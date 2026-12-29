"""Boucles intensives, compilées par numba.

Conventions : les rasters ont le nord en haut, un pixel fait `PAS` mètres. Un plan de toit
s'écrit z = c + a·x + b·y avec x vers l'est et y vers le nord.
"""

from __future__ import annotations

import numpy as np
from numba import njit

PAS = 0.5
FIN = 4  # sous-pixels par pixel, pour mesurer les reculs
MAILLE = 0.1  # finesse du calepinage, en mètres
RAYON_TERRE = 6_371_000.0
HAUTEUR_POSE = 0.15  # un panneau est posé un peu au-dessus de la couverture


def rayons_proches(azimuts: int, portee: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Décalages (lignes, colonnes, distance) le long de chaque direction, pas croissant."""
    r, distances = PAS, []  # dès le pixel voisin : sinon, le pied d'une cheminée ne la voit pas
    while r <= portee:
        distances.append(r)
        r += max(PAS, 0.06 * r)
    d = np.array(distances)
    az = 2 * np.pi * np.arange(azimuts) / azimuts
    dl = np.round(-np.cos(az)[:, None] * d / PAS).astype(np.int32)
    dc = np.round(np.sin(az)[:, None] * d / PAS).astype(np.int32)
    return dl, dc, np.maximum(np.hypot(dl, dc) * PAS, PAS).astype(np.float32)


@njit(cache=True, fastmath=True)
def horizon_lointain(z, x0, y0, pas, x, y, alt, azimuts, debut, portee):
    """Tangente de l'horizon du relief, vue du point (x, y, alt), dans chaque direction."""
    sortie = np.zeros(azimuts, np.float32)
    lignes, colonnes = z.shape
    for k in range(azimuts):
        az = 2 * np.pi * k / azimuts
        sx, sy = np.sin(az), np.cos(az)
        r = debut
        haut = 0.0
        while r < portee:
            j = (x + r * sx - x0) / pas - 0.5
            i = (y0 - y - r * sy) / pas - 0.5
            i0, j0 = int(np.floor(i)), int(np.floor(j))
            if i0 < 0 or j0 < 0 or i0 >= lignes - 1 or j0 >= colonnes - 1:
                break
            fi, fj = i - i0, j - j0
            h = ((z[i0, j0] * (1 - fj) + z[i0, j0 + 1] * fj) * (1 - fi)
                 + (z[i0 + 1, j0] * (1 - fj) + z[i0 + 1, j0 + 1] * fj) * fi)
            # Courbure terrestre, réfraction atmosphérique déduite
            t = (h - 0.87 * r * r / (2 * RAYON_TERRE) - alt) / r
            if t > haut:
                haut = t
            r += max(pas, 0.01 * r)  # assez fin pour ne pas sauter une crête
        sortie[k] = haut
    return sortie


@njit(cache=True, fastmath=True)
def _horizon(z, i0, j0, z0, loin, dl, dc, dist, horizon):
    """Remplit `horizon` : tangente de l'horizon d'un point dans chaque direction, la première répétée à la fin."""
    nl, nc = z.shape
    naz, nr = dl.shape
    for k in range(naz):
        haut = loin[k]
        for q in range(nr):
            i, j = i0 + dl[k, q], j0 + dc[k, q]
            if i < 0 or j < 0 or i >= nl or j >= nc:
                break
            t = (z[i, j] - z0) / dist[k, q]
            if t > haut:
                haut = t
        horizon[k] = haut
    horizon[naz] = horizon[0]


@njit(cache=True, fastmath=True)
def horizons(z, lignes, colonnes, alt, loin, dl, dc, dist):
    """Hauteur (degrés) de l'horizon de quelques points de toit : une ligne par point, une colonne par direction."""
    naz = dl.shape[0]
    sortie = np.zeros((len(lignes), naz + 1), np.float32)
    for p in range(len(lignes)):
        _horizon(z, lignes[p], colonnes[p], alt[p] + HAUTEUR_POSE, loin, dl, dc, dist, sortie[p])
    return np.degrees(np.arctan(sortie[:, :naz]))


@njit(cache=True, fastmath=True)
def irradiation(z, lignes, colonnes, alt, a, b, loin, dl, dc, dist, s_mois, s_az, s_tan, s_x, s_y, s_z,
                s_e, diffus, global_h, albedo):
    """Irradiation mensuelle (kWh/m²) de chaque pixel de toit, ombres comprises.

    `a` et `b` sont les pentes est et nord du plan porté par le pixel, `alt` son altitude.
    """
    n = len(lignes)
    naz = dl.shape[0]
    sortie = np.zeros((n, 12), np.float32)
    horizon = np.zeros(naz + 1, np.float32)
    pas_az = 2 * np.pi / naz
    for p in range(n):
        _horizon(z, lignes[p], colonnes[p], alt[p] + HAUTEUR_POSE, loin, dl, dc, dist, horizon)

        norme = 1.0 / np.sqrt(1 + a[p] * a[p] + b[p] * b[p])
        nx, ny, nz = -a[p] * norme, -b[p] * norme, norme

        # Part du ciel vue par le plan : intégrale exacte en hauteur, somme en azimut
        ciel = 0.0
        for k in range(naz):
            az = k * pas_az
            m = nx * np.sin(az) + ny * np.cos(az)
            h = np.arctan(horizon[k])
            if m < 0:
                h = max(h, np.arctan2(-m, nz))
            ch = np.cos(h)
            ciel += m * (np.pi / 4 - h / 2 - np.sin(2 * h) / 4) + nz * ch * ch / 2
        ciel *= pas_az / np.pi

        for mois in range(12):
            sortie[p, mois] = diffus[mois] * ciel + global_h[mois] * albedo * (1 - nz) / 2
        for e in range(len(s_e)):
            c = nx * s_x[e] + ny * s_y[e] + nz * s_z[e]
            if c <= 0:
                continue
            f = s_az[e] / pas_az
            k = int(f)
            f -= k
            if s_tan[e] > horizon[k] * (1 - f) + horizon[k + 1] * f:
                sortie[p, s_mois[e]] += s_e[e] * c
        for mois in range(12):
            sortie[p, mois] /= 1000
    return sortie


@njit(cache=True)
def _resoudre(s):
    """Plan aux moindres carrés depuis les sommes (n, x, y, z, xx, xy, yy, xz, yz).

    Renvoie (a, b, c, ajustement possible).
    """
    n, sx, sy, sz, sxx, sxy, syy, sxz, syz = s[0], s[1], s[2], s[3], s[4], s[5], s[6], s[7], s[8]
    mx, my, mz = sx / n, sy / n, sz / n
    cxx, cxy, cyy = sxx / n - mx * mx, sxy / n - mx * my, syy / n - my * my
    cxz, cyz = sxz / n - mx * mz, syz / n - my * mz
    det = cxx * cyy - cxy * cxy
    if det < 1e-6:
        return 0.0, 0.0, mz, False
    a = (cxz * cyy - cyz * cxy) / det
    b = (cyz * cxx - cxz * cxy) / det
    return a, b, mz - a * mx - b * my, True


@njit(cache=True)
def plans_locaux(z, masque):
    """Meilleur plan local de chaque pixel.

    On ajuste un plan sur la fenêtre 5×5 centrée sur chaque pixel, puis chaque pixel choisit,
    parmi les fenêtres qui le contiennent, celle qui s'ajuste le mieux. Les arêtes restent nettes
    alors qu'une fenêtre centrée mélangerait deux pans.
    """
    nl, nc = z.shape
    plan = np.zeros((nl, nc, 3), np.float64)
    erreur = np.full((nl, nc), 1e9)
    for i in range(nl):
        for j in range(nc):
            if not masque[i, j]:
                continue
            n = 0
            sx = sy = sz = sxx = sxy = syy = sxz = syz = szz = 0.0
            z0 = z[i, j]
            for di in range(-2, 3):
                for dj in range(-2, 3):
                    u, v = i + di, j + dj
                    if u < 0 or v < 0 or u >= nl or v >= nc or not masque[u, v]:
                        continue
                    x, y, h = dj * PAS, -di * PAS, z[u, v] - z0
                    n += 1
                    sx += x; sy += y; sz += h
                    sxx += x * x; sxy += x * y; syy += y * y
                    sxz += x * h; syz += y * h; szz += h * h
            if n < 9:
                continue
            a, b, c, ok = _resoudre((float(n), sx, sy, sz, sxx, sxy, syy, sxz, syz))
            if not ok:
                continue
            residu = szz - a * sxz - b * syz - c * sz
            plan[i, j] = (a, b, z0 + c)
            erreur[i, j] = np.sqrt(max(residu, 0.0) / n)
    meilleur = np.zeros((nl, nc, 2), np.float32)
    qualite = np.full((nl, nc), 1e9)
    for i in range(nl):
        for j in range(nc):
            if not masque[i, j]:
                continue
            for di in range(-2, 3):
                for dj in range(-2, 3):
                    u, v = i + di, j + dj
                    if u < 0 or v < 0 or u >= nl or v >= nc or erreur[u, v] >= qualite[i, j]:
                        continue
                    a, b, c = plan[u, v]
                    if abs(c - a * dj * PAS + b * di * PAS - z[i, j]) < 0.2:
                        qualite[i, j] = erreur[u, v]
                        meilleur[i, j, 0] = a
                        meilleur[i, j, 1] = b
    return meilleur, qualite


@njit(cache=True)
def _angle(a1, b1, a2, b2):
    c = (1 + a1 * a2 + b1 * b2) / np.sqrt((1 + a1 * a1 + b1 * b1) * (1 + a2 * a2 + b2 * b2))
    return np.arccos(min(1.0, max(-1.0, c)))


@njit(cache=True)
def dilater(proprietaire, tours):
    """Étend les bâtiments pixel par pixel : un pixel libre revient au plus proche."""
    nl, nc = proprietaire.shape
    for tour in range(tours):
        copie = proprietaire.copy()
        for i in range(nl):
            for j in range(nc):
                if copie[i, j] >= 0:
                    continue
                for di, dj in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)):
                    if tour % 2 and di and dj:  # alterner 8 et 4 voisins approche un disque
                        continue
                    u, v = i + di, j + dj
                    if 0 <= u < nl and 0 <= v < nc and copie[u, v] >= 0:
                        proprietaire[i, j] = copie[u, v]
                        break
    return proprietaire


