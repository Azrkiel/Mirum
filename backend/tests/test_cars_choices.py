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
    quick = Built(replace(PLAN, tyres='wish'), MIDDLE)
    new = judge(quick, detail=True)
    assert MAKES['car'].rated == RATED < MAKES['wish'].rated and not MAKES['wish'].sold
    for limit in ('power for the top speed', 'side wind at top speed'):
        assert new['misses'][limit] > old['misses'][limit]
    assert quick.held['kg'] > car.held['kg']  # its skin has to be held harder, so it weighs a little more
    still, heavier = (np.array([c.on_front, 1 - c.on_front]) * c.mass * 9.81 / 2 / np.array([t.carries for t in c.tyres]) for c in (car, quick))
    assert new['tyres_on'] - heavier == pytest.approx((old['tyres_on'] - still) * (MAKES['wish'].rated / RATED) ** 2)  # what the air adds grows with speed squared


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


FANNED = replace(PLAN, fan=True)


def test_slicks_hold_more_on_the_track_and_only_to_their_own_speed():
    from cars.tyres import RACED, SLICK, TRACK
    car, slick, both = (judge(Built(replace(PLAN, tyres=t), MIDDLE), detail=True) for t in ('car', 'slick', 'both'))
    assert SLICK.grip > TRACK.grip and slick['lap'] < car['lap'] and both['lap'] < car['lap']
    assert slick['lap_run']['fastest'] <= RACED and both['lap_run']['fastest'] <= RACED
    assert both['top'] == car['top'] and both['quick'].compound == TRACK and both['runner'].compound == SLICK  # the other wheels are for the top speed
    for limit in ('tyre load at top speed', 'side wind at top speed', 'runs straight at top speed'):
        assert both['misses'][limit] == car['misses'][limit]
    assert slick['misses']['power for the top speed'] < car['misses']['power for the top speed']


def test_a_lap_stops_at_what_the_tyres_stand():
    from cars import road
    s, bend = road.ring()
    run = judge(Built(PLAN, MIDDLE), detail=True)['runner']
    free = road.lap(run, s, bend, detail=True)
    slow = road.lap(replace(run, lap_top=60.0), s, bend, detail=True)
    assert slow['fastest'] <= 60.0 < free['fastest'] and slow['time'] > free['time']
    assert road.lap(replace(run, lap_top=1e3), s, bend) == road.lap(run, s, bend)


def test_a_stronger_fan_weighs_and_eats_more_and_ends_at_what_was_built():
    from cars import air
    fans = [Built(FANNED, {**MIDDLE, 'suck': k}).fan for k in (10.0, 20.0, 40.0)]
    for key in ('press', 'watts', 'kg', 'floor_kg'):
        assert fans[0][key] < fans[1][key] < fans[2][key]
    assert fans[2]['watts'] / fans[1]['watts'] == pytest.approx(2**1.5)  # a leak's speed grows with the root of the pressure
    assert air.panel(13e3, 1.1) > air.panel(5e3, 1.1) >= air.panel(0.0, 1.1) > 0
    weak = Built(FANNED, {**MIDDLE, 'suck': air.BUILT * fans[0]['area'] / 1e3 * 0.99})
    strong = Built(FANNED, {**MIDDLE, 'suck': air.BUILT * fans[0]['area'] / 1e3 * 1.01})
    assert judge(weak)['misses']['fan'] < 0 < judge(strong)['misses']['fan']


def test_the_fan_of_a_mcmurtry_takes_what_its_maker_is_said_to_give_it():
    """2,000 kg on 1.5 m2 with 50 to 60 kW: sums of ``air.fan`` for a chamber of that size."""
    from cars import air
    long, wide, force = 1.5, 1.0, 2000 * 9.81
    press = force / long / wide
    leak = 0.62 * air.SKIRT * 2 * (long + wide) * np.sqrt(2 * press / air.RHO)
    assert press == pytest.approx(air.BUILT, rel=0.01) and 45e3 < leak * press / air.FANS < 65e3


def test_soft_springs_cannot_carry_a_strong_fan():
    soft, hard = (judge(Built(FANNED, {**MIDDLE, 'suck': 20.0, 'stiff_rear': hz}))['misses']['springs hold the fan, rear'] for hz in (1.6, 5.0))
    assert soft > 0 > hard
    assert not any('springs hold' in k for k in judge(Built(PLAN, MIDDLE))['misses'])


def test_wide_brake_ducts_are_two_pipes_with_the_same_air():
    from cars.solids_body import ONE_DUCT, brake_inlets, brake_pipes
    for air, pipes in ((0.02, 1), (0.06, 1), (0.10, 2)):
        car = Built(PLAN, {**MIDDLE, 'brake_air': air})
        rows = brake_pipes(car)
        assert len(rows) == pipes and sum(np.pi * (r / 1e3) ** 2 for _, _, r in rows) == pytest.approx(air / 4) and all(r <= ONE_DUCT for _, _, r in rows)
        holes = brake_inlets(car)
        assert len(holes) == 2 * pipes and {k.split(',')[0] for k in holes} == {'left', 'right'}
        if pipes == 2:
            assert holes['left, upper'][2] - holes['left, lower'][2] > 2 * rows[0][2]  # they don't touch
    assert brake_inlets(Built(PLAN, {**MIDDLE, 'brake_air': 0.0})) == {}
