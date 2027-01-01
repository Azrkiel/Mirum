"""A body of revolution in finite elements: the section of a piston on the cells of ``heat.Piston``, which bends, stretches, rings and grows with heat.

Square cells with four corners and straight edges, two ways to move at each (outwards and along the axis), exact rings in the third direction. Checked with closed answers in
``tests/test_engines_shake.py`` and ``tests/test_engines_warp.py``; docs/engines/vibration.md, docs/engines/bending.md. SI units."""
from __future__ import annotations

import numpy as np

CORNERS = np.array([(0, 0), (1, 0), (1, 1), (0, 1)])  # outwards, along


class Section:
    """``solid``: which cells are metal, outwards by along the axis; ``cell``: their edge; the axis is the first cell's inner edge, or ``inner`` m inside of it. ``young``: one for all, or one for every cell (like ``solid``)."""

    def __init__(self, solid: np.ndarray, cell: float, *, young, density: float, poisson: float = 0.33, inner: float = 0.0):
        from scipy.sparse import coo_matrix
        self.solid, self.cell, self.inner = solid, cell, inner
        nr, nz = solid.shape
        i, j = np.nonzero(solid)
        raw = (i[:, None] + CORNERS[:, 0]) * (nz + 1) + j[:, None] + CORNERS[:, 1]
        used, at = np.unique(raw, return_inverse=True)
        self.at = at.reshape(-1, 4)  # corners of every cell
        self.r, self.z = used // (nz + 1) * cell + inner, used % (nz + 1) * cell
        self.cells = (i, j)
        law = 1 / (1 + poisson) / (1 - 2 * poisson) * (np.diag([1 - 2 * poisson] * 3 + [0.5 - poisson]) + np.pad(np.full((3, 3), poisson), (0, 1)))
        stiff = np.broadcast_to(young, solid.shape)[i, j]
        n, ways = len(i), np.stack([2 * self.at, 2 * self.at + 1], axis=2).reshape(-1, 8)
        self.points, K, M = [], np.zeros((n, 8, 8)), np.zeros((n, 8, 8))
        for p in (np.array(q) for q in np.ndindex(2, 2)):
            s = 0.5 + (p - 0.5) / np.sqrt(3)
            one = np.where(CORNERS, s, 1 - s)
            shape, slope = one.prod(1), np.where(CORNERS, 1, -1) * one[:, ::-1] / cell
            r = inner + (i + s[0]) * cell
            B = np.zeros((n, 4, 8))
            B[:, 0, 0::2], B[:, 1, 1::2], B[:, 2, 0::2] = slope[:, 0], slope[:, 1], shape / r[:, None]
            B[:, 3, 0::2], B[:, 3, 1::2] = slope[:, 1], slope[:, 0]
            part = 2 * np.pi * r * cell**2 / 4
            K += np.einsum('eki,kl,elj,e->eij', B, law, B, part * stiff, optimize=True)
            N = np.zeros((2, 8))
            N[0, 0::2], N[1, 1::2] = shape, shape
            M += density * part[:, None, None] * (N.T @ N)
            self.points.append((B, shape, part))
        rows, cols = np.repeat(ways, 8, axis=1).ravel(), np.tile(ways, (1, 8)).ravel()
        size = 2 * len(used)
        self.K, self.M = (coo_matrix((x.ravel(), (rows, cols)), shape=(size, size)).tocsc() for x in (K, M))
        self.law, self.ways, self.stiff = law, ways, stiff
        self.axis = 2 * np.flatnonzero(self.r < 1e-9 * cell)  # nothing moves out of the axis

    def near(self, r=None, z=None) -> np.ndarray:
        """Corners at ``r`` and ``z`` (each may be left open)."""
        return np.flatnonzero((True if r is None else abs(self.r - r) < 0.51 * self.cell) & (True if z is None else abs(self.z - z) < 0.51 * self.cell) & np.ones(len(self.r), bool))

    def free(self, held) -> np.ndarray:
        """The ways that are left when ``held`` (numbers of ways: twice the corner outwards, one more along) and the axis are taken out."""
        keep = np.ones(2 * len(self.r), bool)
        keep[self.axis], keep[np.asarray(held, int)] = False, False
        return np.flatnonzero(keep)

    def lowest(self, held, *, rounds: int = 40) -> tuple[float, np.ndarray]:
        """(Hz of the slowest way to ring with ``held`` ways held, how every corner moves in it)."""
        from scipy.sparse.linalg import splu
        free = self.free(held)
        K, M = self.K[free][:, free].tocsc(), self.M[free][:, free]
        solve, x, before = splu(K), np.ones(len(free)), 0.0
        for _ in range(rounds):  # the power method on the inverse
            x = solve.solve(M @ x)
            w2 = (x @ (K @ x)) / (x @ (M @ x))
            x = x / abs(x).max()
            if abs(w2 - before) < 1e-9 * w2:
                break
            before = w2
        out = np.zeros(2 * len(self.r))
        out[free] = x
        return float(np.sqrt(w2) / 2 / np.pi), out.reshape(-1, 2)

    def grow(self, strain) -> np.ndarray:
        """N at every way that cells push with which would stretch by ``strain`` (one for all, or one for every cell) in every direction if nothing held them."""
        each = np.broadcast_to(strain, self.solid.shape)[self.cells] * self.stiff
        return self._sum(sum(np.einsum('eki,k,e->ei', B, self.law @ (1, 1, 1, 0), part * each) for B, _, part in self.points))

    def _sum(self, each):
        return np.bincount(self.ways.ravel(), each.ravel(), 2 * len(self.r))

    def rest(self, load, held) -> np.ndarray:
        """How far every corner goes (outwards, along) under ``load`` with ``held`` ways held."""
        from scipy.sparse.linalg import splu
        free, out = self.free(held), np.zeros(2 * len(self.r))
        out[free] = splu(self.K[free][:, free].tocsc()).solve(load[free])
        return out.reshape(-1, 2)

    def stress(self, moved, strain=0.0) -> np.ndarray:
        """Pa in the middle of every cell: outwards, along, round and shear. ``strain``: as in ``grow``."""
        B = sum(B * (part / sum(q for _, _, q in self.points))[:, None, None] for B, _, part in self.points)
        each = np.broadcast_to(strain, self.solid.shape)[self.cells]
        stretched = np.einsum('eki,ei->ek', B, moved.ravel()[self.ways]) - each[:, None] * np.array([1.0, 1.0, 1.0, 0.0])
        return (stretched @ self.law) * self.stiff[:, None]


def mises(stress) -> np.ndarray:
    a, b, c, d = stress.T
    return np.sqrt(0.5 * ((a - b) ** 2 + (b - c) ** 2 + (c - a) ** 2) + 3 * d**2)
