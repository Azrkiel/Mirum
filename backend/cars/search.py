"""Cars that grow: from random plans with random numbers to a few that stand every check.

Engines come first: a search grows its own from random ones too (``motor.grow``), unless somebody brings his.

1. Random plans (which engine, one or two, where, who sits where, which wheels, a fan or none), each with its numbers searched for a while.
2. They climb a ladder (``evolution.ladder``). The best have children: another place for the engine, another engine, other seats, a fan added. A child starts from its parent's numbers. A third of all cars goes to plans unlike any before. Weak plans are parked, never dropped.
3. The leaders of different families are searched for longer.
4. The leaders, all of different families, get a short 3D solution of their air and are judged on a harder day too. A few go on.
5. Their air is solved in 3D for longer (``flow.py``), the quick estimate learns from what came out, and they are searched on with that. Only what stands there counts.

No car that exists is read here, neither as a start nor as a shape."""
from __future__ import annotations

import json
import os
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import numpy as np

from evolution.early import ERRORS, sift
from evolution.islands import Island, work
from evolution.ladder import Ladder, Rules, leading
from evolution.log import Log, Scored

from . import motor
from .car import ALONE, NAMES, OPEN, PLACES, SEATS, Built, Plan, decode, encode
from .electric import MOTORS, PACKS
from .judge import HARDER, STAGES, Trial, counts, judge


POWER = (800e3, 2600e3)  # W of all engines together


@dataclass(frozen=True)
class Brief:
    drive: str = 'petrol'  # petrol, hybrid or any
    fan: str = 'any'  # yes, no or any
    tyres: str = 'car'  # what every car of the search stands on: one of ``tyres.MAKES``
    carbon: bool = False  # and these two as in ``Plan``
    straight: bool = False
    race: bool = False  # the same; and one seat alone is among its seats
    passenger: bool = False  # the same; and then never one seat alone

    @property
    def seats(self) -> tuple:
        return (*SEATS, ALONE) if self.race and not self.passenger else SEATS


@dataclass(eq=False)
class Grown:
    plan: Plan
    numbers: np.ndarray  # in the unit cube
    value: float
    born: str = 'random'
    tried: int = 0


def allowed(plan: Plan, brief: Brief) -> bool:
    if any(getattr(plan, k) != getattr(brief, k) for k in ('tyres', 'carbon', 'straight', 'race', 'passenger')) or plan.seats not in brief.seats:
        return False
    kw = plan.engine.card['power'] * plan.engines
    if not POWER[0] < kw < POWER[1]:  # too weak for the speed, or more heat than two radiators can shed
        return False
    if plan.hybrid != (brief.drive == 'hybrid') and brief.drive != 'any':
        return False
    if plan.hybrid and plan.motors != 'gearbox' and (plan.drive == 'all' or plan.place in ('front', 'both')):  # motors at the wheels need the place of the engine or of the front differential
        return False
    if not plan.hybrid and (plan.motors, plan.pack) != ('front', 'back'):  # one petrol car, one plan
        return False
    if plan.dam != (plan.fan and plan.race):  # without the wall the wind lifts the nose by more than the wall weighs
        return False
    if plan.place == 'both' and plan.drive != 'all':
        return False
    return brief.fan == 'any' or plan.fan == (brief.fan == 'yes')


def strong(engines: list, count: int) -> list:
    """Those of which ``count`` together give a car its power."""
    return [e for e in engines if POWER[0] < e.card['power'] * count < POWER[1]]


def random_plan(rng, brief: Brief, engines: list) -> Plan:
    if not strong(engines, 1) + strong(engines, 2):
        raise ValueError(f'No engine here gives a car its power: {POWER[0] / 1e3:.0f} to {POWER[1] / 1e3:.0f} kW from one of them or from two')
    while True:
        plan = Plan(engines[int(rng.integers(len(engines)))], str(rng.choice(PLACES)), str(rng.choice(brief.seats)), str(rng.choice(['rear', 'all'])), bool(rng.random() < 0.5), bool(rng.random() < 0.5), tyres=brief.tyres, carbon=brief.carbon, straight=brief.straight, race=brief.race)
        plan = replace(plan, hybrid=False) if brief.drive == 'petrol' else replace(plan, hybrid=True) if brief.drive == 'hybrid' else plan
        if plan.hybrid:
            plan = replace(plan, motors=str(rng.choice(MOTORS)), pack=str(rng.choice(PACKS)))
        if brief.race and plan.fan:
            plan = replace(plan, dam=True)
        plan = replace(plan, passenger=brief.passenger)
        if allowed(plan, brief):
            return plan


