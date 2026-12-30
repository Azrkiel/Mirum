"""Finite elements for thin walls: how stiff the finished tub is, and how hard its carbon is pulled. The slow answer beside the quick rule in ``strength.py``.

Flat triangles with six freedoms at each corner: constant strain in the plane (CST) and the discrete Kirchhoff triangle (DKT, Batoz, Bathe and Ho 1980) for bending. Numpy and scipy only."""
from __future__ import annotations

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import splu

YOUNG, NU = 52e9, 0.30  # Pa: cloth in four directions
STANDS = 330e6  # Pa: strain of 0.6 % in tension, what such a laminate is allowed


def stiffness(points, faces, face_t, core):
    """Global matrix (sparse) and what is needed to find stresses. ``face_t``: m of carbon on each side; ``core``: m between them. Numbers or one per triangle."""
    p = points[faces]
    n = len(faces)
    x = p[:, 1] - p[:, 0]
    length = np.linalg.norm(x, axis=1)
    ex = x / length[:, None]
    normal = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    twice = np.linalg.norm(normal, axis=1)
    ez = normal / twice[:, None]
    ey = np.cross(ez, ex)
    T = np.stack([ex, ey, ez], axis=1)
    local = np.einsum('nij,nkj->nki', T, p - p[:, :1])[:, :, :2]
    xx, yy = local[..., 0], local[..., 1]
    t = np.broadcast_to(np.asarray(face_t, float), n)
    h = np.broadcast_to(np.asarray(core, float), n) + t
    e = YOUNG / (1 - NU**2)
    D = e * np.array([[1, NU, 0], [NU, 1, 0], [0, 0, (1 - NU) / 2]])
    area = twice / 2
    # membrane
    b = np.stack([yy[:, 1] - yy[:, 2], yy[:, 2] - yy[:, 0], yy[:, 0] - yy[:, 1]], 1) / twice[:, None]
    c = np.stack([xx[:, 2] - xx[:, 1], xx[:, 0] - xx[:, 2], xx[:, 1] - xx[:, 0]], 1) / twice[:, None]
    Bm = np.zeros((n, 3, 18))
    for i in range(3):
        Bm[:, 0, 6 * i], Bm[:, 1, 6 * i + 1], Bm[:, 2, 6 * i], Bm[:, 2, 6 * i + 1] = b[:, i], c[:, i], c[:, i], b[:, i]
    K = np.einsum('nai,ab,nbj,n->nij', Bm, D, Bm, 2 * t * area)
    # bending: DKT with three points in the middle of the sides
    Bb = [_dkt(xx, yy, twice, xi, eta) for xi, eta in ((0.5, 0.0), (0.5, 0.5), (0.0, 0.5))]
    for B in Bb:
        K += np.einsum('nai,ab,nbj,n->nij', B, D, B, t * h**2 / 2 * area / 3)
    # a little stiffness against turning in the plane, which flat triangles do not have
    turn = 1e-4 * e * 2 * t * area
    for i in range(3):
        K[:, 6 * i + 5, 6 * i + 5] += turn
        for j in range(3):
            if i != j:
                K[:, 6 * i + 5, 6 * j + 5] -= turn / 2
    R = np.zeros((n, 18, 18))
    for i in range(6):
        R[:, 3 * i:3 * i + 3, 3 * i:3 * i + 3] = T
    K = np.einsum('nki,nkl,nlj->nij', R, K, R)
    dof = (faces[:, :, None] * 6 + np.arange(6)).reshape(n, 18)
    size = 6 * len(points)
    whole = coo_matrix((K.ravel(), (np.repeat(dof, 18, axis=1).ravel(), np.tile(dof, (1, 18)).ravel())), shape=(size, size)).tocsc()
    return whole, {'dof': dof, 'R': R, 'Bm': Bm, 'Bb': Bb, 'D': D, 'half': h / 2, 'area': area}


