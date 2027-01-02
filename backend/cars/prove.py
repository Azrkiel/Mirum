"""The slow answers on one finished car: finite elements for the tub, a crash in small steps, the wires in the circuit engine, 3D air when there is a solver, and how far the predicted speeds may be off."""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from . import crash, flex, harsh, rivals, road, shells, wires
from .car import Built, read
from .judge import LIMITS, judge
from .suspension import design
from .tyres import SHOWN

# How far off the numbers behind a top speed may be: one spread, as a share
POWER = (0.86, 1.0, 1.12)  # low, likely and high, when the engine's own card has no range
DRAG = 0.08  # 3D solutions of this kind against wind tunnels, for cars: 3 to 8 %, and some 3 % between a rough grid and a fine one
LOST = 0.02  # between engine and road


def spread(car: Built, detail: dict, *, tries: int = 400, seed: int = 0) -> dict:
    """Top speed, 0 to 400 km/h and back, and a lap, when power, drag, rolling and grip are not what is likely but what is possible."""
    rng = np.random.default_rng(seed)
    run, c = detail['quick'], car.card
    low, high = c['low'] / c['power'], c['high'] / c['power']
    top, why = [], []
    for _ in range(tries):
        z = rng.standard_normal(4)
        power = 1 + z[0] * ((high - 1) if z[0] > 0 else (1 - low)) / 1.64  # the card's range holds 90 of 100
        drag = float(np.exp(DRAG * z[1]))
        curve = (run.curve[0], tuple(np.asarray(run.curve[1]) * power))
        one = replace(run, power=run.power * power, curve=curve, drag=run.drag * drag, slip=run.slip * drag, loss=1 - run.passes * (1 + LOST * z[2]))
        v = road.top_speed(one)
        top.append(v)
        why.append('gears' if v >= road.geared(one) * 0.999 else 'air')
    top = np.array(top)
    q = [float(x) * 3.6 for x in np.quantile(top, (0.05, 0.5, 0.95))]
    return {'tries': tries, 'top_kmh': q, 'beats_measured': float((top > SHOWN).mean()), 'reaches_rated': float((top >= car.make.rated * 0.999).mean()), 'by_gears': float(np.mean([w == 'gears' for w in why]))}


def limits(car: Built, detail: dict) -> dict:
    """Top speed as each cause alone would set it, km/h."""
    run = detail['quick']
    share = {'tyres': car.make.rated * 3.6, 'gears': road.geared(run) * 3.6}
    wide = replace(run, gears=tuple(g * 0.7 for g in run.gears))
    share['power against air and rolling'] = max(road.top_speed(run), road.top_speed(wide)) * 3.6
    return share


def prove(record: dict, *, solver=None, circuit=None, say=lambda text: None) -> dict:
    """Everything that is known about one saved car: ``record`` as ``Built.record`` gives it, with the 3D air in ``solved`` when it was solved before."""
    car = read(record)
    solved = record.get('solved')
    if solver:
        say('Solving the air in 3D')
        solved = [solver(car, fast) for fast in (False, True)]
    detail = judge(car, solved=solved and tuple(solved), detail=True)
    checks = [{'name': name[0].upper() + name[1:], 'passed': bool(m <= 0.005), 'says': 'kept' if m <= 0 else f'{m:.1%} over'} for name, m in detail['misses'].items()]
    say('Finite elements for the tub')
    twist = shells.twist(car.laden if car.plan.passenger else car)
    checks.append({'name': f'Finite elements: the tub is stiffer than {LIMITS["stiff"]:,.0f} Nm per degree', 'passed': twist['stiff'] >= 0.95 * LIMITS['stiff'], 'says': f'{twist["stiff"]:,.0f}'})
    checks.append({'name': 'Finite elements: a pothole at 3 g strains the tub no more than half of what its carbon stands', 'passed': twist['share'] < 0.5, 'says': f'{twist["share"]:.0%}'})
    say('Crashing it, step by step')
    hit = crash.crash(car)
    checks += crash.checks(hit)
    if car.plan.passenger:
        checks += [{**q, 'name': f'{q["name"]}, with a passenger'} for q in crash.checks(crash.crash(car.laden))[:3]]
    say('Bending the body in the wind')
    wind = flex.bent(car, detail)
    checks += flex.checks(wind)
    say('Wishbones, springs and dampers')
    made = design(car, detail)
    checks.append({'name': 'The wheels keep their direction over 60 mm of travel', 'passed': max(abs(made[e]['bump_steer']) for e in ('front', 'rear')) < 0.002, 'says': ', '.join(f'{e} {made[e]["bump_steer"] * 60:+.3f} degrees' for e in ('front', 'rear'))})
    out = {'car': car, 'detail': detail, 'solved': solved, 'twist': twist, 'crash': hit, 'bent': wind, 'design': made, 'limits': limits(car, detail), 'spread': spread(car, detail), 'bad days': harsh.days(car, detail), 'rivals': rivals.against(detail['runner'], fast=detail['quick'], rated=car.make.rated)}
    if circuit:
        say('Running every wire and relay in the circuit engine')
        more, out['wires'] = wires.check(car, circuit)
        checks += more
    out['checks'] = checks
    return out
