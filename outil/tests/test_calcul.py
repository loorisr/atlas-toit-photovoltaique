"""Vérifie le modèle sur des cas dont la réponse est connue. Aucun accès au réseau."""

import dataclasses
import http.client
import threading
from http.server import ThreadingHTTPServer

import numpy as np
import pytest
import shapely
import shapely.affinity

from cadastre_solaire import calcul, noyaux, serveur, soleil, tuiles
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


def test_rangees_sur_toit_plat(climat):
    """Très écartées, les rangées reçoivent autant qu'un plan isolé ; serrées, elles se font de l'ombre."""
    isole = soleil.plan_degage(climat, 10, 180, 0.2)
    np.testing.assert_allclose(soleil.rangees(climat, 10, 180, 0.2, 1.134, 1000), isole, rtol=1e-3)
    perte = 1 - soleil.rangees(climat, 10, 180, 0.2, 1.134, 1.75) / isole
    assert perte.min() > 0.002  # même l'été, la rangée de devant cache un peu de ciel
    assert perte[11] > 10 * perte[5]
    annuelle = [1 - soleil.rangees(climat, 10, 180, 0.2, 1.134, pas).sum() / isole.sum() for pas in (1.2, 1.4, 1.75, 2.5)]
    assert annuelle == sorted(annuelle, reverse=True) and 0.004 < annuelle[2] < 0.02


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


def une_cheminee(largeur=1, hauteur=1.2, dl=0, dc=0):
    """Terrasse portant une cheminée de `largeur` pixels, décalée de (dl, dc) pixels par rapport au point (100, 100)."""
    z = np.zeros((201, 201))
    z[100 + dl:100 + dl + largeur, 100 + dc:100 + dc + largeur] = hauteur
    return z


def test_ombre_de_cheminee_tourne_avec_le_soleil(climat):
    """Une cheminée à l'est n'ombrage que le matin, à l'ouest que l'après-midi, au sud surtout l'hiver."""
    def perte(garde, **ou):
        c = dataclasses.replace(climat, **{k: getattr(climat, k)[garde] for k in ("mois", "azimut", "sin_h", "direct")},
                                diffus=np.zeros(12), global_h=np.zeros(12))
        return 1 - scene(une_cheminee(2, **ou), [(100, 100)], 0, 0, c)[0] / scene(np.zeros((201, 201)), [(100, 100)], 0, 0, c)[0]

    matin = climat.azimut < 180
    assert perte(matin, dc=3) > 0.05 and perte(~matin, dc=3) == pytest.approx(0, abs=1e-6)
    assert perte(~matin, dc=-4) > 0.05 and perte(matin, dc=-4) == pytest.approx(0, abs=1e-6)
    # Au sud, 2 m de haut et 1 m de large, face à 2,25 m : on perd le soleil d'hiver qui passe derrière, pas celui d'été
    hiver, ete = np.isin(climat.mois, (10, 11, 0)), np.isin(climat.mois, (4, 5, 6))
    bords = np.degrees(np.arctan2([0.75, -0.25], -2.5))
    derriere = (climat.azimut > bords[0]) & (climat.azimut < bords[1] % 360)
    energie = climat.direct * climat.sin_h
    attendu = energie[hiver & derriere].sum() / energie[hiver].sum()
    # La cheminée couvre 22° et l'horizon a un point tous les 6° : un point d'écart est permis
    assert perte(hiver, dl=5, hauteur=2) == pytest.approx(attendu, rel=6 / 22) and attendu > 0.1
    assert perte(ete, dl=5, hauteur=2) < 0.01


def test_pied_de_cheminee_a_l_ombre(climat):
    """Le pixel qui touche une cheminée d'un seul pixel la voit, et plus fort que le suivant."""
    libre = scene(np.zeros((201, 201)), [(100, 100)], 0, 0, climat)[0]
    contre, a_un_metre = (1 - scene(une_cheminee(dl=d), [(100, 100)], 0, 0, climat)[0] / libre for d in (1, 2))
    assert contre > 0.12 and contre > 2 * a_un_metre > 0


def test_horizon_publie():
    """Un mur de 45° à l'est de la carte, relu depuis le nord géographique."""
    hauteurs = np.zeros(60)
    hauteurs[15] = 45
    assert calcul._coder_horizon(np.zeros(60), 2.0, 36) == "#" * 36
    h = [ord(c) - ord("#") for c in calcul._coder_horizon(hauteurs, 0.0, 60)]
    assert h[15] == 45 and sum(h) == 45
    h = [ord(c) - ord("#") for c in calcul._coder_horizon(hauteurs, 6.0, 60)]  # l'est de la carte est à 96°
    assert h[16] == 45 and sum(h) == 45
    texte = calcul._coder_horizon(np.linspace(0, 90, 60), 0.0, 60)
    assert ord(max(texte)) - ord("#") == calcul.HORIZON_MAX and not set(texte) & set('"\\')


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


LU, LV = 1.154, 1.782  # panneau en portrait, jeu compris


def pan_plat(contour, irr=1500.0):
    """Masque des pixels dont le centre est dans un polygone (mètres, y vers le nord)."""
    x, y = np.meshgrid(np.arange(80) * PAS, -np.arange(80) * PAS)
    return shapely.contains_xy(contour, x, y), np.full(x.shape, irr, "f4")


