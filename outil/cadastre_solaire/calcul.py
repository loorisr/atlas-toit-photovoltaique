"""Calcul du potentiel solaire, dalle par dalle d'un kilomètre."""

from __future__ import annotations

import json
import zlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import shapely
from pyproj import Proj, Transformer
from shapely.geometry import shape

from . import noyaux, sources
from .config import Parametres
from .noyaux import PAS
from .soleil import Climat, meilleur_plan, plan_degage, rangees

ECHELLE_RASTER = 8  # un niveau du raster = 8 kWh/m²/an
NATURES_EXCLUES = {"Serre", "Silo"}
HORIZON_ZERO, HORIZON_MAX = ord("#"), 56  # un caractère par degré, de « # » à « [ » : ni guillemet, ni barre oblique
DIRECTIONS_PAN = 36  # horizon publié avec chaque pan : assez fin pour l'heure des ombres, et léger

VERS_WGS84 = Transformer.from_crs(2154, 4326, always_xy=True)
VERS_L93 = Transformer.from_crs(4326, 2154, always_xy=True)


@dataclass
class Commune:
    code: str
    contour: object  # Lambert 93
    lat: float
    lon: float
    climat: Climat
    population: float = 1.0

    def __post_init__(self):
        c = self.climat
        # azimut géographique = azimut Lambert 93 + convergence
        self.convergence = Proj(2154).get_factors(self.lon, self.lat).meridian_convergence
        az = np.radians((c.azimut - self.convergence) % 360)
        cos_h = np.sqrt(1 - c.sin_h**2)
        self.soleil = (c.mois, az, c.sin_h / cos_h, cos_h * np.sin(az), cos_h * np.cos(az), c.sin_h, c.direct)


@dataclass
class Contexte:
    """Tout ce qui est commun aux dalles. Partagé avec les processus fils par `fork`."""

    cache: Path
    p: Parametres
    communes: list[Commune]
    relief: tuple[np.ndarray, float, float, float]

    def __post_init__(self):
        # Une seule référence pour tout le territoire : une couleur ou une classe veut dire partout la même chose
        self.optimum = float(np.average([meilleur_plan(c.climat, self.p.albedo)[0] for c in self.communes],
                                        weights=[c.population for c in self.communes]))
        self.rayons = noyaux.rayons_proches(self.p.azimuts, self.p.marge_m)
        self.arbre = shapely.STRtree([c.contour for c in self.communes])


def batiments_retenus(ctx: Contexte, kx: int, ky: int) -> list[dict]:
    """Bâtiments dont le point intérieur est dans la dalle et dans le territoire."""
    candidats = []
    for b in sources.batiments(ctx.cache, kx, ky):
        geo = shapely.make_valid(shapely.force_2d(shape(b["geometry"])))
        point = geo.representative_point()
        if not (kx * 1000 <= point.x < kx * 1000 + 1000 and ky * 1000 <= point.y < ky * 1000 + 1000):
            continue
        a = b["properties"]
        if (geo.area < ctx.p.surface_min_batiment_m2 or a["nature"] in NATURES_EXCLUES
                or a["etat_de_l_objet"] not in (None, "En service")):
            continue
        candidats.append((point, {"geo": geo, **a}))
    if not candidats:
        return []
    lieu = {}
    for n, k in ctx.arbre.query([point for point, _ in candidats], predicate="within").T.tolist():
        lieu.setdefault(n, ctx.communes[k])
    return [{**b, "lieu": lieu[n]} for n, (_, b) in enumerate(candidats) if n in lieu]


def _fenetre(geo, x0: float, y0: float, forme: tuple[int, int]):
    """Fenêtre de pixels (i0, i1, j0, j1) couvrant une géométrie."""
    xa, ya, xb, yb = geo.bounds
    return (max(int((y0 - yb) / PAS), 0), min(int((y0 - ya) / PAS) + 2, forme[0]),
            max(int((xa - x0) / PAS), 0), min(int((xb - x0) / PAS) + 2, forme[1]))


def _dedans(geo, fen, x0, y0) -> np.ndarray:
    i0, i1, j0, j1 = fen
    x, y = np.meshgrid(x0 + np.arange(j0, j1) * PAS, y0 - np.arange(i0, i1) * PAS)
    shapely.prepare(geo)
    return shapely.contains_xy(geo, x, y)


