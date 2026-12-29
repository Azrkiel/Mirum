"""The mathematics of a smooth body: what it is at every point, before any CAD.

A body runs along X from 0 to ``length``. Stations say how wide it is, where its top and bottom are, how high its widest
line lies and how full its corners are. Between them every quantity follows one curve with continuous curvature that goes
through every station and does not swing past its neighbours. Numpy and scipy only: the search, the flow estimate and the
checks of a finished file all use this module, and ``skin`` turns it into CAD.

Frame: millimetres, X nose to tail, Y across (the body is its own mirror image in Y = 0), Z up.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from functools import cached_property

import numpy as np
from scipy.interpolate import BPoly, CubicSpline, PchipInterpolator

SWING = 0.01  # a curve may pass its two neighbouring stations by this part of their whole range before it is held back
MOST_SWING = 0.045  # what is left after holding back; more than this and the strict curve takes over
DENSE = 361  # points on a section before they are spaced evenly
QUANTITIES = ('width', 'top', 'bottom', 'wide', 'top_power', 'bottom_power')


@dataclass(frozen=True)
class Station:
    """One cross section. ``wide`` is the height of the widest line; a power of 2 is an ellipse, 4 nearly a rounded box."""
    x: float
    width: float
    top: float
    bottom: float
    wide: float
    top_power: float = 2.0
    bottom_power: float = 2.0


class LawError(ValueError):
    """Stations that make no body, in words for the person who gave them."""


def _curve(s: np.ndarray, values: np.ndarray, start, end):
    """A twice continuously differentiable curve through every value that stays between neighbours (up to ``SWING``)."""
    spread = float(np.ptp(values))
    if spread == 0:
        return CubicSpline(s, values, bc_type='natural')
    knots, held = s, values
    for _ in range(4):
        curve = CubicSpline(knots, held, bc_type=(start, end))
        calm = PchipInterpolator(knots, held)
        extra = []
        for a, b in zip(knots[:-1], knots[1:]):
            between = np.linspace(a, b, 21)
            ends = sorted((float(calm(a)), float(calm(b))))
            seen = curve(between)
            if seen.max() > ends[1] + SWING * spread or seen.min() < ends[0] - SWING * spread:
                extra.append((a + b) / 2)
        if not extra:
            break
        more = np.array(extra)
        merged = np.concatenate([knots, more])
        order = np.argsort(merged)
        held = np.concatenate([held, calm(more)])[order]
        knots = merged[order]
    return curve if _swing(curve, s, values) <= MOST_SWING * spread else _strict(s, values)


def _swing(curve, s, values) -> float:
    """How far a curve passes the two values on either side of it, at the worst place."""
    worst = 0.0
    for a, b, p, q in zip(s[:-1], s[1:], values[:-1], values[1:]):
        seen = curve(np.linspace(a, b, 41))
        worst = max(worst, float(seen.max()) - max(p, q), min(p, q) - float(seen.min()))
    return worst


def _strict(s, values):
    """For the few rows of values that a held-back spline still swings past: a curve that only rises or only falls between two of
    them, and is twice continuously differentiable because it does not bend at any."""
    slope = PchipInterpolator(s, values)(s, 1)
    return BPoly.from_derivatives(s, [[v, d, 0.0] for v, d in zip(values, slope)])


class Body:
    """A smooth body from its stations. ``round_nose``/``round_tail`` close it to a rounded point there; otherwise a flat face."""

    def __init__(self, stations, *, round_nose: bool = True, round_tail: bool = False):
        self.stations = tuple(sorted(stations, key=lambda st: st.x))
        self.round_nose, self.round_tail = round_nose, round_tail
        self._check()

    def _check(self):
        st = self.stations
        if len(st) < 2:
            raise LawError('A smooth body needs at least two sections')
        if st[0].x != 0:
            raise LawError('The first section has to be at 0')
        if not all(np.isfinite(getattr(q, f.name)) for q in st for f in fields(q)):
            raise LawError('Every size of a section has to be an ordinary number')
        if any(b.x - a.x < 1e-6 for a, b in zip(st, st[1:])):
            raise LawError('Two sections cannot be at the same place')
        for k, q in enumerate(st):
            if (k == 0 and self.round_nose) or (k == len(st) - 1 and self.round_tail):
                if q.width != 0 or not q.top == q.bottom == q.wide:
                    raise LawError(f'The section at {q.x:g} mm is a rounded end, so its width is 0 and its heights are equal')
                continue
            if not (q.width > 0 and q.bottom < q.wide < q.top):
                raise LawError(f'The section at {q.x:g} mm needs a width above 0 and its widest line between bottom and top')
            if not (1.5 <= q.top_power <= 8 and 1.5 <= q.bottom_power <= 8):
                raise LawError(f'The section at {q.x:g} mm needs corner powers from 1.5 to 8')

    @property
    def length(self) -> float:
        return self.stations[-1].x

    # Along the body everything is a curve of ``s`` in 0..1, not of x. Near a rounded end x grows as s squared, so a
    # width that grows as s is a true round tip and not a sharp one.
    def x_of(self, s):
        s, n = np.asarray(s, float), self.length
        if self.round_nose and self.round_tail:
            return n * (1 - np.cos(np.pi * s)) / 2
        if self.round_nose:
            return n * (1 - np.cos(np.pi * s / 2))
        if self.round_tail:
            return n * np.sin(np.pi * s / 2)
        return n * s

    def s_of(self, x):
        t = np.clip(np.asarray(x, float) / self.length, 0, 1)
        if self.round_nose and self.round_tail:
            return np.arccos(1 - 2 * t) / np.pi
        if self.round_nose:
            return np.arccos(1 - t) * 2 / np.pi
        if self.round_tail:
            return np.arcsin(t) * 2 / np.pi
        return t

    @cached_property
    def curves(self) -> dict:
        s = self.s_of([q.x for q in self.stations])
        s[0], s[-1] = 0.0, 1.0
        still, straight = (1, 0.0), (2, 0.0)
        out = {}
        for name in QUANTITIES:
            values = np.array([float(getattr(q, name)) for q in self.stations])
            if name.endswith('power'):  # a tip has no corners of its own: take the neighbour's
                if self.round_nose:
                    values[0] = values[1]
                if self.round_tail:
                    values[-1] = values[-2]
                out[name] = _curve(s, values, still, still)
            else:
                out[name] = _curve(s, values, straight, straight)
        return out

    def at(self, x) -> dict:
        """Every quantity at ``x`` (a number or an array)."""
        return self._at_s(self.s_of(x))

    def _at_s(self, s) -> dict:
        found = {name: curve(s) for name, curve in self.curves.items()}
        found['width'] = np.maximum(found['width'], 0.0)
        return found

    def section(self, s, count: int) -> tuple[np.ndarray, np.ndarray]:
        """(y, z) of the right half of the sections at ``s``, each ``count`` points evenly spaced from bottom centre to top centre."""
        s = np.atleast_1d(np.asarray(s, float))
        q = self._at_s(s)
        # Even steps of the angle of a circle are dense enough where a full corner turns, after a little crowding there.
        t = np.linspace(-np.pi / 2, np.pi / 2, DENSE)
        c, d = np.cos(t), np.sin(t)
        c[0] = c[-1] = 0.0
        lower = t < 0
        power = np.where(lower[None, :], q['bottom_power'][:, None], q['top_power'][:, None])
        # Polar form of a super-ellipse: no infinite speeds, unlike the usual cos^(2/n), sin^(2/n)
        reach = (np.abs(c)[None, :] ** power + np.abs(d)[None, :] ** power) ** (-1 / power)
        rise = np.where(lower[None, :], (q['wide'] - q['bottom'])[:, None], (q['top'] - q['wide'])[:, None])
        y = (q['width'] / 2)[:, None] * reach * c[None, :]
        z = reach * d[None, :] * rise
        steps = np.hypot(np.diff(y, axis=1), np.diff(z, axis=1))
        total = steps.sum(axis=1, keepdims=True)
        tip = total[:, 0] < 1e-12
        along = np.concatenate([np.zeros((len(s), 1)), np.cumsum(steps, axis=1)], axis=1) / np.where(total > 0, total, 1)
        want = np.linspace(0, 1, count)
        out_y, out_z = np.empty((len(s), count)), np.empty((len(s), count))
        for k in range(len(s)):
            if tip[k]:
                out_y[k], out_z[k] = 0.0, 0.0
            else:
                out_y[k], out_z[k] = np.interp(want, along[k], y[k]), np.interp(want, along[k], z[k])
        out_y[:, 0] = out_y[:, -1] = 0.0
        return out_y, out_z + q['wide'][:, None]

    def grid(self, along: int, around: int, s=None) -> np.ndarray:
        """Points of the right half, ``(along, around, 3)``."""
        s = np.linspace(0, 1, along) if s is None else np.asarray(s, float)
        y, z = self.section(s, around)
        x = np.broadcast_to(self.x_of(s)[:, None], y.shape)
        return np.stack([x, y, z], axis=-1)

    def areas(self, x) -> np.ndarray:
        """Cross-section area at each ``x``."""
        from scipy.special import gamma
        q = self.at(np.atleast_1d(x))

        def quarter(n):
            return gamma(1 + 1 / n) ** 2 / gamma(1 + 2 / n)
        return q['width'] * ((q['top'] - q['wide']) * quarter(q['top_power']) + (q['wide'] - q['bottom']) * quarter(q['bottom_power']))

    def volume(self, count: int = 2001) -> float:
        s = np.linspace(0, 1, count)
        x = self.x_of(s)
        from scipy.integrate import simpson
        return float(simpson(self.areas(x), x=x))

    def tightest_bend(self, count: int = 400) -> dict:
        """The smallest radius of the outline seen from the side and from above, and where: a sign of a lump or a crease."""
        s = np.linspace(0.02, 0.98, count)
        x, out = self.x_of(s), {}
        q = self._at_s(s)
        for name, v in (('top', q['top']), ('bottom', q['bottom']), ('side', q['width'] / 2)):
            dx, dv = np.gradient(x, s), np.gradient(v, s)
            ddx, ddv = np.gradient(dx, s), np.gradient(dv, s)
            bend = np.abs(dx * ddv - dv * ddx) / np.maximum((dx * dx + dv * dv) ** 1.5, 1e-12)
            k = int(np.argmax(bend[5:-5])) + 5
            out[name] = {'radius_mm': float(1 / max(bend[k], 1e-9)), 'x_mm': float(x[k])}
        return out
