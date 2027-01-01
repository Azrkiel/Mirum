"""Engines that grow: from random layouts with random numbers to a few that stand every check.

1. Random ideas (how many shafts, spokes, rows, which angle, with or without turbochargers, which fuel, one engine or two), each with its numbers searched for a short while.
2. The best ideas have children: one spoke more, a row less, another angle, a turbocharger added. A child starts from its parent's numbers. Now and then a new random idea comes in. Weak ones go.
3. The best few of different kinds are searched for longer.
4. They are searched on with the slow method: pressure waves in every pipe and a flame in every chamber (``prove.py``). Only what stands there counts.

No engine that exists is read here, neither as a start nor as a shape."""
from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, replace

import numpy as np

from . import engine, prove
from .engine import Brief
from .evolve import Evolution
from .gas import FUELS
from .layout import Layout, name

MOST = 24  # cylinders


@dataclass(frozen=True)
class Idea:
    layout: Layout
    turbo: bool
    fuel: int
    engines: int = 1

    def words(self) -> str:
        return ('two times ' if self.engines == 2 else '') + name(self.layout) + (', turbocharged' if self.turbo else ', naturally aspirated') + (', E85' if self.fuel else '')


@dataclass(eq=False)
class Grown:
    idea: Idea
    numbers: np.ndarray  # in the unit cube
    value: float
    born: str = 'random'
    path: tuple = ()  # the best value after each generation of its numbers


def allowed(idea: Idea, brief: Brief) -> bool:
    q = idea.layout
    if q.cylinders * idea.engines > MOST or q.rows > 8 or q.spokes > 7 or q.shafts > 2:
        return False
    if q.kind == 'ring':
        return q.rows == 1 and q.shafts == 1 and q.gap is None and 3 <= q.spokes <= 9
    if q.kind == 'opposed':
        return q.spokes == 1 and idea.turbo  # without a compressor nothing pushes the old gas out
    if q.shafts > 1 and q.spokes > 2:
        return False
    if q.gap is not None and (q.gap < 10 or q.gap * (q.spokes - 1) > 360 - q.gap):
        return False
    return not (brief.air == 'natural' and idea.turbo) and not (brief.air == 'turbo' and not idea.turbo)


def random_idea(rng, brief: Brief) -> Idea:
    while True:
        kind = rng.choice(['crank', 'crank', 'crank', 'crank', 'crank', 'crank', 'opposed', 'ring'])
        if kind == 'crank':
            spokes = int(rng.integers(1, 6))
            q = Layout(spokes, int(rng.integers(1, 9)), int(rng.choice([1, 1, 1, 2])), None if spokes == 1 or rng.random() < 0.25 else float(rng.integers(3, 37) * 5))
        elif kind == 'opposed':
            q = Layout(1, int(rng.integers(2, 9)), 2, kind='opposed')
        else:
            q = Layout(int(rng.integers(3, 10)), 1, 1, kind='ring')
        idea = Idea(q, _air(rng, brief), _fuel(rng, brief), _engines(rng, brief))
        if allowed(idea, brief):
            return idea


def _air(rng, brief):
    return bool(rng.random() < 0.6) if brief.air == 'any' else brief.air == 'turbo'


def _fuel(rng, brief):
    return int(rng.integers(0, len(FUELS))) if brief.fuel == 'any' else FUELS.index(brief.fuel)


def _engines(rng, brief):
    return int(rng.integers(1, 3)) if brief.engines == 0 else brief.engines


def child(rng, idea: Idea, brief: Brief) -> Idea:
    """One thing about the layout changed, sometimes two."""
    for _ in range(200):
        q, turbo, fuel, engines = idea.layout, idea.turbo, idea.fuel, idea.engines
        for _ in range(1 if rng.random() < 0.7 else 2):
            what = rng.choice(['rows', 'rows', 'spokes', 'gap', 'gap', 'shafts', 'air', 'fuel', 'engines'])
            step = int(rng.choice([-1, 1]))
            if what == 'rows' and q.kind != 'ring':
                q = replace(q, rows=max(q.rows + step, 1))
            elif what == 'spokes' and q.kind != 'opposed':
                n = max(q.spokes + step, 1)
                q = replace(q, spokes=n, gap=None if n == 1 or q.kind == 'ring' else (q.gap if q.gap is not None else float(rng.integers(3, 37) * 5)))
            elif what == 'gap' and q.kind == 'crank' and q.spokes > 1:
                q = replace(q, gap=None if rng.random() < 0.15 else float(np.clip((q.gap if q.gap is not None else 360 / q.spokes) + 5 * rng.integers(-6, 7), 10, 180)))
            elif what == 'shafts' and q.kind == 'crank':
                q = replace(q, shafts=3 - q.shafts)
            elif what == 'air' and brief.air == 'any':
                turbo = not turbo
            elif what == 'fuel' and brief.fuel == 'any':
                fuel = 1 - fuel
            elif what == 'engines' and brief.engines == 0:
                engines = 3 - engines
        new = Idea(q, turbo, fuel, engines)
        if new != idea and allowed(new, brief):
            return new
    return idea