def _axe_principal(geo) -> float:
    """Azimut (grille) de la façade la plus proche du sud."""
    xy = np.array(shapely.minimum_rotated_rectangle(geo).exterior.coords)
    d = np.diff(xy[:3], axis=0)
    long = d[np.argmax(np.hypot(*d.T))]
    az = np.degrees(np.arctan2(long[0], long[1]))
    return min(((az + q) % 360 for q in (0, 90, 180, 270)), key=lambda v: abs(v - 180))


def _vecteurs(azimut_grille: float, contraction: float):
    a = np.radians(azimut_grille)
    return np.cos(a), -np.sin(a), np.sin(a) * contraction, np.cos(a) * contraction


def _en_rangs(rangs: list[int], colonnes: list[float]) -> list[list]:
    """Regroupe des panneaux triés en files [rang, première colonne, nombre].

    Une colonne est entière quand elle suit l'alignement du pan, fractionnaire sinon.
    """
    files = []
    for kv, ku in zip(rangs, colonnes):
        if files and files[-1][0] == kv and abs(files[-1][1] + files[-1][2] - ku) < 0.01:
            files[-1][2] += 1
        else:
            files.append([kv, ku, 1])

    par_rang: dict[int, list] = {}
    for f in files:
        par_rang.setdefault(f[0], []).append(f)

    def isole(kv, ku, n):
        """Un panneau seul n'a pas d'intérêt : il doit toucher un rang voisin sur la moitié de sa largeur."""
        return n == 1 and not any(min(ku + 1, debut + m) - max(ku, debut) >= 0.5
                                  for d in (-1, 1) for _, debut, m in par_rang.get(kv + d, []))

    # Arrondi au centimètre ; un entier s'écrit plus court dans les tuiles
    return [[kv, int(r) if (r := round(ku, 2)).is_integer() else r, n]
            for kv, ku, n in files if not isole(kv, ku, n)]


def _sous_panneaux(files, du, dv, lu, lv, pas_v, vecteurs, i_ref, j_ref) -> tuple[np.ndarray, np.ndarray]:
    """Pixels (lignes, colonnes) les plus proches de 16 points répartis sur chaque panneau."""
    ux, uy, vx, vy = vecteurs
    quarts = (np.arange(4) + 0.5) / 4
    rangs = np.concatenate([np.full(n, kv) for kv, _, n in files])
    colonnes = np.concatenate([ku + np.arange(n) for _, ku, n in files])
    u = du + (colonnes[:, None, None] + quarts[:, None]) * lu
    v = dv + rangs[:, None, None] * pas_v + quarts * lv
    x, y = u * ux + v * vx, u * uy + v * vy
    return np.round(i_ref - y / PAS).astype(int).ravel(), np.round(j_ref + x / PAS).astype(int).ravel()


def _coder_horizon(hauteurs: np.ndarray, convergence: float, directions: int) -> str:
    """Horizon lisible par le site : un caractère par direction depuis le nord géographique, au degré près."""
    n = len(hauteurs)
    geographique = np.arange(directions) * 360 / directions
    grille = (geographique - convergence) % 360 * n / 360  # le calcul est fait par rapport au nord de la carte
    h = np.interp(grille, np.arange(n + 1), np.append(hauteurs, hauteurs[0]))
    return bytes((HORIZON_ZERO + np.clip(np.round(h), 0, HORIZON_MAX)).astype("u1")).decode("ascii")


def _relief_autour(ctx: Contexte, x: float, y: float, alt: float) -> np.ndarray:
    """Tangente de l'horizon des montagnes dans chaque direction."""
    return noyaux.horizon_lointain(*ctx.relief, x, y, alt, ctx.p.azimuts, float(ctx.p.marge_m),
                                   float(ctx.p.portee_relief_m))


