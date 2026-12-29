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

from cadastre_solaire import calcul, soleil, sources, tuiles
from cadastre_solaire.config import Parametres, lire_territoire

KX, KY = 926, 6514
MARGE = 40


def bati(cleabs, x, y, largeur, hauteur):
    return {"geometry": shapely.geometry.mapping(shapely.box(x, y, x + largeur, y + hauteur)),
            "properties": {"cleabs": cleabs, "nature": "Indifférenciée", "usage_1": "Résidentiel",
                           "construction_legere": False, "etat_de_l_objet": "En service", "hauteur": 6.0,
                           "nombre_de_logements": 1, "identifiants_rnb": None}}


@pytest.fixture
def preparer(monkeypatch, climat, tmp_path):  # noqa: F811
    """Prépare la scène ; `retouche` modifie le MNS avant le calcul, `crete` ajoute une montagne au sud."""
    return lambda retouche=None, crete=False, **reglages: _scene(monkeypatch, climat, tmp_path, retouche, crete, reglages)


@pytest.fixture
def dalle(preparer):
    ctx = preparer()
    return ctx, calcul.traiter_dalle(ctx, KX, KY)


def _scene(monkeypatch, climat, tmp_path, retouche, crete, reglages):  # noqa: F811
    p = Parametres(**{"marge_m": MARGE, **reglages})
    n = (1000 + 2 * MARGE) * 2
    x = KX * 1000 - MARGE + np.arange(n) * 0.5
    y = KY * 1000 + 1000 + MARGE - np.arange(n) * 0.5
    z = np.full((n, n), 300.0, "f4")
    # Maison de 14 × 10 m à deux pans de 30°, faîtage est-ouest, 60 cm de débord tout autour
    i = np.flatnonzero((y >= KY * 1000 + 499.4) & (y <= KY * 1000 + 510.6))
    j = np.flatnonzero((x >= KX * 1000 + 499.4) & (x <= KX * 1000 + 514.6))
    z[np.ix_(i, j)] = (308 - np.tan(np.radians(30)) * np.abs(y[i] - (KY * 1000 + 505)))[:, None]
    if retouche:
        retouche(z, x - KX * 1000, y - KY * 1000)
    x0, y0 = KX * 1000, KY * 1000
    monkeypatch.setattr(sources, "batiments", lambda *a: [
        bati("BATIMENT0000000000000042", x0 + 500, y0 + 500, 14, 10),
        bati("BATIMENT0000000000000043", x0 + 700, y0 + 700, 10, 10),  # absent du MNS
        bati("BATIMENT0000000000000044", x0 + 1200, y0 + 700, 10, 10),  # dalle voisine
    ])
    monkeypatch.setattr(sources, "dalle_mns", lambda *a: z)
    monkeypatch.setattr(sources, "dalle_sol", lambda *a: np.full((n // 4, n // 4), 300.0, "f4"))
    relief = np.full((400, 400), 300.0, "f4")
    if crete:
        relief[298:302] = 1500  # premier rang à 2 462 m au sud de la dalle
    return calcul.Contexte(
        cache=tmp_path, p=p,
        communes=[calcul.Commune("73065", shapely.box(x0 - 9000, y0 - 5000, x0 - 5000, y0 + 5000), LAT, LON, climat),
                  calcul.Commune("73008", shapely.box(x0 - 5000, y0 - 5000, x0 + 5000, y0 + 5000), LAT, LON, climat)],
        relief=(relief, x0 - 5000.0, y0 + 5000.0, 25.0),
    )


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


def degres(horizon):
    """Horizon publié, en degrés, une valeur par direction depuis le nord."""
    return [ord(c) - calcul.HORIZON_ZERO for c in horizon]


def test_pan_peu_ensoleille_en_option(dalle, preparer):
    ctx, (bats, _) = dalle
    maison = bats[0]
    sud, nord = maison["pans"]
    assert "f" not in sud and nord["f"] == 1 and nord["n"] >= 30
    assert ctx.p.seuil_pose * ctx.optimum < sum(nord["m"]) < ctx.p.seuil_approprie * ctx.optimum
    # En option seulement : ni le nombre de panneaux ni la production du bâtiment ne les comptent
    assert maison["panneaux"] == sud["n"]
    assert maison["kwh"] == pytest.approx(sud["n"] * sum(sud["m"]) * 0.45 * 0.8, abs=1)
    strict = calcul.traiter_dalle(preparer(seuil_pose=0.7), KX, KY)[0][0]
    assert [p["n"] for p in strict["pans"]] == [sud["n"], 0] and "f" not in strict["pans"][1]


def test_relief_lointain(dalle, preparer):
    """Une montagne au sud ombrage les toits calculés, et se retrouve dans l'horizon des toits à décrire à la main."""
    maison, recent = dalle[1][0]
    assert degres(recent["horizon"]) == [0] * 60
    ombragee, recent = calcul.traiter_dalle(preparer(crete=True), KX, KY)[0]
    h = degres(recent["horizon"])
    vue = [np.degrees(np.arctan((1500 - 306) / (2462 + y))) for y in (705, 505)]  # 21° et 22°
    assert h[30] == pytest.approx(vue[0], abs=1) and max(h[45:] + h[:15]) == 0
    libre, pan = maison["pans"][0], ombragee["pans"][0]
    assert degres(libre["h"])[18] == 0 and degres(pan["h"])[18] == pytest.approx(vue[1], abs=1)
    assert pan["m"][11] < 0.6 * libre["m"][11] and pan["m"][5] > 0.95 * libre["m"][5]


def test_production_sous_les_panneaux(dalle, preparer):
    """Un coin de pan à l'ombre, laissé sans panneau, ne pèse pas sur la production."""
    def recu_et_moyenne(resultat):
        bats, raster = resultat
        sud = raster["i"] > -round((KY * 1000 + 505) * 2)  # lignes croissantes vers le sud
        return sum(bats[0]["pans"][0]["m"]), raster["v"][sud].mean() * calcul.ECHELLE_RASTER

    def tour(z, x, y):
        z[np.ix_((y > 493) & (y < 498), (x > 509) & (x < 516))] = 320

    recu, moyenne = recu_et_moyenne(dalle[1])
    assert recu == pytest.approx(moyenne, rel=0.01)
    recu, moyenne = recu_et_moyenne(calcul.traiter_dalle(preparer(tour), KX, KY))
    assert recu > 1.05 * moyenne


def test_toit_plat(preparer):
    """Le gain d'inclinaison est celui de l'année entière, ombre entre rangées déduite."""
    def terrasse(z, x, y):
        z[np.ix_((y > 499) & (y < 511), (x > 499) & (x < 515))] = 306

    ctx = preparer(terrasse)
    pan, = calcul.traiter_dalle(ctx, KX, KY)[0][0]["pans"]
    c, p = ctx.communes[1].climat, ctx.p
    assert pan["t"] == 2 and pan["n"] > 20 and pan["a"] == pytest.approx(182, abs=1)
    plan = soleil.plan_degage(c, 10, pan["a"], p.albedo).sum()
    assert 0.98 * plan < sum(pan["m"]) < 0.997 * plan
    # Le seuil se juge sur ce que les panneaux reçoivent vraiment
    for part, faible in ((0.99, False), (1.01, True)):
        ctx = preparer(terrasse, seuil_approprie=part * sum(pan["m"]) / ctx.optimum)
        autre, = calcul.traiter_dalle(ctx, KX, KY)[0][0]["pans"]
        assert autre["n"] == pan["n"] and ("f" in autre) == faible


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
    assert "h" not in maison["properties"]
    recent = next(o for _, v in vecteurs for o in mapbox_vector_tile.decode(gzip.decompress(v))["batiments"]["features"]
                  if o["id"] == 43 and "pans" in o["properties"])
    assert recent["properties"]["h"] == "#" * 60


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


def test_territoire_de_plusieurs_departements(tmp_path, monkeypatch):
    def lire(texte):
        (tmp_path / "t.toml").write_text('nom = "T"\nslug = "t"\n' + texte, encoding="utf8")
        return lire_territoire(tmp_path / "t.toml")

    assert lire('departement = "73"').departement == ["73"]
    t = lire('departement = ["73", "74"]')
    assert t.departement == ["73", "74"]
    with pytest.raises(SystemExit):
        lire('departement = "73"\nepci = "200068674"')

    class Reponse:
        def __init__(self, url):
            self.code = url.split("/")[-2] + "001"

        def json(self):
            return {"features": [{"properties": {"code": self.code}, "geometry": {"coordinates": [6.0, 45.0]}}]}

    monkeypatch.setattr(sources, "_get", lambda url, champs: Reponse(url))
    lues = sources.communes(tmp_path, t.departement, t.epci, t.communes)
    assert [o["properties"]["code"] for o in lues] == ["73001", "74001"]
    assert (tmp_path / "territoire-73-74.json").exists()
