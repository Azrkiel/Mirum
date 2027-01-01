"""Cars that grow: from random plans with random numbers to a few that stand every check.

Engines come first: a search grows its own from random ones too (``motor.grow``), unless somebody brings his.

1. Random plans (which engine, one or two, where, who sits where, which wheels, a fan or none), each with its numbers searched for a while.
2. The best have children: another place for the engine, another engine, other seats, a fan added. A child starts from its parent's numbers. New random plans keep coming in. Weak ones go.
3. The best few of different kinds are searched for longer.
4. Their air is solved in 3D (``flow.py``), the quick estimate learns from what came out, and they are searched on with that. Only what stands there counts.

No car that exists is read here, neither as a start nor as a shape."""
from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, replace

import numpy as np

from . import motor
from .car import NAMES, PLACES, SEATS, Built, Plan, decode, encode
from .electric import MOTORS, PACKS
from .judge import judge


POWER = (800e3, 2600e3)  # W of all engines together


@dataclass(frozen=True)
class Brief:
    drive: str = 'petrol'  # petrol, hybrid or any
    fan: str = 'any'  # yes, no or any


@dataclass(eq=False)
class Grown:
    plan: Plan
    numbers: np.ndarray  # in the unit cube
    value: float
    born: str = 'random'
    tried: int = 0


def allowed(plan: Plan, brief: Brief) -> bool:
    kw = plan.engine.card['power'] * plan.engines
    if not POWER[0] < kw < POWER[1]:  # too weak for the speed, or more heat than two radiators can shed
        return False
    if plan.hybrid != (brief.drive == 'hybrid') and brief.drive != 'any':
        return False
    if plan.hybrid and plan.motors != 'gearbox' and (plan.drive == 'all' or plan.place in ('front', 'both')):  # motors at the wheels need the place of the engine or of the front differential
        return False
    if not plan.hybrid and (plan.motors, plan.pack) != ('front', 'back'):  # one petrol car, one plan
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
        plan = Plan(engines[int(rng.integers(len(engines)))], str(rng.choice(PLACES)), str(rng.choice(SEATS)), str(rng.choice(['rear', 'all'])), bool(rng.random() < 0.5), bool(rng.random() < 0.5))
        plan = replace(plan, hybrid=False) if brief.drive == 'petrol' else replace(plan, hybrid=True) if brief.drive == 'hybrid' else plan
        if plan.hybrid:
            plan = replace(plan, motors=str(rng.choice(MOTORS)), pack=str(rng.choice(PACKS)))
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
            new = replace(plan, seats=str(rng.choice(SEATS)))
        elif what == 'drive':
            new = replace(plan, drive='rear' if plan.drive == 'all' else 'all')
        elif what == 'fan':
            new = replace(plan, fan=not plan.fan)
        elif brief.drive == 'any':
            new = replace(plan, hybrid=not plan.hybrid, motors='gearbox' if not plan.hybrid and (plan.drive == 'all' or plan.place in ('front', 'both')) else 'front', pack='back')
        if new != plan and allowed(new, brief):
            return new
    return plan


def score(plan: Plan, u, fix=None) -> float:
    try:
        return judge(Built(plan, decode(u)), hasty=True, solved=fix)['value']
    except (ValueError, FloatingPointError, np.linalg.LinAlgError, ZeroDivisionError):
        return 1e6


def grow(task: tuple) -> Grown:
    """The numbers of one plan, searched for some generations."""
    from engines.evolve import Evolution
    plan, start, sigma, rounds, many, seed, born, *fix = task
    fix = fix[0] if fix else None
    np.seterr(all='ignore')
    rng = np.random.default_rng(seed)
    tried = 0
    if start is None:
        u = rng.random((2 * many, len(NAMES)))
        values = [score(plan, x, fix) for x in u]
        start, tried = u[int(np.argmin(values))], len(u)
    walk = Evolution(start, sigma=sigma, many=many, seed=seed)
    for _ in range(rounds):
        walk.tell(np.array([score(plan, x, fix) for x in walk.ask()]))
        tried += many
        if walk.spread < 1.5e-3:
            break
    best, value = walk.best, walk.value
    first = score(plan, start, fix)
    if first < value:
        best, value = start, first
    return Grown(plan, best, float(value), born, tried + 1)