def _calepiner(ctx: Contexte, lieu: Commune, geo, dans_pan, irr, z, plan, pente, azimut):
    """Pose les panneaux sur un pan. Renvoie un dict, ou None si rien ne tient.

    Si aucune place n'est assez ensoleillée pour être « appropriée », on accepte des places qui le sont moins :
    le pan est alors marqué `faible`, et le site ne l'équipe que sur demande.
    """
    p = ctx.p
    # On ne garde que le pan et un pixel de marge ; le plan est ramené au nouveau coin
    ii, jj = np.nonzero(dans_pan)
    i0, j0 = ii.min() - 1, jj.min() - 1

    def decoupe(t, vide):
        return np.pad(t, 1, constant_values=vide)[i0 + 1:ii.max() + 3, j0 + 1:jj.max() + 3]

    a, b, c = plan
    pan, irr = noyaux.boucher_trous(decoupe(dans_pan, False), decoupe(irr, 0), decoupe(z, -9999.0),
                                    a, b, c + (a * j0 - b * i0) * PAS, p.bosse_max_m)
    i_ref, j_ref = float(ii.mean() - i0), float(jj.mean() - j0)
    jeu = 0.02
    plat = pente < p.pente_plate_deg
    utile = noyaux.zone_utile(pan, p.recul_toit_plat_m if plat else p.recul_m)
    if plat:
        azimut = _axe_principal(geo)
        horizontal = plan_degage(lieu.climat, 0, 180, p.albedo)
        incline = rangees(lieu.climat, p.inclinaison_toit_plat_deg, azimut + lieu.convergence, p.albedo,
                          p.panneau_large_m, p.pas_rangee_toit_plat_m)
        facteur, gain = incline / horizontal, float(incline.sum() / horizontal.sum())
        profondeur = p.panneau_large_m * np.cos(np.radians(p.inclinaison_toit_plat_deg))
        essais = [(2, p.panneau_long_m + jeu, profondeur, p.pas_rangee_toit_plat_m, 1.0)]
    else:
        facteur, gain = np.ones(12), 1.0
        c = float(np.cos(np.radians(pente)))
        essais = [
            (0, p.panneau_large_m + jeu, p.panneau_long_m + jeu, p.panneau_long_m + jeu, c),
            (1, p.panneau_long_m + jeu, p.panneau_large_m + jeu, p.panneau_large_m + jeu, c),
        ]
    for seuil, faible in ((p.seuil_approprie, False), (p.seuil_pose, True)):
        if irr[pan].max() * gain < ctx.optimum * seuil:
            continue  # aucun point n'atteint le seuil : aucun panneau ne l'atteindra
        meilleur = None
        for pose, lu, lv, pas_v, contraction in essais:
            ux, uy, vx, vy = vecteurs = _vecteurs(azimut, contraction)
            du, dv, rangs, colonnes = noyaux.placer_panneaux(
                utile, pan, irr * gain, i_ref, j_ref, ux, uy, vx, vy, lu, lv, pas_v, ctx.optimum * seuil)
            files = _en_rangs(rangs.tolist(), colonnes.tolist())
            n = sum(f[2] for f in files)
            if n and (meilleur is None or n > meilleur["n"]):
                dx, dy = du * ux + dv * vx, du * uy + dv * vy
                i, j = _sous_panneaux(files, du, dv, lu, lv, pas_v, vecteurs, i_ref + i0, j_ref + j0)
                meilleur = {"n": n, "pose": pose, "rangs": files, "pixels": (i, j), "faible": faible,
                            "origine": (i_ref + i0 - dy / PAS, j_ref + j0 + dx / PAS)}
        if meilleur:
            return meilleur | {"azimut": azimut, "facteur": facteur}
    return None


def _sans_resultat(ctx: Contexte, b: dict, motif: str, sol: float) -> dict:
    """Bâtiment gardé sur la carte sans calcul : le site propose alors une saisie manuelle.

    motif : « absent » (pas de relevé laser à cet endroit), « recent » (rien de bâti au moment du relevé)
    ou « illisible » (aucun pan reconnu). `horizon` est celui des montagnes, seule ombre connue ici ; `sol` est
    l'altitude du terrain.
    """
    centre = b["geo"].representative_point()
    if sol < -500:  # pas de terrain fin à cet endroit : celui du relief lointain suffit
        rel, rx, ry, pas = ctx.relief
        i, j = int((ry - centre.y) / pas), int((centre.x - rx) / pas)
        sol = float(rel[min(max(i, 0), rel.shape[0] - 1), min(max(j, 0), rel.shape[1] - 1)])
    relief = _relief_autour(ctx, centre.x, centre.y, sol + (b["hauteur"] or 5.0))
    return {**_identite(b), "surface": round(b["geo"].area, 1), "classes": [0, 0, 0], "irr": 0, "panneaux": 0,
            "kwh": 0, "pans": [], "motif": motif,
            "horizon": _coder_horizon(np.degrees(np.arctan(relief)), b["lieu"].convergence, len(relief))}