def _for(brief: Brief, idea: Idea) -> Brief:
    return replace(brief, engines=idea.engines, fuel=FUELS[idea.fuel])


def grow(task: tuple) -> Grown:
    """The numbers of one idea, searched for some generations."""
    idea, start, sigma, rounds, many, seed, brief, born = task
    np.seterr(all='ignore')
    b, n, rng = _for(brief, idea), engine.width(idea.layout, brief), np.random.default_rng(seed)

    def score(u, cycles=5):
        return engine.value(engine.judge(engine.decode(u, idea.layout, b, idea.turbo), idea.layout, idea.turbo, b, fuel=idea.fuel, cycles=cycles), b)
    if start is None or len(start) != n:
        u = rng.random((3 * many, n))
        start = u[np.argmin(score(u, 4))]
    walk = Evolution(start, sigma=sigma, many=many, seed=seed)
    path = []
    for _ in range(rounds):
        found = score(walk.ask())
        walk.tell(found)
        path.append(round(float(np.nanmin(found)), 4))
        if walk.spread < 2e-3:
            break
    final = float(score(np.stack([walk.best, start]), 8)[0])
    return Grown(idea, walk.best, final, born, tuple(path))


def refine(task: tuple) -> dict:
    """On with the slow method: every engine of every generation with pressure waves, the flame looked at again after every few."""
    grown, brief, turns, rounds, many, seed = task
    np.seterr(all='ignore')
    idea, b = grown.idea, _for(brief, grown.idea)
    q = idea.layout
    numbers, sigma = grown.numbers, 0.05
    steps, best = [], None
    for turn in range(turns + 1):
        v = engine.decode(numbers, q, b, idea.turbo)
        found, flames = prove.strict(v, q, idea.turbo, b, idea.fuel, given=best and best['burn'])
        value = float(engine.value(found, b)[0])
        now = {'numbers': numbers, 'value': value, 'burn': float(np.ravel(found['chamber']['burn'])[0]), 'score': float(found['score'][0]) if 'score' in found else None, 'per_kg': float(found['per_kg'][0]), 'power': float(found['power'][0] * b.engines), 'bad': float(found['bad'][0]),
               'burned': flames[0]['burned'], 'length': flames[0]['length'], 'misses': {k: float(np.ravel(m)[0]) for k, m in found['misses'].items() if np.ravel(m)[0] > 0.0}}
        steps.append(now)
        if best is None or value < best['value']:
            best = now
        if turn == turns:
            break
        walk = Evolution(best['numbers'], sigma=sigma, many=many, seed=seed + turn)
        for _ in range(rounds):
            w = engine.decode(walk.ask(), q, b, idea.turbo)
            w['given'] = {'burn': np.full(many, best['burn'])}
            walk.tell(engine.value(engine.judge(w, q, idea.turbo, b, fuel=idea.fuel, pipes='waves', cycles=4), b))
        numbers, sigma = walk.best, sigma * 0.7
    return {'idea': idea, 'quick': grown.value, 'steps': steps, **best}


EFFORT = {'quick': dict(ideas=18, rounds=2, children=12, keep=6, first=4, later=5, last=10, many=48, finalists=2, turns=1, slow=3, few=12),
          'normal': dict(ideas=72, rounds=6, children=24, keep=9, first=6, later=8, last=40, many=64, finalists=4, turns=2, slow=6, few=16),
          'deep': dict(ideas=160, rounds=10, children=40, keep=12, first=8, later=12, last=90, many=80, finalists=6, turns=3, slow=10, few=20)}