EFFORT = {'quick': dict(plans=10, rounds=2, children=5, keep=4, first=25, later=25, last=80, many=16, finalists=2),
          'normal': dict(plans=28, rounds=4, children=12, keep=7, first=40, later=30, last=110, many=16, finalists=4),
          'deep': dict(plans=56, rounds=6, children=20, keep=10, first=60, later=50, last=250, many=20, finalists=6)}


def evolve(brief: Brief = Brief(), *, engines: list | None = None, effort: str = 'normal', seed: int = 0, workers: int | None = None, pool=None, say=lambda text: None, saved=lambda herd: None) -> dict:
    how, rng = EFFORT[effort], np.random.default_rng(seed)
    workers = workers or max(1, os.cpu_count() or 2)
    history, count, tried = [], [0], [0]

    def seeds():
        count[0] += 1
        return seed * 100003 + count[0]

    def go(tasks):
        out = []
        for g in pool.map(grow, tasks):
            tried[0] += g.tried
            out.append(g)
        return out
    with ProcessPoolExecutor(workers) if pool is None else nullcontext(pool) as pool:
        engines = engines or motor.grow(effort=effort, seed=seed, pool=pool, say=say)
        if brief.drive != 'petrol':
            say('Finding how much electricity their exhaust can make')
            engines = list(pool.map(motor.turbined, engines))
        plans = []
        for _ in range(100 * how['plans']):  # one engine alone allows only so many plans
            plan = random_plan(rng, brief, engines)
            if plan not in plans and len(plans) < how['plans']:
                plans.append(plan)
        say(f'{len(plans)} random plans')
        herd = go([(q, None, 0.25, how['first'], how['many'], seeds(), 'random') for q in plans])
        history.append(note(0, herd))
        herd = best_of(herd, how['keep'])
        saved(herd)
        say(f'{tried[0]:,} cars; best: {herd[0].plan.words()}, {herd[0].value:.1f}')
        for r in range(how['rounds']):
            tasks = [(g.plan, g.numbers, 0.09, how['later'], how['many'], seeds(), g.born) for g in herd]
            for k in range(how['children']):
                if k % 5 == 4:
                    tasks.append((random_plan(rng, brief, engines), None, 0.25, how['first'] + how['later'], how['many'], seeds(), 'random'))
                else:
                    parent = herd[min(int(rng.exponential(len(herd) / 3)), len(herd) - 1)]
                    tasks.append((child(rng, parent.plan, brief, engines), parent.numbers, 0.16, how['first'], how['many'], seeds(), parent.plan.words()))
            every = herd + go(tasks)
            history.append(note(r + 1, every))
            herd = best_of(every, how['keep'])
            saved(herd)
            say(f'Generation {r + 1}, {tried[0]:,} cars; best: {herd[0].plan.words()}, {herd[0].value:.1f}')
        few = go([(g.plan, g.numbers, 0.06, how['last'], how['many'], seeds(), g.born) for g in herd[:how['finalists']]])
        history.append(note(how['rounds'] + 1, few))
        few.sort(key=lambda g: g.value)
        saved(few)
    return {'finalists': few, 'herd': herd, 'history': history, 'tried': tried[0]}


def best_of(herd, keep):
    """The best, each plan once, and no more than two with the engine in the same place, so that the herd stays mixed."""
    out, seen = [], {}
    for g in sorted(herd, key=lambda g: g.value):
        family = (g.plan.place, g.plan.fan, g.plan.motors if g.plan.hybrid else '')
        if any(g.plan == o.plan for o in out) or seen.get(family, 0) >= 2:
            continue
        seen[family] = seen.get(family, 0) + 1
        out.append(g)
    return out[:keep]


def note(r, herd):
    return {'generation': r, 'herd': [{'plan': g.plan.words(), 'value': round(g.value, 2), 'from': g.born, 'tried': g.tried} for g in sorted(herd, key=lambda g: g.value)]}


# ---------------------------------------------------------------- the finalists, in 3D air

def lesson(car: Built, fast: bool, found: dict) -> tuple:
    """One 3D solution as the learned air takes it: (traits, drag, down, turn)."""
    from .learned import traits
    down = found['front'] + found['rear']
    return tuple(float(q) for q in traits(car, fast)), float(found['drag']), float(down), float(down / 2 - found['front'])