def _dkt(x, y, twice, xi, eta):
    """(n, 3, 18) curvatures from w and its slopes at the corners."""
    n = len(x)
    x23, x31, x12 = x[:, 1] - x[:, 2], x[:, 2] - x[:, 0], x[:, 0] - x[:, 1]
    y23, y31, y12 = y[:, 1] - y[:, 2], y[:, 2] - y[:, 0], y[:, 0] - y[:, 1]
    sq = lambda a, b: a**2 + b**2  # noqa: E731
    l23, l31, l12 = sq(x23, y23), sq(x31, y31), sq(x12, y12)
    p4, p5, p6 = -6 * x23 / l23, -6 * x31 / l31, -6 * x12 / l12
    t4, t5, t6 = -6 * y23 / l23, -6 * y31 / l31, -6 * y12 / l12
    q4, q5, q6 = 3 * x23 * y23 / l23, 3 * x31 * y31 / l31, 3 * x12 * y12 / l12
    r4, r5, r6 = 3 * y23**2 / l23, 3 * y31**2 / l31, 3 * y12**2 / l12
    o = 1 - 2 * xi
    s = 1 - 2 * eta
    hx_xi = np.stack([p6 * o + (p5 - p6) * eta, q6 * o - (q5 + q6) * eta, -4 + 6 * (xi + eta) + r6 * o - eta * (r5 + r6), -p6 * o + eta * (p4 + p6), q6 * o - eta * (q6 - q4), -2 + 6 * xi + r6 * o + eta * (r4 - r6), -eta * (p5 + p4), eta * (q4 - q5), -eta * (r5 - r4)], 1)
    hy_xi = np.stack([t6 * o + eta * (t5 - t6), 1 + r6 * o - eta * (r5 + r6), -q6 * o + eta * (q5 + q6), -t6 * o + eta * (t4 + t6), -1 + r6 * o + eta * (r4 - r6), -q6 * o - eta * (q4 - q6), -eta * (t4 + t5), eta * (r4 - r5), -eta * (q4 - q5)], 1)
    hx_eta = np.stack([-p5 * s - xi * (p6 - p5), q5 * s - xi * (q5 + q6), -4 + 6 * (xi + eta) + r5 * s - xi * (r5 + r6), xi * (p4 + p6), xi * (q4 - q6), -xi * (r6 - r4), p5 * s - xi * (p4 + p5), q5 * s + xi * (q4 - q5), -2 + 6 * eta + r5 * s + xi * (r4 - r5)], 1)
    hy_eta = np.stack([-t5 * s - xi * (t6 - t5), 1 + r5 * s - xi * (r5 + r6), -q5 * s + xi * (q5 + q6), xi * (t4 + t6), xi * (r4 - r6), -xi * (q4 - q6), t5 * s - xi * (t4 + t5), -1 + r5 * s + xi * (r4 - r5), -q5 * s - xi * (q4 - q5)], 1)
    B9 = np.stack([y31[:, None] * hx_xi + y12[:, None] * hx_eta, -x31[:, None] * hy_xi - x12[:, None] * hy_eta, -x31[:, None] * hx_xi - x12[:, None] * hx_eta + y31[:, None] * hy_xi + y12[:, None] * hy_eta], 1) / twice[:, None, None]
    out = np.zeros((n, 3, 18))
    for i in range(3):  # w, turn about x, turn about y
        out[:, :, 6 * i + 2], out[:, :, 6 * i + 3], out[:, :, 6 * i + 4] = B9[:, :, 3 * i], B9[:, :, 3 * i + 1], B9[:, :, 3 * i + 2]
    return out


