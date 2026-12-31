"""Tyres, open pipes and more carbon: each a choice of its own that changes nothing when it is not taken."""
from dataclasses import replace

import numpy as np
import pytest
from cars import carbon, motor
from cars.car import NAMES, Built, decode, read
from cars.judge import judge
from cars.tyres import MAKES, RATED, stretch
from tests.made_engines import plan as with_engine

MIDDLE = decode(np.full(len(NAMES), 0.5))
PLAN = with_engine('w15')
ROW = {'made': 0.0, 'power': 1.02, 'water': 1.0, 'oil': 1.0}
OPEN = replace(PLAN, engine=motor.Engine('w15', {**PLAN.engine.card, 'turbo': True, 'open': (ROW, {**ROW, 'made': 80e3, 'power': 1.0})}))


def test_open_pipes_give_power_and_take_weight():
    plain, straight = Built(OPEN, MIDDLE), Built(replace(OPEN, straight=True), MIDDLE)
    assert straight.card['power'] == pytest.approx(1.02 * plain.card['power']) and straight.card['made'] == 0
    assert straight.mass < plain.mass - 5
    assert {q.name for q in straight.parts} >= {'open exhaust pipes'} and not any('silencer' in q.name for q in straight.parts)


def test_carbon_only_goes_where_it_holds():
    for f in (carbon.frame(), carbon.case()):
        assert f['ratio'] < 1 and f['strength'] >= 1 and f['stiffness'] >= 1
    assert carbon.hoop()['strength'] >= 1  # a hoop has to be strong, not stiff
    plain, light = Built(PLAN, MIDDLE), Built(replace(PLAN, carbon=True), MIDDLE)
    rows = carbon.swaps(plain, plain.parts)
    less = sum(q['goes'] - q['comes'] for q in rows)
    assert less <= plain.mass - light.mass <= 1.2 * less + 1e-6
    assert {q.name for q in plain.parts} == {q.name for q in light.parts}
    assert all(any(word in stays for stays in carbon.STAYS) for word in ('crankshaft', 'gears', 'calipers'))


def test_a_tyre_for_more_speed_asks_the_whole_car_for_more_speed():
    car = Built(PLAN, MIDDLE)
    old = judge(car, detail=True)
    new = judge(Built(replace(PLAN, tyres='wish'), MIDDLE), detail=True)
    assert MAKES['car'].rated == RATED < MAKES['wish'].rated and not MAKES['wish'].sold
    for limit in ('power for the top speed', 'side wind at top speed'):
        assert new['misses'][limit] > old['misses'][limit]
    still = np.array([car.on_front, 1 - car.on_front]) * car.mass * 9.81 / 2 / np.array([t.carries for t in car.tyres])
    assert new['tyres_on'] - still == pytest.approx((old['tyres_on'] - still) * (MAKES['wish'].rated / RATED) ** 2)  # what the air adds grows with speed squared


def test_the_belts_of_the_tyre_that_nobody_makes_pull_no_harder_at_its_speed():
    t, w = Built(PLAN, MIDDLE).tyres[0], MAKES['wish']
    assert stretch(t, w.rated, w.tread, w.belts) < stretch(t, RATED)


def test_a_saved_car_keeps_its_choices_and_strange_ones_are_refused():
    data = Built(replace(PLAN, tyres='record', carbon=True), MIDDLE).record()
    assert data['plan']['tyres'] == 'record' and data['plan']['carbon'] is True
    with pytest.raises(ValueError, match='does not know'):
        read({**data, 'plan': {**data['plan'], 'tyres': 'wood'}})


def test_a_rocket_pushes_while_its_gas_lasts_and_weighs_after_that():
    from cars import road
    car = road.Runner(mass=1300.0, front=0.44, height=0.40, wheelbase=2.7, track=1.65, drag=0.70, down_front=0.4, down_rear=0.6, tyre_front=Built(PLAN, MIDDLE).tyres[0], tyre_rear=Built(PLAN, MIDDLE).tyres[1], power=1200e3)
    plain = road.there_and_back(car)['up']
    burns = [road.there_and_back(replace(car, mass=1400.0, jet=5000.0, jet_up=20.0, jet_gas=50.0, jet_for=s))['up'] for s in (1.0, 4.0, 8.0)]
    dead = road.there_and_back(replace(car, mass=1400.0))['up']
    assert dead > plain > burns[1] > burns[2] and dead > burns[0]
    f0, r0 = road.loads(car, 50.0)
    f1, r1 = road.loads(replace(car, jet=5000.0, jet_up=90.0), 50.0)
    assert f1 + r1 == pytest.approx(f0 + r0 + 5000.0) and f1 < f0  # behind the rear axle it lifts the nose


def test_the_list_of_parts_names_what_a_tube_is_made_of_and_weighs_no_full_bar():
    from cars.listing import material
    assert material('roll hoop', 'carbon') == ('carbon fibre tube, drawn full', None) and material('rear frame, upper left', 'steel') == ('steel tube, drawn full', None)
    assert material('open exhaust pipe, left', 'hot') == ('titanium tube, drawn full', None)
    assert material('front roll bar', 'metal')[1] and material('engine, cam cover, bank 1', 'carbon') == ('carbon fibre', 1550)