def child(rng, plan: Plan, brief: Brief, engines: list) -> Plan:
    for _ in range(300):
        what = rng.choice(['engine', 'engine', 'place', 'place', 'seats', 'drive', 'fan', 'hybrid', *(['motors', 'motors', 'pack'] if plan.hybrid else [])])
        new = plan
        if what == 'engine':
            new = replace(plan, engine=engines[int(rng.integers(len(engines)))])
        elif what == 'place':
            new = replace(plan, place=str(rng.choice(PLACES)))
            if new.engines != plan.engines:  # one engine becomes two smaller ones, or the other way round
                fits = strong(engines, new.engines)
                if not fits:
                    continue
                new = replace(new, engine=fits[int(rng.integers(len(fits)))])
            if new.place == 'both':
                new = replace(new, drive='all')
            if new.hybrid and new.place in ('front', 'both'):  # no room for motors at those wheels
                new = replace(new, motors='gearbox')
        elif what == 'motors':
            new = replace(plan, motors=str(rng.choice(MOTORS)))
        elif what == 'pack':
            new = replace(plan, pack=str(rng.choice(PACKS)))
        elif what == 'seats':
            new = replace(plan, seats=str(rng.choice(brief.seats)))
        elif what == 'drive':
            new = replace(plan, drive='rear' if plan.drive == 'all' else 'all')
        elif what == 'fan':
            new = replace(plan, fan=not plan.fan, dam=brief.race and not plan.fan)
        elif brief.drive == 'any':
            new = replace(plan, hybrid=not plan.hybrid, motors='gearbox' if not plan.hybrid and (plan.drive == 'all' or plan.place in ('front', 'both')) else 'front', pack='back')
        if new != plan and allowed(new, brief):
            return new
    return plan


def score(plan: Plan, u, fix=None, whole=False) -> float:
    """``whole``: to the end even when parts don't fit."""
    try:
        return judge(Built(plan, decode(u)), hasty=not whole, solved=fix)['value']
    except ERRORS:
        return 1e6


def grow(task: tuple) -> Grown:
    """The numbers of one plan, searched for some generations. ``fix``: what 3D air said about the car that it starts from."""
    plan, start, sigma, rounds, many, seed, born, *fix = task
    problem = Cars(solved=fix[0] if fix else None, many=many)
    q = Island(0, plan, born, seed, sigma, start=np.asarray(start, float))
    first = score(plan, start, problem.solved)
    work((problem, [(q, rounds, 0.0)], None, None))
    best, value = (q.best, q.value) if q.value < first else (np.asarray(start, float), first)
    return Grown(plan, best, float(value), born, q.tried + 1)


