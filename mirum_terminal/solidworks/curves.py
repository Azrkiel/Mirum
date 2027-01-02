"""Free curves (Reverie's ``curve`` and ``loop``) as points for SolidWorks.

Mirum and SolidWorks both run a cubic spline through points, but each ends it in its own way, so the same few points give
two shapes. Between points that are close enough together there is no room left for that. ``through`` gives Mirum's own curve
as such points.
"""
from __future__ import annotations

import math

import numpy as np

CLOSE, WIDE = 5e-4, 1e-5  # how far off the curve of SolidWorks may be: mm, and as a part of its size
TIGHT = .02  # mm between two points at the least: SolidWorks warned about the one sketch that had them 0.0016 mm apart


def _slopes(h: np.ndarray, p: np.ndarray, first, last) -> np.ndarray:
    """The slope at each point of the cubic spline with these slopes at its ends, or the one that closes when they are None."""
    n = len(p)
    ring = first is None
    m, right = np.zeros((n, n)), np.zeros_like(p)
    for i in range(n):
        if not ring and i in (0, n - 1):
            m[i, i], right[i] = 1.0, first if i == 0 else last
            continue
        a, b = h[i - 1], h[i]
        m[i, i - 1] += b
        m[i, i] += 2 * (a + b)
        m[i, (i + 1) % n] += a
        right[i] = 3 * (b * (p[i] - p[i - 1]) / a + a * (p[(i + 1) % n] - p[i]) / b)
    return np.linalg.solve(m, right)


def _end(t: np.ndarray, p: np.ndarray) -> np.ndarray:
    """The slope at the first of a few points, of the one polynomial through all of them."""
    out = np.zeros(p.shape[1])
    for i in range(len(t)):
        rest = [k for k in range(len(t)) if k != i]
        below = math.prod(t[i] - t[k] for k in rest)
        out += p[i] * sum(math.prod(t[0] - t[k] for k in rest if k != j) for j in rest) / below
    return out


class Curve:
    """Mirum's curve through points: by chord length, and open or closed."""

    def __init__(self, points, closed: bool = False, *, natural: bool = False):
        self.p = np.array(points, float)
        self.closed = closed
        there = np.roll(self.p, -1, axis=0) if closed else self.p[1:]
        self.h = np.linalg.norm(there - self.p[:len(there)], axis=1)
        self.t = np.concatenate([[0.0], np.cumsum(self.h)])
        if closed:
            self.m = _slopes(self.h, self.p, None, None)
        elif natural:
            self.m = self._natural()
        else:
            few = min(4, len(self.p))
            last = _end(self.t[::-1][:few], self.p[::-1][:few])
            self.m = _slopes(self.h, self.p, _end(self.t[:few], self.p[:few]), last)

    def _natural(self):
        """Slopes of the spline that does not bend at its ends."""
        n, h, p = len(self.p), self.h, self.p
        m, right = np.zeros((n, n)), np.zeros_like(p)
        m[0, :2], right[0] = (2, 1), 3 * (p[1] - p[0]) / h[0]
        m[-1, -2:], right[-1] = (1, 2), 3 * (p[-1] - p[-2]) / h[-1]
        for i in range(1, n - 1):
            m[i, i - 1:i + 2] = h[i], 2 * (h[i - 1] + h[i]), h[i - 1]
            right[i] = 3 * (h[i] * (p[i] - p[i - 1]) / h[i - 1] + h[i - 1] * (p[i + 1] - p[i]) / h[i])
        return np.linalg.solve(m, right)

    def at(self, t) -> np.ndarray:
        t = np.atleast_1d(np.asarray(t, float))
        k = np.clip(np.searchsorted(self.t, t, side='right') - 1, 0, len(self.h) - 1)
        h, s = self.h[k][:, None], ((t - self.t[k]) / self.h[k])[:, None]
        j = (k + 1) % len(self.p)
        return ((1 + 2 * s) * (1 - s) ** 2 * self.p[k] + s * (1 - s) ** 2 * h * self.m[k]
                + s * s * (3 - 2 * s) * self.p[j] - s * s * (1 - s) * h * self.m[j])


WAYS = tuple((parts, near) for parts in (1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64) for near in range(6))


def _stretches(curve: Curve) -> list:
    """(first point, last point) of each spline: one for an open curve, and two for a closed one, so that no spline has to
    end where it starts."""
    n = len(curve.p)
    return [(0, n // 2), (n // 2, n)] if curve.closed else [(0, n - 1)]


def _spots(curve: Curve, low: int, high: int, way: tuple) -> np.ndarray:
    """Where on the curve the points of one spline are, with each side of it in ``parts``. The ends are where two splines
    differ most, so there are ``near`` more points there, closer and closer together."""
    parts, near = way
    t = np.unique(np.concatenate([np.linspace(curve.t[k], curve.t[k + 1], parts + 1) for k in range(low, high)]))
    for a, b in ((t[0], t[1]), (t[-1], t[-2])):
        t = np.concatenate([t, a + (b - a) * 3.0 ** -np.arange(1, near + 1)])
    return np.sort(t)


def dense(points, closed: bool) -> tuple:
    """The fewest points, as (parts, near), that leave nothing to choose."""
    curve = Curve(points, closed)
    close = CLOSE + WIDE * float(np.ptp(curve.p, axis=0).max())
    tight = min(TIGHT, .05 * float(curve.h.min()))
    between = np.linspace(0, 1, 9)[1:-1]

    def tells(way) -> bool:
        for low, high in _stretches(curve):
            t = _spots(curve, low, high, way)
            if np.hypot(*np.diff(curve.at(t), axis=0).T).min() < tight:
                return False
            made = Curve(curve.at(t), natural=True)
            mine, its = (np.concatenate([a + (b - a) * between for a, b in zip(s, s[1:])]) for s in (t, made.t))
            if np.abs(curve.at(mine) - made.at(its)).max() >= close:
                return False
        return True
    ways = sorted(WAYS, key=lambda w: w[0] * len(curve.h) + 2 * w[1])
    return next((way for way in ways if tells(way)), (WAYS[-1][0], 0))


def through(points, closed: bool, way: tuple | None = None) -> list:
    """Mirum's curve as stretches of points, each for a spline of its own."""
    curve = Curve(points, closed)
    way = way or dense(points, closed)
    return [[tuple(map(float, p)) for p in curve.at(_spots(curve, low, high, way))] for low, high in _stretches(curve)]
