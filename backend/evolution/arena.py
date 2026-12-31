"""Where search methods are compared: the same tasks, the same scorers, the same clock.

The clock does not run on the wall. It adds up what every piece of scoring costs in the code as it was before this work (``COSTS``, milliseconds measured alone on one core of the machine that ``MACHINE`` names), so that a
run gives the same numbers tomorrow and on another computer. A method that skips a piece does not pay for it. Every design that is scored is kept: numbers, value, how far it got, and the limits that it missed most."""
from __future__ import annotations

import os
import pickle
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

MACHINE = 'Intel Xeon 2.6 GHz, 4 cores, 15 GB; Python 3.13.18, numpy 2.2.6, scipy 1.15.3'
CODE = '507a24eb (car/hybrid)'
COSTS = {'skin': 17.0, 'room': 8.5, 'weight': 1.7, 'air': 7.5, 'top speed': 5.7, 'lap': 35.0, 'top speed, petrol': 3.0, 'lap, petrol': 23.0,  # one car
         'engines': ((1, 1.32), (16, 1.70), (64, 2.17), (256, 3.27), (1024, 6.81), (4096, 22.0)),  # s for so many engines at once, 5 cycles
         'dragster, not legal': 12.4, 'dragster': 125.7}


class Over(Exception):
    """The time is up."""


@dataclass
class Clock:
    limit: float = float('inf')  # core seconds of the old code
    spent: float = 0.0
    told: list = field(default_factory=list)  # (spent, best value)
    best: float = float('inf')
    count: int = 0
    full: int = 0

    def pay(self, seconds: float):
        self.spent += seconds

    def see(self, value: float):
        if value < self.best:
            self.best = float(value)
            self.told.append((round(self.spent, 2), self.best))

    def check(self):
        if self.spent >= self.limit:
            raise Over


class Log:
    """Every design, packed: 65,535 steps between 0 and 1 for each number, the value, the step at which it stopped, and its three worst misses."""

    def __init__(self):
        self.kinds, self.names, self.rows, self.numbers = {}, {}, [], []
        self.front = Front()

    def add(self, kind: str, u, value, stage=0, miss=None, tag=0):
        k = self.kinds.setdefault(kind, len(self.kinds))
        worst = sorted(((m if np.isfinite(m) else 9.0, n) for n, m in (miss or {}).items() if not m <= 1e-6), reverse=True)[:3]
        ids = [self.names.setdefault(n, len(self.names) + 1) for _, n in worst] + [0] * (3 - len(worst))
        self.rows.append((k, value, stage, tag, *ids, *([float(m) for m, _ in worst] + [0.0] * (3 - len(worst)))))
        self.numbers.append(np.round(np.clip(np.asarray(u, float), 0, 1) * 65535).astype(np.uint16))

    def save(self, file: Path):
        wide = max((len(q) for q in self.numbers), default=0)
        n = np.zeros((len(self.numbers), wide), np.uint16)
        for i, q in enumerate(self.numbers):
            n[i, :len(q)] = q
        r = np.array(self.rows, float).reshape(-1, 10)
        np.savez_compressed(file, numbers=n, kind=r[:, 0].astype(np.uint16), value=r[:, 1].astype(np.float32), stage=r[:, 2].astype(np.uint8), tag=r[:, 3].astype(np.uint16), missed=r[:, 4:7].astype(np.uint8),
                            by=r[:, 7:10].astype(np.float32), kinds=np.array(list(self.kinds)), limits=np.array(['', *self.names]))


class Front:
    """The designs that keep every limit and that no other one of their kind beats in everything, for every kind. All goals are written so that less is better."""

    def __init__(self):
        self.kinds = {}

    def add(self, kind, family, u, goals):
        row = self.kinds.setdefault(kind, (family, []))[1]
        g = np.asarray(goals, float)
        if any(np.all(h <= g) for h, _ in row):
            return
        row[:] = [(h, w) for h, w in row if not np.all(g <= h)] + [(g, np.array(u, float))]

    def rows(self):
        return [(k, f, g, u) for k, (f, row) in self.kinds.items() for g, u in row]

    def whole(self):
        """What is left when all kinds are held against each other."""
        rows = self.rows()
        return [r for r in rows if not any(np.all(o[2] <= r[2]) and np.any(o[2] < r[2]) for o in rows)]


# ---------------------------------------------------------------------- cars

