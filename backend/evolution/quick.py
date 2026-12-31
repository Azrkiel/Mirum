"""The same car score, sooner: ``on()`` puts the compiled loops of ``quick.rs`` in the place of the Python ones, ``off()`` takes them out again.

Prototype for the speed test. Nothing in Mirum's own search uses it. Build: ``rustc -O -C target-cpu=native --crate-type cdylib -o quick.so quick.rs`` and set MIRUM_QUICK to the file."""
from __future__ import annotations

import ctypes
import inspect
import os
import textwrap
from functools import cached_property

import numpy as np
from cars import road, shape, tyres
from smooth import law

_lib = None
P = ctypes.POINTER(ctypes.c_double)


def lib():
    global _lib
    if _lib is None:
        _lib = ctypes.CDLL(os.environ.get('MIRUM_QUICK', '/home/claude/work/quick.so'))
        f, i, n = ctypes.c_double, ctypes.c_int, ctypes.c_size_t
        _lib.outline.argtypes = [n, n, n, P, P, P, P, P]
        _lib.spaced.argtypes = [n, n, n, P, P, P, P]
        _lib.drive.argtypes = [n, f, f, P, P, P, P, P]
        _lib.sprint.argtypes = [i, f, f, f, f, P, P, P]
        _lib.curve.argtypes = [n, P, P, i, i, P, P, P]
        _lib.curve.restype = i
        _lib.shares.argtypes, _lib.pushes.argtypes, _lib.limits.argtypes = [n, *[P] * 6], [n, *[P] * 4], [n, P, P, i, P]
        for k in ('outline', 'spaced', 'drive', 'sprint', 'shares', 'pushes', 'limits'):
            getattr(_lib, k).restype = None
    return _lib


def _p(a):
    return a.ctypes.data_as(P)


class Pieces:
    """A cubic in pieces from knots, values and slopes."""

    def __init__(self, x, y, m):
        self.x, self.y, self.m = x, y, m
        h = np.diff(x)
        d = np.diff(y) / h
        self.c = (m[:-1] + m[1:] - 2 * d) / h
        self.b = (d - m[:-1]) / h - self.c
        self.c = self.c / h

    def __call__(self, s):
        s = np.asarray(s, float)
        i = np.clip(np.searchsorted(self.x, s, 'right') - 1, 0, len(self.x) - 2)
        u = s - self.x[i]
        return ((self.c[i] * u + self.b[i]) * u + self.m[i]) * u + self.y[i]


_room = [np.empty(512) for _ in range(3)]


def _curve(s, values, start, end):
    s, values = np.ascontiguousarray(s, float), np.ascontiguousarray(values, float)
    k = lib().curve(len(s), _p(s), _p(values), start[0], end[0], *map(_p, _room))
    return Pieces(*(r[:k].copy() for r in _room)) if k > 0 else _old['_curve'](s, values, start, end)


_shares = {}


def _outline(self, x, count=shape.RAYS):
    x = np.atleast_1d(np.asarray(x, float))
    rows = self._forms(x)
    n = count // 2 + 1
    if n not in _shares:
        _shares[n] = np.ascontiguousarray(1 - (1 - np.linspace(0, 1, n)) ** 2.6)
    forms = np.ascontiguousarray(np.array([[np.broadcast_to(v, x.shape) for v in r] for r in rows]).transpose(2, 0, 1), float)
    far = np.array([1.4 * np.max(rows[0][4]) + 0.05, 1.4 * max(float(np.max(rows[0][3])), self.canopy.top, 0.3)])
    y, z = np.empty((len(x), n)), np.empty((len(x), 2, n))
    lib().outline(len(x), len(rows), n, _p(forms), _p(_shares[n]), _p(far), _p(y), _p(z))
    return np.concatenate([y, y[:, -2::-1]], axis=1), np.concatenate([z[:, 0], z[:, 1, -2::-1]], axis=1)


def section(self, s, count, rays=shape.RAYS):
    s = np.atleast_1d(np.asarray(s, float))
    x = self.x_of(s) / 1e3
    y, z = (np.ascontiguousarray(q) for q in self._outline(x, rays))
    oy, oz = np.empty((len(s), count)), np.empty((len(s), count))
    lib().spaced(len(s), y.shape[1], count, _p(y), _p(z), _p(oy), _p(oz))
    none = (x < 1e-9) | (np.hypot(np.diff(y, axis=1), np.diff(z, axis=1)).sum(axis=1) < 1e-6)
    if none.any():
        oy[none], oz[none] = 0.0, self.hull(np.array([0.0]))['wide'][0]
    oy[:, 0] = oy[:, -1] = 0.0
    return oy * 1e3, oz * 1e3


def _drive(limit, k, ds, side, brake, back, able, ways):
    table = np.ascontiguousarray(np.stack([side, brake, back, able[0], able[1], *ways[0], *ways[1]]), float)
    limit, k, ds = (np.ascontiguousarray(q, float) for q in (limit, k, ds))

    def drive(cut):
        v = np.empty(len(limit))
        lib().drive(len(limit), cut, road.SLIPS, _p(limit), _p(k), _p(ds), _p(table), _p(v))
        return v
    return drive


