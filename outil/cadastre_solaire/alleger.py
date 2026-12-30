"""Convertit des données publiées avant la séparation des fiches, sans refaire le calcul.

Les tuiles de bâtiments portaient tout le détail des pans. Il passe dans les archives `fiches-*`, lues au clic.
"""

from __future__ import annotations

import gzip
import json
import multiprocessing
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import mapbox_vector_tile
from mapbox_vector_tile.Mapbox import vector_tile_pb2
from pmtiles.reader import MmapSource, Reader, all_tiles
from pmtiles.tile import zxy_to_tileid

from . import tuiles

GARDES = {"c", "s", "rnb"}  # les seuls attributs lus sans clic


def _sans_detail(donnees: bytes) -> bytes:
    """Retire les autres attributs, sans toucher à la géométrie."""
    tuile = vector_tile_pb2.tile()
    tuile.ParseFromString(donnees)
    for couche in tuile.layers:
        cles, valeurs = list(couche.keys), [v.SerializeToString() for v in couche.values]
        nouvelles_cles, nouvelles_valeurs = {}, {}
        for objet in couche.features:
            paires = list(zip(objet.tags[::2], objet.tags[1::2]))
            del objet.tags[:]
            for k, v in paires:
                if cles[k] in GARDES:
                    objet.tags.append(nouvelles_cles.setdefault(cles[k], len(nouvelles_cles)))
                    objet.tags.append(nouvelles_valeurs.setdefault(valeurs[v], len(nouvelles_valeurs)))
        del couche.keys[:]
        del couche.values[:]
        couche.keys.extend(nouvelles_cles)
        for v in nouvelles_valeurs:
            couche.values.add().ParseFromString(v)
    return tuile.SerializeToString()


def _lire_archive(chemin: Path) -> tuple[list[tuple[int, bytes]], dict[int, tuple]]:
    """Tuiles allégées d'une archive, et pour chaque bâtiment : son rectangle englobant (mètres web) et sa fiche."""
    legeres, trouves = [], {}
    with open(chemin, "rb") as f:
        for (z, x, y), donnees in all_tiles(MmapSource(f)):
            tid = zxy_to_tileid(z, x, y)
            if z < tuiles.ZOOM_VECTEUR[0]:
                legeres.append((tid, donnees))  # vue d'ensemble : inchangée
                continue
            brut = gzip.decompress(donnees)
            legeres.append((tid, gzip.compress(_sans_detail(brut), 9, mtime=0)))
            if z < tuiles.ZOOM_VECTEUR[1]:
                continue
            x0, y0, x1, _ = tuiles.tuile_vers_web(z, x, y)
            couche = mapbox_vector_tile.decode(brut, default_options={"geojson": False})["batiments"]
            pas = (x1 - x0) / couche["extent"]
            for objet in couche["features"]:
                sommets = list(_sommets(objet["geometry"]))
                if not sommets:  # miette au bord d'une tuile : invisible, le bâtiment est dans la tuile voisine
                    continue
                p = objet["properties"]
                xs, ys = zip(*sommets)
                boite = (x0 + min(xs) * pas, y0 + min(ys) * pas, x0 + max(xs) * pas, y0 + max(ys) * pas)
                if objet["id"] in trouves:  # coupé par un bord de tuile
                    boite = _reunir(boite, trouves[objet["id"]][0])
                fiche = {k: p[k] for k in ("n", "motif", "u", "s", "co")}
                fiche |= {"cl": json.loads(p["cl"]), "pans": json.loads(p["pans"])}
                if "h" in p:
                    fiche["h"] = p["h"]
                trouves[objet["id"]] = (boite, fiche)
    return legeres, trouves


def _sommets(geometrie):
    """Points d'une géométrie, quel que soit son niveau d'imbrication."""
    if isinstance(geometrie, dict):
        geometrie = geometrie["coordinates"]
    if geometrie and isinstance(geometrie[0], (int, float)):
        yield geometrie
    else:
        for partie in geometrie:
            yield from _sommets(partie)


def _reunir(a, b):
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def alleger(dossier: Path, processus: int) -> None:
    fichier = dossier / "territoire.json"
    territoire = tuiles.lire_territoire_publie(fichier)
    if "fiches" in territoire["archives"]:
        print(f"{dossier} : déjà fait")
        return
    archives = sorted(dossier.glob("batiments-*.pmtiles"))
    if len(archives) != len(territoire["archives"]["batiments"]["debuts"]):
        raise SystemExit(f"{dossier} : {len(archives)} archive(s) de bâtiments, territoire.json en annonce "
                         f"{len(territoire['archives']['batiments']['debuts'])}.")
    avant = sum(f.stat().st_size for f in archives)
    with open(archives[0], "rb") as f:
        attribution = Reader(MmapSource(f)).metadata()["attribution"]
    legeres, batiments = [], {}
    with ProcessPoolExecutor(processus, mp_context=multiprocessing.get_context("fork")) as pool:
        for tuiles_lues, trouves in pool.map(_lire_archive, archives):
            legeres += tuiles_lues
            for cle, (boite, fiche) in trouves.items():
                batiments[cle] = (_reunir(boite, batiments[cle][0]) if cle in batiments else boite, fiche)
        contenu = defaultdict(dict)
        for cle, ((xa, ya, xb, yb), fiche) in sorted(batiments.items()):
            m = tuiles.MARGE_FICHES
            for x, y in tuiles.tuiles_couvrant((xa - m, ya - m, xb + m, yb + m), tuiles.ZOOM_FICHES):
                contenu[zxy_to_tileid(tuiles.ZOOM_FICHES, x, y)][cle] = fiche
        fiches = list(zip(contenu, pool.map(tuiles.coder_fiches, contenu.values(), chunksize=64)))

    # Rien n'est écrit avant que tout soit relu
    racine, bornes = tuiles.ZOOM_VECTEUR[0], territoire["bornes"]
    for nom, liste, genre, zooms in (
        ("batiments", legeres, "vecteur", territoire["archives"]["batiments"]["zooms"]),
        ("fiches", fiches, "fiches", [tuiles.ZOOM_FICHES] * 2),
    ):
        debuts = tuiles.ecrire_archives(dossier, nom, liste, genre, zooms, racine, bornes, attribution)
        territoire["archives"][nom] = {"zooms": zooms, "racine": racine, "debuts": debuts}
    tuiles.ecrire_territoire(fichier, territoire)
    apres = {nom: sum(f.stat().st_size for f in dossier.glob(f"{nom}-*.pmtiles")) / 1e6 for nom in ("batiments", "fiches")}
    print(f"{dossier} : {len(batiments)} bâtiments, {avant / 1e6:.1f} Mo → {apres['batiments']:.1f} Mo de tuiles "
          f"et {apres['fiches']:.1f} Mo de fiches", flush=True)
