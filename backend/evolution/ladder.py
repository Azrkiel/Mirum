"""The search itself: a ladder on which every kind of design can climb, and from which none falls.

Designs are dealt out in rungs of some generations, twice that, four times that, and so on. What did best on a rung goes on to the next, and so does the best of every family on the lowest ones, since an early score says little about what a kind can become.
Whatever does not go on is parked with all that its strategy has learned. It is never dropped: a share of the designs goes to parked kinds drawn by lot, and a search that is taken up again can go on with any of them.
Another share goes to kinds as unlike everything tried as can be found. New kinds are only held against other new ones, because a child begins where its parent ended.
The last part of the designs goes to leaders of different families, of which fewer and fewer stay.

Every decision waits for the same results whatever computer it runs on, so the same seed, budget and ``window`` give the same designs on one core or on many (see ``Rules.window``)."""
from __future__ import annotations

import json
import pickle
import time
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .islands import Island, work
from .log import Front, Log


@dataclass(frozen=True)
class Rules:
    """How a problem is searched. What is here was measured: docs/evolution.md."""
    first: int = 14  # random kinds to begin with
    rung: int = 10  # generations on the lowest rung
    most: int = 5  # rungs above it
    eta: float = 2.0  # one in so many goes on
    protect: int = 2  # lowest rungs on which the best of every family goes on too
    novel: float = 0.30  # share of the designs for kinds unlike any before
    second: float = 0.15  # share for a second look at parked kinds
    final: float = 0.30  # share for the leaders at the end
    heats: tuple = ((10, 0.4), (5, 0.3), (3, 0.3))  # leaders, and their share of that
    mixed: bool = True  # the last of those heats too goes to different families first, and not simply to the best
    leaders: int = 6  # parents come from so many
    sigma: tuple = (0.25, 0.16, 0.09, 0.06)  # first steps of a new kind, of a child, of a strategy that starts again, and the least of those
    restart: bool = True  # a strategy starts again with smaller steps on every rung, and not only when it has arrived
    window: int = 16  # jobs on their way at a time, or more where there are more cores; what comes next waits for the one before these
    pack: int = 1  # islands in a job


def strange(problem, rng, known: list, tries: int = 60):
    """Of many random kinds the one least like any that is known."""
    had = [problem.traits(k) for k in known]

    def far(kind):
        t = problem.traits(kind)
        return min((sum(t[n] != h[n] for n in t) for h in had), default=9) + rng.random() * 0.5
    return max((problem.random(rng) for _ in range(tries)), key=far)


def leading(problem, bag: list, count: int) -> list:
    """The best of every family, best first, then the seconds of the families."""
    seen, one, rest, kinds = set(), [], [], []
    for q in sorted((q for q in bag if np.isfinite(q.value)), key=lambda q: q.value):
        if any(q.kind == k for k in kinds):
            continue
        kinds.append(q.kind)
        family = problem.family(q.kind)
        (rest if family in seen else one).append(q)
        seen.add(family)
    return (one + rest)[:count]