def _lap():
    """``road._hybrid_lap`` word for word, but for its inner loop."""
    text = inspect.getsource(road._hybrid_lap)
    a, b = text.index('    def drive(cut'), text.index('    def account(')
    text = text[:a] + '    drive = _fast_drive(limit, k, ds, side, brake, back / heavy, [LAPS * h / car.mass for h in (hold_f, hold_r)], [[w[e] / heavy for e in ("front", "rear")] for w in (plain, strong)])\n\n' + text[b:]
    space = dict(vars(road), _fast_drive=_drive)
    exec(textwrap.dedent(text), space)
    return space['_hybrid_lap']


_speeds = np.concatenate([np.linspace(0.5, 40, 80), np.linspace(41, 180, 140)])


def _ahead(car, table):
    draw = between = None
    if car.hybrid:
        strong, plain = road.shares(car, table, False), road.shares(car, table, False, boost=False)
        gear, with_, without = strong['gear'], strong['front'] + strong['rear'], plain['front'] + plain['rear']
        draw, between = strong['draw'], strong['front'] / car.mass
    else:
        with_, gear = road.pushes(car, table, False)
        without = with_
        draw = between = np.zeros_like(table)
    back = road.resists(car, table, False)
    heavy = car.mass * road.inertia(car, gear)
    return np.ascontiguousarray(np.stack([(with_ - back) / heavy, (without - back) / heavy, np.asarray(gear, float), back / car.mass, draw, between]), float)


def there_and_back(car):
    if car.jet:
        return _old['there_and_back'](car)
    out = np.empty(4)
    lib().sprint(int(car.hybrid), car.shift, car.lag, car.battery, road.LOSES / max(car.battery_out, 1.0), _p(_speeds), _p(_ahead(car, _speeds)), _p(out))
    run = {'v': out[1], 'warmer': out[3] / max(car.battery_kg * road.WARMS, 1.0), 'left': out[2] / max(car.battery, 1.0), 'speed': {}}
    if out[0] > 0:
        t, _ = road.stop(car, 400 / 3.6)
        return {'time': out[0] + t, 'up': out[0], 'down': t, 'far': np.nan, 'run': run}
    return {'time': 60.0 + (400 - out[1] * 3.6) * 0.5, 'up': np.inf, 'down': np.inf, 'far': np.inf, 'run': run}


def _axles(car, fast):
    c, f, r = car.compound, car.tyre_front, car.tyre_rear
    return np.array([car.mass, car.front, car.height, car.wheelbase, car.down_front, car.down_rear, car.keeps if fast else 1.0, 0.0 if fast else car.fan, car.fan_front, f.width * f.outer, r.width * r.outer, c.grip, tyres.USUAL, tyres.FADES, tyres.TIRES,
                     car.held, {'rear': 0, 'front': 1, 'all': 2}[car.drive], car.split, car.drag - (car.slip if fast else 0.0), car.passes, car.track, car.roll_front, car.tuck, car.brake_area], float)


def shares(car, v, fast=False, *, boost=True):
    if car.jet:
        return _old['shares'](car, v, fast, boost=boost)
    v = np.maximum(np.atleast_1d(np.asarray(v, float)), 0.5)
    watts, gear = road.engine_power(car, v)
    full = car.power if car.curve is None else float(np.max(car.curve[1]))
    made = np.ascontiguousarray(car.made * np.clip(watts / full, 0, 1))
    more = np.array([car.battery_out if boost else 0.0, car.battery_in, car.motors, car.motors_torque / car.tyre_front.rolling, car.motors_end, car.mate, road.GOOD, road.GEARS], float)
    out = np.empty((6, len(v)))
    lib().shares(len(v), _p(_axles(car, fast)), _p(more), _p(v), _p(np.ascontiguousarray(watts, float)), _p(made), _p(out))
    return {'rear': out[0], 'front': out[1], 'gear': gear, 'draw': out[2], 'motor': out[3], 'mate': out[4], 'made': made, 'engine': out[5]}


def pushes(car, v, fast=False):
    if car.jet:
        return _old['pushes'](car, v, fast)
    v = np.maximum(np.atleast_1d(np.asarray(v, float)), 0.5)
    watts, gear = road.engine_power(car, v)
    out = np.empty(len(v))
    lib().pushes(len(v), _p(_axles(car, fast)), _p(v), _p(np.ascontiguousarray(watts, float)), _p(out))
    return out, gear


def corners(car, v, ax=0.0):
    if car.jet or np.any(ax):
        return _old['corners'](car, v, ax)
    v = np.ascontiguousarray(v, float)
    out = np.empty(len(v))
    lib().limits(len(v), _p(_axles(car, False)), _p(v), 1, _p(out))
    return out


def brakes(car, v, fast=False):
    if car.jet or fast:
        return _old['brakes'](car, v, fast)
    v = np.ascontiguousarray(v, float)
    out = np.empty(len(v))
    lib().limits(len(v), _p(_axles(car, False)), _p(v), 0, _p(out))
    return out


_old = {}
ROAD = ('shares', 'pushes', 'corners', 'brakes', 'there_and_back')


def on():
    if _old:
        return
    _old.update(_curve=law._curve, _outline=shape.Shell._outline, section=shape.Shell.section, _hybrid_lap=road._hybrid_lap, **{k: getattr(road, k) for k in ROAD})
    shape._curve = _curve
    shape.Shell._outline, shape.Shell.section = _outline, section
    for k in ROAD:
        setattr(road, k, globals()[k])
    road._hybrid_lap = _lap()


def off():
    if _old:
        shape._curve = _old['_curve']
        shape.Shell._outline, shape.Shell.section = _old['_outline'], _old['section']
        for k in (*ROAD, '_hybrid_lap'):
            setattr(road, k, _old[k])
        _old.clear()
