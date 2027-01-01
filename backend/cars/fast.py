"""The loops that take most of a car's quick score, compiled: how ``road`` and ``shape`` hand their numbers to ``smooth.loops``.

Every function here gives what the Python beside its caller gives, or None when there is nothing compiled on this computer or the car needs more than the compiled loop knows (a rocket); then the caller goes on in Python."""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from smooth import loops

from . import tyres

WAYS = {'rear': 0, 'front': 1, 'all': 2}


class Pieces:
    """A cubic in pieces from knots, values and slopes."""

    def __init__(self, x, y, m):
        h = np.diff(x)
        d = np.diff(y) / h
        c = (m[:-1] + m[1:] - 2 * d) / h
        self.x, self.y, self.m, self.b, self.c = x, y, m, (d - m[:-1]) / h - c, c / h

    def __call__(self, s):
        s = np.asarray(s, float)
        i = np.clip(np.searchsorted(self.x, s, 'right') - 1, 0, len(self.x) - 2)
        u = s - self.x[i]
        return ((self.c[i] * u + self.b[i]) * u + self.m[i]) * u + self.y[i]


def curve(s, values, start, end):
    """``smooth.law._curve``, for the same ends."""
    run = loops.here()
    if run is None:
        return None
    count, *rows = run('curve', len(s), np.asarray(s, float), np.asarray(values, float), start[0], end[0], (512,), (512,), (512,))
    return Pieces(*(r[:count].copy() for r in rows)) if count > 0 else None


@lru_cache(maxsize=8)
def _crowded(n: int) -> np.ndarray:
    return 1 - (1 - np.linspace(0, 1, n)) ** 2.6


def outline(rows, top: float, n: int):
    """(y, z below and above) of ``Shell._outline`` for the forms in ``rows``."""
    run = loops.here()
    if run is None:
        return None
    count = len(rows[0][0])
    forms = np.array([[np.broadcast_to(v, (count,)) for v in r] for r in rows], float).transpose(2, 0, 1)
    far = np.array([1.4 * np.max(rows[0][4]) + 0.05, 1.4 * max(float(np.max(rows[0][3])), top, 0.3)])
    return run('outline', count, len(rows), n, forms, _crowded(n), far, (count, n), (count, 2, n))


def spaced(y, z, count: int):
    """(y, z) at ``count`` evenly spaced points along every outline."""
    run = loops.here()
    return None if run is None else run('spaced', len(y), y.shape[1], count, y, z, (len(y), count), (len(y), count))


def _axles(car, fast) -> np.ndarray:
    c, f, r = car.compound, car.tyre_front, car.tyre_rear
    return np.array([car.mass, car.front, car.height, car.wheelbase, car.down_front, car.down_rear, car.keeps if fast else 1.0, 0.0 if fast else car.fan, car.fan_front, f.width * f.outer, r.width * r.outer, c.grip, tyres.USUAL, tyres.FADES, tyres.TIRES,
                     car.held, WAYS[car.drive], car.split, car.drag - (car.slip if fast else 0.0), car.passes, car.track, car.roll_front, car.tuck, car.brake_area], float)


def pushes(car, v, fast, watts):
    run = loops.here()
    return None if run is None or car.jet else run('pushes', v.size, _axles(car, fast), v, watts, v.shape)


def shares(car, v, fast, watts, made, out, good, gears):
    """Rows: rear, front, draw, motor, mate, engine."""
    run = loops.here()
    if run is None or car.jet:
        return None
    more = np.array([out, car.battery_in, car.motors, car.motors_torque / car.tyre_front.rolling, car.motors_end, car.mate, good, gears], float)
    return run('shares', v.size, _axles(car, fast), more, v, watts, made, (6, *v.shape))


def limits(car, v, bends: bool):
    """m/s2 sideways or braking at every speed, without push."""
    run = loops.here()
    return None if run is None or car.jet else run('limits', v.size, _axles(car, False), v, int(bends), v.shape)


def drive(limit, k, ds, slips, rows):
    """The speed round a lap as a function of the speed up to which the battery helps. ``rows``: side, brake, back, able front and rear, plain front and rear, strong front and rear."""
    run = loops.here()
    if run is None:
        return None
    table = np.array(rows, float)
    return lambda cut: run('drive', len(limit), float(cut), float(slips), limit, k, ds, table, (len(limit),))


def sprint(car, speeds, rows, loses):
    """(s to 400 km/h or -1, last speed, J left, J of heat) from standing. ``rows``: with, without, gear, back, draw, between."""
    run = loops.here()
    return None if run is None or car.jet else run('sprint', int(car.hybrid), float(car.shift), float(car.lag), float(car.battery), loses / max(car.battery_out, 1.0), speeds, np.array(rows, float), (4,))
