"""The outside of a car as mathematics: what the skin is at every point, before any CAD.

A section across the car is one smooth line round four forms that melt into each other: the hull, the canopy over the people, and a fender over each front and rear wheel. Along the car every size
of a form follows one curve with continuous curvature (``smooth.law``). So the whole skin is one surface without a seam, whatever the numbers are. Nothing here comes from a car that exists.

Frame: metres, x from the nose to the tail, y to the left, z up from the road. ``grid`` and its like give millimetres, because ``smooth.panels`` and ``smooth.skin`` read this body like one of their own."""
from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

import numpy as np

from smooth.law import _curve

from . import fast

MELT = 9.0  # how sharply two forms meet: the higher, the tighter the hollow between them
RAYS = 121
INNER = 1.9  # a fender falls to the hood in a wide curve, not like a wall


@dataclass(frozen=True)
class Fender:
    axle: float  # m from the nose
    middle: float  # m from the middle of the car
    half: float  # half of its width
    top: float  # height over the axle
    ahead: float  # m that it runs out before the axle
    behind: float
    power: float = 2.6


@dataclass(frozen=True)
class Canopy:
    start: float
    peak: float
    end: float
    half: float  # half of its width at the peak
    top: float
    power: float = 2.3
    narrow: float = 0.55  # of its width that is left near the end


@dataclass(frozen=True)
class Lines:
    """Curves of the hull: rows of (x, value)."""
    half: tuple  # half width
    top: tuple
    bottom: tuple
    wide: tuple  # height of the widest line
    top_power: tuple
    bottom_power: tuple


def bump(u):
    """1 in the middle, 0 with no slope and no bend at -1 and 1."""
    return np.clip(1 - np.asarray(u) ** 2, 0, None) ** 3


def _there(rise, over=0.55):
    """How much of a form is there: it fades in over the first half of its height, so that nobody sees where it begins."""
    u = np.clip(rise / over, 0, 1)
    return u * u * u * (10 - 15 * u + 6 * u * u)


