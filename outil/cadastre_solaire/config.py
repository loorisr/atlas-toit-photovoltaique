"""Lecture du fichier de territoire et paramètres du calcul."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path


@dataclass
class Parametres:
    """Réglages du modèle. Chacun peut être surchargé dans [parametres] du fichier .toml."""

    # Climat
    annee_debut: int = 2014
    annee_fin: int = 2023
    albedo: float = 0.2
    maille_climat_m: int = 15_000  # un point climatique par maille habitée
    lissage_climat_m: int = 8_000  # chaque commune mélange les points voisins (écart type d'une gaussienne)

    # Ombrage
    marge_m: int = 120  # portée des obstacles proches lus dans le MNS à 50 cm
    portee_relief_m: int = 40_000  # portée des montagnes lues dans le MNT à 25 m
    azimuts: int = 60  # nombre de directions de l'horizon

    # Toitures
    debord_m: float = 2.5  # l'emprise BD TOPO suit les murs : un pan peut dépasser d'autant
    hauteur_min_m: float = 2.0
    surface_min_batiment_m2: float = 20.0
    surface_min_pan_m2: float = 6.0
    pente_plate_deg: float = 6.0
    pente_max_deg: float = 65.0

    # Panneaux
    panneau_long_m: float = 1.762
    panneau_large_m: float = 1.134
    panneau_wc: int = 450
    ratio_performance: float = 0.80  # onduleur, câbles, température, salissures
    inclinaison_toit_plat_deg: float = 10.0
    pas_rangee_toit_plat_m: float = 1.75
    recul_m: float = 0.3  # distance aux bords et aux obstacles, toit incliné
    recul_toit_plat_m: float = 0.5  # il faut pouvoir y circuler
    bosse_max_m: float = 0.3  # un point isolé qui dépasse moins que cela n'est pas un obstacle

    # Classes, en part de l'irradiation du meilleur plan possible sans aucune ombre
    seuil_tres_approprie: float = 0.80
    seuil_approprie: float = 0.70
    # Un pan sans aucune place « appropriée » est quand même calepiné au-dessus de ce seuil, à titre d'option
    seuil_pose: float = 0.40


@dataclass
class Territoire:
    nom: str
    slug: str
    departement: list[str] = field(default_factory=list)  # « "73" » est accepté et devient une liste
    epci: str | None = None
    communes: list[str] = field(default_factory=list)
    parametres: Parametres = field(default_factory=Parametres)


def lire_territoire(chemin: Path) -> Territoire:
    brut = tomllib.loads(Path(chemin).read_text(encoding="utf8"))
    surcharge = brut.pop("parametres", {})
    connus = {f.name for f in fields(Parametres)}
    inconnus = set(surcharge) - connus
    if inconnus:
        raise SystemExit(f"Paramètres inconnus dans {chemin} : {', '.join(sorted(inconnus))}")
    if isinstance(brut.get("departement"), str):
        brut["departement"] = [brut["departement"]]
    territoire = Territoire(**brut, parametres=Parametres(**surcharge))
    if sum(map(bool, (territoire.departement, territoire.epci, territoire.communes))) != 1:
        raise SystemExit(f"{chemin} : indiquez `departement`, `epci` ou `communes` (un seul des trois).")
    return territoire