@njit(cache=True)
def segmenter(z, masque, large, tours, local, qualite, taille_min):
    """Découpe un toit en pans plans. Renvoie (étiquettes, plans) ; 0 = hors pan.

    Les pans naissent dans `masque` (l'emprise du bâtiment) puis peuvent s'étendre de `tours`
    pixels dans `large`, tant que l'altitude reste dans leur plan : ce sont les débords de toit.
    """
    nl, nc = z.shape
    etiq = np.zeros((nl, nc), np.int32)
    base = 0.0
    nb = 0
    for i in range(nl):
        for j in range(nc):
            if masque[i, j]:
                base += z[i, j]
                nb += 1
    if nb == 0:
        return etiq, np.zeros((0, 3))
    base /= nb

    ordre = np.argsort(qualite.ravel())
    pile = np.zeros((nb + 1, 2), np.int32)
    sommes = np.zeros((nb + 2, 9))
    plans = np.zeros((nb + 2, 3))
    n_reg = 0

    # 1. Croissance de régions depuis les pixels les mieux ajustés
    for g in ordre:
        i, j = g // nc, g % nc
        if qualite[i, j] > 0.12:
            break
        if etiq[i, j]:
            continue
        n_reg += 1
        r = n_reg
        a, b = float(local[i, j, 0]), float(local[i, j, 1])
        c = z[i, j] - base - a * j * PAS + b * i * PAS
        s = sommes[r]
        prochain = 12
        pile[0] = (i, j)
        etiq[i, j] = r
        tete, queue = 0, 1
        while tete < queue:
            pi, pj = pile[tete]
            tete += 1
            x, y, h = pj * PAS, -pi * PAS, z[pi, pj] - base
            s[0] += 1; s[1] += x; s[2] += y; s[3] += h
            s[4] += x * x; s[5] += x * y; s[6] += y * y; s[7] += x * h; s[8] += y * h
            if s[0] >= prochain:
                na, nb_, nc_, ok = _resoudre(s)
                if ok:
                    a, b, c = na, nb_, nc_
                prochain = int(s[0] * 1.3) + 1
            for di, dj in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                u, v = pi + di, pj + dj
                if u < 0 or v < 0 or u >= nl or v >= nc or not masque[u, v] or etiq[u, v]:
                    continue
                if abs(z[u, v] - base - (a * v * PAS - b * u * PAS + c)) > 0.2:
                    continue
                if _angle(a, b, local[u, v, 0], local[u, v, 1]) > 0.21:  # 12°
                    continue
                etiq[u, v] = r
                pile[queue] = (u, v)
                queue += 1
        na, nb_, nc_, ok = _resoudre(s)
        plans[r] = (na, nb_, nc_) if ok else (a, b, c)

    # 2. Fusion des voisins coplanaires
    parent = np.arange(n_reg + 1)
    change = True
    while change:
        change = False
        for i in range(nl):
            for j in range(nc):
                p = etiq[i, j]
                if not p:
                    continue
                for di, dj in ((0, 1), (1, 0), (0, 2), (2, 0)):
                    u, v = i + di, j + dj
                    if u >= nl or v >= nc or not etiq[u, v]:
                        continue
                    r1, r2 = p, etiq[u, v]
                    while parent[r1] != r1:
                        r1 = parent[r1]
                    while parent[r2] != r2:
                        r2 = parent[r2]
                    if r1 == r2:
                        continue
                    if sommes[r1, 0] < sommes[r2, 0]:
                        r1, r2 = r2, r1
                    s2 = sommes[r2]
                    petit = s2[0] < 12
                    if not petit and _angle(plans[r1, 0], plans[r1, 1], plans[r2, 0], plans[r2, 1]) > 0.12:
                        continue
                    mx, my, mz = s2[1] / s2[0], s2[2] / s2[0], s2[3] / s2[0]
                    if abs(plans[r1, 0] * mx + plans[r1, 1] * my + plans[r1, 2] - mz) > 0.15:
                        continue
                    parent[r2] = r1
                    sommes[r1] += s2
                    na, nb_, nc_, ok = _resoudre(sommes[r1])
                    if ok:
                        plans[r1] = (na, nb_, nc_)
                    change = True
    for i in range(nl):
        for j in range(nc):
            r = etiq[i, j]
            if r:
                while parent[r] != r:
                    r = parent[r]
                etiq[i, j] = r if sommes[r, 0] >= taille_min else 0

    # 3. Bords restés libres et débords de toit rejoignent le pan voisin s'ils sont dans son plan
    for _ in range(tours):
        copie = etiq.copy()
        for i in range(nl):
            for j in range(nc):
                if not large[i, j] or copie[i, j]:
                    continue
                mieux = 0.15
                for di, dj in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    u, v = i + di, j + dj
                    if u < 0 or v < 0 or u >= nl or v >= nc or not copie[u, v]:
                        continue
                    r = copie[u, v]
                    e = abs(z[i, j] - base - (plans[r, 0] * j * PAS - plans[r, 1] * i * PAS + plans[r, 2]))
                    if e < mieux:
                        mieux = e
                        etiq[i, j] = r

    # 4. Numérotation compacte
    nouveau = np.zeros(n_reg + 1, np.int32)
    k = 0
    for i in range(nl):
        for j in range(nc):
            r = etiq[i, j]
            if r:
                if not nouveau[r]:
                    k += 1
                    nouveau[r] = k
                etiq[i, j] = nouveau[r]
    finaux = np.zeros((k, 3))
    for r in range(1, n_reg + 1):
        if nouveau[r]:
            finaux[nouveau[r] - 1] = plans[r]
            finaux[nouveau[r] - 1, 2] += base
    return etiq, finaux


