"""Around the chamber: the fuel line, the control unit with its maps, the test bench, and the car the engine has to fit in."""
import dataclasses
import json

import numpy as np
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from backend.engines import car, control, dyno, engine, fuel
from backend.engines.layout import Layout
from tests.hypothesis_profiles import examples

V8 = Layout(2, 4, gap=90)
BRIEF = engine.Brief(power=300e3)
NUMBERS = (.092, .080, 1.8, 10.0, 21.0, .74, .55, .31, .33, 250, 250, 108, 112, .15, .95, .35, 1.0, 1.15, 1.12, 2.2)


@pytest.fixture(scope='module')
def v8():
    v = {row[0]: np.array([x], float) for row, x in zip(engine.OPEN['crank'], NUMBERS)}
    return v, engine.judge(v, V8, True, BRIEF, detail=True)


def line(q=V8, per_cycle=1.0e-4, rpm=8000.0, kind='petrol'):
    return fuel.design(q, fuel=kind, per_cycle=per_cycle, rpm=rpm)


# ---- fuel

def test_fuel_reaches_every_cylinder():
    r = fuel.simulate(line(), V8)
    assert all(c['passed'] for c in r['checks']), [c for c in r['checks'] if not c['passed']]
    assert r['delivered'] == pytest.approx(1.0e-4, rel=0.02)


@settings(max_examples=examples(8))
@given(st.floats(3e-5, 1.4e-4), st.floats(3000, 9500), st.sampled_from([V8, Layout(1, 3), Layout(3, 5, gap=60), Layout(2, 2, 2, gap=180), Layout(1, 4, 2, kind='opposed')]), st.sampled_from(['petrol', 'e85']))
def test_every_system_that_is_drawn_up_is_joined_and_loses_no_fuel(per_cycle, rpm, q, kind):
    if q.two_stroke:
        rpm = rpm / 2
    system = line(q, per_cycle, rpm, kind)
    assert fuel.connected(system) == []
    assert sum(1 for p in system['parts'] if p.kind == 'injector') >= q.cylinders
    r = fuel.simulate(system, q, step=2.0)
    assert r['delivered'] == pytest.approx(per_cycle, rel=0.05) and 0 < r['low_bar'] <= r['high_bar'] < 500


def test_a_part_that_is_blocked_or_missing_is_found():
    system = line()
    pipe = next(p.name for p in system['parts'] if 'to rail 1' in p.name)
    starved = fuel.simulate(system, V8, blocked=(pipe,))
    assert not all(c['passed'] for c in starved['checks']) and starved['delivered'].min() < 0.5e-4
    without = {**system, 'parts': [p for p in system['parts'] if p.name != 'filter']}
    assert any('filter' in w for w in fuel.connected(without))
    weak = {**system, 'parts': [dataclasses.replace(p, rating=100e5) if p.kind == 'rail' else p for p in system['parts']]}
    assert any('stands 100 bar' in w for w in fuel.connected(weak))


# ---- control

@settings(max_examples=examples(12))
@example(700.0, 0.0, 0, Layout(1, 3))  # a slow, uneven three: how fast it turns changes a lot from tooth to tooth
@example(700.0, 0.0, 900, Layout(1, 3))  # started just after the cam's edge, which comes again only two turns later
@example(9081.8, 42.896, 935, V8)  # 40 us at this speed are more than two degrees
@example(7241.4, 89.63, 0, Layout(1, 4, 2, kind='opposed'))  # just after the missing teeth, too near to the first tooth
@given(st.floats(700, 12000), st.floats(0, 60), st.integers(0, 1000), st.sampled_from([V8, Layout(1, 3), Layout(3, 5, gap=60), Layout(2, 2, 2, gap=180), Layout(1, 4, 2, kind='opposed')]))
def test_every_spark_comes_and_within_a_degree(rpm, advance, seed, q):
    r = control.run(q, rpm, advance, pulse=600.0, inertia=0.10, seed=seed)
    assert r['sparks'] >= r['due'] > 0 and r['worst'] <= 1.0
    assert r['found_after_turns'] < 2.6


def test_a_shaft_that_speeds_up_is_followed_and_a_coil_without_time_is_told():
    assert control.run(V8, 5000.0, 25.0, pulse=900.0, inertia=0.12, rise=9000.0)['worst'] < 1.0
    late = control.run(Layout(1, 4, 2, kind='opposed'), 24000.0, 20.0, pulse=100.0, inertia=0.12)
    assert not all(c['passed'] for c in late['checks'])


