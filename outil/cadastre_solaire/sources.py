"""Téléchargement (avec cache) des données ouvertes. Aucune clé d'API n'est nécessaire.

- communes : geo.api.gouv.fr
- bâtiments : BD TOPO® (IGN), service WFS de la Géoplateforme
- MNS à 50 cm : LiDAR HD (IGN), service WMS de la Géoplateforme
- MNT à 2 m et 25 m : RGE ALTI® / BD ALTI® (IGN), même service
- rayonnement horaire : EUMETSAT SARAH-3, via l'API Open-Meteo
- température : réanalyse ERA5, via l'API Open-Meteo
"""

from __future__ import annotations

import json
import threading
import time
import zlib
from pathlib import Path

import numpy as np
import requests

WMS = "https://data.geopf.fr/wms-r/wms"
WFS = "https://data.geopf.fr/wfs/ows"
GEO = "https://geo.api.gouv.fr"
CLIMAT = "https://satellite-api.open-meteo.com/v1/archive"
METEO = "https://archive-api.open-meteo.com/v1/archive"

COUCHE_MNS = "IGNF_LIDAR-HD_MNS_ELEVATION.ELEVATIONGRIDCOVERAGE.LAMB93"
COUCHE_MNT_FIN = "ELEVATION.ELEVATIONGRIDCOVERAGE.HIGHRES"
COUCHE_MNT = "ELEVATION.ELEVATIONGRIDCOVERAGE"

ABSENT = -9999.0
_local = threading.local()


def _get(url: str, params: dict, essais: int = 6, delai: int = 90) -> requests.Response:
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
    attente = 2.0
    for essai in range(essais):
        try:
            r = _local.session.get(url, params=params, timeout=delai)
            if r.status_code == 200:
                return r
            erreur = f"HTTP {r.status_code} : {r.text[:200]}"
            if r.status_code not in (408, 429, 500, 502, 503, 504):
                break
        except requests.RequestException as e:
            erreur = str(e)
        if essai < essais - 1:
            time.sleep(attente)
            attente = min(attente * 2, 30)
    raise RuntimeError(f"Échec de {url} ({erreur})")


def _ecrire(chemin: Path, contenu: bytes) -> None:
    """Écriture atomique : une interruption ne laisse jamais un fichier tronqué en cache."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    temporaire = chemin.with_suffix(f".{threading.get_ident()}.tmp")
    temporaire.write_bytes(contenu)
    temporaire.replace(chemin)


# --- Limites administratives -------------------------------------------------


def communes(cache: Path, epci: str | None, codes: list[str]) -> list[dict]:
    """Liste de communes (Feature GeoJSON, WGS84)."""
    fichier = cache / f"communes-{epci or '-'.join(codes)}.json"
    if not fichier.exists():
        champs = {"fields": "nom,code,population", "format": "geojson", "geometry": "contour"}
        if epci:
            resultat = _get(f"{GEO}/epcis/{epci}/communes", champs).json()["features"]
        else:
            resultat = [_get(f"{GEO}/communes/{c}", champs).json() for c in codes]
        if not resultat:
            raise RuntimeError(f"Aucune commune trouvée pour {epci or codes}")
        _ecrire(fichier, json.dumps(resultat).encode())
    return json.loads(fichier.read_bytes())


# --- Bâtiments ---------------------------------------------------------------


def batiments(cache: Path, kx: int, ky: int) -> list[dict]:
    """Bâtiments BD TOPO touchant la dalle d'un kilomètre (coordonnées Lambert 93)."""
    fichier = cache / "bati" / f"{kx}_{ky}.json.z"
    if not fichier.exists():
        objets, debut = [], 0
        while True:
            page = _get(
                WFS,
                {
                    "SERVICE": "WFS",
                    "VERSION": "2.0.0",
                    "REQUEST": "GetFeature",
                    "TYPENAMES": "BDTOPO_V3:batiment",
                    "OUTPUTFORMAT": "application/json",
                    "SRSNAME": "EPSG:2154",
                    "SORTBY": "cleabs",
                    "COUNT": 5000,
                    "STARTINDEX": debut,
                    "BBOX": f"{kx * 1000},{ky * 1000},{kx * 1000 + 1000},{ky * 1000 + 1000},EPSG:2154",
                },
            ).json()["features"]
            objets += page
            debut += len(page)
            if len(page) < 5000:
                break
        gardes = ("cleabs", "nature", "usage_1", "construction_legere", "etat_de_l_objet", "hauteur",
                  "nombre_de_logements", "identifiants_rnb")
        leger = [
            {"geometry": o["geometry"], "properties": {k: o["properties"].get(k) for k in gardes}}
            for o in objets
        ]
        _ecrire(fichier, zlib.compress(json.dumps(leger).encode(), 6))
    return json.loads(zlib.decompress(fichier.read_bytes()))