class Shell:
    """The skin. Round at the nose, cut off flat at the tail."""
    round_nose, round_tail = True, False

    def __init__(self, length: float, lines: Lines, canopy: Canopy, fenders: tuple):
        self.long, self.lines, self.canopy, self.fenders = length, lines, canopy, fenders

    # ---- along the car: s from 0 to 1, x grows as s squared near the nose, so that a width that grows as s is a round tip
    def x_of(self, s):
        return self.length * (1 - np.cos(np.pi * np.asarray(s, float) / 2))

    def s_of(self, x):
        return np.arccos(1 - np.clip(np.asarray(x, float) / self.length, 0, 1)) * 2 / np.pi

    @property
    def length(self) -> float:
        return self.long * 1e3

    @cached_property
    def curves(self) -> dict:
        out = {}
        for name in ('half', 'top', 'bottom', 'wide', 'top_power', 'bottom_power'):
            rows = sorted(getattr(self.lines, name))
            s = self.s_of(np.array([r[0] for r in rows]) * 1e3)
            v = np.array([r[1] for r in rows], float)
            if s[0] > 1e-9:
                s, v = np.append(0.0, s), np.append(v[0], v)
            if s[-1] < 1 - 1e-9:
                s, v = np.append(s, 1.0), np.append(v, v[-1])
            end = (1, 0.0) if 'power' in name else (2, 0.0)
            out[name] = fast.curve(s, v, end, end) or _curve(s, v, end, end)
        return out

    def hull(self, x):
        """Every size of the hull at ``x`` (m)."""
        s = self.s_of(np.asarray(x, float) * 1e3)
        found = {k: c(s) for k, c in self.curves.items()}
        found['half'] = np.maximum(found['half'], 0.0)
        found['bottom'] = np.minimum(found['bottom'], found['top'] - 0.04 * np.clip(np.asarray(x, float) / 0.05, 0, 1))  # a floor raised at a low nose doesn't come out of its top
        high = found['top'] - found['bottom']
        found['wide'] = np.clip(found['wide'], found['bottom'] + 0.08 * high, found['top'] - 0.08 * high)
        return found

    def _forms(self, x):
        """For every x: rows of (middle y, half width, middle z, up, down, power up, power down, how much of it is there)."""
        h, x = self.hull(x), np.asarray(x, float)
        rows = [(np.zeros_like(x), np.maximum(h['half'], 1e-6), h['wide'], np.maximum(h['top'] - h['wide'], 1e-6), np.maximum(h['wide'] - h['bottom'], 1e-6), h['top_power'], h['bottom_power'], np.ones_like(x))]
        c = self.canopy
        ahead = x < c.peak
        u = np.where(ahead, (x - c.peak) / (c.peak - c.start), (x - c.peak) / (c.end - c.peak))
        rise = np.where(ahead, np.clip(1 - np.abs(np.clip(u, -1, 1)) ** 2.0, 0, None) ** 1.5, np.clip(1 - np.abs(np.clip(u, -1, 1)) ** 1.8, 0, None) ** 1.7)
        half = np.minimum(0.93 * h['half'], c.half * np.where(ahead, 0.55 + 0.45 * np.sqrt(np.maximum(rise, 0)), c.narrow + (1 - c.narrow) * np.sqrt(np.maximum(rise, 0))))
        low = h['wide']
        up = np.maximum((c.top - low) * rise, 1e-3)
        rows.append((np.zeros_like(x), np.maximum(half, 1e-3), low, up, 0.8 * rows[0][4], np.full_like(x, c.power), rows[0][6], _there(rise)))
        for f in self.fenders:
            v = np.where(x < f.axle, (x - f.axle) / f.ahead, (x - f.axle) / f.behind)
            size = bump(np.clip(v, -1, 1))
            up = np.maximum((f.top - low) * size, 1e-3)
            outer, inner = np.minimum(f.middle + f.half, 0.985 * h['half']), f.middle - f.half  # the hull alone says how wide the car is
            half = (outer - inner) / 2
            rows.append(((outer + inner) / 2, np.maximum(half, 0.02), low, up, 0.8 * rows[0][4], np.full_like(x, f.power), rows[0][6], _there(size) * _there(half / f.half / 3, 0.10)))
        return rows

    def depth(self, x, y, z):
        """1 on the skin, less inside, more outside; the same for y and -y. Arrays of one shape."""
        x, y, z = np.broadcast_arrays(*(np.asarray(v, float) for v in (x, y, z)))
        return self._gauge(self._forms(x), np.abs(y), z)

    @staticmethod
    def _gauge(rows, y, z):
        whole = 0.0
        for middle, half, low, up, down, p_up, p_down, there in rows:
            a, b = np.abs(y - middle) / half, z - low
            over = b >= 0
            p = np.where(over, np.where(y < middle, np.minimum(p_up, INNER), p_up), p_down)
            b = np.where(over, b / up, -b / down)
            size = (np.minimum(a, 1e4) ** p + np.minimum(b, 1e4) ** p) ** (1 / p)
            whole = whole + there * np.maximum(size, 1e-3) ** -MELT
        return whole ** (-1 / MELT)

    def _outline(self, x, count=RAYS):
        """(y, z) round the left half of the section at every ``x``, from the middle below to the middle above.

        Every form has its widest line at the same height, and gets no deeper away from it. So above that line the skin is a height over y, and below it a depth, each found in one go; nothing can hide behind a fender."""
        x = np.atleast_1d(np.asarray(x, float))
        rows, n = self._forms(x), count // 2 + 1
        found = fast.outline(rows, self.canopy.top, n)
        if found is not None:
            y, (below, above) = found[0], found[1].transpose(1, 0, 2)
            return np.concatenate([y, y[:, -2::-1]], axis=1), np.concatenate([below, above[:, -2::-1]], axis=1)
        rows = [[np.asarray(v)[:, None] for v in r] for r in rows]
        low = rows[0][2]
        a, b = rows[0][1] * 0.9, rows[0][1] * 1.35 + 1e-6
        for _ in range(22):
            m = (a + b) / 2
            deep = self._gauge(rows, m, low) < 1
            a, b = np.where(deep, m, a), np.where(deep, b, m)
        half = a
        y = half * (1 - (1 - np.linspace(0, 1, n)[None]) ** 2.6)  # columns crowd where the side stands upright
        found = []
        for sign, far in ((-1, 1.4 * np.max(rows[0][4]) + 0.05), (1, 1.4 * max(float(np.max(rows[0][3])), self.canopy.top, 0.3))):
            a, b = np.zeros_like(y), np.full_like(y, far)
            for _ in range(18):
                m = (a + b) / 2
                deep = self._gauge(rows, y, low + sign * m) < 1
                a, b = np.where(deep, m, a), np.where(deep, b, m)
            found.append(low + sign * (a + b) / 2)
        below, above = found
        below[:, -1] = above[:, -1] = low[:, 0]
        return np.concatenate([y, y[:, -2::-1]], axis=1), np.concatenate([below, above[:, -2::-1]], axis=1)

    def section(self, s, count: int, rays=RAYS):
        """(y, z) in mm of the left half at each ``s``, ``count`` points evenly spaced from the middle below to the middle above."""
        s = np.atleast_1d(np.asarray(s, float))
        x = self.x_of(s) / 1e3
        y, z = self._outline(x, rays)
        steps = np.hypot(np.diff(y, axis=1), np.diff(z, axis=1))
        along = np.concatenate([np.zeros((len(s), 1)), np.cumsum(steps, axis=1)], axis=1)
        total = along[:, -1:]
        want = np.linspace(0, 1, count)
        found = fast.spaced(y, z, count)
        out = np.empty((2, len(s), count)) if found is None else np.array(found)
        none = (x < 1e-9) | (total[:, 0] < 1e-6)
        for k in np.flatnonzero(none) if found is not None else range(len(s)):
            if none[k]:
                out[0, k], out[1, k] = 0.0, self.hull(np.array([0.0]))['wide'][0]
            else:
                out[0, k], out[1, k] = np.interp(want, along[k] / total[k], y[k]), np.interp(want, along[k] / total[k], z[k])
        out[0, :, 0] = out[0, :, -1] = 0.0
        return out[0] * 1e3, out[1] * 1e3

    def grid(self, along: int, around: int, s=None, rays=RAYS) -> np.ndarray:
        s = np.linspace(0, 1, along) if s is None else np.asarray(s, float)
        y, z = self.section(s, around, rays)
        return np.stack([np.broadcast_to(self.x_of(s)[:, None], y.shape), y, z], axis=-1)

    def areas(self, x) -> np.ndarray:
        """mm2 of the section at each ``x`` in mm."""
        y, z = self.section(self.s_of(np.atleast_1d(x)), 81)
        return np.abs(np.sum((y[:, 1:] + y[:, :-1]) * np.diff(z, axis=1), axis=1))

    # ---- sizes, in metres
    @cached_property
    def sized(self) -> dict:
        g = self.grid(56, 45, rays=67) / 1e3
        a, b, c, d = g[:-1, :-1], g[1:, :-1], g[1:, 1:], g[:-1, 1:]
        cross = np.cross(c - a, d - b) / 2
        area = np.linalg.norm(cross, axis=-1)
        sections = np.abs(np.sum((g[:, 1:, 1] + g[:, :-1, 1]) * np.diff(g[..., 2], axis=1), axis=1))
        # frontal area: the outline of all sections laid over each other
        part = np.linspace(0, 1, 7)[:, None, None]
        y, z = (g[:, :-1, k] * (1 - part) + g[:, 1:, k] * part for k in (1, 2))
        zs = np.linspace(0, float(g[..., 2].max()), 121)
        wide = np.zeros_like(zs)
        np.maximum.at(wide, np.rint(np.clip(z, 0, None) / zs[1]).astype(int).clip(0, 120).ravel(), y.ravel())
        return {'length': self.long, 'width': 2 * float(g[..., 1].max()), 'height': float(g[..., 2].max()), 'skin': 2 * float(area.sum()), 'front': 2 * float(np.trapezoid(wide, zs)), 'volume': float(np.trapezoid(sections, g[:, 0, 0])),
                'tail': float(sections[-1]), 'up': 2 * float(np.where(cross[..., 2] > 0, np.abs(cross[..., 2]), 0).sum())}