def evolve(brief: Brief, *, effort: str = 'normal', seed: int = 0, workers: int | None = None, pool=None, say=lambda text: None) -> dict:
    """The whole search, on ``pool`` or on as many processes as there are ``workers``. Same brief, effort and seed give the same engines."""
    how, rng = EFFORT[effort], np.random.default_rng(seed)
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    history, count = [], [0]

    def seeds():
        count[0] += 1
        return seed * 100003 + count[0]
    with ProcessPoolExecutor(workers) if pool is None else nullcontext(pool) as pool:
        ideas = []
        while len(ideas) < how['ideas']:
            idea = random_idea(rng, brief)
            if idea not in ideas:
                ideas.append(idea)
        say(f'{len(ideas)} random engines')
        herd = list(pool.map(grow, [(i, None, 0.25, how['first'], how['many'], seeds(), brief, 'random') for i in ideas]))
        tried, herd = herd, _best(herd, how['keep'])
        history.append(_note(0, herd, tried))
        for r in range(how['rounds']):
            tasks = [(g.idea, g.numbers, 0.10, how['later'], how['many'], seeds(), brief, g.born) for g in herd]
            for k in range(how['children']):
                parent = herd[min(int(rng.exponential(len(herd) / 3)), len(herd) - 1)]
                if k % 6 == 5:
                    tasks.append((random_idea(rng, brief), None, 0.25, how['first'] + how['later'], how['many'], seeds(), brief, 'random'))
                else:
                    tasks.append((child(rng, parent.idea, brief), parent.numbers, 0.14, how['later'], how['many'], seeds(), brief, parent.idea.words()))
            tried = list(pool.map(grow, tasks))
            herd = _best(herd + tried, how['keep'])
            history.append(_note(r + 1, herd, tried))
            say(f'Generation {r + 1}: {herd[0].idea.words()}, {_tell(herd[0], brief)}')
        few = _different(herd, how['finalists'])
        few = sorted(pool.map(grow, [(g.idea, g.numbers, 0.08, how['last'], how['many'], seeds(), brief, g.born) for g in few]), key=lambda g: g.value)
        history.append(_note(how['rounds'] + 1, few, few))
        say(f'{len(few)} finalists go on with pressure waves and flames')
        finalists = sorted(pool.map(refine, [(g, brief, how['turns'], how['slow'], how['few'], seeds()) for g in few]), key=lambda f: f['value'])
    history[-1].update({'finalists': [{'layout': f['idea'].words(), **{k: f[k] for k in ('value', 'score', 'per_kg', 'power', 'bad', 'misses')}, 'numbers': np.round(f['numbers'], 6).tolist(),
                                       'steps': [{k: s[k] for k in ('value', 'score', 'per_kg', 'power', 'bad', 'burned', 'length', 'misses')} for s in f['steps']]} for f in finalists]})
    for f in finalists:
        say(f'{f["idea"].words()}: ' + ('' if f['score'] is None else f'score {f["score"]:.0f}, ') + f'{f["per_kg"] / 1e3:.2f} kW per kg, {f["power"] / 1e3:.0f} kW' + (f', but {len(f["misses"])} limits missed' if f['bad'] > 0 else ''))
    return {'finalists': finalists, 'history': history, 'judged': count[0]}


def _best(herd, keep):
    """The best, each idea once and no layout more than twice, so that the herd stays mixed."""
    out, seen = [], {}
    for g in sorted(herd, key=lambda g: g.value):
        q = g.idea.layout
        family = (q.kind, q.spokes, q.shafts, g.idea.turbo, g.idea.engines)
        if any(g.idea == o.idea for o in out) or seen.get(family, 0) >= 2:
            continue
        seen[family] = seen.get(family, 0) + 1
        out.append(g)
    return out[:keep]


def _different(herd, count):
    out = []
    for g in herd:
        q = g.idea.layout
        if all((q.kind, q.spokes, q.shafts, g.idea.engines) != (o.idea.layout.kind, o.idea.layout.spokes, o.idea.layout.shafts, o.idea.engines) for o in out):
            out.append(g)
    return (out + [g for g in herd if g not in out])[:count]


def _tell(g: Grown, brief: Brief) -> str:
    if g.value >= 0:
        return 'still over a limit'
    return f'{-g.value:.2f} kW per kg' if brief.mix is None else f'score {-g.value / 0.06:.0f}'


def _note(r, herd, tried):
    """One round for the record: who stays, and everything that was tried, with its numbers as places between the least and the most of each (``engine.rows``). Lower values are better."""
    return {'generation': r, 'herd': [{'layout': g.idea.words(), 'value': round(g.value, 4), 'from': g.born} for g in herd],
            'tried': [{'layout': g.idea.words(), 'value': round(g.value, 4), 'from': g.born, 'kept': any(g is o for o in herd), 'path': list(g.path), 'numbers': np.round(g.numbers, 5).tolist()} for g in tried]}
