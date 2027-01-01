"""What 3D air taught about car bodies: drag, downforce and where it acts, learned from solutions of ``flow.py`` for many random cars and for the leaders of earlier searches.

A Gaussian process on numbers that describe the shape. It also says how sure it is, and the search is told the worse end of that: a shape unlike any that was solved gets no credit for it. ``tools/fit_air.py``
makes ``fitted.json``; the solutions themselves are in there, so that the fit can be done again."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np

FILE = Path(__file__).with_name('fitted.json')
WALLED = Path(__file__).with_name('fitted-walled.json')  # the same for cars with a fan that have skirts and a wall under the nose on the road: no air flows under them
TRAITS = ('front', 'skin', 'tail', 'length', 'ride', 'rake', 'diffuser', 'diffuser_long', 'lip', 'tip', 'hood', 'drop', 'deck', 'screen', 'waist', 'tail_wide', 'wheels', 'fenders', 'hump', 'nose_blunt', 'under')
GIVES = ('drag', 'down', 'turn')  # m2, m2, and the downforce's moment about the middle between the axles over the wheelbase, m2


def traits(car, fast=False) -> np.ndarray:
    """The shape of a car in one setting, in numbers."""
    v, a, (f, r) = car.v, car.at, car.tyres
    shell = car.shell(fast)
    size, c = shell.sized, shell.canopy
    front, rear, end = a['front'], a['rear'], a['end']
    x = np.array([0.25 * front, front, (a['hip'] + a['wall']) / 2, rear, end - 0.02, 0.5 * front])
    h = shell.hull(x)
    lift = 0.020 if fast else 0.0
    start = a['wall'] + (rear + 0.10 - a['wall']) * v['throat']
    angle = v['diffuser_fast'] if fast else v['diffuser']
    begins = float(h['top'][2])
    ride = v['ride'] + lift
    floor = 2 * float(h['half'][2]) * a['wheelbase']
    return np.array([size['front'], size['skin'], size['tail'], size['length'], ride, v['rake'], angle, end - start, v['lip'], float(h['bottom'][0] + h['top'][0]) / 2, float(h['top'][1]), np.arctan2(c.top - float(h['top'][4]), max(end - c.peak, 0.3)), np.arctan2(float(h['top'][3] - h['top'][4]), end - rear),
                     (c.top - begins) / max(c.peak - c.start, 0.2), float(h['half'][2]), float(h['half'][4]), 2 * (f.width + r.width) * (ride + 0.02), f.outer + r.outer + v['fender_front'] + v['fender_rear'], size['volume'] / size['length'] / size['front'], float(h['half'][0]) * float(h['top'][0] - h['bottom'][0]), floor * 0.05 / ride])


SHUT = ('ahead', 'beside', 'behind', 'bow', 'reach')  # and for cars that stand over a fan's chamber, m2 of floor that the wind still sees ahead of the chamber, beside it and behind it, how blunt the wall under the nose is, and how far back the chamber begins


def shut_traits(car) -> np.ndarray:
    """``traits`` and ``SHUT``."""
    from .flow import dam
    q, a, (f, r) = car.fan, car.at, car.tyres
    begins, ends = q['middle'] - q['long'] / 2, q['middle'] + q['long'] / 2
    nose, tail = np.linspace(0.06, begins - 0.02, 24), np.linspace(ends, a['end'] - 0.03, 12)
    wall, half = dam(car, nose), car.shell().hull(np.concatenate([nose, tail]))['half']
    ahead = 2 * float(np.maximum(half[:24] - wall, 0).mean()) * begins - 2 * f.width * f.outer
    beside = 2 * float(half[23] - q['wide'] / 2) * q['long']
    behind = 2 * float(half[24:].mean()) * (a['end'] - ends) - 2 * r.width * r.outer
    return np.append(traits(car), [ahead, beside, behind, float(wall[:8].mean()), begins / a['end']])


def _kernel(a, b, how):
    """A straight part and a bent part."""
    x, y = a / how['long'], b / how['long']
    d = np.maximum((x**2).sum(1)[:, None] + (y**2).sum(1)[None] - 2 * x @ y.T, 0)
    return how['bent'] ** 2 * np.exp(-d / 2) + how['flat'] ** 2 * (a * how['slope']) @ (b * how['slope']).T


def _unpack(p, n):
    p = np.exp(p)
    return {'bent': p[0], 'flat': p[1], 'noise': p[2], 'long': p[3:3 + n], 'slope': 1 / p[3:3 + n]}


def fit(x, y, *, starts=3, seed=0, prior=1.2) -> dict:
    """One process for one answer: lengths, sizes and noise that make the answers likeliest."""
    from scipy.linalg import cho_factor, cho_solve
    from scipy.optimize import minimize
    middle, spread = x.mean(0), x.std(0) + 1e-9
    u = (x - middle) / spread
    level, scale = float(y.mean()), float(y.std() + 1e-9)
    t = (y - level) / scale
    n = x.shape[1]

    def cost(p):
        how = _unpack(p, n)
        k = _kernel(u, u, how) + (how['noise'] ** 2 + 1e-6) * np.eye(len(u))
        try:
            c = cho_factor(k, lower=True)
        except np.linalg.LinAlgError:
            return 1e6
        w = cho_solve(c, t)
        long = p[3:] - np.log(4.0)  # most traits matter little until the answers say otherwise
        return float(0.5 * t @ w + np.log(np.diag(c[0])).sum() + 0.5 * ((long / prior) ** 2).sum() + 0.5 * ((p[2] - np.log(0.25)) / 0.7) ** 2 + 0.5 * (p[0] / 1.0) ** 2 + 0.5 * (p[1] / 1.0) ** 2)
    rng = np.random.default_rng(seed)
    best = min((minimize(cost, np.concatenate([[0.0, 0.0, np.log(0.25)], np.log(4.0) + 0.5 * rng.standard_normal(n)]), method='L-BFGS-B', options={'maxiter': 120}) for _ in range(starts)), key=lambda q: q.fun)
    how = _unpack(best.x, n)
    k = _kernel(u, u, how) + (how['noise'] ** 2 + 1e-6) * np.eye(len(u))
    back = np.linalg.inv(k)
    w = back @ t
    alone = w / np.diag(back)  # what is wrong with the guess for each case when it is left out
    return {'bent': float(how['bent']), 'flat': float(how['flat']), 'noise': float(how['noise']), 'long': how['long'].tolist(), 'middle': middle.tolist(), 'spread': spread.tolist(), 'level': level, 'scale': scale, 'weights': w.tolist(), 'missed': float(np.sqrt((alone**2).mean()) * scale), 'knew': float(1 - (alone**2).mean())}


class Learned:
    def __init__(self, data: dict):
        self.x = np.array(data['x'], float)
        self.gives = {}
        for name, m in data['models'].items():
            long = np.array(m['long'])
            how = {'bent': m['bent'], 'flat': m['flat'], 'long': long, 'slope': 1 / long}
            middle, spread = np.array(m['middle']), np.array(m['spread'])
            u = (self.x - middle) / spread
            back = np.linalg.inv(_kernel(u, u, how) + (m['noise'] ** 2 + 1e-6) * np.eye(len(u)))  # never from a rounded copy: far away its error hides all that is not known
            self.gives[name] = (m, how, middle, spread, u, np.array(m['weights']), back)

    def say(self, x) -> dict:
        """{answer: (the likely value, one spread of what is not known)}."""
        out = {}
        for name, (m, how, middle, spread, u, w, back) in self.gives.items():
            q = ((np.asarray(x, float) - middle) / spread)[None]
            k = _kernel(q, u, how)[0]
            own = float(_kernel(q, q, how)[0, 0])
            out[name] = (m['level'] + m['scale'] * float(k @ w), m['scale'] * float(np.sqrt(max(own - k @ back @ k, 0.0) + m['noise'] ** 2)))
        return out


    def more(self, rows) -> Learned:
        """The same, knowing some more solutions: rows of (traits, {answer: value}). What was learned about how fast answers change with the shape stays."""
        out = object.__new__(Learned)
        x = np.array([r[0] for r in rows], float)
        out.x, out.gives = np.concatenate([self.x, x]), {}
        for name, (m, how, middle, spread, u, w, _) in self.gives.items():
            noise = m['noise'] ** 2 + 1e-6
            old = (_kernel(u, u, how) + noise * np.eye(len(u))) @ w
            t = np.concatenate([old, (np.array([r[1][name] for r in rows]) - m['level']) / m['scale']])
            every = np.concatenate([u, (x - middle) / spread])
            back = np.linalg.inv(_kernel(every, every, how) + noise * np.eye(len(every)))
            out.gives[name] = (m, how, middle, spread, every, back @ t, back)
        return out


@lru_cache(maxsize=2)
def _first(walled: bool = False) -> Learned | None:
    file = WALLED if walled and WALLED.is_file() else FILE
    return Learned(json.loads(file.read_text(encoding='utf-8'))) if file.is_file() else None


@lru_cache(maxsize=4)
def known(extra: tuple = (), walled: bool = False) -> Learned | None:
    """``extra``: more solutions, each as (traits, drag, down, turn, walled)."""
    return _first(walled).more([(r[0], dict(zip(('drag', 'down', 'turn'), r[1:4]))) for r in extra]) if extra else _first(walled)
