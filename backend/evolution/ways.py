"""Ways to search. ``classic`` is what Mirum does today, step for step, with one switch for every idea, so that each can be tried alone. ``blanket`` is the way that the speed test led to.

Every way gets a problem (``arena.Cars``, ``arena.Engines``), a clock and a log, and stops when the clock says so."""
from __future__ import annotations

import numpy as np

from .arena import Island, Over
from .model import screen

FINAL = {'car': 0.14, 'engine': 0.07}  # share of the time that today's searches give to their finalists


class Seeds:
    def __init__(self, seed):
        self.seed, self.count = seed, 0

    def __call__(self):
        self.count += 1
        return self.seed * 100003 + self.count


def advance(P, clock, log, islands, rounds, *, still=1.5e-3, model=0, inside=0, stop=None):
    """So many generations for every island, all in step; a list of ``rounds`` has a number for each. ``model``: how many times as many candidates a model looks through first. ``inside``: every so many generations one changes only what lies under the skin."""
    going = list(islands)
    until = {id(q): n for q, n in zip(going, rounds)} if isinstance(rounds, list) else {}
    for r in range(max(rounds, default=0) if until else rounds):
        going = [q for q in going if q.walk.spread >= still and until.get(id(q), r + 1) > r] if r else going
        if not going or (stop and stop()):
            break
        tasks, asked = [], []
        for q in going:
            points = screen(q, model) if model else q.walk.ask()
            if q.gift is not None:
                points = give(q.walk, points, q.gift)
                q.gift = None
            asked.append(points)
            tasks.append((q.kind, points, P.many // 2, q.tag, q.aim))
        for q, points, values in zip(going, asked, P.score(clock, log, tasks)):
            if model:
                q.seen = (points, values) if q.seen is None else (np.concatenate([q.seen[0], points])[-480:], np.concatenate([q.seen[1], values])[-480:])
            q.tell(points, values)
        if inside:
            under(P, clock, log, [q for q in going if q.rounds % inside == 0 and q.value < 1000])
        clock.check()


def give(walk, points, u):
    """Put a design from elsewhere into a generation (Hansen 2011): the strategy learns from it as from its own, but no step may be longer than its own longest usual one."""
    step = (u - walk.middle) / walk.sigma
    far = np.linalg.norm((walk._axes.T @ step) / walk._root)
    step = step * min(1.0, (np.sqrt(walk.n) + 2 * walk.n / (walk.n + 2)) / max(far, 1e-9))
    walk._steps[-1], walk._points[-1] = step, walk.middle + walk.sigma * step
    points = np.array(points)
    from engines.evolve import fold
    points[-1] = fold(walk._points[-1])
    return points


def under(P, clock, log, islands, rounds=4):
    """A few generations that change only what lies under the skin of the best design so far. Its skin was measured once and stays as it is."""
    from engines.evolve import Evolution
    for q in islands:
        k = P.inside(q.kind)
        if q.inner is None:
            q.inner = Evolution(q.best[k], sigma=0.08, many=P.many, seed=q.rounds + 17)
        walk = q.inner
        walk.middle = q.best[k].copy()
        for _ in range(rounds):
            points = np.repeat(q.best[None], P.many, axis=0)
            points[:, k] = walk.ask()
            values = P.score(clock, log, [(q.kind, points, P.many // 2, q.tag, q.aim)])[0]
            walk.tell(np.asarray(values, float))
            b = int(np.argmin(values))
            if values[b] < q.value:
                q.best, q.value = points[b].copy(), float(values[b])
                q.gift = q.best  # goes into the whole search's next generation as one of its designs
        q.story[-1:] = [q.value]


def fresh(P, clock, log, kinds, seeds, sigma, born='random', tag=0, library=None):
    """Islands from random numbers: the best of some random designs is where each begins. ``library``: designs of earlier searches as (who may not use it, numbers); half of the random ones give way to some of those."""
    starts = []
    for _ in kinds:
        starts.append(seeds())
    points = [np.random.default_rng(s).random(((2 if P.name == 'car' else 3) * P.many, P.size(k))) for s, k in zip(starts, kinds)]
    for u, k, s in zip(points, kinds, starts):
        rows = [n for who, n in library or () if who not in P.key(k) and len(n) == u.shape[1]]
        if rows:
            pick = np.random.default_rng(s + 1).permutation(len(rows))[:len(u) // 2]
            u[:len(pick)] = np.array(rows)[pick]
    values = P.score(clock, log, [(k, u, None, tag) for k, u in zip(kinds, points)])
    out = []
    for k, u, v, s in zip(kinds, points, values, starts):
        q = Island(k, u[int(np.argmin(v))], sigma, P.many, s, born, float(np.min(v)))
        q.tag = tag
        out.append(q)
    return out


def classic(P, clock, log, seed, *, keep=False, halve=False, niche=False, novel=0.0, model=0, inside=0, natural=False, watch=None, library=None, hide=()):
    """Today's search. Without a switch and with ``natural`` it is ``cars.search.evolve`` and ``engines.search.evolve``; with a limit on the clock it goes on in rounds until the finalists' share of the time is left."""
    rng, seeds = np.random.default_rng(seed), Seeds(seed)
    herd, few, parked, every = [], [], [], []
    how = dict(model=model, inside=inside)
    try:
        kinds = list(hide)  # known winners, put among the random kinds without a word
        for _ in range(100 * P.plans):
            k = P.random(rng)
            if k not in kinds and len(kinds) < P.plans:
                kinds.append(k)
        born = every = fresh(P, clock, log, kinds, seeds, P.sigma[0], library=library)
        if halve:
            race(P, clock, log, born, P.first, how)
        else:
            advance(P, clock, log, born, P.first, **how)
        herd = best_of(P, born, P.keep, niche)
        if watch:
            watch('first', born, herd)
        r = 0
        while r < P.rounds if natural else clock.spent < (1 - FINAL[P.name]) * clock.limit:
            old = herd
            if not keep:
                old = [again(P, q, seeds(), P.sigma[1]) for q in herd]
            young = []
            for c in range(P.children):
                parent = herd[min(int(rng.exponential(len(herd) / 3)), len(herd) - 1)]
                if novel and rng.random() < novel:
                    young.append(('new', strange(P, rng, [q.kind for q in herd + parked]), None))
                elif not novel and c % (5 if P.name == 'car' else 6) == (4 if P.name == 'car' else 5):
                    young.append(('new', P.random(rng), None))
                else:
                    young.append(('child', P.child(rng, parent.kind), parent))
            new = fresh(P, clock, log, [k for what, k, _ in young if what == 'new'], seeds, P.sigma[0], tag=r + 1) if any(w == 'new' for w, *_ in young) else []
            kids = []
            for what, k, parent in young:
                if what == 'child':
                    u = P.carry(parent.kind, parent.best, k)
                    if u is None:
                        new += fresh(P, clock, log, [k], seeds, P.sigma[0], P.key(parent.kind), r + 1)
                        continue
                    q = Island(k, u, P.sigma[2], P.many, seeds(), P.key(parent.kind))
                    q.tag = r + 1
                    kids.append(q)
            if P.name == 'car':
                turns = ((old, P.later), (kids, P.first), (new, P.first + P.later))
            else:
                turns = ((old, P.later), (kids, P.later), (new, P.first + P.later))
            every = herd + old + kids + new
            if halve:
                race(P, clock, log, kids + new, P.first, how)
                turns = turns[:1]
            for group, n in turns:
                advance(P, clock, log, group, n, **how)
            herd = best_of(P, every, P.keep, niche)
            parked += [q for q in every if q not in herd]
            r += 1
        few = herd[:P.finalists] if P.name == 'car' else different(P, herd, P.finalists)
        few = few if keep else [again(P, q, seeds(), P.sigma[3]) for q in few]
        advance(P, clock, log, few, P.last if natural else 100000, **how)
    except Over:
        pass
    every = {id(q): q for q in herd + few + parked + every}.values()
    return sorted(every, key=lambda q: q.value)


def again(P, q, seed, sigma):
    n = Island(q.kind, q.best, sigma, P.many, seed, q.born, q.value)
    n.tag, n.seen, n.story, n.aim = q.tag, q.seen, list(q.story), q.aim
    return n


def renew(P, q, seed):
    """The same island, its strategy started again from its best design with smaller steps, as today's search does it after every round."""
    from engines.evolve import Evolution
    q.walk = Evolution(q.best, sigma=min(P.sigma[1], max(q.walk.sigma, P.sigma[3])) if q.rounds > 1 else q.walk.sigma, many=P.many, seed=seed)


def race(P, clock, log, islands, rounds, how):
    """Stop the weak ones early: all run a quarter of the way, the better half goes on to the half, and so on, for the same time in all."""
    turn, going = max(rounds // 4, 1), list(islands)
    while going:
        advance(P, clock, log, going, turn, **how)
        if len(going) <= max(1, len(islands) // 8):
            break
        going = sorted(going, key=lambda q: q.value)[:(len(going) + 1) // 2]
        turn *= 2


def best_of(P, herd, keep, niche=False):
    out, seen, most = [], {}, 1 if niche else 2
    for q in sorted(herd, key=lambda q: q.value):
        family = P.family(q.kind)
        if any(q.kind == o.kind for o in out) or seen.get(family, 0) >= most:
            continue
        seen[family] = seen.get(family, 0) + 1
        out.append(q)
    return out[:keep]


def different(P, herd, count):
    out = []
    for q in herd:
        if all(P.family(q.kind) != P.family(o.kind) for o in out):
            out.append(q)
    return (out + [q for q in herd if q not in out])[:count]


def traits(P, kind):
    """What a kind is made of, as words, so that two kinds can be held against each other."""
    if P.name == 'car':
        from cars.car import Plan  # noqa: F401
        c = kind.engine.card
        return {'engine': kind.engine.key, 'cylinders': c['cylinders'] // 4, 'place': kind.place, 'seats': kind.seats, 'drive': kind.drive, 'fan': kind.fan, 'motors': kind.motors if kind.hybrid else '-', 'pack': kind.pack if kind.hybrid else '-'}
    q = kind.layout
    return {'kind': q.kind, 'spokes': q.spokes, 'rows': q.rows, 'shafts': q.shafts, 'gap': None if q.gap is None else round(q.gap / 25), 'turbo': kind.turbo, 'engines': kind.engines, 'fuel': kind.fuel}


def strange(P, rng, known, tries=60):
    """Of many random kinds the one least like anything that was tried."""
    had = [traits(P, k) for k in known]

    def far(k):
        t = traits(P, k)
        return min((sum(t[n] != h[n] for n in t) for h in had), default=9) + rng.random() * 0.5
    return max((P.random(rng) for _ in range(tries)), key=far)


def dragsters(P, clock, log, seed, *, model=0):
    """``mirum race`` as it is: half of the time for every layout of the wheels from random cars, half for four searches that go on from the best two."""
    from .arena import Clock, Loose
    found, turns = [], [(k, None) for k in P.kinds] + [None] * 4
    part = clock.limit / len(turns)
    for n, turn in enumerate(turns):
        mine = Clock(limit=part)  # every search has a core of its own
        try:
            if turn:
                value, u = P.start(turn[0], seed * 1000 + n, mine, log)
                kind = turn[0]
            else:
                legal = sorted((q for q in found[:len(P.kinds)] if q.value < P.feasible), key=lambda q: q.value)[:2] or sorted(found, key=lambda q: q.value)[:1]
                kind, u, value = legal[n % len(legal)].kind, legal[n % len(legal)].best, legal[n % len(legal)].value
            q = Loose(P, kind, u, seed * 1000 + n, 'random', value)
            q.tag = n
            found.append(q)
            advance(P, mine, log, [q], 100000, still=2e-4, model=model)
        except Over:
            pass
        clock.spent += mine.spent
        clock.count += mine.count
        clock.full += mine.full
        if mine.best < clock.best:
            clock.best = mine.best
            clock.told.append((round(clock.spent, 1), mine.best))
    return sorted(found, key=lambda q: q.value)


# ---------------------------------------------------------------------- the way that came out of it

def blanket(P, clock, log, seed, *, novel=0.15, rung=10, most=5, eta=2.0, model=0, inside=0, final=0.30, protect=True, apart=True, shrink=False, second=0.0, width=0, leaders=6, watch=None, library=None, hide=()):
    """One way for every problem. No kind is ever thrown away: whatever does not go on is parked with all that its strategy has learned, and can be taken up again.

    Time is dealt out in rungs of ``rung``, twice that, four times that ... generations. From each rung the best ``1/eta`` go on, and so does the best of every family (``protect``: on every rung, or on so many of the lowest). Kinds that start from random numbers are only
    compared with others that did (``apart``), since a child begins where its parent ended. ``novel`` is the share of all designs that goes to kinds as unlike everything tried as can be found.
    ``second``: share of the designs that goes to parked kinds drawn by lot, one rung further. ``shrink``: on every new rung a kind's strategy starts again from its best design with smaller steps. The last ``final`` of the time goes to the leaders of different families, half of which stop at each half of what is left."""
    rng, seeds = np.random.default_rng(seed), Seeds(seed)
    width = width or (12 if P.name == 'car' else 24)
    how = dict(model=model, inside=inside)
    reach = [rung * 2**k for k in range(most + 1)]
    bag, spent_new, spent_second, few = [], 0, 0, []
    done = {}  # island -> rungs that it has left behind

    def level(q):
        return max((k for k, n in enumerate(reach) if q.rounds >= n), default=-1)

    def promote():
        """The island that has earned its next rung, the highest first."""
        for k in range(most - 1, -1, -1):
            here = [q for q in bag if level(q) >= k]
            for cohort in (('new', 'child') if apart else (None,)):
                row = sorted((q for q in here if cohort is None or (q.born == 'new') == (cohort == 'new')), key=lambda q: q.story[min(reach[k], len(q.story)) - 1])
                go_on = row[:int(len(row) / eta)]
                if k < (99 if protect is True else int(protect)):
                    seen = set()
                    for q in row:
                        if P.family(q.kind) not in seen:
                            seen.add(P.family(q.kind))
                            go_on.append(q)
                for q in go_on:
                    if level(q) == k and id(q) not in taken and q.walk.spread >= 1.5e-3:
                        return q, reach[k + 1] - q.rounds
        return None
    try:
        first = list(hide)
        while len(first) < P.plans // 2:
            k = P.random(rng) if len(first) < 4 + len(hide) else strange(P, rng, first, 12)
            if k not in first:
                first.append(k)
        bag = fresh(P, clock, log, first, seeds, P.sigma[0], 'new', library=library)
        advance(P, clock, log, bag, rung, **how)
        while clock.spent < (1 - final) * clock.limit:
            jobs, taken, new = [], set(), []
            for _ in range(width):
                if spent_new < novel * clock.count:
                    k = strange(P, rng, [q.kind for q in bag] + new)
                    new.append(k)
                    spent_new += rung * P.many
                    continue
                q = None
                if spent_second < second * clock.count:  # a second look at a parked kind, drawn by lot
                    parked = [o for o in bag if id(o) not in taken and 0 <= level(o) < most - 2 and o.walk.spread >= 1.5e-3]
                    if parked:
                        o = parked[int(rng.integers(len(parked)))]
                        q = o, reach[level(o) + 1] - o.rounds
                        spent_second += q[1] * P.many
                q = q or promote()
                if q is None:
                    lead = leading(P, bag, leaders)
                    parent = lead[min(int(rng.exponential(max(len(lead) / 3, 1))), len(lead) - 1)]
                    for _ in range(20):
                        k = P.child(rng, parent.kind)
                        if all(k != o.kind for o in bag) and k not in new:
                            break
                    else:
                        k = P.random(rng)
                    u = P.carry(parent.kind, parent.best, k)
                    if u is None:
                        new.append(k)
                        continue
                    n = Island(k, u, P.sigma[2], P.many, seeds(), P.key(parent.kind))
                    n.tag = len(bag)
                    bag.append(n)
                    q = n, rung
                elif shrink:
                    renew(P, q[0], seeds())
                taken.add(id(q[0]))
                jobs.append(q)
                if q[0].born == 'new':
                    spent_new += q[1] * P.many if q[0].rounds <= reach[1] else 0
            if new:
                young = fresh(P, clock, log, new, seeds, P.sigma[0], 'new', tag=len(bag))
                bag += young
                jobs += [(q, rung) for q in young]
            advance(P, clock, log, [q for q, _ in jobs], [n for _, n in jobs], **how)
            if watch:
                watch(bag)
        few = leading(P, bag, 8)
        while True:
            left = clock.limit - clock.spent
            before, count = clock.spent, 0
            while clock.spent - before < (0.5 if len(few) > 1 else 1.0) * left:
                advance(P, clock, log, few, 10, **how)
                count += 1
                if all(q.walk.spread < 1.5e-3 for q in few):  # arrived: look round once more from where they stand
                    few = [again(P, q, seeds(), P.sigma[1]) for q in few]
                    bag += few
            few = leading(P, few, max(len(few) // 2, 1))
    except Over:
        pass
    return sorted({id(q): q for q in bag + few}.values(), key=lambda q: q.value)


def leading(P, bag, count):
    """The best of every family, best first, then the seconds of the families."""
    rows = sorted(bag, key=lambda q: q.value)
    seen, one, rest = set(), [], []
    for q in rows:
        if any(q.kind == o.kind for o in one + rest):
            continue
        (rest if P.family(q.kind) in seen else one).append(q)
        seen.add(P.family(q.kind))
    return (one + rest)[:count]


def sprinters(P, clock, log, seed, *, model=4, starts=3, rung=15):
    """The new way for the dragsters: ``starts`` random cars for every layout of the wheels, all for a short while; then the better half and the best of every layout go on for twice as long, and so on, until two layouts share what is left."""
    from .arena import Loose
    bag, going = [], []
    try:
        for n, kind in enumerate(list(P.kinds) * starts):
            value, u = P.start(kind, seed * 1000 + n, clock, log)
            q = Loose(P, kind, u, seed * 1000 + n, 'random', value)
            q.tag = n
            bag.append(q)
        going, turn = list(bag), rung
        while len(going) > 2:
            advance(P, clock, log, going, turn, still=2e-4, model=model)
            row = sorted(going, key=lambda q: q.value)
            going = row[:max(len(row) // 2, 2)]
            if len(going) >= len(P.kinds):
                going += [q for q in row if P.family(q.kind) not in {P.family(o.kind) for o in going} and q is min((o for o in row if o.kind == q.kind), key=lambda o: o.value)]
            turn *= 2
        while True:
            advance(P, clock, log, going, 100000, still=2e-4, model=model)
            new = []
            for q in going:  # arrived: once more from there, a little wider
                o = Loose(P, q.kind, q.best, seed * 1000 + 500 + len(bag) + len(new), 'random', q.value, sigma=0.015)
                o.seen, o.tag = q.seen, q.tag
                new.append(o)
            bag += new
            going = new
    except Over:
        pass
    return sorted(bag, key=lambda q: q.value)
