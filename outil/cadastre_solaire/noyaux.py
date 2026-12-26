"""Boucles intensives, compilées par numba.

Conventions : les rasters ont le nord en haut, un pixel fait `PAS` mètres. Un plan de toit
s'écrit z = c + a·x + b·y avec x vers l'est et y vers le nord.
"""

from __future__ import annotations

import numpy as np
from numba import njit

PAS = 0.5
RAYON_TERRE = 6_371_000.0


def rayons_proches(azimuts: int, portee: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Décalages (lignes, colonnes, distance) le long de chaque direction, pas croissant."""
    r, distances = 2 * PAS, []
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
def irradiation(z, lignes, colonnes, alt, a, b, loin, dl, dc, dist, s_mois, s_az, s_tan, s_x, s_y, s_z,
                s_e, diffus, global_h, albedo):
    """Irradiation mensuelle (kWh/m²) de chaque pixel de toit, ombres comprises.

    `a` et `b` sont les pentes est et nord du plan porté par le pixel, `alt` son altitude.
    """
    n = len(lignes)
    naz, nr = dl.shape
    nl, nc = z.shape
    sortie = np.zeros((n, 12), np.float32)
    horizon = np.zeros(naz + 1, np.float32)
    pas_az = 2 * np.pi / naz
    for p in range(n):
        i0, j0, z0 = lignes[p], colonnes[p], alt[p] + 0.15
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
def placer_panneaux(utile, irr, i_ref, j_ref, ux, uy, vx, vy, lu, lv, pas_v, seuil):
    """Calepinage : cherche la grille régulière qui pose le plus de panneaux dans `utile`.

    (ux, uy) est la direction horizontale du pan, (vx, vy) celle de la pente, toutes deux mesurées
    au sol en mètres par mètre de panneau. Renvoie (nombre, décalages, cases occupées).
    """
    nl, nc = utile.shape
    # Étendue du pan dans le repère (u, v)
    norme_v = vx * vx + vy * vy
    u0 = v0 = 1e9
    u1 = v1 = -1e9
    for i in range(nl):
        for j in range(nc):
            if utile[i, j]:
                x, y = (j - j_ref) * PAS, (i_ref - i) * PAS
                u, v = x * ux + y * uy, (x * vx + y * vy) / norme_v
                u0, u1 = min(u0, u), max(u1, u)
                v0, v1 = min(v0, v), max(v1, v)
    mieux, cases_mieux = 0, np.zeros((0, 2), np.int32)
    du = dv = 0.0
    if u1 < u0:
        return mieux, du, dv, cases_mieux
    nu, nv = int((u1 - u0) / lu) + 2, int((v1 - v0) / pas_v) + 2
    pu, pv = int(lu / 0.35) + 1, int(lv / 0.35) + 1
    cases = np.zeros((nu * nv, 2), np.int32)
    for eu in range(5):
        for ev in range(5):
            ou, ov = u0 - lu * eu / 5, v0 - pas_v * ev / 5
            n = 0
            for kv in range(nv):
                for ku in range(nu):
                    somme, libre = 0.0, True
                    for a in range(pu + 1):
                        for b in range(pv + 1):
                            u = ou + ku * lu + lu * a / pu
                            v = ov + kv * pas_v + lv * b / pv
                            j = int(np.round(j_ref + (u * ux + v * vx) / PAS))
                            i = int(np.round(i_ref - (u * uy + v * vy) / PAS))
                            if i < 0 or j < 0 or i >= nl or j >= nc or not utile[i, j]:
                                libre = False
                                break
                            somme += irr[i, j]
                        if not libre:
                            break
                    if libre and somme / ((pu + 1) * (pv + 1)) >= seuil:
                        cases[n] = (kv, ku)
                        n += 1
            if n > mieux:
                mieux, du, dv = n, ou, ov
                cases_mieux = cases[:n].copy()
    return mieux, du, dv, cases_mieux