class Ladder:
    """One search. ``climb`` runs it; ``save`` and ``read`` keep it for another day."""

    def __init__(self, problem, *, budget: int, seconds: float | None = None, seed: int = 0, rules: Rules | None = None, log: Log | None = None, library=None, kinds=(), begins=()):
        self.problem, self.budget, self.seed, self.rules = problem, int(budget), seed, rules or problem.rules
        self.seconds = seconds  # with this it stops after so much time instead of after its budget, and no two searches are the same
        self.log, self.library, self.ask, self.begins = log or Log(), library, list(kinds), begins  # ``kinds``: some to try among the random ones, for a test or because somebody believes in them; ``begins``: the numbers that each of these starts from, None for random ones
        self.log.checks = problem.checks
        self.rng, self.bag, self.front, self.history = np.random.default_rng(seed), [], Front(), []
        self.given = self.on_new = self.on_second = self.settled = self.seeds = 0  # designs handed out, and to whom; ``settled``: the time it took to set new kinds right, in designs
        self.going, self.until, self.took = {}, None, 0.0

    # ---- who is next
    def _seed(self) -> int:
        self.seeds += 1
        return self.seed * 100003 + self.seeds

    @property
    def reach(self) -> list:
        return [self.rules.rung * 2**k for k in range(self.rules.most + 1)]

    def level(self, q: Island) -> int:
        """The highest rung whose end an island has reached; -1 before the first."""
        return max((k for k, n in enumerate(self.reach) if q.rounds >= n), default=-1)

    def _free(self, q: Island) -> bool:
        return q.number not in self.going and not q.arrived(self.problem)

    def _earned(self):
        """(the island that has earned its next rung, the highest first, its generations)."""
        reach, rules = self.reach, self.rules
        for k in range(rules.most - 1, -1, -1):
            here = [q for q in self.bag if self.level(q) >= k]
            for new in (True, False):
                row = sorted((q for q in here if (q.born == 'new') == new), key=lambda q: q.story[min(reach[k], len(q.story)) - 1])
                go_on = row[:int(len(row) / rules.eta)]
                if k < rules.protect:
                    seen = set()
                    for q in row:
                        family = self.problem.family(q.kind)
                        if family not in seen:
                            seen.add(family)
                            go_on.append(q)
                for q in go_on:
                    if self.level(q) == k and self._free(q):
                        return q, reach[k + 1] - q.rounds
        return None

    def _island(self, kind, born: str, sigma: float, start=None, value=np.inf) -> Island:
        q = Island(len(self.bag), kind, born, self._seed(), sigma, start=start, value=value)
        self.bag.append(q)
        return q

    def _new(self, kind=None) -> tuple:
        known, extra = [q.kind for q in self.bag], getattr(self.problem, 'settling', 0)
        self.settled += extra
        self.on_new += extra
        return self._island(kind or strange(self.problem, self.rng, known), 'new', self.rules.sigma[0]), self.rules.rung

    def _child(self) -> tuple:
        rules, rng = self.rules, self.rng
        lead = leading(self.problem, self.bag, rules.leaders)
        if not lead or self.problem.child is None:
            return self._new()
        parent = lead[min(int(rng.exponential(max(len(lead) / 3, 1))), len(lead) - 1)]
        for _ in range(20):
            kind = self.problem.child(rng, parent.kind)
            if all(kind != q.kind for q in self.bag):
                break
        else:
            return self._new()
        start = self.problem.carry(parent.kind, parent.best, kind)
        return self._new(kind) if start is None else (self._island(kind, self.problem.key(parent.kind), rules.sigma[1], start), rules.rung)

    def _again(self, q: Island) -> Island:
        """An island before its next rung: its strategy starts again from its best design with smaller steps."""
        s = self.rules.sigma
        if not self.rules.restart and not q.arrived(self.problem):
            return q
        q.renew(self.problem, self._seed(), min(s[2], max(q.walk.sigma, s[3])) if q.rounds > 1 else q.walk.sigma)
        return q

    def _twin(self, q: Island) -> Island:
        twin = self._island(q.kind, self.problem.key(q.kind), self.rules.sigma[2], q.best.copy(), q.value)
        twin.begin(self.problem)
        twin.story, twin.rounds = list(q.story), q.rounds
        return twin

    def _next(self) -> tuple:
        """(an island, its generations)."""
        rules, many = self.rules, self.problem.many
        if self.on_new < rules.novel * (self.given + self.settled):
            q, n = self._new()
            self.on_new += n * many
            return q, n
        if self.on_second < rules.second * self.given:  # a second look at a parked kind, drawn by lot
            parked = [q for q in self.bag if self._free(q) and 0 <= self.level(q) < rules.most - 2]
            if parked:
                q = parked[int(self.rng.integers(len(parked)))]
                n = self.reach[self.level(q) + 1] - q.rounds
                self.on_second += n * many
                return self._again(q), n
        found = self._earned()
        if found is None:
            return self._child()
        q, n = found
        if q.born == 'new' and q.rounds <= self.reach[min(1, rules.most)]:
            self.on_new += n * many
        return self._again(q), n

    # ---- running
    def _hand_out(self, pool, rows: list):
        """A job of some islands, each with its generations and, for the last part, the steps with which it goes on when it arrives early."""
        many = self.problem.many
        cost = sum(n * many + (self.problem.starts if q.start is None else 0) for q, n, _ in rows)
        self.given += cost
        for q, _, _ in rows:
            self.going[q.number] = q
        job = (self.problem, rows, self.library if any(q.start is None for q, _, _ in rows) else None, self.until)
        self.queue.append((pool.submit(work, job) if hasattr(pool, 'submit') else list(pool.map(work, [pickle.loads(pickle.dumps(job))]))[0], cost, [(q.number, q.tried) for q, _, _ in rows]))

    def _take_in(self):
        """The oldest job on its way, whatever else is ready: that keeps a search the same on every computer."""
        found, cost, before = self.queue.popleft()
        islands, batches, front = found.result() if hasattr(found, 'result') else found
        for q in islands:
            self.bag[q.number] = q
            del self.going[q.number]
        self.given += sum(q.tried for q in islands) - sum(n for _, n in before) - cost  # an island that arrived early gives back what it did not use
        for batch in batches:
            self.log.add(batch, self.problem.impossible)
        for key, family, goals, numbers in front.rows():
            self.front.add(key, family, goals, numbers)

    def _note(self, name: str, few=None) -> None:
        rows = leading(self.problem, few or self.bag, 10)
        self.history.append({'part': name, 'designs': self.log.count, 'kinds': len(self.bag), 'herd': [{'plan': self.problem.key(q.kind), 'value': round(q.value, 4), 'from': q.born, 'tried': q.tried, 'generations': q.rounds} for q in rows]})

    def first(self) -> list:
        """The kinds it begins with: those asked for, four random ones, and then each time one unlike those before."""
        first = list(self.ask)
        for _ in range(100 * self.rules.first):
            if len(first) >= self.rules.first:
                break
            kind = self.problem.random(self.rng) if len(first) < 4 + len(self.ask) else strange(self.problem, self.rng, first, 12)
            if all(kind != k for k in first):
                first.append(kind)
        return first

    def climb(self, pool, *, say=lambda text: None, saved=lambda ladder: None, every: float = 120.0) -> list:
        """Runs until the budget is used. Returns the leaders, best first. ``saved`` is called every so many seconds and at the end."""
        rules, self.queue, began, last, told = self.rules, deque(), time.time(), time.time(), 0
        waiting, beginning = [], not self.bag
        if beginning:
            first, start = self.first(), list(self.begins)
            start += [None] * (len(first) - len(start))
            waiting = [self._new(kind) if u is None else (self._island(kind, 'new', self.rules.sigma[2], np.asarray(u, float)), self.rules.rung) for kind, u in zip(first, start)]
            self.on_new += sum(n for _, n in waiting) * self.problem.many
            say(f'{len(first)} random kinds')
        self._note('start')
        if self.seconds:
            self.until = began + (1 - rules.final) * self.seconds  # the leaders get the rest
        open_ = (1 - rules.final) * self.budget

        def more(out=0):
            return time.time() < self.until if self.seconds else self.given + out < open_
        while more() or waiting:
            rows = []
            while len(rows) < rules.pack and (waiting or more(sum(n for _, n, _ in rows) * self.problem.many)):
                q, n = waiting.pop(0) if waiting else self._next()
                self.going[q.number] = q
                rows.append((q, n, 0.0))
            self._hand_out(pool, rows)
            if beginning and not waiting:  # there is nothing to choose from before the first rung is done
                beginning = False
                self._all_in()
            while len(self.queue) >= max(rules.window, getattr(pool, '_max_workers', 1) + 1):  # the same designs on every computer, as long as it has fewer cores than the window has jobs
                self._take_in()
            done = (time.time() - began) / self.seconds if self.seconds else self.log.count / self.budget
            if done >= told + 0.1:
                told = done
                self._note('ladder')
                if lead := self.history[-1]['herd']:
                    say(f'{self.log.count:,} designs of {len(self.bag)} kinds; best: {lead[0]["plan"]}, {self.problem.tell(lead[0]["value"])}')
            if time.time() - last > every:
                last = time.time()
                saved(self)
        self._all_in()
        few, final = self.bag, began + self.seconds - time.time() if self.seconds else 0.0
        for count, share in rules.heats:
            last_heat = share == rules.heats[-1][1] and count == rules.heats[-1][0]
            few = leading(self.problem, few, count) if rules.mixed or not last_heat else sorted((q for q in few if np.isfinite(q.value)), key=lambda q: q.value)[:count]
            if not few:
                break
            lead = list(few)
            while self.seconds and lead and len(few) < getattr(pool, '_max_workers', 1):  # by the clock no core may stand idle: the best go on twice, each time with other random numbers
                q = lead[len(few) % len(lead)]
                few.append(self._twin(q))
            n = max(int(share * (self.budget - open_) / max(len(few), 1) / self.problem.many), 1)
            if self.seconds:
                n, self.until = 10**6, time.time() + share * final
            self._note('leaders', few)
            say(f'{self.log.count:,} designs; {len(few)} leaders go on. Best: {self.problem.key(few[0].kind)}, {self.problem.tell(few[0].value)}')
            size = min(rules.pack, -(-len(few) // 4))  # in four jobs or more, or most cores would watch one that has all the leaders
            for k in range(0, len(few), size):
                self._hand_out(pool, [(self._again(q), n, rules.sigma[2]) for q in few[k:k + size]])
            self._all_in()
            few = [self.bag[q.number] for q in few]
            saved(self)
        self.took += time.time() - began
        self._note('end', few)
        self.log.save()
        saved(self)
        return leading(self.problem, few, len(few))

    def _all_in(self):
        while self.queue:
            self._take_in()

    # ---- on disk
    def save(self, folder: Path) -> None:
        """Everything that is needed to go on: every kind with its strategy, the parked ones too. Kinds that are on their way are kept as they were sent off."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        arrays, rows = {}, []
        for q in self.bag:
            words, more = q.state()
            rows.append({**words, 'kind': self.problem.record(q.kind), 'name': self.problem.key(q.kind), 'family': [str(f) for f in np.atleast_1d(np.array(self.problem.family(q.kind), dtype=object))]})
            arrays |= {f'{q.number}:{k}': a for k, a in more.items()}
        data = {'problem': self.problem.name, 'seed': self.seed, 'budget': self.budget, 'rules': asdict(self.rules), 'given': self.given, 'on_new': self.on_new, 'on_second': self.on_second, 'settled': self.settled, 'seeds': self.seeds, 'rng': self.rng.bit_generator.state, 'seconds': round(self.took, 1),
                'designs': {'scored': self.log.count, 'to the end': self.log.full, 'impossible': self.log.impossible, 'left early': self.log.left}, 'history': self.history, 'islands': rows,
                'front': [{'kind': key, 'family': [str(f) for f in np.atleast_1d(np.array(family, dtype=object))], 'goals': g.tolist(), 'numbers': u.tolist()} for key, family, g, u in self.front.rows()]}
        for name, write in (('ladder.json', lambda p: p.write_text(json.dumps(data, indent=1), encoding='utf-8')), ('ladder.npz', lambda p: np.savez_compressed(p, **arrays))):
            part = folder / f'part-{name}'
            write(part)
            part.replace(folder / name)

    @classmethod
    def read(cls, folder: Path, problem, *, budget: int, log: Log | None = None, library=None) -> Ladder:
        """A saved search, ready to go on for ``budget`` designs more. Every kind that it ever tried is there again, parked where it stood."""
        data = json.loads((Path(folder) / 'ladder.json').read_text(encoding='utf-8'))
        if data['problem'] != problem.name:
            raise ValueError(f'{folder} holds a search for {data["problem"]}s, not for {problem.name}s')
        rules = Rules(**{**data['rules'], 'heats': tuple(map(tuple, data['rules']['heats'])), 'sigma': tuple(data['rules']['sigma'])})
        out = cls(problem, budget=data['given'] + budget, seed=data['seed'], rules=rules, log=log, library=library)
        out.settled = data.get('settled', 0)
        out.given, out.on_new, out.on_second, out.seeds, out.took, out.history = data['given'], data['on_new'], data['on_second'], data['seeds'], data['seconds'], data['history']
        out.rng.bit_generator.state = data['rng']
        out.log.count, out.log.full, out.log.impossible, out.log.left = (data['designs'][k] for k in ('scored', 'to the end', 'impossible', 'left early'))
        with np.load(Path(folder) / 'ladder.npz', allow_pickle=False) as arrays:
            more = {}
            for name in arrays.files:
                number, key = name.split(':', 1)
                more.setdefault(int(number), {})[key] = arrays[name]
        for row in data['islands']:
            out.bag.append(Island.read(row, more.get(row['number'], {'story': np.array([])}), problem))
        for row in data['front']:
            out.front.add(row['kind'], tuple(row['family']), row['goals'], row['numbers'])
        return out
