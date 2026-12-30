"""Independent affine Q2 element action, no scikit-fem or solver imports."""

from itertools import product
import numpy as np

OFF = np.array(
    [
        [int(c) for c in s]
        for s in "000 020 200 002 220 022 202 222 010 100 001 120 021 210 201 012 102 221 122 212 110 101 011 211 121 112 111".split()
    ]
)


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def element(dx):
    mu = 70000 / 2.6
    lam = 2 * mu * 0.3 / 0.4
    C = np.diag([2 * mu] * 3 + [mu] * 3)
    C[:3, :3] += lam
    K = np.zeros((81, 81))
    q, w = np.polynomial.legendre.leggauss(3)
    for idx in product(range(3), repeat=3):
        t = q[list(idx)]
        N = np.array([t * (t - 1) / 2, 1 - t * t, t * (t + 1) / 2])
        d = np.array([t - 0.5, -2 * t, t + 0.5])
        G = np.empty((3, 27))
        for j in range(3):
            H = N.copy()
            H[:, j] = d[:, j]
            G[j] = H[OFF, np.arange(3)].prod(axis=1) * 2 / dx[j]
        B = np.zeros((6, 81))
        for j in range(3):
            k = (j + 1) % 3
            B[j, j::3] = G[j]
            B[j + 3, j::3] = G[k]
            B[j + 3, k::3] = G[j]
        K += B.T @ C @ B * np.prod(w[list(idx)] * dx / 2)
    return K


def audit(z, grid, origin, extent, clamp):
    dx = extent / grid
    cells = np.prod(grid)
    n = 3 * np.prod(2 * np.array(grid) + 1)
    ids = z["element_dofs"].T
    loc = z["dof_locations"].T
    bricks = z["bricks"].T
    vertices = z["vertices"].T
    check(
        ids.shape == (cells, 81) and loc.shape == (n, 3) and bricks.shape == (cells, 8),
        "shape",
    )
    check(
        (ids >= 0).all()
        and (ids < n).all()
        and (bricks >= 0).all()
        and (bricks < len(vertices)).all(),
        "index",
    )
    check(
        np.array_equal(np.unique(ids), np.arange(n))
        and np.array_equal(ids % 3, np.tile(np.arange(3), (cells, 27))),
        "coverage",
    )
    check(
        np.array_equal(ids.reshape(cells, 27, 3), ids[:, ::3, None] + np.arange(3)),
        "component map",
    )
    base = vertices[bricks[:, 0]]
    flat = np.rint((base - origin) / dx).astype(int)
    check(
        len(np.unique(flat, axis=0)) == cells
        and (flat >= 0).all()
        and (flat < grid).all(),
        "cell lattice",
    )
    expected = origin + (flat[:, None, :] + OFF / 2) * dx
    check(
        np.max(abs(vertices[bricks] - expected[:, :8])) < 1e-6
        and np.max(abs(loc[ids[:, ::3]] - expected)) < 1e-6,
        "element order",
    )
    u = z["displacements"]
    f = z["forces"]
    fixed = np.repeat(clamp, 3)
    check(np.all(u[fixed] == 0), "support")
    internal = np.bincount(
        ids.ravel(), weights=(u[ids] @ element(dx).T).ravel(), minlength=n
    )
    r = internal - f
    scale = np.linalg.norm(f)
    free = float(np.linalg.norm(r[~fixed]) / scale)
    delta = float(np.linalg.norm(r - z["residual"]) / scale)
    check(free <= 1e-6 and delta <= 1e-6, ("residual", free, delta))
    force = r.reshape(-1, 3)[fixed[::3]].sum(axis=0)
    check(np.linalg.norm(force + [0, 0, 50]) <= 50e-6, "reaction")
    return dict(free=free, delta=delta, reaction=force.tolist())