class Cars:
    """Mirum's hypercars with their quick score. A kind is a ``Plan``."""
    name, many, feasible = 'car', 16, 400.0
    first, later, last, sigma = 40, 30, 110, (0.25, 0.09, 0.16, 0.06)
    plans, rounds, children, keep, finalists = 28, 4, 12, 7, 4

    def __init__(self, engines: list, brief=None, *, lazy=False, extra=None, fits=False):
        from cars import search
        from cars.car import NAMES
        self.S, self.engines, self.brief, self.lazy = search, engines, brief or search.Brief('hybrid', 'any'), lazy
        self.fits = fits
        self.names, self.skins, self.extra = NAMES, {}, extra
        self.inside = lambda plan: np.array([NAMES.index(n) for n in search.inside(plan)])
        self._share_skins()

    def _share_skins(self):
        from cars import shape
        if hasattr(shape.Shell, 'measured'):
            return
        plain = shape.Shell.sized.func
        shape.Shell.measured, shape.Shell.known = 0, {}

        def sized(shell):
            key = (shell.long, shell.lines, shell.canopy, shell.fenders)
            known = shape.Shell.known
            if key not in known:
                shape.Shell.measured += 1
                if len(known) > 64:
                    known.clear()
                known[key] = plain(shell)
            return known[key]
        shape.Shell.sized = property(sized)

    def size(self, kind):
        return len(self.names)

    def random(self, rng):
        return self.S.random_plan(rng, self.brief, self.engines)

    def child(self, rng, kind):
        return self.S.child(rng, kind, self.brief, self.engines)

    def key(self, kind):
        return kind.words()

    def family(self, kind):
        return kind.place, kind.fan, kind.motors if kind.hybrid else ''

    def carry(self, kind, numbers, to):
        return numbers

    def score(self, clock, log, tasks, final=False):
        """Values for ``tasks``, rows of (kind, points, how many exact values are needed or None, tag)."""
        from cars.shape import Shell

        from .staged import STAGES, Staged, best
        out = []
        for kind, points, need, tag, *aim in tasks:
            aim = aim[0] if aim and aim[0] is not None else 0.5
            cars = [Staged(kind, u, self.extra, aim=aim, fits=self.fits) for u in points]
            seen = Shell.measured
            if need:  # the search goes the same way whether the worse half is worked out or not; without ``lazy`` it is paid for all the same
                values = best(cars, need)
            else:
                values = np.array([q.finish() for q in cars])
            dear = '' if kind.hybrid else ', petrol'
            skins = Shell.measured - seen
            for q in cars:
                done = q.stage
                if q.value is None and not self.lazy:
                    done = 2 if q.floor >= 1e5 else len(STAGES)
                    skins += (q.stage < 2) + (done > 2 and q.stage < 3)
                q.paid = done
            ms = COSTS['skin'] * skins
            for q in cars:
                for name in STAGES[:q.paid]:
                    ms += COSTS.get(name + dear, COSTS[name])
            clock.pay(ms / 1e3)
            for u, q, value in zip(points, cars, values):
                clock.count += 1
                clock.full += q.stage == len(STAGES)
                log.add(self.key(kind), u, value, q.stage, q.miss, tag)
                if q.value is not None:
                    clock.see(q.plain if q.plain is not None else q.value)
                    if q.plain is not None and q.goals:
                        log.front.add(self.key(kind), self.family(kind), u, q.goals)
            out.append(values)
        return out


# ---------------------------------------------------------------------- engines

