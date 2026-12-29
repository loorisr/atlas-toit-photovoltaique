"""Position du soleil et climat type.

Le climat horaire de plusieurs années est résumé en une « année type » : pour chaque mois et
chaque heure, l'énergie directe (rayonnement circumsolaire compris) et l'énergie diffuse
isotrope. Le modèle de transposition est celui de Hay et Davies.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

JOURS_MOIS = np.array([31, 28.25, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31])
PREMIER_JOUR = np.array([0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334])
CONSTANTE_SOLAIRE = 1361.0


def position(jour: np.ndarray, heure_utc: np.ndarray, lat: float, lon: float):
    """Azimut (degrés depuis le nord, sens horaire) et sinus de la hauteur du soleil.

    `jour` va de 1 à 365. Formules de Spencer : précision d'environ 0,3°.
    """
    g = 2 * np.pi * (jour - 1 + (heure_utc - 12) / 24) / 365.0
    decl = (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g) - 0.006758 * np.cos(2 * g)
            + 0.000907 * np.sin(2 * g) - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))
    equation = 229.18 * (0.000075 + 0.001868 * np.cos(g) - 0.032077 * np.sin(g)
                         - 0.014615 * np.cos(2 * g) - 0.040849 * np.sin(2 * g))
    angle = np.radians((heure_utc * 60 + equation + 4 * lon) / 4 - 180)
    phi = np.radians(lat)
    sin_h = np.sin(phi) * np.sin(decl) + np.cos(phi) * np.cos(decl) * np.cos(angle)
    est = -np.cos(decl) * np.sin(angle)
    nord = np.cos(phi) * np.sin(decl) - np.sin(phi) * np.cos(decl) * np.cos(angle)
    return np.degrees(np.arctan2(est, nord)) % 360, sin_h


def extraterrestre(jour: np.ndarray) -> np.ndarray:
    return CONSTANTE_SOLAIRE * (1 + 0.033 * np.cos(2 * np.pi * jour / 365.0))


@dataclass
class Climat:
    """Climat type. Énergies en Wh/m² sur le mois entier."""

    # Une entrée par position du soleil échantillonnée
    mois: np.ndarray
    azimut: np.ndarray
    sin_h: np.ndarray
    direct: np.ndarray  # normal au soleil, circumsolaire compris
    # Une valeur par mois
    diffus: np.ndarray
    global_h: np.ndarray
    # Profils horaires pour le site : [mois, type de jour, heure UTC] en W/m² moyens
    profil_direct: np.ndarray
    profil_diffus: np.ndarray


def tables_horaires(series: dict[str, np.ndarray], lat: float, lon: float) -> dict[str, np.ndarray]:
    """Moyennes par mois et par heure UTC, à partir des séries d'un point climatique (W/m²)."""
    t, g, b, d = series["t"], series["g"], series["b"], series["d"]
    fin = t.astype("datetime64[h]")
    debut = fin - np.timedelta64(1, "h")  # les cumuls sont horodatés en fin d'heure
    date = debut.astype("datetime64[D]")
    mois = debut.astype("datetime64[M]").astype(int) % 12
    jour = (date - debut.astype("datetime64[Y]").astype("datetime64[D]")).astype(int) + 1
    heure = (debut - date).astype(int)

    # Moyenne du sinus de la hauteur pendant l'heure, soleil levé seulement
    sous = (np.arange(6) + 0.5) / 6
    _, s = position(jour[:, None], heure[:, None] + sous, lat, lon)
    sin_moyen = np.where(s > 0, s, 0).mean(axis=1)

    valide = ~(np.isnan(g) | np.isnan(b) | np.isnan(d))
    jour_ok = sin_moyen > 0.03
    e0 = extraterrestre(jour)
    dni = np.where(jour_ok, np.nan_to_num(b) / np.maximum(sin_moyen, 0.03), 0)
    dni = np.minimum(dni, e0)
    diffus = np.maximum(np.nan_to_num(g) - dni * sin_moyen, 0)
    anisotropie = np.clip(dni / e0, 0, 1)
    direct = dni + np.where(jour_ok, diffus * anisotropie / np.maximum(sin_moyen, 0.03), 0)
    isotrope = np.where(jour_ok, diffus * (1 - anisotropie), diffus)

    # Trois types de jour par mois, du plus couvert au plus clair : une journée « moyenne »
    # lisserait la production et surestimerait l'autoconsommation.
    numero = (date - date[0]).astype(int)
    total_jour = np.bincount(numero, np.nan_to_num(g))
    mois_jour = np.zeros(len(total_jour), int)
    mois_jour[numero] = mois
    type_jour = np.zeros(len(total_jour), int)
    for m in range(12):
        ids = np.flatnonzero(mois_jour == m)
        rang = np.argsort(np.argsort(total_jour[ids]))
        type_jour[ids] = rang * 3 // max(len(ids), 1)

    def moyenne(valeurs, *cles_formes):
        cles = np.ravel_multi_index([c for c, _ in cles_formes], [n for _, n in cles_formes])
        n = int(np.prod([n for _, n in cles_formes]))
        somme = np.bincount(cles[valide], valeurs[valide], n)
        nombre = np.bincount(cles[valide], minlength=n)
        return (somme / np.maximum(nombre, 1)).reshape([n for _, n in cles_formes])

    cles = ((mois, 12), (heure, 24))
    cles_profil = ((mois, 12), (type_jour[numero], 3), (heure, 24))
    return {
        "direct_h": moyenne(direct * sin_moyen, *cles),  # ramené à l'horizontale
        "diffus": moyenne(isotrope, *cles),
        "global_h": moyenne(np.nan_to_num(g), *cles),
        "profil_direct": moyenne(direct, *cles_profil),
        "profil_diffus": moyenne(isotrope, *cles_profil),
    }


