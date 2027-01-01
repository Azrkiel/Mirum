"""An island: one kind of design with an evolution strategy of its own, which it keeps for as long as the search runs."""
from __future__ import annotations

import time

import numpy as np

from engines.evolve import Evolution

from .guess import MOST, screen
from .log import Batch, Front

STILL = 1.5e-3  # a strategy whose designs lie closer together than this has arrived, unless its problem says otherwise


def strategy(problem, kind, start, sigma: float, seed: int) -> Evolution:
    """The problem's own, where it has one."""
    own = getattr(problem, 'strategy', None)
    return own(kind, start, sigma, seed) if own else Evolution(start, sigma=sigma, many=problem.many, seed=seed)


class Island:
    """``kind`` is whatever the problem calls a kind: a car's plan, an engine's layout. ``story`` has the best value after every generation."""

    def __init__(self, number: int, kind, born: str, seed: int, sigma: float, *, start=None, value: float = np.inf):
        self.number, self.kind, self.born, self.seed, self.sigma = number, kind, born, seed, sigma
        self.start, self.best, self.value = start, start, value
        self.walk, self.seen, self.rounds, self.tried, self.story = None, None, 0, 0, []

    def arrived(self, problem) -> bool:
        return self.walk is not None and self.walk.spread < getattr(problem, 'still', STILL)

    def begin(self, problem) -> None:
        self.walk = strategy(problem, self.kind, self.start, self.sigma, self.seed)

    def renew(self, problem, seed: int, sigma: float) -> None:
        """The strategy starts again from its best design. It gets rid of a shape of steps that led it into a corner, and is why a search that is restarted ends better than one that is not."""
        self.walk = strategy(problem, self.kind, self.best, sigma, seed)

    def tell(self, points, values) -> None:
        self.walk.tell(np.asarray(values, float))
        k = int(np.argmin(values))
        if values[k] < self.value:
            self.best, self.value = np.array(points[k]), float(values[k])
        self.rounds += 1
        self.tried += len(values)
        self.story.append(self.value)

    # ---- on disk: numbers and words only, so that a file from somebody else can't do anything
    def state(self) -> tuple[dict, dict]:
        """(words, arrays)."""
        words = {'number': self.number, 'born': self.born, 'seed': self.seed, 'sigma': self.sigma, 'value': self.value, 'rounds': self.rounds, 'tried': self.tried}
        arrays = {'start': self.start, 'best': self.best, 'story': np.array(self.story)}
        if self.seen is not None:
            arrays |= {'seen_x': self.seen[0], 'seen_y': self.seen[1]}
        if self.walk is not None:
            w = self.walk
            words['walk'] = {'sigma': w.sigma, 'round': w.round, 'value': w.value, 'rng': w.rng.bit_generator.state}
            arrays |= {'walk_middle': w.middle, 'walk_C': w.C, 'walk_ps': w.ps, 'walk_pc': w.pc, 'walk_best': w.best}
        return words, {k: a for k, a in arrays.items() if a is not None}

    @classmethod
    def read(cls, words: dict, arrays: dict, problem) -> Island:
        kind = problem.read(words['kind'])
        q = cls(words['number'], kind, words['born'], words['seed'], words['sigma'], start=arrays.get('start'))
        q.best, q.value, q.rounds, q.tried, q.story = arrays.get('best'), words['value'], words['rounds'], words['tried'], arrays['story'].tolist()
        if 'seen_x' in arrays:
            q.seen = arrays['seen_x'], arrays['seen_y']
        if 'walk' in words:
            s = words['walk']
            w = strategy(problem, kind, arrays['walk_middle'], s['sigma'], 0)
            w.C, w.ps, w.pc, w.best, w.value, w.round = arrays['walk_C'], arrays['walk_ps'], arrays['walk_pc'], arrays['walk_best'], s['value'], s['round']
            w.rng.bit_generator.state = s['rng']
            q.walk = w
        return q


def work(job: tuple) -> tuple:
    """Some islands, each for its number of generations, all in step so that a problem can score them together. Stops early at the time ``until``, if there is one. Runs in a process of its own. Returns (islands, batches for the log, trade-offs)."""
    problem, rows, library, until = job
    np.seterr(all='ignore')
    batches, front, every = [], Front(), [q for q, _, _ in rows]
    if until and time.time() > until:  # a new kind whose turn came too late is not begun
        rows = [(q, n, again) for q, n, again in rows if q.start is not None]

    def scored(tasks, islands):
        out = problem.score(tasks)
        for q, (_, points, _), s in zip(islands, tasks, out):
            batches.append(Batch.of(q.number, points, s))
            for u, goals in zip(points, s.goals):
                if goals is not None:
                    front.add(problem.key(q.kind), problem.family(q.kind), goals, u)
        return [s.values for s in out]
    young = [q for q, _, _ in rows if q.start is None]
    if young:  # the best of some random designs is where a new kind begins
        points = [problem.random_points(q.kind, np.random.default_rng(q.seed), library) for q in young]
        for q, u, values in zip(young, points, scored([(q.kind, u, None) for q, u in zip(young, points)], young)):
            k = int(np.argmin(values))
            q.start, q.best, q.value, q.tried = u[k], u[k], float(values[k]), q.tried + len(u)
        if hasattr(problem, 'settle'):  # a random design that needs to be set right before a strategy can do anything with it
            points = [problem.settle(q.kind, q.start, np.random.default_rng(q.seed + 1)) for q in young]
            for q, u, values in zip(young, points, scored([(q.kind, u, None) for q, u in zip(young, points)], young)):
                k, q.tried = int(np.argmin(values)), q.tried + len(u)
                if values[k] < q.value:
                    q.start, q.best, q.value = u[k], u[k], float(values[k])
    for q, _, _ in rows:
        if q.walk is None:
            q.begin(problem)
    most = max((n for _, n, _ in rows), default=0)
    for r in range(most):
        if until and r and time.time() > until:
            break
        here = []
        for q, n, again in rows:
            if r >= n:
                continue
            if r and q.arrived(problem):
                if not again:
                    continue
                q.renew(problem, q.seed * 7919 + q.rounds, again)  # arrived with time left: it looks round once more from where it stands
            here.append(q)
        if not here:
            break
        points = [screen(q.walk, q.seen, problem.guess) for q in here]
        for q, u, values in zip(here, points, scored([(q.kind, u, problem.many // 2) for q, u in zip(here, points)], here)):
            if problem.guess > 1:
                q.seen = (u, values) if q.seen is None else (np.concatenate([q.seen[0], u])[-MOST:], np.concatenate([q.seen[1], values])[-MOST:])
            q.tell(u, values)
    return every, batches, front
