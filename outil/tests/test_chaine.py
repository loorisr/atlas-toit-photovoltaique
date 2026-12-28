"""Chaîne complète sur une dalle synthétique : MNS → pans → panneaux → tuiles relues."""

import gzip
import json
import zlib

import mapbox_vector_tile
import numpy as np
import pytest
import shapely
from pmtiles.reader import MmapSource, Reader, all_tiles
from test_calcul import LAT, LON, climat  # noqa: F401 (fixture)

from cadastre_solaire import calcul, sources, tuiles
from cadastre_solaire.config import Parametres

KX, KY = 926, 6514
MARGE = 40


def bati(cleabs, x, y, largeur, hauteur):
    return {"geometry": shapely.geometry.mapping(shapely.box(x, y, x + largeur, y + hauteur)),
            "properties": {"cleabs": cleabs, "nature": "Indifférenciée", "usage_1": "Résidentiel",
                           "construction_legere": False, "etat_de_l_objet": "En service", "hauteur": 6.0,
                           "nombre_de_logements": 1, "identifiants_rnb": None}}


@pytest.fixture
def dalle(monkeypatch, climat, tmp_path):  # noqa: F811
    p = Parametres(marge_m=MARGE)
    n = (1000 + 2 * MARGE) * 2
    x = KX * 1000 - MARGE + np.arange(n) * 0.5
    y = KY * 1000 + 1000 + MARGE - np.arange(n) * 0.5
    z = np.full((n, n), 300.0, "f4")
    # Maison de 14 × 10 m à deux pans de 30°, faîtage est-ouest, 60 cm de débord tout autour
    i = np.flatnonzero((y >= KY * 1000 + 499.4) & (y <= KY * 1000 + 510.6))
    j = np.flatnonzero((x >= KX * 1000 + 499.4) & (x <= KX * 1000 + 514.6))
    z[np.ix_(i, j)] = (308 - np.tan(np.radians(30)) * np.abs(y[i] - (KY * 1000 + 505)))[:, None]
    x0, y0 = KX * 1000, KY * 1000
    monkeypatch.setattr(sources, "batiments", lambda *a: [
        bati("BATIMENT0000000000000042", x0 + 500, y0 + 500, 14, 10),
        bati("BATIMENT0000000000000043", x0 + 700, y0 + 700, 10, 10),  # absent du MNS
        bati("BATIMENT0000000000000044", x0 + 1200, y0 + 700, 10, 10),  # dalle voisine
    ])
    monkeypatch.setattr(sources, "dalle_mns", lambda *a: z)
    monkeypatch.setattr(sources, "dalle_sol", lambda *a: np.full((n // 4, n // 4), 300.0, "f4"))
    ctx = calcul.Contexte(
        cache=tmp_path, p=p,
        communes=[calcul.Commune("73065", shapely.box(x0 - 9000, y0 - 5000, x0 - 5000, y0 + 5000), LAT, LON, climat),
                  calcul.Commune("73008", shapely.box(x0 - 5000, y0 - 5000, x0 + 5000, y0 + 5000), LAT, LON, climat)],
        relief=(np.full((400, 400), 300.0, "f4"), x0 - 5000.0, y0 + 5000.0, 25.0),
    )
    return ctx, calcul.traiter_dalle(ctx, KX, KY)


def test_maison(dalle):
    ctx, (bats, raster) = dalle
    assert [b["id"] for b in bats] == ["42", "43"]
    maison, recent = bats
    assert maison["commune"] == "73008"
    assert recent["motif"] == "recent" and recent["pans"] == []
    assert maison["motif"] == "" and len(maison["pans"]) == 2
    sud, nord = maison["pans"]  # triés du plus au moins ensoleillé
    assert sud["a"] == pytest.approx(182, abs=2)  # sud de la grille + convergence de 2°
    assert (nord["a"] - 2 + 90) % 360 == pytest.approx(90, abs=2)
    assert sud["p"] == pytest.approx(30, abs=1)
    # Toit réel, débords compris : 15,2 × 11,2 m au sol
    assert maison["surface"] == pytest.approx(15.2 * 11.2 / np.cos(np.radians(30)), rel=0.08)
    assert sum(sud["m"]) == pytest.approx(ctx.optimum, rel=0.03) and sum(sud["m"]) > 1.3 * sum(nord["m"])
    # Un pan de 15,2 × 6,5 m moins 30 cm de recul : au plus cinq rangées de huit en paysage
    assert 35 <= sud["n"] <= 40 and sud["n"] == sum(r[2] for r in sud["r"])
    assert len(raster["v"]) == pytest.approx(15.2 * 11.2 * 4, rel=0.08)


def test_publication_relue(dalle, tmp_path):
    ctx, resultat = dalle
    calcul.enregistrer(tmp_path / "r", KX, KY, *resultat)
    web = tuiles.L93_VERS_WEB.transform(KX * 1000 + 507, KY * 1000 + 505)
    boite = (web[0] - 1, web[1] - 1, web[0] + 1, web[1] + 1)
    table, _ = tuiles.table_couleurs(ctx.optimum)

    (x, y), = tuiles.tuiles_couvrant(boite, 14)
    images = tuiles.raster_racine(tmp_path / "r", x, y, table)
    (x, y), = tuiles.tuiles_couvrant(boite, 13)
    vecteurs = tuiles.vecteurs_racine(tmp_path / "r", x, y, ctx.optimum, (0.7, 0.8))
    bornes = (5.8, 45.6, 6.0, 45.8)
    tuiles.ecrire_pmtiles(tmp_path / "i.pmtiles", images, "raster", (14, 17), bornes, "test")
    tuiles.ecrire_pmtiles(tmp_path / "v.pmtiles", vecteurs, "vecteur", (13, 16), bornes, "test")

    with open(tmp_path / "i.pmtiles", "rb") as f:
        zooms = {zxy[0] for zxy, _ in all_tiles(MmapSource(f))}
        assert zooms == {14, 15, 16, 17}
    with open(tmp_path / "v.pmtiles", "rb") as f:
        source = MmapSource(f)
        assert Reader(source).header()["max_zoom"] == 16
        (x, y), = tuiles.tuiles_couvrant(boite, 16)
        t = mapbox_vector_tile.decode(gzip.decompress(Reader(source).get(16, x, y)))
    maison = next(o for o in t["batiments"]["features"] if o["id"] == 42)
    assert len(json.loads(maison["properties"]["pans"])) == 2 and maison["properties"]["motif"] == ""


def test_vue_d_ensemble(dalle, tmp_path):
    ctx, resultat = dalle
    calcul.enregistrer(tmp_path / "r", KX, KY, *resultat)
    t = tuiles.points(tmp_path / "r", ctx.optimum, (0.7, 0.8))
    assert len(t) == 6  # un seul toit, donc une tuile par zoom
    points = mapbox_vector_tile.decode(gzip.decompress(t[-1][1]))["points"]["features"]
    assert len(points) == 1 and points[0]["properties"]["c"] in (0, 1, 2)


def test_dalle_sans_releve(dalle, monkeypatch):
    ctx, _ = dalle
    n = (1000 + 2 * MARGE) * 2
    monkeypatch.setattr(sources, "dalle_mns", lambda *a: np.full((n, n), sources.ABSENT, "f4"))
    bats, raster = calcul.traiter_dalle(ctx, KX, KY)
    assert [b["motif"] for b in bats] == ["absent", "absent"] and not len(raster["v"])


def test_archives_decoupees(tmp_path, monkeypatch):
    """Chaque tuile se retrouve dans l'archive que le site ira lire."""
    monkeypatch.setattr(tuiles, "TAILLE_ARCHIVE", 1000)
    attendues = {(7, 66, 45): b"vue"} | {
        (z, (x << z - 13) + z - 13, y << z - 13): f"{z}/{x}/{y}".encode() * 20
        for x in range(4230, 4236) for y in range(2900, 2904) for z in (13, 14, 16)}
    (tmp_path / "essai-9.pmtiles").write_bytes(b"ancien calcul")
    liste = [(tuiles.zxy_to_tileid(*zxy), v) for zxy, v in attendues.items()]
    debuts = tuiles.ecrire_archives(tmp_path, "essai", liste, "vecteur", (7, 16), 13, (5.8, 45.6, 6.0, 45.8), "test")
    assert debuts[0] == 0 and debuts == sorted(debuts) and len(debuts) > 5
    assert {f.name for f in tmp_path.glob("*.pmtiles")} == {f"essai-{k}.pmtiles" for k in range(len(debuts))}
    for (z, x, y), valeur in attendues.items():
        d = z - 13
        racine = tuiles.zxy_to_tileid(13, x >> d, y >> d) if d >= 0 else 0
        k = int(np.searchsorted(debuts, racine, "right")) - 1
        with open(tmp_path / f"essai-{k}.pmtiles", "rb") as f:
            assert Reader(MmapSource(f)).get(z, x, y) == valeur


def test_altitudes_en_cache(tmp_path):
    z = np.random.default_rng(1).uniform(230, 900, (50, 60)).astype("f4")
    z[3, 4] = -99999
    sources._stocker_altitudes(tmp_path / "z", z)
    relu = sources._lire_altitudes(tmp_path / "z")
    assert relu[3, 4] == sources.ABSENT
    z[3, 4] = sources.ABSENT
    np.testing.assert_allclose(relu, z, atol=0.012)
    with pytest.raises(zlib.error):
        (tmp_path / "z").write_bytes(b"tronque")
        sources._lire_altitudes(tmp_path / "z")
