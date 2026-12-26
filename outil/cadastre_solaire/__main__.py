"""Ligne de commande : télécharger → calculer → publier, puis servir pour vérifier."""

from __future__ import annotations

import argparse
import datetime
import functools
import hashlib
import json
import multiprocessing
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import mapping, shape

from . import calcul, soleil, sources, tuiles
from .config import Territoire, lire_territoire

ATTRIBUTION = "Potentiel solaire calculé d'après LiDAR HD et BD TOPO® © IGN, rayonnement © EUMETSAT SARAH-3"

_ctx: calcul.Contexte | None = None
_dossier: Path | None = None


def _suivre(titre: str, taches, total: int):
    """Affiche l'avancement et propage la première erreur."""
    debut = time.time()
    for n, tache in enumerate(as_completed(taches), 1):
        tache.result()
        if n == total or n % max(total // 20, 1) == 0:
            print(f"  {titre} : {n}/{total} ({time.time() - debut:.0f} s)", flush=True)


class Projet:
    def __init__(self, t: Territoire, cache: Path, site: Path, processus: int):
        self.t, self.cache, self.site, self.processus = t, cache, site, processus
        self.objets = sources.communes(cache, t.epci, t.communes)
        self.contours = [
            (o["properties"]["code"],
             shapely.transform(shape(o["geometry"]), calcul.VERS_L93.transform, interleaved=False))
            for o in self.objets
        ]
        self.union = shapely.union_all([g for _, g in self.contours])
        # Point climatique : centre de la population, car le centre géométrique peut être en montagne
        poids = np.array([o["properties"].get("population") or 1 for o in self.objets], "f8")
        xy = np.array([g.centroid.coords[0] for _, g in self.contours])
        self.lon, self.lat = calcul.VERS_WGS84.transform(*(poids @ xy / poids.sum()))
        xa, ya, xb, yb = self.union.bounds
        shapely.prepare(self.union)
        self.dalles = [
            (kx, ky)
            for ky in range(int(ya // 1000), int(yb // 1000) + 1)
            for kx in range(int(xa // 1000), int(xb // 1000) + 1)
            if self.union.intersects(shapely.box(kx * 1000, ky * 1000, kx * 1000 + 1000, ky * 1000 + 1000))
        ]
        # Un résultat n'est réutilisé que pour les mêmes paramètres et le même code de calcul
        empreinte = hashlib.sha256(json.dumps(asdict(t.parametres), sort_keys=True).encode())
        for module in ("calcul.py", "noyaux.py", "soleil.py"):
            empreinte.update((Path(__file__).parent / module).read_bytes())
        self.resultats = cache / "resultats" / t.slug / empreinte.hexdigest()[:12]

    @functools.cached_property
    def contexte(self) -> calcul.Contexte:
        p = self.t.parametres
        series = sources.rayonnement(self.cache, self.lat, self.lon, p.annee_debut, p.annee_fin)
        return calcul.Contexte(
            cache=self.cache, p=p,
            climat=soleil.climat_type(series, self.lat, self.lon),
            convergence=calcul.convergence_meridiens(self.lon, self.lat),
            communes=self.contours,
            relief=sources.relief(self.cache, self.union.bounds, p.portee_relief_m),
        )

    @functools.cached_property
    def temperatures(self) -> list[float]:
        # Les habitations occupent surtout le bas du relief : on prend le premier quartile des altitudes
        z, x0, y0, pas = self.contexte.relief
        xa, ya, xb, yb = self.union.bounds
        x, y = np.meshgrid(np.arange(xa, xb, 250), np.arange(ya, yb, 250))
        dedans = shapely.contains_xy(self.union, x, y)
        i, j = ((y0 - y[dedans]) / pas).astype(int), ((x[dedans] - x0) / pas).astype(int)
        p = self.t.parametres
        return sources.temperatures(self.cache, self.lat, self.lon, float(np.percentile(z[i, j], 25)),
                                    p.annee_debut, p.annee_fin)

    # -- Étape 1 --
    def telecharger(self) -> None:
        print(f"{self.t.nom} : {len(self.contours)} commune(s), {len(self.dalles)} dalles de 1 km²")
        ctx = self.contexte
        print(f"  températures mensuelles : {self.temperatures}")
        with ThreadPoolExecutor(6) as pool:
            _suivre("bâtiments", [pool.submit(sources.batiments, self.cache, *d) for d in self.dalles], len(self.dalles))
        utiles = [d for d in self.dalles if calcul.batiments_retenus(ctx, *d)]
        with ThreadPoolExecutor(6) as pool:
            taches = [pool.submit(f, self.cache, *d, ctx.p.marge_m, False)
                      for d in utiles for f in (sources.dalle_mns, sources.dalle_sol)]
            _suivre("altitudes", taches, len(taches))

    # -- Étape 2 --
    def calculer(self) -> None:
        global _ctx, _dossier
        reste = [d for d in self.dalles if not (self.resultats / f"{d[0]}_{d[1]}.json.z").exists()]
        if not reste:
            print("  calcul : déjà fait")
            return
        _ctx, _dossier = self.contexte, self.resultats
        # Compile les noyaux une fois avant de créer les processus
        premiere = next((d for d in reste if calcul.batiments_retenus(_ctx, *d)), reste[0])
        _calculer_dalle(premiere)
        reste.remove(premiere)
        with ProcessPoolExecutor(self.processus, mp_context=multiprocessing.get_context("fork")) as pool:
            _suivre("calcul", [pool.submit(_calculer_dalle, d) for d in reste], len(reste))

    # -- Étape 3 --
    def publier(self) -> None:
        ctx, p = self.contexte, self.t.parametres
        self.site.mkdir(parents=True, exist_ok=True)
        web = shapely.transform(self.union, tuiles.L93_VERS_WEB.transform, interleaved=False).bounds
        bornes = tuiles.bornes_wgs84(self.union)
        table, classes_couleur = tuiles.table_couleurs(ctx.optimum)
        seuils = (p.seuil_approprie, p.seuil_tres_approprie)
        with ProcessPoolExecutor(self.processus, mp_context=multiprocessing.get_context("fork")) as pool:
            r = [pool.submit(tuiles.raster_racine, self.resultats, x, y, table)
                 for x, y in tuiles.tuiles_couvrant(web, tuiles.ZOOM_RACINE)]
            v = [pool.submit(tuiles.vecteurs_racine, self.resultats, x, y, ctx.optimum, seuils)
                 for x, y in tuiles.tuiles_couvrant(web, tuiles.ZOOM_VECTEUR[0])]
            v.append(pool.submit(tuiles.points, self.resultats, ctx.optimum, seuils))
            _suivre("tuiles", r + v, len(r) + len(v))
        for nom, taches, genre, zooms in (
            ("potentiel", r, "raster", (tuiles.ZOOM_RACINE, tuiles.ZOOM_RASTER)),
            ("batiments", v, "vecteur", (tuiles.ZOOM_POINTS[0], tuiles.ZOOM_VECTEUR[1])),
        ):
            liste = [t for tache in taches for t in tache.result()]
            if not liste:
                raise SystemExit("Aucun résultat à publier : lancez d'abord `calculer`.")
            fichier = self.site / f"{nom}.pmtiles"
            tuiles.ecrire_pmtiles(fichier, liste, genre, zooms, bornes, ATTRIBUTION)
            print(f"  {fichier} : {len(liste)} tuiles, {fichier.stat().st_size / 1e6:.1f} Mo")
        self._territoire(bornes, classes_couleur)

    def _territoire(self, bornes, classes_couleur) -> None:
        ctx, p, c = self.contexte, self.t.parametres, self.contexte.climat
        noms = {o["properties"]["code"]: o["properties"]["nom"] for o in self.objets}
        vide = {"batiments": 0, "surface": 0.0, "classes": [0, 0, 0], "kwc": 0.0, "mwh": 0.0}
        bilan = {
            code: {"code": code, "nom": noms[code], "bornes": [round(v, 4) for v in tuiles.bornes_wgs84(contour)],
                   **vide, "classes": [0, 0, 0]}
            for code, contour in self.contours
        }
        for d in self.dalles:
            for b in calcul.relire(self.resultats / f"{d[0]}_{d[1]}.json.z"):
                if b["motif"]:
                    continue
                ligne = bilan[b["commune"]]
                ligne["batiments"] += 1
                ligne["surface"] += b["surface"]
                ligne["classes"] = [u + v for u, v in zip(ligne["classes"], b["classes"])]
                ligne["kwc"] += b["panneaux"] * p.panneau_wc / 1000
                ligne["mwh"] += b["kwh"] / 1000
        for ligne in bilan.values():
            for cle in ("surface", "kwc", "mwh"):
                ligne[cle] = round(ligne[cle])
        contour = shapely.transform(self.union.simplify(15), calcul.VERS_WGS84.transform, interleaved=False)
        contour = shapely.set_precision(contour, 1e-5)
        donnees = {
            "nom": self.t.nom,
            "date": datetime.date.today().isoformat(),
            "bornes": [round(v, 5) for v in bornes],
            "latitude": round(self.lat, 4),
            "longitude": round(self.lon, 4),
            "optimum": round(ctx.optimum),
            "seuils": [p.seuil_approprie, p.seuil_tres_approprie],
            "panneau": {"long": p.panneau_long_m, "large": p.panneau_large_m, "wc": p.panneau_wc,
                        "pas_plat": p.pas_rangee_toit_plat_m, "inclinaison_plat": p.inclinaison_toit_plat_deg},
            "ratio_performance": p.ratio_performance,
            "couleurs": {"teintes": tuiles.COULEURS, "bornes": classes_couleur},
            "climat": {
                "annees": [p.annee_debut, p.annee_fin],
                "albedo": p.albedo,
                "temperature": self.temperatures,
                "direct": np.round(c.profil_direct).astype(int).tolist(),
                "diffus": np.round(c.profil_diffus).astype(int).tolist(),
            },
            "communes": sorted(bilan.values(), key=lambda ligne: -ligne["mwh"]),
            "contour": mapping(contour),
        }
        fichier = self.site / "territoire.json"
        fichier.write_text(json.dumps(donnees, ensure_ascii=False, separators=(",", ":")), encoding="utf8")
        print(f"  {fichier} : {sum(l['batiments'] for l in bilan.values())} bâtiments")


def _calculer_dalle(d: tuple[int, int]) -> None:
    calcul.enregistrer(_dossier, *d, *calcul.traiter_dalle(_ctx, *d))


def servir(dossier: Path, port: int) -> None:
    """Petit serveur local. `python -m http.server` ne convient pas : il ignore les requêtes Range."""
    from .serveur import demarrer

    demarrer(dossier, port)


def main(arguments: list[str] | None = None) -> None:
    a = argparse.ArgumentParser(prog="cadastre-solaire", description=__doc__)
    sous = a.add_subparsers(dest="commande", required=True)
    aides = {
        "telecharger": "récupère les données ouvertes dans le cache",
        "calculer": "calcule l'irradiation, les pans de toit et le calepinage",
        "publier": "écrit les fichiers statiques du site",
        "tout": "enchaîne les trois étapes",
    }
    for nom, aide in aides.items():
        s = sous.add_parser(nom, help=aide)
        s.add_argument("territoire", type=Path, help="fichier .toml du territoire")
        s.add_argument("--cache", type=Path, default=Path("cache"))
        s.add_argument("--sortie", type=Path, default=Path("../site/data"), help="dossier de données du site")
        s.add_argument("--processus", type=int, default=multiprocessing.cpu_count())
    s = sous.add_parser("servir", help="sert le site en local")
    s.add_argument("dossier", type=Path, nargs="?", default=Path("../site"))
    s.add_argument("--port", type=int, default=8000)
    o = a.parse_args(arguments)
    if o.commande == "servir":
        return servir(o.dossier, o.port)
    projet = Projet(lire_territoire(o.territoire), o.cache, o.sortie, o.processus)
    for etape in ("telecharger", "calculer", "publier"):
        if o.commande in (etape, "tout"):
            print(f"[{etape}]", flush=True)
            getattr(projet, etape)()


if __name__ == "__main__":
    sys.exit(main())
