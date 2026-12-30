"""Publication : archives PMTiles et fichier JSON, lisibles depuis n'importe quel hébergement statique."""

from __future__ import annotations

import gzip
import io
import json
import zlib
from pathlib import Path

import mapbox_vector_tile
import numpy as np
import shapely
from PIL import Image
from pmtiles.tile import Compression, TileType, tileid_to_zxy, zxy_to_tileid
from pmtiles.writer import Writer
from pyproj import Transformer

from .calcul import ECHELLE_RASTER, relire
from .noyaux import PAS

ZOOM_RACINE = 14  # unité de travail (environ 1,7 km)
ZOOM_RASTER = 17  # en tuiles de 512 px : 0,42 m par pixel à 46° nord
ZOOM_VECTEUR = (13, 16)
ZOOM_POINTS = (7, 12)  # vue d'ensemble : un point par toit
ZOOM_FICHES = 17  # détail des bâtiments, lu au clic : environ 200 m de côté à 46° nord
TAILLE_ARCHIVE = 45_000_000  # octets : GitHub refuse les fichiers de plus de 100 Mo et avertit dès 50
# Une fiche est rangée dans chaque tuile que touche le rectangle englobant du bâtiment. Le site la cherche au milieu
# de la forme affichée, arrondie à 15 cm et parfois coupée au bord d'une tuile : ce milieu y est toujours.
MARGE_FICHES = 0.5
COTE = 512
MONDE = 20037508.342789244
L93_VERS_WEB = Transformer.from_crs(2154, 3857, always_xy=True)
WEB_VERS_L93 = Transformer.from_crs(3857, 2154, always_xy=True)

# Du moins au plus ensoleillé, clarté croissante : lisible en niveaux de gris et sur photo aérienne
COULEURS = ["#2b1f56", "#3f2768", "#552d73", "#6d3376", "#863a73", "#9f426b", "#b64c5f", "#ca5950",
            "#db6a40", "#e87e31", "#f19527", "#f6ad28", "#f8c537", "#f8dc55", "#f9f07d"]


