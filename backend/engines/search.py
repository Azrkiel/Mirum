"""Engines that grow: from random layouts with random numbers to a few that stand every check.

1. Random ideas (how many shafts, spokes, rows, which angle, with or without turbochargers, which fuel, one engine or two), each with its numbers searched for a short while.
2. They climb a ladder (``evolution.ladder``). The best have children: one spoke more, a row less, another angle, a turbocharger added. A child starts from its parent's numbers. A third of all engines goes to ideas unlike any before. Weak ideas are parked, never dropped.
3. The leaders of different kinds are searched for longer.
4. They are searched on with the slow method: pressure waves in every pipe and a flame in every chamber (``prove.py``). Only what stands there counts.

No engine that exists is read here, neither as a start nor as a shape."""
from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from evolution.ladder import Ladder, Rules
from evolution.log import Log, Scored

from . import cycle, engine, prove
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


class Engines:
    """What ``evolution.ladder`` asks of a problem, for engines. A kind is an ``Idea``. All layouts of a job go through the cycle together, which takes a fifth of the time that one after the other takes."""
    name, checks, impossible, guess = 'engine', 1, np.inf, False  # nothing ends early: every number of an engine comes out of the same run
    rules = Rules(first=36, rung=4, eta=3.0, protect=1, sigma=(0.25, 0.14, 0.10, 0.08), window=5, pack=8)

    def __init__(self, brief: Brief, *, many: int = 64):
        self.brief, self.many, self.starts = brief, many, 3 * many

    def random(self, rng) -> Idea:
        return random_idea(rng, self.brief)

    def child(self, rng, idea: Idea) -> Idea:
        return child(rng, idea, self.brief)

    def key(self, idea: Idea) -> str:
        return idea.words()

    def family(self, idea: Idea) -> tuple:
        q = idea.layout
        return q.kind, q.spokes, q.shafts, idea.turbo, idea.engines

    def traits(self, idea: Idea) -> dict:
        q = idea.layout
        return {'kind': q.kind, 'spokes': q.spokes, 'rows': q.rows, 'shafts': q.shafts, 'gap': None if q.gap is None else round(q.gap / 25), 'turbo': idea.turbo, 'engines': idea.engines, 'fuel': idea.fuel}

    def carry(self, parent: Idea, numbers, idea: Idea):
        """A child starts from its parent's numbers, unless it is built in another way and has other numbers."""
        return numbers if engine.width(parent.layout, self.brief) == engine.width(idea.layout, self.brief) else None

    def random_points(self, idea: Idea, rng, library=None) -> np.ndarray:
        return rng.random((self.starts, engine.width(idea.layout, self.brief)))

    def score(self, tasks) -> list:
        table = cycle.Table(len(tasks))

        def one(task):
            idea, points, _ = task
            np.seterr(all='ignore')
            b = _for(self.brief, idea)
            found = engine.judge(engine.decode(points, idea.layout, b, idea.turbo), idea.layout, idea.turbo, b, fuel=idea.fuel, cycles=5)
            n = len(points)
            misses = [{name: float(m[k]) for name, m in found['misses'].items()} for k in range(n)]
            more = [found['use'][name] for name in ('efficiency', 'pull', 'hours') if name in found.get('use', {})]  # where the score counts a day of its duty too
            goals = [(-float(found['per_kg'][k]) / 1e3, -float(found['efficiency'][k]), *(-float(x[k]) for x in more)) if found['bad'][k] <= 1e-9 else None for k in range(n)]
            return Scored(engine.value(found, b), np.ones(n), misses, goals)
        with ThreadPoolExecutor(len(tasks)) as side:
            return list(side.map(lambda task: table.sit(lambda: one(task)), tasks))

    def tell(self, value: float) -> str:
        if value >= 0:
            return 'still over a limit'
        return f'{-value:.2f} kW per kg' if self.brief.mix is None else f'score {-value / 0.06:.0f}'

    def record(self, idea: Idea) -> dict:
        return {'layout': idea.layout.record(), 'turbo': idea.turbo, 'fuel': idea.fuel, 'engines': idea.engines}

    def read(self, data: dict) -> Idea:
        return Idea(**{**data, 'layout': Layout(**data['layout'])})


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


EFFORT = {'quick': dict(designs=20_000, first=18, heats=((5, 0.5), (2, 0.5)), finalists=2, turns=1, slow=3, few=12),
          'normal': dict(designs=160_000, first=36, heats=((10, 0.4), (5, 0.3), (4, 0.3)), finalists=4, turns=2, slow=6, few=16),
          'deep': dict(designs=700_000, first=72, heats=((16, 0.4), (10, 0.3), (6, 0.3)), finalists=6, turns=3, slow=10, few=20)}


def evolve(brief: Brief, *, effort: str = 'normal', seed: int = 0, workers: int | None = None, pool=None, say=lambda text: None, designs: int | None = None, keep: Path | None = None, ideas=(), rules: Rules | None = None, go_on: bool = False) -> dict:
    """The whole search, on ``pool`` or on as many processes as there are ``workers``. Same brief, effort and seed give the same engines.

    ``designs``: how many to score, in place of what ``effort`` says. ``keep``: a folder for every design and for the search itself; with ``go_on`` the search in that folder is taken up again for so many designs more. ``ideas``: some to put among the random ones."""
    how = EFFORT[effort]
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    problem, log, designs = Engines(brief), Log(keep), designs or how['designs']
    with ProcessPoolExecutor(workers) if pool is None else nullcontext(pool) as pool:
        ladder = Ladder.read(keep, problem, budget=designs, log=log) if go_on else Ladder(problem, budget=designs, seed=seed, rules=rules or replace(Engines.rules, first=how['first'], heats=how['heats']), log=log, kinds=ideas)
        few = ladder.climb(pool, say=say, saved=(lambda q: q.save(keep)) if keep else lambda q: None)[:how['finalists']]
        say(f'{len(few)} finalists go on with pressure waves and flames')
        finalists = sorted(pool.map(refine, [(Grown(q.kind, q.best, q.value, q.born), brief, how['turns'], how['slow'], how['few'], seed * 100003 + 50000 + k) for k, q in enumerate(few)]), key=lambda f: f['value'])
    # the record: everything that was tried, with its numbers as places between the least and the most of each (``engine.rows``), and the finalists step by step. Lower values are better
    ladder.history[-1] |= {'tried': [{'layout': q.kind.words(), 'value': round(q.value, 4), 'from': q.born, 'generations': q.rounds, 'path': [round(v, 4) for v in q.story], 'numbers': np.round(q.best, 5).tolist()} for q in ladder.bag if np.isfinite(q.value)],
                           'finalists': [{'layout': f['idea'].words(), **{k: f[k] for k in ('value', 'score', 'per_kg', 'power', 'bad', 'misses')}, 'numbers': np.round(f['numbers'], 6).tolist(), 'steps': [{k: s[k] for k in ('value', 'score', 'per_kg', 'power', 'bad', 'burned', 'length', 'misses')} for s in f['steps']]} for f in finalists]}
    for f in finalists:
        say(f'{f["idea"].words()}: ' + ('' if f['score'] is None else f'score {f["score"]:.0f}, ') + f'{f["per_kg"] / 1e3:.2f} kW per kg, {f["power"] / 1e3:.0f} kW' + (f', but {len(f["misses"])} limits missed' if f['bad'] > 0 else ''))
    return {'finalists': finalists, 'history': ladder.history, 'judged': log.count, 'ladder': ladder, 'front': ladder.front.rows()}