class Cars:
    """What ``evolution.ladder`` asks of a problem, for cars. A kind is a ``Plan``."""
    name, checks, impossible, guess = 'car', len(STAGES), 1e5, True
    rules = Rules()

    def __init__(self, brief: Brief | None = None, engines: list | None = None, *, solved=None, many: int = 16):
        self.brief, self.engines, self.solved, self.many, self.starts = brief or Brief(), engines or [], solved, many, 2 * many

    def __getstate__(self):
        return {**vars(self), 'engines': []}  # a worker gets its engine with the plan

    def random(self, rng) -> Plan:
        return random_plan(rng, self.brief, self.engines)

    def child(self, rng, plan: Plan) -> Plan:
        return child(rng, plan, self.brief, self.engines)

    def key(self, plan: Plan) -> str:
        return plan.words()

    def family(self, plan: Plan) -> tuple:
        return plan.place, plan.fan, plan.dam, plan.motors if plan.hybrid else ''

    def traits(self, plan: Plan) -> dict:
        """What a plan is made of, so that two can be held against each other."""
        return {'engine': plan.engine.key, 'cylinders': plan.engine.card['cylinders'] // 4, 'place': plan.place, 'seats': plan.seats, 'drive': plan.drive, 'fan': plan.fan, 'dam': plan.dam, 'motors': plan.motors if plan.hybrid else '-', 'pack': plan.pack if plan.hybrid else '-'}

    def carry(self, parent: Plan, numbers, plan: Plan):
        """A child starts from its parent's numbers."""
        return numbers

    def random_points(self, plan: Plan, rng, library=None) -> np.ndarray:
        """``library``: numbers of cars from earlier searches; half of the random ones give way to some of those."""
        u = rng.random((self.starts, len(NAMES)))
        rows = [n for n in library or () if len(n) == len(NAMES)]
        if rows:
            pick = rng.permutation(len(rows))[:len(u) // 2]
            u[:len(pick)] = np.array(rows, float)[pick]
        return u

    def trial(self, plan: Plan, u) -> Trial:
        return Trial(Built(plan, decode(u)), hasty=True, solved=self.solved)

    def score(self, tasks) -> list:
        out = []
        for plan, points, need in tasks:
            cars = [self.trial(plan, u) for u in points]
            out.append(Scored(sift(cars, need), np.array([q.stage for q in cars]), [q.miss for q in cars], [q.goals for q in cars]))
        return out

    def tell(self, value: float) -> str:
        return f'{value:.1f}'

    def record(self, plan: Plan) -> dict:
        return {**asdict(replace(plan, engine=None)), 'engine': plan.engine.key}

    def read(self, data: dict) -> Plan:
        known = {e.key: e for e in self.engines}
        if data['engine'] not in known:
            raise ValueError(f'The engine {data["engine"]} of that search is missing')
        return Plan(**{**data, 'engine': known[data['engine']]})


EFFORT = {'quick': dict(designs=15_000, first=10, heats=((5, 0.5), (2, 0.5)), finalists=2), 'normal': dict(designs=80_000, first=14, heats=((10, 0.4), (5, 0.3), (4, 0.3)), finalists=4), 'deep': dict(designs=400_000, first=28, heats=((16, 0.4), (10, 0.3), (6, 0.3)), finalists=6)}


def evolve(brief: Brief = Brief(), *, engines: list | None = None, effort: str = 'normal', seed: int = 0, workers: int | None = None, pool=None, say=lambda text: None, saved=lambda ladder: None, designs: int | None = None, keep: Path | None = None, library=None, plans=(), begins=(), rules: Rules | None = None, go_on: bool = False, solved=None) -> dict:
    """The search for the best cars on the quick score. Same brief, engines, effort and seed give the same cars on every computer with up to 15 cores.

    ``designs``: how many to score, in place of what ``effort`` says. ``keep``: a folder for every design and for the search itself; with ``go_on`` the search in that folder is taken up again for so many designs more.
    ``library``: numbers of cars from earlier searches to begin near, ``plans``: some to put among the random ones, ``begins``: the numbers that each of these starts from. ``solved``: as ``judge`` takes it, for every car: what the learned air is off by."""
    how = EFFORT[effort]
    workers = workers or max(1, os.cpu_count() or 2)
    with ProcessPoolExecutor(workers) if pool is None else nullcontext(pool) as pool:
        engines = engines or motor.grow(effort=effort, seed=seed, pool=pool, say=say)
        if brief.drive != 'petrol':
            say('Finding how much electricity their exhaust can make')
            engines = list(pool.map(motor.turbined, engines))
        if brief.straight:
            engines = list(pool.map(motor.piped, engines))
        problem, log = Cars(brief, engines, solved=solved), Log(keep)
        designs = designs or how['designs']
        if go_on:
            kept = Path(keep) / 'ranges.json'
            if not kept.is_file() or {n: tuple(r) for n, r in json.loads(kept.read_text(encoding='utf-8')).items()} != {r[0]: r[1:3] for r in OPEN}:
                raise ValueError('That search was made when the numbers of a car had other ranges. Begin a new one near its cars instead (--near)')
            ladder = Ladder.read(keep, problem, budget=designs, log=log, library=library)
        else:
            ladder = Ladder(problem, budget=designs, seed=seed, rules=rules or replace(Cars.rules, first=how['first'], heats=how['heats']), log=log, library=library, kinds=plans, begins=begins)

        def note(ladder):
            if keep:
                ladder.save(keep)
                (Path(keep) / 'ranges.json').write_text(json.dumps({r[0]: r[1:3] for r in OPEN}) + '\n', encoding='utf-8')  # the numbers of the log are shares of these
            saved(ladder)
        few = ladder.climb(pool, say=say, saved=note)
    grown = {q.number: Grown(q.kind, q.best, q.value, q.born, q.tried) for q in ladder.bag if np.isfinite(q.value)}
    return {'finalists': [grown[q.number] for q in few[:how['finalists']]], 'leaders': [grown[q.number] for q in leading(problem, ladder.bag, 10)], 'herd': sorted(grown.values(), key=lambda g: g.value), 'history': ladder.history, 'tried': log.count, 'ladder': ladder, 'front': ladder.front.rows()}


def limited(plan, airs):
    """A car as ``evolution.slopes`` takes it: numbers -> (the time, every limit in each of these airs)."""
    names, sizes = None, None

    def counted(miss):
        return counts(miss) if miss > 0 else float(max(miss, -1e3))

    def one(u, solved):
        nonlocal names, sizes
        try:
            q = judge(Built(plan, decode(u)), solved=solved)
        except ERRORS:
            return None
        if not np.isfinite(q['time']):
            return None
        whole, pieces = {k: counted(v) for k, v in q['misses'].items() if k not in q['pieces']}, q['pieces']
        if names is None:
            names, sizes = list(whole), {k: len(v) for k, v in pieces.items()}
        new = max((v for k, v in whole.items() if k not in names), default=-1.0)  # limits that the car at the start didn't have
        return q['time'], np.concatenate([[whole.get(k, -1.0) for k in names], [max(new, -0.05)], *(pieces[k] for k in sizes)])

    def judged(u):
        found = [one(u, solved) for solved in airs]
        return None if any(q is None for q in found) else (max(q[0] for q in found), np.concatenate([q[1] for q in found]))
    return judged


def slid(task: tuple) -> Grown:
    """One car taken down the slopes of its value, along its limits: ``evolution.slopes``. ``task``: (plan, numbers, solved, rounds, born), and how far from the start any number may go."""
    from evolution import slopes
    np.seterr(all='ignore')
    plan, start, solved, rounds, born, *within = task
    first = score(plan, start, solved, whole=True)
    try:
        found = slopes.down(limited(plan, [solved]), start, rounds=rounds, again=0, within=within[0] if within else 1.0)
    except ValueError:  # it has no air or no room: nothing to follow
        return Grown(plan, np.asarray(start, float), first, born, 1)
    value = score(plan, found['numbers'], solved, whole=True)
    return Grown(plan, found['numbers'], value, born, found['tried']) if value < first else Grown(plan, np.asarray(start, float), first, born, found['tried'])


# ---------------------------------------------------------------- the finalists, in 3D air

def lesson(car: Built, fast: bool, found: dict) -> tuple:
    """One 3D solution as the learned air takes it: (traits, drag, down, turn, whether skirts and a wall kept the wind from under it)."""
    from .air import walled
    from .learned import shut_traits, traits
    down = found['front'] + found['rear']
    return tuple(float(q) for q in (shut_traits(car) if walled(car, fast) else traits(car, fast))), float(found['drag']), float(down), float(down / 2 - found['front']), walled(car, fast)


def _off(step: dict, fast: bool, extra: tuple) -> dict:
    """What the learned air is still off by for a car that was solved. The search keeps its doubt on top of that, since the next car is another one."""
    from .air import body
    likely, found = body(Built(step['plan'], decode(step['numbers'])), fast, extra=extra)['likely'], step['solved'][fast]
    return {k: float(found[k] - likely[k]) for k in ('drag', 'front', 'rear')}


# What can change under a finished skin: its 3D solution stays true
INSIDE = ('span', 'chord', 'above', 'lift', 'flap', 'lift_fast', 'flap_fast', 'fin', 'suck', 'suck_front', 'radiator', 'cooler', 'grille', 'front_disc', 'rear_disc', 'front_thick', 'rear_thick', 'stiff_front', 'stiff_rear', 'roll_front', 'ply', 'first', 'over', 'split', 'brake_air', 'motors_to', 'chill')
PACKED = ('motors', 'battery', 'harvest')  # these too with the battery under the knees; behind the seats a larger one pushes the engine and the tail back

TURBOS = ('small_turbines', 'shaft_motor', 'shaft_back', 'shaft_hold')


def inside(plan: Plan) -> tuple:
    return INSIDE + (PACKED if not plan.hybrid or plan.pack == 'knees' else ()) + (TURBOS if plan.hybrid and plan.lag else ())


def earned(plan, u, solved) -> np.ndarray:
    """The car without what does not help it. The search hardly feels a part that costs next to nothing, so each of these is taken away or made smaller on its own, and stays so when the car is no worse for it."""
    now, u = score(plan, u, solved, whole=True), np.array(u, float)
    for name in ('fin', 'brake_air', 'chord', 'span', 'above', 'flap', 'flap_fast', 'battery', 'suck'):
        if name in PACKED and name not in inside(plan):
            continue
        k = NAMES.index(name)
        for share in (0.0, 0.25, 0.5, 0.75, 0.9):
            less = u.copy()
            less[k] *= share
            value = score(plan, less, solved, whole=True)
            if value <= now + 0.02:  # s; what is not worth two hundredths is not worth a part
                now, u = value, less
                break
    return u


def tune(step: dict, *, rounds=80, many=16, seed=0) -> dict:
    """The last word on a solved car: wing, flaps, fan, brakes, cooling, springs and gears set for the air that the 3D solution found, with the shape left alone."""
    from engines.evolve import Evolution
    np.seterr(all='ignore')
    plan, solved = step['plan'], tuple(step['solved'])
    k = np.array([NAMES.index(n) for n in inside(plan)])

    def whole(x):
        u = np.array(step['numbers'], float)
        u[k] = x
        return u
    walk = Evolution(np.asarray(step['numbers'], float)[k], sigma=0.05, many=many, seed=seed)
    for _ in range(rounds):
        walk.tell(np.array([score(plan, whole(x), solved) for x in walk.ask()]))
    best = earned(plan, min((np.asarray(step['numbers'], float), whole(walk.best)), key=lambda u: score(plan, u, solved, whole=True)), solved)
    q = judge(Built(plan, decode(best)), solved=solved)
    return {**step, 'numbers': best, 'value': q['value'], 'time': q['time'], 'top': q['top'], 'bad': q['bad'], 'misses': {n: round(m, 3) for n, m in q['misses'].items() if m > 0.001}}


def stiffened(step: dict) -> dict:
    """The quick rule for the tub is some 10 % off either way. So finite elements have the last word, and the tub gets the carbon that they ask for."""
    from .judge import LIMITS
    from .shells import twist
    k, u, solved = NAMES.index('ply'), np.array(step['numbers'], float), step.get('solved') and tuple(step['solved'])
    for _ in range(4):
        found = twist(Built(step['plan'], decode(u)))['stiff']
        if found >= LIMITS['stiff'] or u[k] >= 1:
            break
        v = decode(u)
        v['ply'] *= 1.01 * LIMITS['stiff'] / found
        u[k] = min(encode(v)[k], 1.0)
    q = judge(Built(step['plan'], decode(u)), solved=solved)
    return {**step, 'numbers': u, 'value': q['value'], 'time': q['time'], 'top': q['top'], 'bad': q['bad'], 'misses': {n: round(m, 3) for n, m in q['misses'].items() if m > 0.001}}


def _sorted(job) -> dict:
    """One leader set right under its skin for its short 3D air, and judged as it is and on a harder day."""
    plan, numbers, solved, rounds, many, seed = job
    step = {'plan': plan, 'numbers': numbers, 'solved': solved}
    if solved:
        step = tune(step, rounds=rounds, many=many, seed=seed)
    car = Built(plan, decode(step['numbers']))
    return {**step, 'value': judge(car, solved=solved)['value'], 'harder': judge(car, solved=solved, harder=HARDER)['value']}


def qualify(leaders: list, solver, keep: int, *, pool, rounds=30, many=16, seed=1, say=lambda text: None) -> tuple[list, list]:
    """Which of a search's leaders go on to the long 3D air: (those, what came out for every one).

    The quick air is too unsure to choose between leaders: any of some eight in ten could be the best. So each gets a short 3D solution, a third of the time of a long one and good enough to sort by, and is set right under its skin for it.
    Half of the places go by the value on the day that the car was designed for, half by the value with less grip, less power and worse air (``judge.HARDER``), since another car often wins then. ``solver(car, fast, short=True)``; None: the quick air has the word."""
    jobs = []
    for k, g in enumerate(leaders):
        car = Built(g.plan, decode(g.numbers))
        jobs.append((g.plan, g.numbers, tuple(solver(car, fast, short=True) for fast in (False, True)) if solver else None, rounds, many, seed + k))
    rows = [{**found, 'believed': g.value, 'born': g.born, 'tried': g.tried} for g, found in zip(leaders, pool.map(_sorted, jobs))]
    order, chosen = [sorted(range(len(rows)), key=lambda k: rows[k][by]) for by in ('value', 'harder')], []
    for k in (k for pair in zip(*order) for k in pair):
        if k not in chosen and len(chosen) < keep:
            chosen.append(k)
    for k, row in enumerate(rows):
        row['goes on'] = k in chosen
        say(f'{row["plan"].words()}: {row["value"]:.1f} in {"short 3D" if solver else "quick"} air (believed {row["believed"]:.1f}), {row["harder"]:.0f} on a harder day' + (', goes on' if k in chosen else ', parked'))
    return [Grown(rows[k]['plan'], rows[k]['numbers'], rows[k]['value'], rows[k]['born'], rows[k]['tried']) for k in chosen], rows


def _tuned(job):
    """Random steps, and then down the slopes along the limits: with so many limits in the way random steps alone stop a second or two short of it, each time somewhere else, and then one shape can't be told from the next."""
    step, rounds, many, seed = job
    step = tune(step, rounds=rounds, many=many, seed=seed)
    try:
        better = _sunk(step, [tuple(step['solved'])], 10)
    except ValueError:  # no air or no room: nothing to follow
        return step
    return step if better['value'] >= step['value'] else {**step, **{k: better[k] for k in ('numbers', 'value')}, **_told(step['plan'], better['numbers'], tuple(step['solved']))}


def _told(plan, u, solved) -> dict:
    q = judge(Built(plan, decode(u)), solved=solved)
    return {'time': q['time'], 'top': q['top'], 'bad': q['bad'], 'misses': {n: round(m, 3) for n, m in q['misses'].items() if m > 0.001}}


def _sunk(step: dict, airs: list, rounds: int) -> dict:
    """What sits under the skin, taken down its slopes along the limits in every one of these airs."""
    from evolution import slopes
    np.seterr(all='ignore')
    plan, u = step['plan'], np.asarray(step['numbers'], float)

    def hardest(u):
        return max(score(plan, u, solved, whole=True) for solved in airs)
    found = slopes.down(limited(plan, airs), u, rounds=rounds, again=0, free=np.isin(NAMES, inside(plan)))['numbers']
    best = min((u, found), key=hardest)
    return {**step, 'numbers': best, 'value': hardest(best)}


SPARE = {'drag': 0.01, 'front': -0.04, 'rear': -0.04}  # m2 at top speed: three solutions of nearly the same car differ by so much, so a finalist keeps its limits with that against it


def spared(found: dict, fast: bool) -> dict:
    """A 3D solution as a finalist is held to it."""
    return {**found, **{k: found[k] + SPARE[k] for k in SPARE}} if fast else found


def unsure(found) -> list:
    """The air of a finalist as it was found, and two others that it could as well be at top speed: less downforce at both ends, and more in front with less behind, which a car that has to run straight likes least."""
    slow, fast = found
    return [(slow, fast), (slow, spared(fast, True)), (slow, {**fast, 'front': fast['front'] - SPARE['front'], 'rear': fast['rear'] + SPARE['rear']})]


def steady(step: dict, *, rounds=16) -> dict:
    """What sits under the skin of a finalist, set for every air that it could have (``unsure``) and not for one answer alone: down the slopes, along the limits in all of them."""
    return _sunk(step, unsure(step['found']), rounds)


AWAKE = ({'small_turbines': 0.06, 'shaft_motor': 40.0, 'shaft_back': 0.5, 'shaft_hold': 0.65}, {'small_turbines': 0.25, 'shaft_motor': 0.0, 'shaft_back': 0.0, 'shaft_hold': 0.0})  # where the turbochargers of a finalist begin: with motors on their shafts, and with smaller turbines alone


def _begun(job) -> dict:
    step, rounds, start = job
    u = np.array(step['numbers'], float)
    for name, value in start.items():
        k = NAMES.index(name)
        u[k] = (value - OPEN[k][1]) / (OPEN[k][2] - OPEN[k][1])
    return steady({**step, 'numbers': u}, rounds=rounds)


def waiting(step: dict, *, pool=None, rounds=12) -> dict:
    """A hybrid finalist whose laps from now on wait for its turbochargers (``turbo``): turbines, motors on their shafts and all else under the skin are set for that, from every start of ``AWAKE``. Its time gets longer by what the search had left out.
    Only finalists get this, since a lap takes some fifty times as long with it."""
    plan = replace(step['plan'], lag=True, engine=motor.mapped(step['plan'].engine))
    found = list((pool.map if pool else map)(_begun, [({**step, 'plan': plan}, rounds, start) for start in AWAKE]))
    return min(found, key=lambda q: q['value'])


def slide(herd: list, *, pool, solved=None, count=32, rounds=14, say=lambda text: None) -> list:
    """The best car of every kind that a search has tried, the parked ones too, each taken down the slopes along its limits. Random steps leave nearly every kind well short of its best, so their order only counts after this.
    ``herd``: every ``Grown`` of the search."""
    kinds = []
    for g in sorted(herd, key=lambda g: g.value):
        if len(kinds) < count and all(g.plan != k.plan for k in kinds):
            kinds.append(g)
    out = []
    for g, now in zip(kinds, pool.map(slid, [(g.plan, g.numbers, solved, rounds, g.born) for g in kinds])):
        out.append(replace(now, tried=g.tried + now.tried))
        say(f'{g.plan.words()}: {g.value:.1f}, {now.value:.1f} down its slopes')
    return sorted(out, key=lambda g: g.value)


def refine(grown: Grown, solver, *, pool, rounds=3, last=40, many=16, copies=4, slopes=10, near=0.12, lessons: list | None = None, seed=1, lag=False, say=lambda text: None) -> dict:
    """One finalist, in steps that the learned air can be trusted for. Solved in 3D on the track and at top speed, set right under its skin for that air, then taken down its slopes with the learned air that now knows this solution too, no number further than ``near`` of its range from the best car so far. The car that comes out is solved next.
    If it is better, the next step may be longer, and if it is not, half as long: the learned air is good near what was solved and nowhere else.

    ``solver(car, fast)`` gives ``flow.solve``'s answer. ``lessons``: what was solved of other cars, as ``lesson`` gives it; what is solved here is added. ``lag``: see ``waiting``. Returns the car with the best value that a 3D solution of that very car stands behind."""
    lessons, done, now = [] if lessons is None else lessons, [], grown
    for r in range(rounds + 1):
        car = Built(now.plan, decode(now.numbers))
        found = tuple(solver(car, fast) for fast in (False, True))
        lessons += [lesson(car, fast, q) for fast, q in zip((False, True), found)]
        solved = tuple(spared(q, fast) for fast, q in zip((False, True), found))
        true = judge(car, solved=solved)
        step = {'plan': now.plan, 'numbers': now.numbers, 'solved': solved, 'found': found, 'value': true['value'], 'believed': now.value, 'time': true['time'], 'top': true['top'], 'bad': true['bad'], 'misses': {k: round(m, 3) for k, m in true['misses'].items() if m > 0.001}}
        best = min(done, key=lambda d: d['value'], default=None)
        done.append(min(pool.map(_tuned, [(step, last, many, seed + 100 * r + k) for k in range(copies)]), key=lambda d: d['value']))
        say(f'{now.plan.words()}: in 3D air {true["value"]:.1f} (believed {now.value:.1f}), {done[-1]["value"]:.1f} with everything under the skin set for it')
        if best is not None:
            near = min(1.5 * near, 0.4) if done[-1]['value'] < best['value'] else near / 2
        if r == rounds:
            break
        best = min(done, key=lambda d: d['value'])
        extra = tuple(lessons)
        tasks = [(best['plan'], best['numbers'], tuple({'extra': extra, 'off': _off(best, fast, extra), 'doubt': doubt} for fast in (False, True)), slopes, grown.born, way) for way, doubt in ((near, 0.3), (near, 0.6), (near / 2, 0.3), (2 * near, 0.3))]
        found = list(pool.map(slid, tasks))
        least = min(found, key=lambda g: g.value)
        now = least if found[0].value > least.value + 2 else found[0]  # a step of the length that has proved itself, unless another keeps a limit that this one can't
    best = min(done, key=lambda d: d['value'])
    if lag and best['plan'].hybrid and best['plan'].engine.card['turbo']:
        best = waiting(best, pool=pool, rounds=slopes)
        say(f'{best["plan"].words()}: {best["value"]:.1f} when its laps wait for the turbochargers')
    best = stiffened({**steady(best, rounds=2 * slopes), 'solved': best['found']})
    return {**best, 'steps': done, 'born': grown.born}