def poser(pan, irr, azimut=180.0, recul=0.3, seuil=1000.0):
    """Coins de chaque panneau, en mètres."""
    ux, uy, vx, vy = calcul._vecteurs(azimut, 1.0)
    du, dv, rangs, colonnes = noyaux.placer_panneaux(noyaux.zone_utile(pan, recul), pan, irr, 0.0, 0.0,
                                                     ux, uy, vx, vy, LU, LV, LV, seuil)
    coins = []
    for kv, ku in zip(rangs, colonnes):
        u, v = du + ku * LU, dv + kv * LV
        coins.append([(a * ux + b * vx, a * uy + b * vy)
                      for a, b in ((u, v), (u + LU, v), (u + LU, v + LV), (u, v + LV))])
    return [shapely.Polygon(c) for c in coins]


def verifier(panneaux, contour, recul=0.3):
    """Aucun panneau ne déborde ni n'en recouvre un autre, à la finesse du relevé près."""
    interieur = contour.buffer(-recul + 0.2)
    assert all(interieur.covers(q) for q in panneaux)
    assert shapely.union_all(panneaux).area == pytest.approx(len(panneaux) * LU * LV, rel=0.02)


RECTANGLE = shapely.box(4.75, -16.75, 24.75, -10.75)  # 20 × 6 m


def test_calepinage_rectangle():
    pan, irr = pan_plat(RECTANGLE)
    panneaux = poser(pan, irr)
    assert len(panneaux) == 48  # 19,4 × 5,4 m utiles : 3 rangs de 16
    verifier(panneaux, RECTANGLE)
    assert len({round(q.bounds[0], 2) for q in panneaux}) == 16, "les colonnes sont alignées"
    assert not poser(pan, irr * 0.6), "trop peu de soleil"


@pytest.mark.parametrize("angle", [20, 33, 45])
def test_calepinage_toit_en_biais(angle):
    """Un toit tourné par rapport à la grille du relevé ne doit pas perdre de rangs."""
    contour = shapely.affinity.rotate(RECTANGLE, -angle)
    panneaux = poser(*pan_plat(contour), azimut=180.0 + angle)
    assert len(panneaux) >= 32
    verifier(panneaux, contour)
    # Avec un peu plus de place, le troisième rang entre à coup sûr
    contour = shapely.affinity.rotate(RECTANGLE.buffer(0.2, join_style="mitre"), -angle)
    assert len(poser(*pan_plat(contour), azimut=180.0 + angle)) >= 45


def test_calepinage_triangle():
    """Sur une croupe, chaque rang se décale pour profiter de sa propre largeur."""
    contour = shapely.Polygon([(5, -20), (20, -20), (12.5, -10)])
    panneaux = poser(*pan_plat(contour))
    verifier(panneaux, contour)
    par_rang = {}
    for q in panneaux:
        par_rang.setdefault(round(q.bounds[1], 1), []).append(q)
    for bas, rang in par_rang.items():
        largeur = 15 * (1 - (bas + LV + 20) / 10) - 2 * 0.3 / np.sin(np.arctan2(10, 7.5))
        assert len(rang) >= int((largeur - 0.3) / LU)


def test_bosse_isolee_ou_cheminee():
    pan, irr = pan_plat(RECTANGLE)
    z = np.zeros(pan.shape)
    complet = len(poser(pan, irr))
    i, j = 27, 30  # au milieu du pan
    pan[i, j], irr[i, j] = False, 0
    assert len(poser(pan, irr)) < complet
    z[i, j] = 0.18  # une tuile ou un crochet
    bouche, irr_bouchee = noyaux.boucher_trous(pan, irr, z, 0.0, 0.0, 0.0, 0.3)
    assert bouche[i, j] and irr_bouchee[i, j] == pytest.approx(1500) and not pan[i, j]
    assert len(poser(bouche, irr_bouchee)) == complet
    z[i, j] = 1.0  # une cheminée
    bouche, _ = noyaux.boucher_trous(pan, irr, z, 0.0, 0.0, 0.0, 0.3)
    assert not bouche[i, j]
    trou = shapely.box((j - 0.5) * PAS, -(i + 0.5) * PAS, (j + 0.5) * PAS, -(i - 0.5) * PAS)
    assert not any(q.intersects(trou) for q in poser(bouche, irr))
    # Le bord du pan ne s'étend pas, même si le sol voisin est dans son plan
    np.testing.assert_array_equal(noyaux.boucher_trous(*pan_plat(RECTANGLE), z * 0, 0.0, 0.0, 0.0, 0.3)[0],
                                  pan_plat(RECTANGLE)[0])


def test_regroupement_en_files():
    # Un rang complet, un rang décalé après un obstacle, un panneau accroché par un coin, un autre seul au loin
    files = calcul._en_rangs([0, 0, 0, 1, 1, 1, 2, 4], [0.0, 1.0, 2.0, 0.0, 1.4567, 2.4567, 3.2, 5.0])
    assert files == [[0, 0, 3], [1, 0, 1], [1, 1.46, 2]]
    assert all(isinstance(f[1], int) for f in files[:2])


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