def _identite(b: dict) -> dict:
    return {"id": b["cleabs"].removeprefix("BATIMENT").lstrip("0"), "rnb": b["identifiants_rnb"],
            "commune": b["lieu"].code, "usage": b["usage_1"], "hauteur": b["hauteur"],
            "geo": shapely.to_wkb(b["geo"]).hex()}


def traiter_dalle(ctx: Contexte, kx: int, ky: int) -> tuple[list[dict], dict[str, np.ndarray]]:
    """Renvoie (bâtiments, raster creux) pour une dalle."""
    p = ctx.p
    bats = batiments_retenus(ctx, kx, ky)
    vide = {"i": np.zeros(0, "i4"), "j": np.zeros(0, "i4"), "v": np.zeros(0, "u1")}
    if not bats:
        return [], vide
    z = sources.dalle_mns(ctx.cache, kx, ky, p.marge_m)
    sol = sources.dalle_sol(ctx.cache, kx, ky, p.marge_m)
    x0, y0 = kx * 1000.0 - p.marge_m, ky * 1000.0 + 1000 + p.marge_m
    sol = np.repeat(np.repeat(sol, 4, 0), 4, 1)[: z.shape[0], : z.shape[1]]
    toit = (z > -500) & (z - sol > p.hauteur_min_m)

    # À qui appartient chaque pixel : l'emprise au sol, puis les débords de toit possibles
    emprise = np.full(z.shape, -1, np.int32)
    for n, b in enumerate(bats):
        f = _fenetre(b["geo"], x0, y0, z.shape)
        bloc = emprise[f[0]:f[1], f[2]:f[3]]
        bloc[_dedans(b["geo"], f, x0, y0) & (bloc < 0)] = n
    tours = round(p.debord_m / PAS)
    etendue = noyaux.dilater(emprise.copy(), tours)

    seuils = ctx.optimum * np.array([p.seuil_approprie, p.seuil_tres_approprie])
    sortie, raster = [], []
    for n, b in enumerate(bats):
        f = _fenetre(b["geo"].buffer(p.debord_m + 1), x0, y0, z.shape)
        fen = np.s_[f[0]:f[1], f[2]:f[3]]
        lieu = b["lieu"]
        centre = b["geo"].representative_point()
        terrain = float(sol[min(int((y0 - centre.y) / PAS), sol.shape[0] - 1),
                            min(int((centre.x - x0) / PAS), sol.shape[1] - 1)])
        sol_bati = emprise[fen] == n
        masque = sol_bati & toit[fen]
        if (z[fen][sol_bati] < -500).sum() > 0.5 * sol_bati.sum():
            sortie.append(_sans_resultat(ctx, b, "absent", terrain))
            continue
        if masque.sum() * PAS**2 < p.surface_min_batiment_m2 / 2:
            sortie.append(_sans_resultat(ctx, b, "recent", terrain))
            continue
        zf = z[fen].astype(np.float64)
        local, qualite = noyaux.plans_locaux(zf, masque)
        etiq, plans = noyaux.segmenter(zf, masque, (etendue[fen] == n) & toit[fen], tours, local, qualite,
                                       int(p.surface_min_pan_m2 / PAS**2))

        # Chaque pixel porte le plan de son pan, ou à défaut son plan local
        ii, jj = np.nonzero(masque | (etiq > 0))
        a, b_ = local[ii, jj, 0].astype(np.float64), local[ii, jj, 1].astype(np.float64)
        alt = zf[ii, jj].copy()
        e = etiq[ii, jj]
        dans = e > 0
        if dans.any():
            pl = plans[e[dans] - 1]
            a[dans], b_[dans] = pl[:, 0], pl[:, 1]
            alt[dans] = pl[:, 0] * jj[dans] * PAS - pl[:, 1] * ii[dans] * PAS + pl[:, 2]
        garde = np.hypot(a, b_) < np.tan(np.radians(p.pente_max_deg))
        ii, jj, a, b_, alt, e = (v[garde] for v in (ii, jj, a, b_, alt, e))
        if not len(ii):
            sortie.append(_sans_resultat(ctx, b, "illisible", terrain))
            continue

        loin = _relief_autour(ctx, centre.x, centre.y, float(np.median(alt)))
        mensuel = noyaux.irradiation(z, ii + f[0], jj + f[2], alt, a, b_, loin, *ctx.rayons, *lieu.soleil,
                                     lieu.climat.diffus, lieu.climat.global_h, p.albedo)
        annuel = mensuel.sum(1)
        raster.append((ii + f[0], jj + f[2], np.clip(np.round(annuel / ECHELLE_RASTER), 1, 255)))

        irr = np.zeros(masque.shape, np.float32)
        irr[ii, jj] = annuel
        numero = np.full(masque.shape, -1)  # du pixel à sa ligne dans `mensuel`
        numero[ii, jj] = np.arange(len(ii))
        pans, classes, recu = [], np.zeros(3), 0.0
        for k, (pa, pb, pc) in enumerate(plans, 1):
            px = e == k
            if not px.any():
                continue
            pente = float(np.degrees(np.arctan(np.hypot(pa, pb))))
            aire = PAS**2 / np.cos(np.radians(pente))
            classes += np.bincount(2 - np.digitize(annuel[px], seuils), minlength=3) * aire
            azimut = float(np.degrees(np.arctan2(-pa, -pb))) % 360
            pose = _calepiner(ctx, lieu, b["geo"], etiq == k, irr, zf, (pa, pb, pc), pente, azimut)
            mois = mensuel[px].mean(0)
            pan = {"s": round(float(px.sum() * aire), 1), "p": round(pente),
                   "a": round((azimut + lieu.convergence) % 360) % 360,
                   "m": [round(float(v)) for v in mois], "n": 0}
            if pose:
                # La production vient des seuls pixels sous les panneaux, pas des coins à l'ombre laissés vides
                sous = numero[pose["pixels"]]
                sous = sous[(sous >= 0) & (e[sous] == k)]
                points = np.unique(sous)
                points = points[np.linspace(0, len(points) - 1, min(len(points), 64)).astype(int)]
                horizon = np.median(noyaux.horizons(z, ii[points] + f[0], jj[points] + f[2], alt[points], loin,
                                                    *ctx.rayons), axis=0)
                oi, oj = pose["origine"]
                lon, lat = VERS_WGS84.transform(x0 + (f[2] + oj) * PAS, y0 - (f[0] + oi) * PAS)
                pan |= {"n": pose["n"], "t": pose["pose"], "o": [round(lon, 7), round(lat, 7)], "r": pose["rangs"],
                        "m": [round(float(v)) for v in mensuel[sous].mean(0) * pose["facteur"]],
                        "h": _coder_horizon(horizon, lieu.convergence, DIRECTIONS_PAN)}
                if pose["faible"]:
                    pan["f"] = 1
                mois = mois * pose["facteur"]
                if pose["pose"] == 2:
                    pan["a"] = round((pose["azimut"] + lieu.convergence) % 360) % 360
            pans.append(pan)
            recu += float(mois.sum()) * pan["s"]
        if not pans:
            sortie.append(_sans_resultat(ctx, b, "illisible", terrain))
            continue
        pans.sort(key=lambda q: (q["n"] == 0, "f" in q, -sum(q["m"])))
        appropries = [q for q in pans if "f" not in q]  # les autres ne comptent ni dans le total, ni dans le bilan
        nb = sum(q["n"] for q in appropries)
        surface = sum(q["s"] for q in pans)
        sortie.append({
            **_identite(b),
            "surface": round(surface, 1),
            "classes": [round(float(c)) for c in classes],
            "irr": round(recu / surface),
            "panneaux": nb,
            "kwh": round(sum(q["n"] * sum(q["m"]) for q in appropries) * p.panneau_wc / 1000 * p.ratio_performance),
            "pans": pans,
            "motif": "",
        })
    if raster:
        # Indices dans la grille nationale : colonne = 2x, ligne = -2y
        i = np.concatenate([r[0] for r in raster]) - round(y0 / PAS)
        j = np.concatenate([r[1] for r in raster]) + round(x0 / PAS)
        vide = {"i": i.astype("i4"), "j": j.astype("i4"), "v": np.concatenate([r[2] for r in raster]).astype("u1")}
    return sortie, vide


def enregistrer(dossier: Path, kx: int, ky: int, bats: list[dict], raster: dict[str, np.ndarray]) -> None:
    dossier.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(dossier / f"{kx}_{ky}.npz", **raster)
    # Le fichier des bâtiments est écrit en dernier : sa présence signale une dalle terminée
    temporaire = dossier / f"{kx}_{ky}.tmp"
    temporaire.write_bytes(zlib.compress(json.dumps(bats).encode(), 6))
    temporaire.replace(dossier / f"{kx}_{ky}.json.z")


def relire(fichier: Path) -> list[dict]:
    return json.loads(zlib.decompress(fichier.read_bytes()))
