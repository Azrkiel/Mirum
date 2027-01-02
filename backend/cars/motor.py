"""An engine as the car sees it: room, weight, power over speed, heat, air, fuel and electricity. Worked out by the engine simulator (``engines``) from the engine's own numbers.

No engine lies here ready-made. A search grows its own (``grow``), somebody brings an ``engine.json``, or a saved car holds the numbers of its engine.

Power is the likely one: what the simulator predicts, times what real engines gave against its predictions. ``low`` and ``high`` are the ends of that range."""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from functools import lru_cache

import numpy as np


@dataclass(frozen=True)
class Engine:
    """One engine that a car can have. Two are the same when their names are."""
    key: str
    card: dict = field(compare=False, repr=False)


def study(data: dict) -> dict:
    """The card of one saved engine (``engine.json``)."""
    from engines import car, engine, prove
    from engines.engine import Brief
    v, q, turbo, fuel = engine.read(data)
    count = max(1, int(data.get('engines', 1)))
    brief = Brief(power=1.0, most=9e9, fuel=data['fuel'], grade=data.get('grade', 'supercar'), engines=count, car=replace(car.Car(), **data.get('car', {})))  # 'car': the tank and radiators it was grown for, where they are not the usual ones
    return carded(data, q, turbo, prove.prove(v, q, turbo, brief, fuel))


def carded(data: dict, q, turbo: bool, proof: dict) -> dict:
    """What the car needs of a proven engine, in plain numbers."""
    from engines import car, scene
    from engines.layout import name
    f, band, s, c = proof['found'], proof['band'], proof['found']['sized'], proof['found']['cycle']

    def one(x):
        return float(np.ravel(x)[0])
    rpm, turns = one(f['rpm']), 60.0 if q.two_stroke else 120.0
    likely = band['power']['middle']
    curve = [[float(r), float(p) * likely] for r, p in zip(proof['curve']['rpm'], proof['curve']['power'])]
    burned, walls = one(c['energy']) * q.cylinders * rpm / turns, one(c['heat']) * q.cylinders * rpm / turns
    water, oil = car.heats(walls, burned, one(f['fmep']) * one(s['litres']) / 1e3 * rpm / 120)
    air = one(f['air'])
    before = car.compressed(one(f['chamber']['p_plenum'])) if turbo else 0.0
    face, taken = car.charge_cooler(air, before, one(f['chamber']['T_plenum'])) if turbo else (0.0, 0.0)
    return {'name': name(q), 'engine': data, 'turbo': turbo, 'cylinders': q.cylinders, 'litres': one(s['litres']), 'mass': one(f['mass']) * band['mass']['middle'], 'power': one(f['power']) * likely, 'low': one(f['power']) * band['power']['low'], 'high': one(f['power']) * band['power']['high'],
            'rpm': rpm, 'top_rpm': 1.05 * rpm, 'torque': max(p / r * 30 / np.pi for r, p in curve), 'curve': curve, 'length': one(s['length']), 'width': one(s['width']), 'tall': one(s['tall']), 'below': one(s['below']), 'water': water, 'oil': oil, 'charge': float(np.ravel(taken)[0]),
            'charge_before': float(np.ravel(before)[0]), 'air': air, 'fuel': one(f['fuel_kg_s']), 'crank': 22 * one(s['litres']) + 15, 'spin': 0.012 + 0.5 * one(s['one_crank']) * (0.42 * one(s['swing'])) ** 2 * 2 * q.shafts, 'fires': q.cylinders * rpm / turns,
            'drawn': data.get('drawn'),  # the room it takes with every part on it, where somebody has drawn them all
            'passed': [sum(k['passed'] for k in proof['checks']), len(proof['checks'])], 'part_load': float(np.max(proof['part_load']['efficiency'])),
            'scene': json.loads(json.dumps(scene.scene(q, f), default=float))}


HEAD = 0.058  # m from the middle of a cylinder to the side of its head


def laid(card: dict) -> dict:
    """A star may be turned about its shaft before it goes into a car. Four spokes like an X, not like a cross, make it lower and narrower, bring the shaft nearer to the road, and leave four valleys for pipes."""
    spokes = sorted({c['dir'] % 360 for c in card['scene']['cylinders']})
    card['turned'] = 0.0
    if card['scene']['kind'] == 'crank' and len(spokes) == 4 and all(abs(b - a - 90) < 1 for a, b in zip(spokes, spokes[1:])):
        reach = (card['scene']['size']['tip'] + HEAD) * np.sqrt(0.5)
        card.update(turned=45.0, width=2 * reach, tall=2 * reach, below=reach)
    from .valleys import lowest
    deep = max(card['below'], lowest(card))  # with its case and the pipes under it
    card.update(tall=card['tall'] + deep - card['below'], below=deep)
    return card


