"""Engines for the car's tests, made on the spot: every number a little below the middle between its limits, and judged quickly. They are no good engines, and are meant not to be."""
from functools import lru_cache

import numpy as np

from cars import motor
from cars.car import Plan
from engines import engine, prove
from engines.engine import OPEN, Brief
from engines.layout import Layout

LAYOUTS = {'star-of-12': Layout(4, 3), 'flat-12': Layout(2, 6, gap=180), 'w15': Layout(3, 5, gap=60), 'w9': Layout(3, 3, gap=60), 'v6': Layout(2, 3, gap=60)}


@lru_cache(maxsize=None)
def made(key: str) -> motor.Engine:
    q, brief = LAYOUTS[key], Brief(power=6e5)
    v = engine.decode(np.full((1, len(OPEN[q.kind])), 0.45), q, brief, True)
    found = engine.judge(v, q, True, brief, detail=True)
    rpm, power = float(found['rpm'][0]), float(found['power'][0])
    curve = {'rpm': [x * rpm for x in (0.3, 0.5, 0.7, 0.85, 1.0, 1.05)], 'power': [x * power for x in (0.2, 0.5, 0.75, 0.92, 1.0, 0.97)]}
    proof = {'found': found, 'band': prove.band(), 'curve': curve, 'part_load': {'efficiency': [0.35]}, 'checks': []}
    card = motor.laid(motor.carded(engine.record(v, 0, q, True, brief, 0), q, True, proof))
    assert motor.called(card) == key
    return motor.Engine(key, card)


def plan(key: str = 'flat-12', *more, **also) -> Plan:
    return Plan(made(key), *more, **also)