def test_maps_can_be_read_changed_and_refused():
    first = control.Tune(rpm=[1000, 5000], load=[0.5, 1.0], spark=[[20, 30], [10, 20]], mixture=[[1, 1], [1, 1.1]], intake_cam=[[0, 0]] * 2, exhaust_cam=[[0, 0]] * 2, boost=[1.0, 2.0])
    assert first.at('spark', 3000, 0.75) == pytest.approx(20)
    more = first.changed('spark', 2, rpm=(4000, 6000), load=(0.9, 1.0))
    assert more.spark == [[20, 30], [10, 22]] and first.spark == [[20, 30], [10, 20]] and len(more.history) == 1
    assert control.Tune.read(more.dumps()) == more
    for text in ('', '{}', json.dumps({**json.loads(first.dumps()), 'spark': [[1]]}), json.dumps({**json.loads(first.dumps()), 'mixture': [[1, 1], [1, 9]]}), json.dumps({**json.loads(first.dumps()), 'rpm': [5000, 1000]})):
        with pytest.raises(ValueError):
            control.Tune.read(text)


def test_the_coil_circuit_is_judged_by_what_the_circuit_engine_answers():
    """The circuit engine itself runs in ``mirum_terminal/tests/test_engines.py``; here one that answers with a spark, one without, and one that refuses."""
    t = np.linspace(0, 6e-3, 601)

    def answer(arc):
        return lambda request: {'results': [{'x': {'values': t}, 'signals': [{'values': np.full(601, 2e4)}, {'values': np.full(601, -7.0)}, {'values': np.where((t > 4e-3) & (t < 5e-3), arc, 0.0)}]}]}
    assert all(c['passed'] for c in control.check_coil(answer(0.06), rpm=8000))
    assert not any(c['passed'] for c in control.check_coil(answer(0.0), rpm=8000))
    assert control.check_coil(lambda request: {'refusal': {'message': 'no ground'}}, rpm=8000)[0]['says'] == 'no ground'
    assert '.tran' in control.coil_deck(13.5, 3.2, rpm=8000)


# ---- the test bench

def test_a_tuner_can_make_it_better_or_worse(v8):
    v, found = v8
    first = dyno.first_tune(v, 0, V8, True, 0, BRIEF, found['sized'], float(found['rpm'][0]), speeds=5)
    base = dyno.pull(first, v, 0, V8, True, 0, BRIEF, found['sized'])
    late = dyno.pull(first.changed('spark', -10), v, 0, V8, True, 0, BRIEF, found['sized'])
    early = dyno.pull(first.changed('spark', 8), v, 0, V8, True, 0, BRIEF, found['sized'])
    assert np.all(late['power'][1:] < base['power'][1:]) and np.all(np.diff(base['rpm']) > 0)
    assert early['cycle']['pulled'][2] > base['cycle']['pulled'][2] + 2  # the knock sensor takes it back
    assert base['power'].max() == pytest.approx(found['power'][0], rel=0.12)
    half = dyno.pull(first, v, 0, V8, True, 0, BRIEF, found['sized'], load=0.5)
    assert np.all(half['torque'] < 0.75 * base['torque'])


# ---- the car

def test_a_small_engine_fits_and_a_giant_does_not(v8):
    _, found = v8
    good = car.fit(found, turbo=True)
    assert set(good['links']) == {'room', 'gearbox', 'mounts', 'cooling', 'oil', 'air', 'exhaust', 'fuel', 'electrics', 'balance', 'crash', 'on the road'}
    assert good['missed'] == []
    tight = car.fit(found, 0, car.Car(bay=(0.4, 0.4, 0.4), radiator=0.05), turbo=True)
    assert {'along the car', 'across the car', 'upwards, with the intake', 'radiator face for a track lap'} <= set(tight['missed']) and not tight['kept']


@settings(max_examples=examples(20))
@given(st.floats(900, 2000), st.floats(150e3, 1500e3), st.floats(0.36, 0.55))
def test_more_power_is_never_slower_and_more_weight_never_faster(mass, power, front):
    here = car.drive(car.Car(), mass, power, front, step=0.01)
    assert here['100'] <= here['200'] <= here['300'] and here['400 m'] > 6
    assert car.drive(car.Car(), mass, power * 1.2, front, step=0.01)['200'] <= here['200'] + 0.011
    assert car.drive(car.Car(), mass * 1.2, power, front, step=0.01)['200'] >= here['200'] - 0.011


def test_a_light_car_with_two_driven_wheels_needs_nearly_three_seconds():
    """Weight and power of the GMA T.50 (986 kg, a driver, 488 kW): up to 100 km/h the tyres decide, not the engine, as with every such car."""
    run = car.drive(car.Car(), 986 + 75, 488e3, 0.42)
    assert run['100'] == pytest.approx(2.8, abs=0.35)
