"""Vérifie le modèle sur des cas dont la réponse est connue. Aucun accès au réseau."""

import http.client
import threading
from http.server import ThreadingHTTPServer

import numpy as np
import pytest

from cadastre_solaire import noyaux, serveur, soleil, tuiles
from cadastre_solaire.noyaux import PAS

LAT, LON = 45.7, 5.9


@pytest.fixture(scope="module")
def climat():
    """Trois ans de climat fictif, un tiers en diffus. Un jour sur trois couvert, moyen puis clair."""
    t = np.arange("2019-01-01T00:00", "2022-01-01T00:00", 60, dtype="datetime64[m]")
    debut = t - np.timedelta64(60, "m")
    jour = (debut.astype("datetime64[D]") - debut.astype("datetime64[Y]").astype("datetime64[D]")).astype(int) + 1
    heure = (debut - debut.astype("datetime64[D]")).astype(int) / 60
    _, s = soleil.position(jour[:, None], heure[:, None] + (np.arange(6) + 0.5) / 6, LAT, LON)
    g = np.array([0.3, 0.55, 0.75])[jour % 3] * soleil.extraterrestre(jour) * np.where(s > 0, s, 0).mean(1)
    tables = soleil.tables_horaires({"t": t, "g": g, "b": g * 2 / 3, "d": g / 3}, LAT, LON)
    return soleil.climat_type([tables], [1], LAT, LON)


def scene(z, pixels, a, b, climat, loin=None):
    """Irradiation annuelle de quelques pixels d'un MNS."""
    i, j = np.array(pixels).T
    c = climat
    cos_h = np.sqrt(1 - c.sin_h**2)
    az = np.radians(c.azimut)
    n = len(i)
    return noyaux.irradiation(
        z.astype("f4"), i, j, z[i, j].astype("f8"), np.full(n, float(a)), np.full(n, float(b)),
        np.zeros(60, "f4") if loin is None else loin, *noyaux.rayons_proches(60, 50),
        c.mois, az, c.sin_h / cos_h, cos_h * np.sin(az), cos_h * np.cos(az), c.sin_h, c.direct,
        c.diffus, c.global_h, 0.2,
    ).sum(1)


# --- Soleil et climat --------------------------------------------------------


def test_hauteur_du_soleil_au_solstice():
    # Midi solaire à 5,9° est : environ 11 h 38 UTC fin juin
    h = np.arange(0, 24, 1 / 60)
    az, s = soleil.position(np.full(h.shape, 172), h, LAT, LON)
    k = s.argmax()
    assert np.degrees(np.arcsin(s[k])) == pytest.approx(90 - LAT + 23.44, abs=0.2)
    assert az[k] == pytest.approx(180, abs=1)
    assert h[k] == pytest.approx(11.64, abs=0.05)
    assert az[np.searchsorted(h, 6)] < 90 < 270 < az[np.searchsorted(h, 18)]


def test_energie_conservee(climat):
    reconstruit = np.bincount(climat.mois, climat.direct * climat.sin_h, 12) + climat.diffus
    np.testing.assert_allclose(reconstruit, climat.global_h, rtol=0.01)


def test_melange_de_points_climatiques(climat):
    def point(facteur):
        cles = ("direct_h", "diffus", "global_h", "profil_direct", "profil_diffus")
        return {c: np.full((12, 3, 24) if "profil" in c else (12, 24), facteur * 100.0) for c in cles}

    moitie, double = point(0.5), point(2)
    mele = soleil.climat_type([moitie, double], [2, 1], LAT, LON)
    np.testing.assert_allclose(mele.global_h, soleil.climat_type([point(1)], [1], LAT, LON).global_h)
    np.testing.assert_allclose(soleil.climat_type([moitie, double], [1, 0], LAT, LON).diffus * 4,
                               soleil.climat_type([moitie, double], [0, 1], LAT, LON).diffus)


def test_types_de_jour_ordonnes(climat):
    jour = (climat.profil_direct + climat.profil_diffus).sum(2)
    assert (np.diff(jour, axis=1) >= -1e-6).all()


# --- Irradiation -------------------------------------------------------------


def test_plan_horizontal_degage(climat):
    recu = scene(np.zeros((201, 201)), [(100, 100)], 0, 0, climat)
    assert recu[0] == pytest.approx(climat.global_h.sum() / 1000, rel=0.01)


@pytest.mark.parametrize("pente,azimut", [(30, 180), (30, 90), (45, 270), (20, 0)])
def test_noyau_conforme_a_la_formule_sans_ombre(climat, pente, azimut):
    t, az = np.tan(np.radians(pente)), np.radians(azimut)
    a, b = -t * np.sin(az), -t * np.cos(az)  # le plan descend vers son azimut
    # Un pan isolé en hauteur : rien ne l'ombrage
    z = np.full((201, 201), -50.0)
    z[100, 100] = 0
    attendu = soleil.plan_degage(climat, pente, azimut, 0.2).sum()
    assert scene(z, [(100, 100)], a, b, climat)[0] == pytest.approx(attendu, rel=0.02)


def test_mur_au_sud_plus_penalisant_qu_au_nord(climat):
    libre = scene(np.zeros((201, 201)), [(100, 100)], 0, 0, climat)[0]
    sud, nord = np.zeros((201, 201)), np.zeros((201, 201))
    sud[110:112] = 10  # 5 m au sud, lignes croissantes vers le sud
    nord[88:90] = 10
    assert scene(sud, [(100, 100)], 0, 0, climat)[0] < 0.55 * libre
    assert 0.75 * libre < scene(nord, [(100, 100)], 0, 0, climat)[0] < 0.95 * libre