def solve(points, faces, face_t, core, fixed, forces):
    """``fixed``: freedoms that stay; ``forces``: {freedom: N or Nm}. (moves (points, 6), greatest stress of each triangle in Pa)."""
    K, back = stiffness(points, faces, face_t, core)
    size = K.shape[0]
    f = np.zeros(size)
    for k, v in forces.items():
        f[k] += v
    used = (np.unique(faces)[:, None] * 6 + np.arange(6)).ravel()
    free = np.setdiff1d(used, np.asarray(list(fixed)))
    u = np.zeros(size)
    part = K[free][:, free]
    u[free] = splu(part.tocsc()).solve(f[free])
    here = np.einsum('nij,nj->ni', back['R'], u[back['dof']])
    flat = np.einsum('ab,nbi,ni->na', back['D'], back['Bm'], here)
    worst = np.zeros(len(faces))
    for B in back['Bb']:
        bend = np.einsum('ab,nbi,ni->na', back['D'], B, here) * back['half'][:, None]
        for sign in (-1, 1):
            s = flat + sign * bend
            middle, r = (s[:, 0] + s[:, 1]) / 2, np.hypot((s[:, 0] - s[:, 1]) / 2, s[:, 2])
            worst = np.maximum(worst, np.maximum(np.abs(middle + r), np.abs(middle - r)))
    return u.reshape(-1, 6), worst


def lattice(panels, size=0.045):
    """Flat panels on shared lines -> (points, faces, panel of every face). A panel is (axis it stands on, its place, (low, high) along the two other axes, name)."""
    lines = [set(), set(), set()]
    for axis, place, a, b, _ in panels:
        others = [k for k in range(3) if k != axis]
        lines[axis].add(round(place, 5))
        lines[others[0]].update(round(q, 5) for q in a)
        lines[others[1]].update(round(q, 5) for q in b)
    grid = []
    for row in lines:
        row = sorted(row)
        fine = [row[0]]
        for lo, hi in zip(row, row[1:]):
            if hi - lo < 1e-4:
                continue
            n = max(int(np.ceil((hi - lo) / size)), 1)
            fine += list(lo + (hi - lo) * np.arange(1, n + 1) / n)
        grid.append(np.array(fine))
    points, index, faces, which = [], {}, [], []

    def at(q):
        key = tuple(np.round(q, 5))
        if key not in index:
            index[key] = len(points)
            points.append(q)
        return index[key]
    for k, (axis, place, a, b, _) in enumerate(panels):
        others = [j for j in range(3) if j != axis]
        us = grid[others[0]][(grid[others[0]] >= a[0] - 2e-5) & (grid[others[0]] <= a[1] + 2e-5)]
        vs = grid[others[1]][(grid[others[1]] >= b[0] - 2e-5) & (grid[others[1]] <= b[1] + 2e-5)]
        ids = np.empty((len(us), len(vs)), int)
        for i, u in enumerate(us):
            for j, w in enumerate(vs):
                q = [0.0, 0.0, 0.0]
                q[axis], q[others[0]], q[others[1]] = place, u, w
                ids[i, j] = at(q)
        for i in range(len(us) - 1):
            for j in range(len(vs) - 1):
                c = ids[i, j], ids[i + 1, j], ids[i + 1, j + 1], ids[i, j + 1]
                faces += [(c[0], c[1], c[2]), (c[0], c[2], c[3])] if (i + j) % 2 else [(c[0], c[1], c[3]), (c[1], c[2], c[3])]
                which += [k, k]
    return np.array(points), np.array(faces), np.array(which)