class _Meet:
    """Lets engines of different layouts share one run of the cycle: every layout's ``judge`` waits in a thread of its own until all have come, then one of them runs the cycle for all."""

    def __init__(self, plain, count):
        self.plain, self.left, self.waiting, self.turn = plain, count, [], threading.Condition()
        self.sizes = []

    def run(self, tables, e, rpm, **options):
        from engines import cycle
        n = len(tables['V'])
        e = {k: np.broadcast_to(np.asarray(v, float), n) for k, v in {**cycle.DEFAULTS, **e}.items()}
        seat = {'tables': tables, 'e': e, 'rpm': np.broadcast_to(np.asarray(rpm, float), n), 'options': options}
        with self.turn:
            self.waiting.append(seat)
            self._go()
            while 'found' not in seat:
                self.turn.wait()
        if isinstance(seat['found'], Exception):
            raise seat['found']
        return seat['found']

    def leave(self):
        with self.turn:
            self.left -= 1
            self._go()

    def _go(self):
        if not self.waiting or len(self.waiting) < self.left:
            return
        rows, self.waiting = self.waiting, []
        groups = {}
        for q in rows:
            groups.setdefault((q['tables']['V'].shape[1], q['tables']['step'], q['tables']['period'], tuple(sorted(q['tables'])), tuple(sorted(q['e'])), tuple(sorted(q['options'].items()))), []).append(q)
        for group in groups.values():
            try:
                t = {k: np.concatenate([q['tables'][k] for q in group]) if isinstance(v, np.ndarray) and np.ndim(v) == 2 else v for k, v in group[0]['tables'].items()}
                found = self.plain(t, {k: np.concatenate([q['e'][k] for q in group]) for k in group[0]['e']}, np.concatenate([q['rpm'] for q in group]), **group[0]['options'])
                self.sizes.append(sum(len(q['rpm']) for q in group) // 2)
                at = 0
                for q in group:
                    n = len(q['rpm'])
                    q['found'] = {k: x[at:at + n] for k, x in found.items()}
                    at += n
            except Exception as error:  # noqa: BLE001 - every thread has to hear of it
                for q in group:
                    q['found'] = error
        self.turn.notify_all()


def _takes(n, cycles=5):
    many, seconds = zip(*COSTS['engines'])
    return float(np.interp(n, many, seconds)) * cycles / 5


class Engines:
    """Mirum's engines with their quick method. A kind is an ``Idea``."""
    name, many, feasible = 'engine', 64, -0.5
    first, later, last, sigma = 6, 8, 40, (0.25, 0.10, 0.14, 0.08)
    plans, rounds, children, keep, finalists = 72, 6, 24, 9, 4

    def __init__(self, brief=None, *, together=False):
        from engines import cycle, search
        from engines.engine import OPEN, Brief
        self.S, self.OPEN, self.brief, self.together, self.cycle = search, OPEN, brief or Brief(), together, cycle
        self.plain = cycle.run

    def size(self, kind):
        return len(self.OPEN[kind.layout.kind])

    def random(self, rng):
        return self.S.random_idea(rng, self.brief)

    def child(self, rng, kind):
        return self.S.child(rng, kind, self.brief)

    def key(self, kind):
        return kind.words()

    def family(self, kind):
        q = kind.layout
        return q.kind, q.spokes, q.shafts, kind.turbo, kind.engines

    def carry(self, kind, numbers, to):
        return numbers if self.size(kind) == self.size(to) else None

    def score(self, clock, log, tasks, cycles=5, final=False):
        from engines import engine
        out = [None] * len(tasks)
        for a in range(0, len(tasks), 24):
            part = range(a, min(a + 24, len(tasks)))
            meet = _Meet(self.plain, len(part))

            def one(k):
                kind, points, *_ = tasks[k]
                np.seterr(all='ignore')
                b = self.S._for(self.brief, kind)
                try:
                    found = engine.judge(engine.decode(points, kind.layout, b, kind.turbo), kind.layout, kind.turbo, b, fuel=kind.fuel, cycles=8 if final else cycles)
                    aim = tasks[k][4] if len(tasks[k]) > 4 else None
                    out[k] = engine.value(found, replace(b, goal=aim) if aim else b), {**found, 'plain': engine.value(found, b)}
                except Exception as error:  # noqa: BLE001
                    out[k] = error
                finally:
                    meet.leave()
            self.cycle.run = meet.run
            try:
                threads = [threading.Thread(target=one, args=(k,)) for k in part]
                [t.start() for t in threads]
                [t.join() for t in threads]
            finally:
                self.cycle.run = self.plain
        for q in out:
            if isinstance(q, Exception):
                raise q
        c = 8 if final else cycles
        clock.pay(_takes(sum(len(t[1]) for t in tasks), c) if self.together else sum(_takes(len(t[1]), c) for t in tasks))
        for (kind, points, _, tag, *_), (values, found) in zip(tasks, out):
            for i, u in enumerate(points):
                clock.count += 1
                clock.full += 1
                log.add(self.key(kind), u, values[i], 1, {k: float(m[i]) for k, m in found['misses'].items()}, tag)
                clock.see(found['plain'][i])
                if found['bad'][i] <= 1e-9:
                    log.front.add(self.key(kind), self.family(kind), u, (-found['per_kg'][i] / 1e3, -found['efficiency'][i]))
        return [q[0] for q in out]


# ---------------------------------------------------------------------- one island of a search

class Island:
    """One kind of design with its own evolution strategy, which it keeps."""
    __slots__ = ('kind', 'walk', 'best', 'value', 'born', 'rounds', 'story', 'inner', 'seen', 'tag', 'aim', 'gift')

    def __init__(self, kind, start, sigma, many, seed, born, value=np.inf):
        from engines.evolve import Evolution
        self.kind, self.born, self.rounds, self.story, self.inner, self.seen, self.tag, self.aim, self.gift = kind, born, 0, [], None, None, 0, None, None
        self.walk = Evolution(start, sigma=sigma, many=many, seed=seed)
        self.best, self.value = np.asarray(start, float), value

    def tell(self, points, values):
        self.walk.tell(np.asarray(values, float))
        k = int(np.argmin(values))
        if values[k] < self.value:
            self.best, self.value = np.array(points[k]), float(values[k])
        self.rounds += 1
        self.story.append(self.value)


def pool_of_engines():
    return pickle.loads(Path(os.environ.get('MIRUM_ENGINES', '/home/claude/work/engines.pkl')).read_bytes())


def stamp():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())