@njit(cache=True)
def boucher_trous(pan, irr, z, a, b, c, tolerance):
    """Rend au pan ses pixels isolés qui dépassent à peine de son plan : tuile, crochet, bruit de mesure.

    Un pixel est repris si cinq voisins sur huit sont dans le pan ; il reçoit leur irradiation moyenne.
    Les vrais obstacles (cheminée, lucarne) s'écartent plus du plan. Renvoie (pan, irradiation).
    """
    nl, nc = pan.shape
    pan, irr = pan.copy(), irr.copy()
    for _ in range(2):
        avant = pan.copy()
        for i in range(1, nl - 1):
            for j in range(1, nc - 1):
                if avant[i, j] or abs(z[i, j] - (a * j * PAS - b * i * PAS + c)) > tolerance:
                    continue
                n, somme = 0, 0.0
                for di in (-1, 0, 1):
                    for dj in (-1, 0, 1):
                        if avant[i + di, j + dj]:
                            n += 1
                            somme += irr[i + di, j + dj]
                if n >= 5:
                    pan[i, j] = True
                    irr[i, j] = somme / n
    return pan, irr


@njit(cache=True)
def zone_utile(pan, recul):
    """Points à `recul` mètres au moins du bord du pan et de ses trous, sur une grille `FIN` fois plus fine.

    Le contour est d'abord lissé : en escalier, il coûterait jusqu'à un pixel de trop sur un toit en biais.
    """
    nl, nc = pan.shape
    ml, mc = nl * FIN, nc * FIN
    dedans = np.zeros((ml, mc), np.bool_)
    for k in range(ml):
        y = (k + 0.5) / FIN - 0.5
        i = int(np.floor(y))
        for m in range(mc):
            x = (m + 0.5) / FIN - 0.5
            j = int(np.floor(x))
            part = 0.0
            for u, pu in ((i, 1 - y + i), (i + 1, y - i)):
                for v, pv in ((j, 1 - x + j), (j + 1, x - j)):
                    if 0 <= u < nl and 0 <= v < nc and pan[u, v]:
                        part += pu * pv
            dedans[k, m] = part >= 0.5
    utile = dedans.copy()
    rayon = recul * FIN / PAS
    r = int(np.ceil(rayon))
    for k in range(ml):
        for m in range(mc):
            if dedans[k, m]:
                continue
            for dk, dm in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                if 0 <= k + dk < ml and 0 <= m + dm < mc and dedans[k + dk, m + dm]:
                    break
            else:
                continue  # loin du contour : rien à effacer
            for u in range(max(k - r, 0), min(k + r + 1, ml)):
                for v in range(max(m - r, 0), min(m + r + 1, mc)):
                    if (u - k) ** 2 + (v - m) ** 2 <= rayon * rayon:
                        utile[u, v] = False
    return utile