def panels(car) -> list:
    """The walls of a car's tub, as the middle planes of the sandwich: a narrow box round the legs, and behind the front wheels a floor between two hollow sills."""
    a, v, t = car.at, car.v, car.tub
    x0, x1 = float(a['feet'] - 0.06), float(a['wall'])
    xs = float(t['wide_from'])
    door = float(max(a['hip'] - 0.52, xs + 0.06)), float(a['wall'] - 0.12)
    z0 = float(a['floor'] - 0.012)
    high = v['sill']
    out_y, in_y, leg = t['wide'] / 2, t['half'], t['legs']
    cover, back = 0.38, 0.74
    tw, th = t['tunnel'][0] / 2, min(t['tunnel'][1], cover - 0.03) if 'front_engine' in a or car.plan.drive == 'all' else min(t['tunnel'][1], high)
    rows = [(2, z0, (xs, x1), (-out_y, out_y), 'floor'), (0, x1, (-out_y, out_y), (z0, z0 + high), 'back wall, lower'), (0, x1, (-in_y, in_y), (z0 + high, z0 + back), 'back wall, upper')]
    long = xs - x0 > 0.03
    rows += [(0, x0 if long else xs, (-leg, leg), (z0, z0 + cover), 'front wall')]
    if long:
        rows += [(2, z0, (x0, xs), (-leg, leg), 'floor under the legs')]
    for s in (-1, 1):
        side = tuple(sorted((s * in_y, s * out_y)))
        rows += [(1, s * out_y, (xs, x1), (z0, z0 + high), 'sill, outside'), (1, s * in_y, (xs, x1), (z0, z0 + high), 'sill, inside'), (2, z0 + high, (xs, x1), side, 'sill, top'), (0, xs, tuple(sorted((s * leg, s * out_y))), (z0, z0 + min(high, cover)), 'wall behind the wheel')]
        if long:
            rows += [(1, s * leg, (x0, xs), (z0, z0 + cover), 'side of the legs')]
        rows += [(1, s * leg, (xs, door[0]), (z0, z0 + cover), 'side of the legs')]
        if car.plan.seats != 'line':
            rows += [(1, s * tw, (x0 if long else xs, x1), (z0, z0 + th), 'tunnel, side')]
    if car.plan.seats != 'line':
        rows += [(2, z0 + th, (x0 if long else xs, x1), (-tw, tw), 'tunnel, top')]
    rows += [(2, z0 + cover, (x0 if long else xs, door[0]), (-leg, leg), 'cover over the legs')]
    return rows


def twist(car, *, size=0.05, moment=5000.0) -> dict:
    """Nm per degree between the front wall and the back wall, and the greatest stress, scaled to the load of one front wheel in a pothole at 3 g."""
    from .strength import THICK
    where = panels(car)
    points, faces, which = lattice(where, size)
    t = car.v['ply'] / 1e3
    x0, x1 = points[:, 0].min(), points[:, 0].max()
    z0 = points[:, 2].min()
    out_y, leg = car.tub['wide'] / 2, car.tub['legs']

    def near(x, y, z):
        return int(np.argmin(((points - (x, y, z)) ** 2).sum(axis=1)))
    held = [near(x1, s * out_y, z0 + h) for s in (-1, 1) for h in (0, car.v['sill'])]
    fixed = [6 * n + k for n in held for k in range(3)]
    forces, arm, arms = {}, 2 * leg, []
    for s in (-1, 1):
        for h in (0.0, min(car.v['sill'], 0.38)):
            n = near(x0, s * leg, z0 + h)
            forces[6 * n + 2] = forces.get(6 * n + 2, 0) + s * moment / arm / 2
            arms.append((n, s))
    u, stress = solve(points, faces, t, THICK, fixed, forces)
    angle = np.mean([s * u[n, 2] for n, s in arms]) / leg
    pothole = 3.0 * car.mass * 9.81 * car.on_front / 2 * car.tracks[0] / 2
    worst = float(np.quantile(stress, 0.995)) * pothole / moment  # the last half per cent are points where a force enters a single corner; there a real tub has metal inserts
    return {'stiff': float(moment / np.degrees(angle)), 'stress': worst, 'share': worst / STANDS, 'points': points, 'faces': faces, 'which': which, 'names': [q[4] for q in where], 'u': u, 'each': stress * pothole / moment, 'area': float(np.linalg.norm(np.cross(points[faces[:, 1]] - points[faces[:, 0]], points[faces[:, 2]] - points[faces[:, 0]]), axis=1).sum() / 2)}
