"""A dragster's quick score, sooner: ``on()`` puts the compiled loops of ``air.rs`` in the place of the Python ones. Prototype for the speed test.

Build: ``rustc -O -C target-cpu=native --crate-type cdylib -o quickair.so air.rs`` and set MIRUM_QUICK_AIR to the file."""
from __future__ import annotations

import ctypes
import os

import numpy as np
from dragsters.race import run, score, search
from scipy.linalg import lu_factor
from smooth import panels

P, n_, f_ = ctypes.POINTER(ctypes.c_double), ctypes.c_size_t, ctypes.c_double
I = ctypes.POINTER(ctypes.c_int64)
_lib = None


def lib():
    global _lib
    if _lib is None:
        _lib = ctypes.CDLL(os.environ.get('MIRUM_QUICK_AIR', '/home/claude/work/quickair.so'))
        _lib.pull.argtypes, _lib.race.argtypes = [n_, n_, P, P, P, P], [P, P]
        _lib.march.argtypes = [n_, n_, f_, f_, P, P, P, P, I, P, P, P, I]
        for k in ('pull', 'race', 'march'):
            getattr(_lib, k).restype = None
    return _lib


def _p(a):
    return a.ctypes.data_as(P)


def _init(self, points, tail_points):
    whole = points if tail_points is None else np.concatenate([points, tail_points], axis=0)
    corners, middle, normal, area = panels._quads(whole)
    normal = -normal if (normal[:, 1] * middle[:, 1]).sum() < 0 else normal
    self.real = area > 1e-12
    self.keep = (points.shape[0] - 1) * (points.shape[1] - 1)
    self.all = middle, normal, area
    corners, middle, self.normal, self.area = corners[self.real], middle[self.real], normal[self.real], area[self.real]
    area, k = self.area, np.arange(len(middle))
    pull = np.empty((3, len(k), len(k)))
    lib().pull(len(k), len(k), _p(np.ascontiguousarray(middle)), _p(np.ascontiguousarray(corners)), _p(np.ascontiguousarray(area)), _p(pull))
    pull[:, k, k] -= panels._pull_self(middle, corners, area).T
    self.pull = pull
    matrix = sum(pull[j] * self.normal[:, j, None] for j in range(3))
    matrix[k, k] += 0.5
    self.solver = lu_factor(matrix)


def layer(along, speed, width, nu=panels.NU, trip=None):
    steps, strips = along.shape
    u = np.maximum(speed, 1e-3)
    ds = np.diff(along, axis=0)
    grad = np.gradient(u, axis=0) / np.maximum(np.gradient(along, axis=0), 1e-9)
    five = u**5 * width**2
    grown = np.concatenate([np.zeros((1, strips)), np.cumsum((five[1:] + five[:-1]) / 2 * ds, axis=0)])
    thin = np.sqrt(0.45 * nu * grown / (u**6 * np.maximum(width, 1e-9) ** 2) + 1e-14)
    lam = np.clip(thin**2 * grad / nu, -0.09, 0.1)
    h_lam = np.where(lam >= 0, 2.61 - 3.75 * lam + 5.24 * lam**2, 2.088 + 0.0731 / (lam + 0.14))
    l_lam = np.where(lam >= 0, 0.22 + 1.57 * lam - 1.8 * lam**2, 0.22 + 1.402 * lam + 0.018 * lam / (lam + 0.107))
    re_x, re_t = u * along / nu, u * thin / nu
    change = (re_t > 1.174 * (1 + 22400 / np.maximum(re_x, 1)) * np.maximum(re_x, 1) ** 0.46) | (thin**2 * grad / nu < -0.09)
    if trip is not None:
        change |= along >= trip
    change[0] = False
    turned = np.where(change.any(axis=0), change.argmax(axis=0), steps).astype(np.int64)
    c = np.ascontiguousarray
    theta, shape, rub, gone = c(thin).copy(), c(h_lam).copy(), c(np.maximum(2 * l_lam / np.maximum(re_t, 1), 0)), np.empty(strips, np.int64)
    lib().march(steps, strips, nu, panels.SEPARATES, _p(c(ds)), _p(c(u)), _p(c(width, float)), _p(c(thin)), turned.ctypes.data_as(I), _p(theta), _p(shape), _p(rub), gone.ctypes.data_as(I))
    return theta, shape, rub, turned, gone


def race(car, cartridge=run.Cartridge(), *, track_m=20.0, air=run.AIR, step=2e-4, longest_s=4.0):
    every = (*vars(car).values(), *vars(cartridge).values(), air)
    if any(np.ndim(v) for v in every):
        return _old['race'](car, cartridge, track_m=track_m, air=air, step=step, longest_s=longest_s)
    p, out = np.array([*every, track_m, step, longest_s], float), np.empty(5)
    lib().race(_p(p), _p(out))
    return dict(zip(('time_s', 'top_speed_m_s', 'top_acceleration_m_s2', 'least_front_n', 'least_rear_n'), out.tolist())) | {'history': []}


_old = {}


def on():
    if _old:
        return
    _old.update(init=panels.Outer.__init__, layer=panels.layer, race=run.race)
    panels.Outer.__init__, panels.layer = _init, layer
    for m in (run, score, search):
        if getattr(m, 'race', None) is _old['race']:
            m.race = race


def off():
    if _old:
        panels.Outer.__init__, panels.layer = _old['init'], _old['layer']
        for m in (run, score, search):
            if getattr(m, 'race', None) is race:
                m.race = _old['race']
        _old.clear()