def called(card: dict) -> str:
    """'W15, 80 degrees apart' is called w15, 'star of 12 in 3 rows' star-of-12."""
    return card['name'].split(',')[0].split(' in ')[0].strip().lower().replace(' ', '-')


@lru_cache(maxsize=64)
def _known(text: str) -> Engine:
    card = laid(study(json.loads(text)))
    return Engine(called(card), card)


def known(data: dict) -> Engine:
    """The engine of an ``engine.json``; ``ValueError`` in words when it is none. It takes some twenty seconds, once."""
    from engines import engine
    if not isinstance(data, dict):
        raise ValueError('Not an engine that Mirum saved')
    engine.read(data)
    return _known(json.dumps({**data, 'engines': 1}, sort_keys=True))


HARVEST = (0.0, 25e3, 50e3, 75e3, 100e3)  # J of electricity from every kilogram of exhaust


OPEN_PIPE = 1.05e5  # Pa behind the turbine with nothing but a pipe of 110 mm to each turbocharger: some 0.85 kg/s of gas at 1000 K leave through it at 250 m/s, and 1.3 m of pipe with its bends takes 3 to 4 kPa. With catalysts and silencers ``engines`` counts 1.20 bar


@lru_cache(maxsize=64)
def _turbined(text: str, back: float | None = None) -> tuple:
    """What the engine gives and sheds with a generator on its turbochargers' shafts, for each of ``HARVEST``: all gas goes through the turbine, and it stands before it at a higher pressure. ``back``: Pa behind the turbine, where they are not the usual ones; what the engine gives is still told as a share of the usual engine's."""
    from engines import car, engine, prove
    from engines.engine import Brief
    data = json.loads(text)
    v, q, turbo, fuel = engine.read(data)
    n = len(HARVEST)
    many = {k: np.repeat(x, n + 1) for k, x in v.items()}
    many['given'] = {'harvest': np.array([0.0, *HARVEST]), 'through_turbine': np.array([0.9, *np.ones(n)])}
    if back:
        many['given']['p_back'] = np.array([1.20e5, *np.full(n, back)])
        many['given']['through_turbine'][1] = 0.9  # without a generator the wastegate has its share, as in the usual engine
    brief = Brief(power=1.0, most=9e9, fuel=data['fuel'], grade=data.get('grade', 'supercar'), engines=1, car=replace(car.Car(), **data.get('car', {})))
    f, _ = prove.strict(many, q, turbo, brief, fuel)
    c, turns = f['cycle'], 60.0 if q.two_stroke else 120.0
    likely = prove.band()['power']['middle']
    burned, walls = (np.asarray(c[k]) * q.cylinders * f['rpm'] / turns for k in ('energy', 'heat'))
    water, oil = car.heats(walls, burned, f['fmep'] * f['sized']['litres'] / 1e3 * f['rpm'] / 120)
    rows = []
    bad = sum(np.maximum(np.broadcast_to(m, n + 1), 0.0) for name, m in f['misses'].items() if name not in ('balance of the car', 'tank'))  # those two speak of the car that the engine was grown for
    for k in range(1, n + 1):
        if k > 1 and bad[k] > bad[0] + 0.004:  # the exhaust gets too hot, the old gas too much or the flame too slow
            break
        rows.append({'made': HARVEST[k - 1] * float(f['air'][k]) * 1.07 * likely, 'power': float(f['power'][k] / f['power'][0]), 'water': float(water[k] / water[0]), 'oil': float(oil[k] / oil[0]), 'before_turbine': float(c['p_exhaust'][k]), 'exhaust_T': float(c['T_exhaust'][k])})
    return tuple(rows)


def turbined(e: Engine) -> Engine:
    """The same engine, with what its exhaust can give. It takes a minute, once. An engine without turbochargers has none."""
    if 'harvest' in e.card:
        return e
    data = {**e.card['engine'], 'engines': 1}
    return Engine(e.key, {**e.card, 'harvest': _turbined(json.dumps(data, sort_keys=True)) if e.card['turbo'] else ()})