def test_horizon_lointain():
    # Une crête étroite (50 m) de 1 000 m d'altitude, à 5 km à l'est d'une plaine
    z = np.zeros((800, 800), "f4")
    z[:, 599:602] = 1000
    t = noyaux.horizon_lointain(z, 0.0, 20000.0, 25.0, 10000.0, 10000.0, 0.0, 60, 100.0, 9000.0)
    assert t[15] == pytest.approx(1000 / 5012, rel=0.02)  # est
    assert t[45] == 0  # ouest


# --- Toitures ----------------------------------------------------------------


def maison(bruit=0.02):
    """Toit à deux pans de 30°, faîtage est-ouest, 12 m × 10 m, avec une cheminée."""
    n = 40
    y = -(np.arange(n) * PAS)
    faitage = y[20]
    z = np.repeat((8 - np.tan(np.radians(30)) * np.abs(y - faitage))[:, None], n, 1)
    z = z + np.random.default_rng(0).normal(0, bruit, z.shape)
    masque = np.zeros((n, n), bool)
    masque[10:31, 8:32] = True
    z[~masque] = 0
    z[24:26, 18:20] += 1.2
    return z, masque


def test_segmentation_deux_pans():
    z, masque = maison()
    etiq, plans = noyaux.segmenter(z, masque, masque, 5, *noyaux.plans_locaux(z, masque), 24)
    assert len(plans) == 2
    pentes = np.degrees(np.arctan(np.hypot(plans[:, 0], plans[:, 1])))
    azimuts = np.degrees(np.arctan2(-plans[:, 0], -plans[:, 1])) % 360
    np.testing.assert_allclose(pentes, 30, atol=1.5)
    ecart = np.abs((np.sort(azimuts) - [0, 180] + 180) % 360 - 180) if azimuts.min() < 90 else [abs(azimuts.max() - 360), abs(azimuts.min() - 180)]
    assert np.max(ecart) < 3
    assert (etiq[24:26, 18:20] == 0).all(), "la cheminée ne fait partie d'aucun pan"
    assert (etiq[masque] > 0).mean() > 0.9


def test_debord_de_toit_recupere():
    z, masque = maison(0.01)
    murs = masque.copy()
    murs[29:31] = False  # l'emprise au sol s'arrête 1 m avant le bord du toit
    large = masque.copy()
    etiq, _ = noyaux.segmenter(z, murs, large, 5, *noyaux.plans_locaux(z, murs), 24)
    assert (etiq[29:31, 8:32] > 0).mean() > 0.9


def test_calepinage_rectangle():
    utile = np.zeros((40, 60), bool)
    utile[10:22, 10:50] = True  # 20 m × 6 m
    n, _, _, cases = noyaux.placer_panneaux(utile, np.full(utile.shape, 1500.0, "f4"), 16.0, 30.0,
                                            1.0, 0.0, 0.0, 1.0, 1.154, 1.782, 1.782, 1000.0)
    assert 16 * 3 <= n <= 17 * 3
    assert len(cases) == n
    aucun, *_ = noyaux.placer_panneaux(utile, np.full(utile.shape, 900.0, "f4"), 16.0, 30.0,
                                       1.0, 0.0, 0.0, 1.0, 1.154, 1.782, 1.782, 1000.0)
    assert aucun == 0


# --- Publication -------------------------------------------------------------


def test_table_de_couleurs_et_image():
    table, bornes = tuiles.table_couleurs(1600)
    assert table[0] == 0 and table[1] == 1 and table[255] == len(tuiles.COULEURS)
    assert (np.diff(table.astype(int)) >= 0).all() and len(bornes) == len(tuiles.COULEURS) - 1
    import io

    from PIL import Image

    indices = np.zeros((512, 512), "u1")
    indices[5, 7] = 15
    im = Image.open(io.BytesIO(tuiles._image(indices))).convert("RGBA")
    assert im.getpixel((0, 0))[3] == 0
    assert "#%02x%02x%02x" % im.getpixel((7, 5))[:3] == tuiles.COULEURS[-1]


def test_tuiles_couvrant():
    x, y = 8, 5
    b = tuiles.tuile_vers_web(4, x, y)
    assert list(tuiles.tuiles_couvrant((b[0] + 1, b[1] + 1, b[2] - 1, b[3] - 1), 4)) == [(x, y)]


def test_serveur_requetes_partielles(tmp_path):
    (tmp_path / "f.pmtiles").write_bytes(bytes(range(100)))

    class G(serveur.Gestionnaire):
        def __init__(self, *a):
            super().__init__(*a, directory=str(tmp_path))

    s = ThreadingHTTPServer(("127.0.0.1", 0), G)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", s.server_port, timeout=5)
        c.request("GET", "/f.pmtiles", headers={"Range": "bytes=10-19"})
        r = c.getresponse()
        assert (r.status, r.read(), r.headers["Content-Range"]) == (206, bytes(range(10, 20)), "bytes 10-19/100")
        c.request("GET", "/f.pmtiles", headers={"Range": "bytes=500-"})
        r = c.getresponse()
        r.read()
        assert r.status == 416
    finally:
        s.shutdown()
