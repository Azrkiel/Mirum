"""An engine as the car sees it: room, weight, power over speed, heat, air, fuel and electricity. Worked out once by the engine simulator (``engines``), then kept as plain numbers.

Power is the likely one: what the simulator predicts, times what real engines gave against its predictions. ``low`` and ``high`` are the ends of that range."""
from __future__ import annotations

import json
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

import numpy as np

HERE = Path(__file__).with_name('engines')


def study(data: dict) -> dict:
    """The card of one saved engine (``engine.json``)."""
    from engines import car, engine, prove, scene
    from engines.engine import Brief
    from engines.layout import name
    v, q, turbo, fuel = engine.read(data)
    count = max(1, int(data.get('engines', 1)))
    brief = Brief(power=1.0, most=9e9, fuel=data['fuel'], grade=data.get('grade', 'supercar'), engines=count, car=replace(car.Car(), **data.get('car', {})))  # 'car': the tank and radiators it was grown for, where they are not the usual ones
    proof = prove.prove(v, q, turbo, brief, fuel)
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
            'passed': [sum(k['passed'] for k in proof['checks']), len(proof['checks'])], 'part_load': float(np.max(proof['part_load']['efficiency'])),
            'scene': json.loads(json.dumps(scene.scene(q, f), default=float))}


@lru_cache(maxsize=None)
def cards() -> dict:
    """Every engine that a car can have, by its key."""
    return {p.stem: laid(json.loads(p.read_text(encoding='utf-8'))) for p in sorted(HERE.glob('*.json'))}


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


def keep(key: str, data: dict) -> dict:
    card = study(data)
    HERE.mkdir(exist_ok=True)
    (HERE / f'{key}.json').write_text(json.dumps(card, indent=1) + '\n', encoding='utf-8')
    return card