def _off(step: dict, fast: bool, extra: tuple) -> dict:
    """What the learned air is still off by for a car that was solved. The search keeps its doubt on top of that, since the next car is another one."""
    from .air import body
    likely, found = body(Built(step['plan'], decode(step['numbers'])), fast, extra=extra)['likely'], step['solved'][fast]
    return {k: float(found[k] - likely[k]) for k in ('drag', 'front', 'rear')}


# What can change under a finished skin: its 3D solution stays true
INSIDE = ('span', 'chord', 'above', 'lift', 'flap', 'lift_fast', 'flap_fast', 'fin', 'suck', 'suck_front', 'radiator', 'cooler', 'grille', 'front_disc', 'rear_disc', 'front_thick', 'rear_thick', 'stiff_front', 'stiff_rear', 'roll_front', 'ply', 'first', 'over', 'split', 'brake_air', 'motors_to', 'chill')
PACKED = ('motors', 'battery', 'harvest')  # these too with the battery under the knees; behind the seats a larger one pushes the engine and the tail back


def inside(plan: Plan) -> tuple:
    return INSIDE + (PACKED if not plan.hybrid or plan.pack == 'knees' else ())


def earned(plan, u, solved) -> np.ndarray:
    """The car without what does not help it. The search hardly feels a part that costs next to nothing, so each of these is taken away or made smaller on its own, and stays so when the car is no worse for it."""
    now, u = score(plan, u, solved), np.array(u, float)
    for name in ('fin', 'brake_air', 'chord', 'span', 'above', 'flap', 'flap_fast', 'battery', 'suck'):
        if name in PACKED and name not in inside(plan):
            continue
        k = NAMES.index(name)
        for share in (0.0, 0.25, 0.5, 0.75, 0.9):
            less = u.copy()
            less[k] *= share
            value = score(plan, less, solved)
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
    best = earned(plan, min((np.asarray(step['numbers'], float), whole(walk.best)), key=lambda u: score(plan, u, solved)), solved)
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


def _tuned(job):
    step, rounds, many, seed = job
    return tune(step, rounds=rounds, many=many, seed=seed)


def refine(grown: Grown, solver, *, pool, rounds=3, last=60, many=16, copies=3, seed=1, say=lambda text: None) -> dict:
    """One finalist: solved in 3D, set right under its skin for that air, searched on nearby with the learned air that now knows this solution too, solved again, and so on. ``solver(car, fast)`` gives ``flow.solve``'s answer.

    Returns the car with the best value that a 3D solution of that very car stands behind."""
    done, now, extra = [], grown, ()
    for r in range(rounds + 1):
        car = Built(now.plan, decode(now.numbers))
        solved = tuple(solver(car, fast) for fast in (False, True))
        extra += tuple(lesson(car, fast, q) for fast, q in zip((False, True), solved))
        true = judge(car, solved=solved)
        step = {'plan': now.plan, 'numbers': now.numbers, 'solved': solved, 'value': true['value'], 'believed': now.value, 'time': true['time'], 'top': true['top'], 'bad': true['bad'], 'misses': {k: round(m, 3) for k, m in true['misses'].items() if m > 0.001}}
        done.append(min(pool.map(_tuned, [(step, last, many, seed + 100 * r + k) for k in range(copies)]), key=lambda d: d['value']))
        say(f'{now.plan.words()}: in 3D air {true["value"]:.1f} (believed {now.value:.1f}), {done[-1]["value"]:.1f} with everything under the skin set for it')
        if r == rounds:
            break
        fixes = {id(d): tuple({'extra': extra, 'off': _off(d, fast, extra)} for fast in (False, True)) for d in done}
        starts = sorted(done, key=lambda d: d['value'])[:2]  # from the best, and from the one after it
        tasks = [(q['plan'], q['numbers'], 0.05 / (1 + 0.5 * r), last, many, seed * 977 + 31 * r + k, grown.born, fixes[id(q)]) for k in range(copies) for q in (starts[k % len(starts)],)]
        found = list(pool.map(grow, tasks))
        now = min(found, key=lambda g: g.value)
    best = stiffened(min(done, key=lambda d: d['value']))
    return {**best, 'steps': done, 'born': grown.born}