# --- Altimétrie --------------------------------------------------------------


def _altitudes(couche: str, x0: float, y0: float, x1: float, y1: float, pas: float) -> np.ndarray:
    largeur, hauteur = round((x1 - x0) / pas), round((y1 - y0) / pas)
    r = _get(
        WMS,
        {
            "SERVICE": "WMS",
            "VERSION": "1.3.0",
            "REQUEST": "GetMap",
            "LAYERS": couche,
            "STYLES": "normal",
            "CRS": "EPSG:2154",
            "BBOX": f"{x0},{y0},{x1},{y1}",
            "WIDTH": largeur,
            "HEIGHT": hauteur,
            "FORMAT": "image/x-bil;bits=32",
        },
        delai=180,
    )
    if len(r.content) != 4 * largeur * hauteur:
        raise RuntimeError(f"Réponse inattendue du WMS pour {couche} : {r.content[:200]!r}")
    return np.frombuffer(r.content, "<f4").reshape(hauteur, largeur)


def _lire_altitudes(fichier: Path) -> np.ndarray:
    brut = zlib.decompress(fichier.read_bytes())
    lignes, colonnes = np.frombuffer(brut, "<i4", 2)
    base, unite = np.frombuffer(brut, "<f4", 2, 8)
    q = np.frombuffer(brut, "<u2", offset=16).reshape(lignes, colonnes)
    z = q.astype("f4") * unite + base
    z[q == 65535] = ABSENT
    return z


def _stocker_altitudes(fichier: Path, z: np.ndarray) -> None:
    """Entiers 16 bits au centimètre (ou plus grossier si le relief l'impose), compressés."""
    valide = z > -500
    base = float(z[valide].min()) if valide.any() else 0.0
    etendue = float(z[valide].max()) - base if valide.any() else 0.0
    unite = max(0.01, etendue / 65000)
    q = np.full(z.shape, 65535, "<u2")
    q[valide] = np.round((z[valide] - base) / unite)
    entete = np.array(z.shape, "<i4").tobytes() + np.array([base, unite], "<f4").tobytes()
    _ecrire(fichier, zlib.compress(entete + q.tobytes(), 1))


def dalle_mns(cache: Path, kx: int, ky: int, marge: int, lire: bool = True) -> np.ndarray | None:
    """MNS LiDAR HD d'une dalle kilométrique et de sa marge.

    Le pixel (i, j) est centré sur x = kx*1000 - marge + j/2, y = (ky+1)*1000 + marge - i/2 :
    c'est la grille native de l'IGN, il n'y a donc aucun rééchantillonnage.
    """
    fichier = cache / "mns" / f"{kx}_{ky}_{marge}.z"
    if not fichier.exists():
        x0, y0 = kx * 1000 - marge - 0.25, ky * 1000 - marge + 0.25
        cote = 1000 + 2 * marge
        _stocker_altitudes(fichier, _altitudes(COUCHE_MNS, x0, y0, x0 + cote, y0 + cote, 0.5))
    return _lire_altitudes(fichier) if lire else None