def tuile_vers_web(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    t = 2 * MONDE / 2**z
    return -MONDE + x * t, MONDE - (y + 1) * t, -MONDE + (x + 1) * t, MONDE - y * t


def tuiles_couvrant(bornes: tuple[float, float, float, float], z: int):
    t = 2 * MONDE / 2**z
    xa, ya, xb, yb = bornes
    for x in range(int((xa + MONDE) // t), int((xb + MONDE) // t) + 1):
        for y in range(int((MONDE - yb) // t), int((MONDE - ya) // t) + 1):
            yield x, y


# --- Raster ------------------------------------------------------------------


def table_couleurs(optimum: float) -> tuple[np.ndarray, list[float]]:
    """Table valeur du raster → indice de couleur, et bornes des classes en kWh/m²/an."""
    bornes = np.linspace(0.40 * optimum, 0.98 * optimum, len(COULEURS) - 1)
    niveaux = np.arange(256) * ECHELLE_RASTER
    table = (np.digitize(niveaux, bornes) + 1).astype("u1")
    table[0] = 0
    return table, [round(float(b)) for b in bornes]


PALETTE = np.array([(0, 0, 0, 0)] + [(*bytes.fromhex(c[1:]), 255) for c in COULEURS], "u1")


def _image(indices: np.ndarray) -> bytes:
    """WebP sans perte : un quart de moins que le PNG à palette."""
    tampon = io.BytesIO()
    Image.fromarray(PALETTE[indices]).save(tampon, "WEBP", lossless=True, quality=80, method=4)
    return tampon.getvalue()


def _reduire(v: np.ndarray) -> np.ndarray:
    """Divise la résolution par deux : moyenne des pixels de toit."""
    b = v.reshape(v.shape[0] // 2, 2, v.shape[1] // 2, 2).astype("u2")
    n = (b > 0).sum((1, 3))
    return np.where(n >= 2, b.sum((1, 3)) // np.maximum(n, 1), 0).astype("u1")


def raster_racine(resultats: Path, x: int, y: int, table: np.ndarray) -> list[tuple[int, bytes]]:
    """Toutes les tuiles raster sous une tuile racine."""
    x0, y0, x1, y1 = tuile_vers_web(ZOOM_RACINE, x, y)
    coins = WEB_VERS_L93.transform([x0, x0, x1, x1], [y0, y1, y0, y1])
    xa, xb = min(coins[0]) - 5, max(coins[0]) + 5
    ya, yb = min(coins[1]) - 5, max(coins[1]) + 5
    j0, i0 = int(np.floor(xa / PAS)), int(np.floor(-yb / PAS))
    source = np.zeros((int((yb - ya) / PAS) + 2, int((xb - xa) / PAS) + 2), "u1")
    # Un bâtiment à cheval déborde d'au plus une dalle
    for kx in range(int(xa // 1000) - 1, int(xb // 1000) + 2):
        for ky in range(int(ya // 1000) - 1, int(yb // 1000) + 2):
            fichier = resultats / f"{kx}_{ky}.npz"
            if fichier.exists():
                with np.load(fichier) as d:
                    i, j, v = d["i"] - i0, d["j"] - j0, d["v"]
                ok = (i >= 0) & (j >= 0) & (i < source.shape[0]) & (j < source.shape[1])
                np.maximum.at(source, (i[ok], j[ok]), v[ok])
    if not source.any():
        return []

    # Reprojection par le plus proche voisin, coordonnées interpolées sur une grille de contrôle
    n = COTE << (ZOOM_RASTER - ZOOM_RACINE)
    noeuds = np.linspace(0, n, 65)
    taille = (x1 - x0) / n
    gx, gy = np.meshgrid(x0 + noeuds * taille, y1 - noeuds * taille)
    lx, ly = WEB_VERS_L93.transform(gx, gy)
    centre = np.arange(n) + 0.5
    k = np.minimum((centre / (n / 64)).astype(int), 63)
    f = (centre - noeuds[k]) / (n / 64)

    def interpoler(g, lignes):
        haut = g[k[lignes]][:, k] * (1 - f) + g[k[lignes]][:, k + 1] * f
        bas = g[k[lignes] + 1][:, k] * (1 - f) + g[k[lignes] + 1][:, k + 1] * f
        w = f[lignes][:, None]
        return haut * (1 - w) + bas * w

    valeurs = np.zeros((n, n), "u1")
    for debut in range(0, n, COTE):
        lignes = np.arange(debut, debut + COTE)
        j = np.round(interpoler(lx, lignes) / PAS).astype(int) - j0
        i = np.round(-interpoler(ly, lignes) / PAS).astype(int) - i0
        valeurs[lignes] = source[np.clip(i, 0, source.shape[0] - 1), np.clip(j, 0, source.shape[1] - 1)]

    sortie = []
    for z in range(ZOOM_RASTER, ZOOM_RACINE - 1, -1):
        cotes = valeurs.shape[0] // COTE
        for a in range(cotes):
            for b in range(cotes):
                bloc = valeurs[a * COTE : (a + 1) * COTE, b * COTE : (b + 1) * COTE]
                if bloc.any():
                    tx, ty = (x << (z - ZOOM_RACINE)) + b, (y << (z - ZOOM_RACINE)) + a
                    sortie.append((zxy_to_tileid(z, tx, ty), _image(table[bloc])))
        if z > ZOOM_RACINE:
            valeurs = _reduire(valeurs)
    return sortie


# --- Vecteur -----------------------------------------------------------------


def identifiant(cleabs: str) -> int:
    return int(cleabs) if cleabs.isdigit() else zlib.crc32(cleabs.encode()) + 2**40


def fiche(b: dict) -> dict:
    """Ce que le site ne lit qu'au clic sur un bâtiment."""
    f = {"n": b["panneaux"], "motif": b["motif"], "u": b["usage"] or "", "s": b["surface"], "co": b["commune"],
         "cl": b["classes"], "pans": b["pans"]}
    return f | {"h": b["horizon"]} if b["motif"] else f


def coder_fiches(fiches: dict[int, dict]) -> bytes:
    """Tuile de fiches : un objet JSON, dont les clés sont les identifiants des bâtiments."""
    return gzip.compress(json.dumps(fiches, ensure_ascii=False, separators=(",", ":")).encode(), 9, mtime=0)


def vecteurs_racine(resultats: Path, x: int, y: int, optimum: float,
                    seuils: tuple[float, float]) -> tuple[list[tuple[int, bytes]], list[tuple[int, bytes]]]:
    """Toutes les tuiles vectorielles, puis toutes les tuiles de fiches, sous une tuile de zoom 13."""
    emprise = tuile_vers_web(ZOOM_VECTEUR[0], x, y)
    coins = WEB_VERS_L93.transform([emprise[0], emprise[0], emprise[2], emprise[2]],
                                   [emprise[1], emprise[3], emprise[1], emprise[3]])
    geos, attributs = [], []
    for kx in range(int(min(coins[0]) // 1000) - 1, int(max(coins[0]) // 1000) + 2):
        for ky in range(int(min(coins[1]) // 1000) - 1, int(max(coins[1]) // 1000) + 2):
            fichier = resultats / f"{kx}_{ky}.json.z"
            if fichier.exists():
                for b in relire(fichier):
                    geos.append(shapely.from_wkb(bytes.fromhex(b["geo"])))
                    attributs.append(b)
    if not geos:
        return [], []
    geos = shapely.transform(np.array(geos, object), L93_VERS_WEB.transform, interleaved=False)
    arbre = shapely.STRtree(geos)
    sortie = []
    for z in range(ZOOM_VECTEUR[0], ZOOM_VECTEUR[1] + 1):
        d = z - ZOOM_VECTEUR[0]
        detail = z == ZOOM_VECTEUR[1]
        for tx in range(x << d, (x + 1) << d):
            for ty in range(y << d, (y + 1) << d):
                bornes = tuile_vers_web(z, tx, ty)
                marge = (bornes[2] - bornes[0]) / 64
                cadre = shapely.box(bornes[0] - marge, bornes[1] - marge, bornes[2] + marge, bornes[3] + marge)
                objets = []
                for n in sorted(arbre.query(cadre, predicate="intersects")):
                    b = attributs[n]
                    g = geos[n] if detail else geos[n].simplify((bornes[2] - bornes[0]) / 2048)
                    g = shapely.make_valid(g.intersection(cadre))
                    if g.is_empty or g.area == 0:
                        continue
                    part = b["irr"] / optimum
                    classe = -1 if b["motif"] else 2 if part >= seuils[1] else 1 if part >= seuils[0] else 0
                    a = {"c": classe}
                    if detail:  # de quoi reconnaître le bâtiment d'une adresse
                        a |= {"s": b["surface"], "rnb": b["rnb"] or ""}
                    objets.append({"geometry": g, "properties": a, "id": identifiant(b["id"])})
                if objets:
                    donnees = mapbox_vector_tile.encode(
                        [{"name": "batiments", "features": objets}],
                        default_options={"quantize_bounds": bornes, "extents": 4096},
                    )
                    sortie.append((zxy_to_tileid(z, tx, ty), gzip.compress(donnees, 9, mtime=0)))
    fiches = []
    d = ZOOM_FICHES - ZOOM_VECTEUR[0]
    for tx in range(x << d, (x + 1) << d):
        for ty in range(y << d, (y + 1) << d):
            ici = arbre.query(shapely.box(*tuile_vers_web(ZOOM_FICHES, tx, ty)).buffer(MARGE_FICHES))
            if len(ici):
                tuile = {identifiant(attributs[n]["id"]): fiche(attributs[n]) for n in sorted(ici)}
                fiches.append((zxy_to_tileid(ZOOM_FICHES, tx, ty), coder_fiches(tuile)))
    return sortie, fiches


def points(resultats: Path, optimum: float, seuils: tuple[float, float]) -> list[tuple[int, bytes]]:
    """Tuiles de la vue d'ensemble. Les toits trop proches pour être distingués sont regroupés."""
    xy, classes = [], []
    for fichier in sorted(resultats.glob("*.json.z")):
        for b in relire(fichier):
            if not b["motif"]:
                c = shapely.from_wkb(bytes.fromhex(b["geo"])).centroid
                xy.append((c.x, c.y))
                classes.append(int(np.digitize(b["irr"] / optimum, seuils)))
    if not xy:
        return []
    x, y = L93_VERS_WEB.transform(*np.array(xy).T)
    classes = np.array(classes)
    sortie = []
    for z in range(ZOOM_POINTS[0], ZOOM_POINTS[1] + 1):
        maille = 2 * MONDE / 2**z / 512
        cases, inverse = np.unique(np.floor(np.stack([x + MONDE, MONDE - y], 1) / maille).astype(int), axis=0,
                                   return_inverse=True)
        inverse = inverse.ravel()
        nombre = np.bincount(inverse)
        cx, cy = np.bincount(inverse, x) / nombre, np.bincount(inverse, y) / nombre
        classe = np.round(np.bincount(inverse, classes) / nombre).astype(int)
        for tx, ty in np.unique(cases // 512, axis=0).tolist():
            ici = np.flatnonzero((cases // 512 == (tx, ty)).all(1))
            objets = [{"geometry": shapely.Point(cx[k], cy[k]), "properties": {"c": int(classe[k])}}
                      for k in ici[np.argsort(classe[ici], kind="stable")]]
            donnees = mapbox_vector_tile.encode(
                [{"name": "points", "features": objets}],
                default_options={"quantize_bounds": tuile_vers_web(z, tx, ty), "extents": 4096},
            )
            sortie.append((zxy_to_tileid(z, tx, ty), gzip.compress(donnees, 9, mtime=0)))
    return sortie


# --- Archives ----------------------------------------------------------------


def ecrire_territoire(fichier: Path, donnees: dict) -> int:
    """Écrit `territoire.json` compressé : un stockage de fichiers ne compresse pas lui-même. Le site le reconnaît."""
    octets = gzip.compress(json.dumps(donnees, ensure_ascii=False, separators=(",", ":")).encode(), 9, mtime=0)
    fichier.write_bytes(octets)
    return len(octets)


def lire_territoire_publie(fichier: Path) -> dict:
    octets = fichier.read_bytes()
    return json.loads(gzip.decompress(octets) if octets[:2] == b"\x1f\x8b" else octets)


def ecrire_archives(dossier: Path, nom: str, tuiles: list[tuple[int, bytes]], genre: str, zooms: tuple[int, int],
                    racine: int, bornes: tuple[float, float, float, float], attribution: str) -> list[int]:
    """Répartit les tuiles en archives `nom-0.pmtiles`, `nom-1.pmtiles`… de taille limitée.

    Une tuile racine et toutes ses descendantes restent ensemble. Le site retrouve l'archive d'une tuile
    grâce à la liste renvoyée : l'identifiant de la première tuile racine de chaque archive.
    """
    groupes: dict[int, list] = {}
    for tid, donnees in tuiles:
        z, x, y = tileid_to_zxy(tid)
        d = z - racine
        # La vue d'ensemble, au-dessus des racines, va dans la première archive
        groupes.setdefault(zxy_to_tileid(racine, x >> d, y >> d) if d >= 0 else 0, []).append((tid, donnees))
    debuts, lots, taille = [0], [[]], 0
    for cle in sorted(groupes):  # l'ordre des identifiants suit une courbe de Hilbert : chaque archive est groupée
        poids = sum(len(donnees) for _, donnees in groupes[cle])
        if lots[-1] and taille + poids > TAILLE_ARCHIVE:
            debuts.append(cle)
            lots.append([])
            taille = 0
        lots[-1] += groupes[cle]
        taille += poids
    for perime in dossier.glob(f"{nom}*.pmtiles"):
        perime.unlink()
    for k, lot in enumerate(lots):
        ecrire_pmtiles(dossier / f"{nom}-{k}.pmtiles", lot, genre, zooms, bornes, attribution)
    return debuts


def ecrire_pmtiles(chemin: Path, tuiles: list[tuple[int, bytes]], genre: str, zooms: tuple[int, int],
                   bornes: tuple[float, float, float, float], attribution: str) -> None:
    """`bornes` en degrés (ouest, sud, est, nord)."""
    ouest, sud, est, nord = (round(v * 1e7) for v in bornes)
    temporaire = chemin.with_suffix(".tmp")
    with open(temporaire, "wb") as f:
        w = Writer(f)
        for tid, donnees in sorted(tuiles):
            w.write_tile(tid, donnees)
        metadonnees = {"attribution": attribution, "name": chemin.stem}
        if genre == "vecteur":
            metadonnees["vector_layers"] = [
                {"id": "points", "fields": {}, "minzoom": ZOOM_POINTS[0], "maxzoom": ZOOM_POINTS[1]},
                {"id": "batiments", "fields": {}, "minzoom": ZOOM_VECTEUR[0], "maxzoom": ZOOM_VECTEUR[1]},
            ]
        w.finalize(
            {
                "tile_type": {"vecteur": TileType.MVT, "raster": TileType.WEBP, "fiches": TileType.UNKNOWN}[genre],
                "tile_compression": Compression.NONE if genre == "raster" else Compression.GZIP,
                "min_zoom": zooms[0], "max_zoom": zooms[1],
                "min_lon_e7": ouest, "min_lat_e7": sud, "max_lon_e7": est, "max_lat_e7": nord,
                "center_zoom": zooms[0],
                "center_lon_e7": (ouest + est) // 2, "center_lat_e7": (sud + nord) // 2,
            },
            metadonnees,
        )
    temporaire.replace(chemin)


def bornes_wgs84(geo_l93) -> tuple[float, float, float, float]:
    g = shapely.transform(geo_l93, Transformer.from_crs(2154, 4326, always_xy=True).transform, interleaved=False)
    return g.bounds