# ---------------------------------------------------------------------- dragsters

class Drags:
    """Mirum's CO2 cars with their quick score. A kind is a ``Layout``: which wheels are inside."""
    name, many, feasible = 'dragster', 20, 2.5

    def __init__(self, season='2025', *, screen=0):
        from dragsters.race import search
        self.S, self.season, self.screen, self.kinds = search, season, screen, search.layouts(season)
        self.steps = [0, 0]

    def size(self, kind):
        return self.S.open_numbers(kind)

    def random(self, rng):
        return self.kinds[int(rng.integers(len(self.kinds)))]

    def child(self, rng, kind):
        return self.random(rng)

    def key(self, kind):
        return f'{kind.season}: {kind.name}'

    def family(self, kind):
        return kind.front_inside, kind.rear_inside

    def carry(self, kind, numbers, to):
        return numbers

    def score(self, clock, log, tasks, final=False):
        out = []
        for kind, points, _, tag, *_ in tasks:
            values = np.empty(len(points))
            for k, u in enumerate(points):
                value, info = self.S.aim(u, kind)
                legal = value < 5 or 'wavy' in info
                flown = 'drag_area' in info or 'let_go' in info
                clock.pay(COSTS['dragster' if flown else 'dragster, not legal'] / 1e3)
                clock.count += 1
                clock.full += flown
                miss = info.get('reasons') or {n: info[n] for n in ('wavy', 'light') if info.get(n, 0) > (40 if n == 'wavy' else 1e-6)}
                if flown and info['let_go'] > self.S.MOST_GONE:
                    miss = {**miss, 'air lets go': info['let_go'] - self.S.MOST_GONE}
                log.add(self.key(kind), u, value, 2 if flown else 1 if legal else 0, miss, tag)
                clock.see(value)
                values[k] = value
            out.append(values)
        return out

    def start(self, kind, seed, clock, log):
        """A random car, straightened until it keeps to the rules, as ``hunt`` does it."""
        rng, best = np.random.default_rng(seed), None
        calls = [0]

        def count():
            calls[0] += 1
            if calls[0] % 50 == 0:
                clock.pay(50 * COSTS['dragster, not legal'] * 0.8 / 1e3)
                clock.check()
        for _ in range(4):
            many = [self.S.random_car(kind, rng) for _ in range(self.S.DRAWN)]
            v = self.score(clock, log, [(kind, many, None, 0)])[0]
            near = self.S.straighten(many[int(np.argmin(v))], kind, tell=count)
            v = float(self.score(clock, log, [(kind, [near], None, 0)])[0][0])
            if best is None or v < best[0]:
                best = v, near
            if best[0] < 11:
                break
        return best


class Loose(Island):
    """An island for the dragsters: its points are not folded back into the cube, and neighbouring sections begin as kin."""
    __slots__ = ()

    def __init__(self, P, kind, start, seed, born, value=np.inf, sigma=0.04):
        super().__init__(kind, start, sigma, P.many, seed, born, value)
        self.walk.C = P.S.kinship(kind).copy()
        walk = self.walk
        ask = walk.ask

        def raw():
            ask()
            return walk._points
        walk.ask = raw