def dalle_sol(cache: Path, kx: int, ky: int, marge: int, lire: bool = True) -> np.ndarray | None:
    """Altitude du sol à 2 m sur la même emprise."""
    fichier = cache / "sol" / f"{kx}_{ky}_{marge}.z"
    if not fichier.exists():
        x0, y0 = kx * 1000 - marge - 0.25, ky * 1000 - marge + 0.25
        cote = 1000 + 2 * marge
        _stocker_altitudes(fichier, _altitudes(COUCHE_MNT_FIN, x0, y0, x0 + cote, y0 + cote, 2.0))
    return _lire_altitudes(fichier) if lire else None


def relief(cache: Path, emprise: tuple[float, float, float, float], portee: int) -> tuple[np.ndarray, float, float, float]:
    """MNT à 25 m autour du territoire, pour l'horizon lointain. Renvoie (z, x_gauche, y_haut, pas)."""
    pas = 25.0
    x0, y0 = (np.floor((v - portee) / 1000) * 1000 for v in emprise[:2])
    x1, y1 = (np.ceil((v + portee) / 1000) * 1000 for v in emprise[2:])
    fichier = cache / f"relief-{x0:.0f}_{y0:.0f}_{x1:.0f}_{y1:.0f}.npy"
    if not fichier.exists():
        bloc = 100_000  # le WMS limite une image à 5010 pixels de côté
        lignes = []
        for yb in np.arange(y1, y0, -bloc):
            ya = max(yb - bloc, y0)
            lignes.append(np.hstack([
                _altitudes(COUCHE_MNT, xa, ya, min(xa + bloc, x1), yb, pas) for xa in np.arange(x0, x1, bloc)
            ]))
        z = np.vstack(lignes)
        fichier.parent.mkdir(parents=True, exist_ok=True)
        np.save(fichier, np.where(z < -500, 0, z).astype("f4"))
    return np.load(fichier), float(x0), float(y1), pas


# --- Climat ------------------------------------------------------------------


def rayonnement(cache: Path, lat: float, lon: float, debut: int, fin: int) -> dict[str, np.ndarray]:
    """Séries horaires (heure de fin de cumul, UTC) : global, direct horizontal, diffus, température."""
    champs = {"g": "shortwave_radiation", "b": "direct_radiation", "d": "diffuse_radiation"}
    series: dict[str, list] = {k: [] for k in ("t", *champs)}
    for annee in range(debut, fin + 1):
        fichier = cache / "climat" / f"{lat:.2f}_{lon:.2f}_{annee}.json"
        if not fichier.exists():
            r = _get(
                CLIMAT,
                {
                    "latitude": round(lat, 2),
                    "longitude": round(lon, 2),
                    "start_date": f"{annee}-01-01",
                    "end_date": f"{annee}-12-31",
                    "hourly": ",".join(champs.values()),
                    "models": "eumetsat_sarah3",
                    "timezone": "GMT",
                },
            )
            _ecrire(fichier, r.content)
        h = json.loads(fichier.read_bytes())["hourly"]
        series["t"] += h["time"]
        for k, nom in champs.items():
            series[k] += [np.nan if v is None else v for v in h[nom]]
    return {
        "t": np.array(series["t"], "datetime64[m]"),
        **{k: np.array(series[k], "f8") for k in champs},
    }


def temperatures(cache: Path, lat: float, lon: float, altitude: float, debut: int, fin: int) -> list[float]:
    """Température moyenne de chaque mois (°C), réanalyse ERA5 ramenée à l'altitude des habitations."""
    fichier = cache / "climat" / f"temperature_{lat:.2f}_{lon:.2f}_{altitude:.0f}_{debut}_{fin}.json"
    if not fichier.exists():
        r = _get(
            METEO,
            {
                "latitude": round(lat, 2),
                "longitude": round(lon, 2),
                "elevation": round(altitude),
                "start_date": f"{debut}-01-01",
                "end_date": f"{fin}-12-31",
                "daily": "temperature_2m_mean",
                "timezone": "GMT",
            },
        )
        _ecrire(fichier, r.content)
    j = json.loads(fichier.read_bytes())["daily"]
    mois = np.array([int(t[5:7]) - 1 for t in j["time"]])
    valeurs = np.array([np.nan if v is None else v for v in j["temperature_2m_mean"]], "f8")
    return [round(float(np.nanmean(valeurs[mois == m])), 1) for m in range(12)]