def climat_type(points: list[dict[str, np.ndarray]], poids: np.ndarray, lat: float, lon: float) -> Climat:
    """Climat type d'un lieu, par moyenne pondérée des tables horaires des points climatiques voisins."""
    t = {cle: np.average([p[cle] for p in points], axis=0, weights=poids) for cle in points[0]}
    # Trois jours par mois, toutes les 20 minutes
    pas = 3
    jj = np.array([5, 15, 25])
    m_, j_, h_, s_ = (a.ravel() for a in np.meshgrid(np.arange(12), jj, np.arange(24), np.arange(pas), indexing="ij"))
    az, sin_h = position(PREMIER_JOUR[m_] + j_, h_ + (s_ + 0.5) / pas, lat, lon)
    leve = (sin_h > 0.01) & (t["direct_h"][m_, h_] > 0)
    # L'énergie de l'heure est répartie sur les seules positions où le soleil est levé
    cle = m_ * 24 + h_
    poids_sin = np.bincount(cle[leve], sin_h[leve], 288)
    energie = np.where(leve, t["direct_h"].ravel()[cle] / np.maximum(poids_sin[cle], 1e-9), 0) * JOURS_MOIS[m_]
    garde = energie > 0
    return Climat(
        mois=m_[garde].astype(np.int64),
        azimut=az[garde],
        sin_h=sin_h[garde],
        direct=energie[garde],
        diffus=t["diffus"].sum(1) * JOURS_MOIS,
        global_h=t["global_h"].sum(1) * JOURS_MOIS,
        profil_direct=t["profil_direct"],
        profil_diffus=t["profil_diffus"],
    )


def plan_degage(climat: Climat, pente: float, azimut: float, albedo: float) -> np.ndarray:
    """Irradiation mensuelle (kWh/m²) d'un plan sans aucune ombre ni relief."""
    p, a = np.radians(pente), np.radians(azimut)
    cos_h = np.sqrt(1 - climat.sin_h**2)
    cos_i = np.cos(p) * climat.sin_h + np.sin(p) * cos_h * np.cos(np.radians(climat.azimut) - a)
    direct = np.bincount(climat.mois, climat.direct * np.maximum(cos_i, 0), 12)
    ciel = climat.diffus * (1 + np.cos(p)) / 2
    sol = climat.global_h * albedo * (1 - np.cos(p)) / 2
    return (direct + ciel + sol) / 1000


def rangees(climat: Climat, pente: float, azimut: float, albedo: float, largeur: float, pas: float) -> np.ndarray:
    """Irradiation mensuelle (kWh/m²) de rangées parallèles posées à plat, chacune à l'ombre de la précédente.

    `largeur` est celle du panneau dans le sens de la pente, `pas` l'écart au sol entre deux rangées. Les rangées
    sont supposées très longues, et la première compte comme les autres.
    """
    p, ecart = np.radians(pente), np.radians(climat.azimut - azimut)
    haut, vide = largeur * np.sin(p), pas - largeur * np.cos(p)
    cos_h = np.sqrt(1 - climat.sin_h**2)
    cos_i = np.cos(p) * climat.sin_h + np.sin(p) * cos_h * np.cos(ecart)
    # Hauteur du soleil vue dans le plan perpendiculaire aux rangées : seul un soleil de face fait de l'ombre
    face = cos_h * np.cos(ecart)
    tangente = climat.sin_h / np.maximum(face, 1e-9)
    ombre = np.clip((haut - vide * tangente) / (np.sin(p) + np.cos(p) * tangente) / largeur, 0, 1)
    ombre = np.where(face > 0, ombre, 0)
    direct = np.bincount(climat.mois, climat.direct * np.maximum(cos_i, 0) * (1 - ombre), 12)
    # Ciel caché par la rangée de devant, en moyenne du bas au haut du panneau
    x = (np.arange(20) + 0.5) / 20 * largeur
    masque = np.arctan2(haut - x * np.sin(p), vide + x * np.cos(p))
    ciel = climat.diffus * np.mean(1 + np.cos(p + masque)) / 2
    sol = climat.global_h * albedo * (1 - np.cos(p)) / 2
    return (direct + ciel + sol) / 1000


def meilleur_plan(climat: Climat, albedo: float) -> tuple[float, float, float]:
    """(irradiation annuelle, pente, azimut) du plan fixe optimal."""
    return max(
        (float(plan_degage(climat, p, a, albedo).sum()), float(p), float(a))
        for p in range(20, 51, 2)
        for a in range(150, 211, 10)
    )