def piped(e: Engine) -> Engine:
    """The same engine with open pipes behind its turbochargers: no catalysts and no silencer."""
    if 'open' in e.card or not e.card['turbo']:
        return e
    data = {**e.card['engine'], 'engines': 1}
    return Engine(e.key, {**e.card, 'open': _turbined(json.dumps(data, sort_keys=True), OPEN_PIPE)})


@lru_cache(maxsize=16)
def _mapped(text: str) -> dict:
    from . import turbo
    return turbo.mapped(json.loads(text))


def mapped(e: Engine) -> Engine:
    """The same engine with its map over speed, boost and the pressure before its turbines, so that a car's laps can count how long its turbochargers take (``turbo``). It takes a minute, once."""
    if 'map' in e.card or not e.card['turbo']:
        return e
    return Engine(e.key, {**e.card, 'map': _mapped(json.dumps({**e.card['engine'], 'engines': 1}, sort_keys=True))})


def harvested(card: dict, share: float, straight: bool = False) -> dict:
    """The card with that share of the most electricity that its exhaust can give; ``straight``: through open pipes."""
    rows = card.get('open' if straight else 'harvest') or ()
    if len(rows) < 2 or share <= 0.02:  # a generator that gives next to nothing stays away
        if not rows or not straight:
            return {**card, 'made': 0.0}
        share = 0.0
    made = np.array([r['made'] for r in rows])
    want = share * made[-1]
    f = {k: float(np.interp(want, made, [r[k] for r in rows])) for k in ('power', 'water', 'oil')}
    return {**card, 'made': float(want), **{k: card[k] * f['power'] for k in ('power', 'low', 'high', 'torque')}, 'curve': [[r, p * f['power']] for r, p in card['curve']], 'water': card['water'] * f['water'], 'oil': card['oil'] * f['oil']}


def named(engines: list) -> list:
    """The same engines, each with a name of its own."""
    out = []
    for e in engines:
        key, k = e.key, 2
        while any(o.key == key for o in out):
            key, k = f'{e.key}-{k}', k + 1
        out.append(Engine(key, e.card))
    return out


# What a car asks for: one strong engine, one or two of a middling size, or two small ones. (W at least, W at most)
SIZES = ((1650e3, 2600e3), (1150e3, 1650e3), (600e3, 1100e3))
ROOM = dict(empty=980.0, tank=115.0, radiator=0.95, cooler=0.60)  # what these cars weigh without their engine, and the tank and radiators that they have room for
EFFORT = {'quick': ('quick', 1, 1), 'normal': ('quick', 2, 2), 'deep': ('normal', 2, 3)}  # how long each search for an engine takes, how many searches there are for a size, and how many engines each may give
MISSED = 0.05  # how far past its limits, all together, an engine may lie


def grow(*, effort: str = 'normal', seed: int = 0, pool, say=lambda text: None, sizes=SIZES) -> list:
    """Engines for a search to pick from, grown from random ones by ``engines.search``: for each size the best of different kinds. The sizes grow side by side on ``pool``."""
    from concurrent.futures import ThreadPoolExecutor

    from engines import engine, search
    from engines.car import Car
    from engines.engine import Brief

    how, runs, keep = EFFORT[effort]

    def one(job: tuple) -> list:
        (least, most), start = job
        brief = Brief(power=least, most=most, engines=1, air='turbo', car=Car(**ROOM))
        good = [f for f in search.evolve(brief, effort=how, seed=start, pool=pool)['finalists'] if f['bad'] <= MISSED]
        out = []
        for f in good[:keep]:
            q, turbo, fuel = f['idea'].layout, f['idea'].turbo, f['idea'].fuel
            data = engine.record(engine.decode(f['numbers'], q, brief, turbo), 0, q, turbo, brief, fuel)
            out.append({**data, 'engines': 1, 'power_w': least, 'most_w': most, 'car': ROOM})
        return out
    say('Growing engines: ' + ', '.join(f'{least / 1e3:.0f} to {most / 1e3:.0f} kW' for least, most in sizes))
    jobs = [(size, seed * len(sizes) * runs + k) for k, size in enumerate(sizes * runs)]
    with ThreadPoolExecutor(len(jobs)) as side:
        found = [data for some in side.map(one, jobs) for data in some]
    if not found:
        raise ValueError('No engine kept within its limits. Try another seed or more effort')
    say(f'Proving {len(found)} engines')
    out = named(list(pool.map(known, found)))
    for e in out:
        say(f'{e.card["name"]}: {e.card["power"] / 1e3:.0f} kW, {e.card["mass"]:.0f} kg')
    return out