@njit(cache=True)
def _departs(bloque, total, nombre, haut, bas, large, seuil, bon):
    """Marque les colonnes où un panneau peut commencer, pour un rang allant de `haut` à `bas`."""
    bon[:] = False
    suite, somme, n = 0, 0.0, 0
    for a in range(len(bon)):
        suite = suite + 1 if bloque[bas, a] == bloque[haut, a] else 0
        somme += total[bas, a] - total[haut, a]
        n += nombre[bas, a] - nombre[haut, a]
        if a >= large:
            somme -= total[bas, a - large] - total[haut, a - large]
            n -= nombre[bas, a - large] - nombre[haut, a - large]
        if suite >= large and n and somme / n >= seuil:
            bon[a - large + 1] = True


@njit(cache=True)
def _remplir(bon, pas, depart, glisser, sortie):
    """Pose un rang de gauche à droite ; `glisser` autorise à se décaler après un obstacle."""
    n, u = 0, float(depart)
    while True:
        a = int(np.round(u))
        if a >= len(bon):
            return n
        if bon[a]:
            sortie[n] = u
            n += 1
            u += pas
        elif glisser:
            u = a + 1.0
        else:
            u += pas


@njit(cache=True)
def placer_panneaux(utile, pan, irr, i_ref, j_ref, ux, uy, vx, vy, lu, lv, pas_v, seuil):
    """Calepinage : cherche les rangs qui posent le plus de panneaux dans `utile` (voir `zone_utile`).

    (ux, uy) est la direction horizontale du pan, (vx, vy) celle de la pente, toutes deux mesurées
    au sol en mètres par mètre de panneau. Les colonnes sont alignées d'un rang à l'autre, sauf quand
    décaler un rang permet d'y poser plus de panneaux (toit en triangle, cheminée).
    Renvoie (décalages, rang de chaque panneau, colonne de chaque panneau, éventuellement fractionnaire).
    """
    nl, nc = pan.shape
    ml, mc = utile.shape
    norme_v = vx * vx + vy * vy
    # Étendue de la zone utile dans le repère (u, v)
    u0 = v0 = 1e9
    u1 = v1 = -1e9
    for k in range(ml):
        for m in range(mc):
            if utile[k, m]:
                x, y = ((m + 0.5) / FIN - 0.5 - j_ref) * PAS, (i_ref - (k + 0.5) / FIN + 0.5) * PAS
                u, v = x * ux + y * uy, (x * vx + y * vy) / norme_v
                u0, u1 = min(u0, u), max(u1, u)
                v0, v1 = min(v0, v), max(v1, v)
    rien = (0.0, 0.0, np.zeros(0, np.int64), np.zeros(0))
    if u1 < u0:
        return rien

    # Le pan redressé, un point tous les 10 cm, en sommes cumulées le long de la pente
    nu, nv = int((u1 - u0) / MAILLE) + 2, int((v1 - v0) / MAILLE) + 2
    bloque = np.zeros((nv + 1, nu), np.int32)
    total = np.zeros((nv + 1, nu))
    nombre = np.zeros((nv + 1, nu), np.int32)
    for b in range(nv):
        for a in range(nu):
            u, v = u0 + a * MAILLE, v0 + b * MAILLE
            i, j = i_ref - (u * uy + v * vy) / PAS, j_ref + (u * ux + v * vx) / PAS
            k, m = int(np.floor((i + 0.5) * FIN)), int(np.floor((j + 0.5) * FIN))
            libre = 0 <= k < ml and 0 <= m < mc and utile[k, m]
            bloque[b + 1, a] = bloque[b, a] + (not libre)
            i, j = int(np.round(i)), int(np.round(j))
            compte = 0 <= i < nl and 0 <= j < nc and pan[i, j]
            total[b + 1, a] = total[b, a] + (irr[i, j] if compte else 0.0)
            nombre[b + 1, a] = nombre[b, a] + compte

    haut, large = int(np.ceil(lv / MAILLE - 1e-9)), int(np.ceil(lu / MAILLE - 1e-9))
    pas, rangee = lu / MAILLE, pas_v / MAILLE
    if haut > nv or large > nu:
        return rien
    bon = np.zeros(nu, np.bool_)
    rang = np.zeros(int(nu / pas) + 2)

    # 1. Position des rangs : celle qui pose le plus de panneaux ; à égalité, celle du milieu
    essais = np.zeros(int(np.ceil(rangee)), np.int64)
    for e in range(len(essais)):
        b = float(e)
        while int(np.round(b)) + haut <= nv:
            _departs(bloque, total, nombre, int(np.round(b)), int(np.round(b)) + haut, large, seuil, bon)
            essais[e] += _remplir(bon, pas, 0.0, True, rang)
            b += rangee
    if not essais.max():
        return rien
    ex_aequo = np.flatnonzero(essais == essais.max())
    depart_v = int(ex_aequo[len(ex_aequo) // 2])

    # 2. Alignement des colonnes : celui qui convient au plus de panneaux sans en perdre
    tops = []
    b = float(depart_v)
    while int(np.round(b)) + haut <= nv:
        tops.append(int(np.round(b)))
        b += rangee
    accord = np.zeros(int(np.ceil(pas)), np.int64)
    for top in tops:
        _departs(bloque, total, nombre, top, top + haut, large, seuil, bon)
        n = _remplir(bon, pas, 0.0, True, rang)
        for e in range(len(accord)):
            if _remplir(bon, pas, float(e), False, rang) == n:
                accord[e] += n
    ex_aequo = np.flatnonzero(accord == accord.max())
    depart_u = int(ex_aequo[len(ex_aequo) // 2])

    # 3. Pose
    rangs, colonnes = np.zeros(essais.max(), np.int64), np.zeros(essais.max())
    fait = 0
    for kv in range(len(tops)):
        _departs(bloque, total, nombre, tops[kv], tops[kv] + haut, large, seuil, bon)
        n = _remplir(bon, pas, 0.0, True, rang)
        if _remplir(bon, pas, float(depart_u), False, rang) < n:
            _remplir(bon, pas, 0.0, True, rang)
        rangs[fait:fait + n] = kv
        colonnes[fait:fait + n] = (rang[:n] - depart_u) / pas
        fait += n
    return u0 + depart_u * MAILLE, v0 + depart_v * MAILLE, rangs, colonnes
