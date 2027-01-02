"""Turbochargers that take their time. The engine here is a made-up map, so that nothing of a finished car lies in the repository."""
from dataclasses import replace

import numpy as np
import pytest

from cars import road, turbo
from cars.turbo import Setup, Wheels
from cars.tyres import TRACK, Compound, Tyre

RPM = np.linspace(3000, 15700, 7)
PM, PX = np.array([0.4, 1.0, 2.0, 3.6]) * 1e5, np.array([1.05, 2.0, 4.0]) * 1e5


def made_up():
    r, m, x = np.meshgrid(RPM / 15000, PM / 3.39e5, PX / 2.4e5, indexing='ij')
    return {'rpm': RPM, 'pm': PM, 'px': PX, 'power': 1.9e6 * r * (1.12 * m - 0.05 * x - 0.07), 'air': 2.02 * r * (1.03 * m - 0.02 * x), 'T': 1313 + 0 * r}


def runner(**more):
    m = made_up()
    full = [float(np.interp(r, RPM, [turbo.chart(q, PM, PX, 3.39e5, 2.3e5)[0] for q in turbo.charted(m, RPM)])) for r in RPM]
    tyre = Tyre(0.37, 0.72, 0.53)
    return road.Runner(mass=1400.0, front=0.40, height=0.38, wheelbase=2.9, track=1.64, drag=0.78, down_front=0.0, down_rear=0.3, tyre_front=tyre, tyre_rear=tyre, power=max(full), curve=(tuple(RPM), tuple(full)), gears=(26.0, 20.0, 15.4, 11.8, 9.0, 6.9, 5.3, 4.1), fan=29e3, fan_front=0.45,
                       compound=Compound('slick', 1.12 * TRACK.grip), motors=270e3, motors_torque=1600.0, motors_end=115.0, battery=7.5e6, battery_out=290e3, battery_in=117e3, battery_kg=44.0, **more)


def with_(car, setup, m=None):
    """The same car with turbochargers that take their time."""
    rpm = car.curve[0][-1]
    return replace(car, shafts=turbo.Shafts(setup, m or made_up(), 0.0, rpm, float(np.interp(rpm, *car.curve))))


@pytest.fixture(scope='module')
def driven():
    car, (s, bend) = runner(), road.ring()
    cases = {'instant': Setup(instant=True), 'plain': Setup(), 'small turbines': Setup(wheels=replace(Wheels(), throat=0.6)), 'motors': Setup(drives=40e3, holds=0.6, shared=True), 'light': Setup(wheels=replace(Wheels(), inertia=0.5e-3))}
    return car, s, bend, {k: road.lap(with_(car, u), s, bend, detail=True) for k, u in cases.items()}


def test_without_lag_it_is_the_lap_of_road(driven):
    car, s, bend, q = driven
    assert q['instant']['time'] == pytest.approx(road.lap(car, s, bend), abs=0.05)


def test_lag_costs_time_and_what_cures_it_wins_some_back(driven):
    t = {k: q['time'] for k, q in driven[3].items()}
    assert t['plain'] > t['instant'] + 0.5
    for better in ('small turbines', 'motors', 'light'):
        assert t['instant'] - 0.02 < t[better] < t['plain']


def test_the_battery_ends_a_lap_as_it_began(driven):
    q = driven[3]['motors']
    assert abs(q['left']) < 0.02 * q['used_j']
    assert q['drawn_j'] > 0 and q['made_j'] == 0


def test_at_rest_the_gate_holds_the_boost_and_the_sums_come_out():
    m, u = made_up(), Setup(wheels=replace(Wheels(), throat=0.8))
    q, z = u.numbers(), turbo.start(u.numbers(), 0.95)
    row = turbo.charted(m, np.array([14000.0]))[0]
    z[turbo.PLENUM] = u.target
    for _ in range(2500):
        turbo.turn(z, q, row, PM, PX, 1.0, 0.01, 0.0)
    was = z.copy()
    turbo.turn(z, q, row, PM, PX, 1.0, 0.01, 0.0)
    assert z[turbo.OMEGA] == pytest.approx(was[turbo.OMEGA], rel=1e-4)
    assert min(z[turbo.PLENUM], u.target) == pytest.approx(u.target, rel=0.01)
    assert 0.3 < z[turbo.GATE] < 1
    air = turbo.chart(row, PM, PX, u.target, z[turbo.BEFORE])[1]
    gas = air * 1.08 / 2 * z[turbo.GATE]
    gives, takes = turbo.turbine(q[:9], z[turbo.OMEGA], gas, 1313.0, z[turbo.BEFORE] / u.back), turbo.compressor(q[:9], z[turbo.OMEGA], air / 2)[1]
    assert gives == pytest.approx(takes, rel=0.06)  # bearings take the rest


def test_a_motor_wakes_a_shaft_and_a_generator_gives_back():
    m = made_up()
    slow, quick = (turbo.wakes(Setup(drives=d), m, 13000.0, 0.4) for d in (0.0, 60e3))
    assert quick < 0.5 * slow
    car, (s, bend) = runner(), road.ring()
    q = road.lap(with_(car, Setup(wheels=replace(Wheels(), throat=0.7), drives=40e3, makes=40e3, holds=0.6, shared=True)), s, bend, detail=True)
    assert q['made_j'] > 0


def test_a_sprint_waits_for_them_too():
    car = runner()
    told = road.there_and_back(replace(car, lag=0.0))
    now, slow, quick = (road.there_and_back(with_(car, u)) for u in (Setup(instant=True), Setup(), Setup(drives=60e3, holds=0.6, shared=True)))
    assert now['time'] == pytest.approx(told['time'], abs=0.08)
    assert slow['time'] > quick['time'] >= now['time'] - 0.02
    far = road.sprint(with_(car, Setup()), to=380.0)
    assert list(far['speed'].values()) == sorted(far['speed'].values()) and 100 in far['speed'] and far['speed'][100] < far['400 m'] < far['t'] and far['trace'][-1][1] * 3.6 > 370


def test_a_weaker_engine_is_weaker_with_lag_too():
    car, (s, bend) = with_(runner(), Setup()), road.ring()
    weak = replace(car, power=car.power * 0.8, curve=(car.curve[0], tuple(0.8 * np.asarray(car.curve[1]))))
    assert road.lap(weak, s, bend) > road.lap(car, s, bend) + 1


def test_a_car_chooses_its_turbochargers():
    """Numbers of a car become turbines and motors, which weigh something and change what the engine gives."""
    m = {**made_up(), 'wheels': Wheels(), 'target': 3.39e5, 'hot': 1311.0}
    full = [[float(r), float(p)] for r, p in zip(RPM, runner().curve[1])]
    card = {'map': m, 'curve': full, 'rpm': float(RPM[-1]), 'power': full[-1][1], 'low': 0.9 * full[-1][1], 'high': 1.1 * full[-1][1]}
    none = {'small_turbines': 0.0, 'shaft_motor': 0.0, 'shaft_back': 0.0, 'shaft_hold': 0.5}
    as_made, small = turbo.fitted(card, none, True), turbo.fitted(card, {**none, 'small_turbines': 0.3, 'shaft_motor': 40.0, 'shaft_back': 0.5}, True)
    assert as_made['power'] == pytest.approx(card['power']) and as_made['turbos'].drives == 0 == as_made['turbos'].holds
    assert small['power'] < as_made['power'] and small['exhaust_hot'] >= as_made['exhaust_hot'] - 1
    assert (small['turbos'].drives, small['turbos'].makes, small['turbos'].wheels.throat) == (40e3, 20e3, 0.7)
    assert turbo.shafts(small, 1e5).whole == pytest.approx(small['settled'] - 1e5)


def test_a_car_that_waits_for_its_turbochargers_is_judged_so(monkeypatch):
    from cars import motor, search
    from cars.car import NAMES, Built, decode, encode
    from cars.judge import judge
    from tests.made_engines import plan as with_engine
    PLAN, MIDDLE = with_engine('w15'), decode(np.full(len(NAMES), 0.5))
    card = PLAN.engine.card
    plan = replace(PLAN, hybrid=True, engine=motor.Engine(PLAN.engine.key, {**card, 'harvest': (), 'map': {**made_up(), 'wheels': Wheels(), 'target': 3.39e5, 'hot': 1311.0}}))
    at_once, asks = Built(plan, MIDDLE), {**MIDDLE, 'shaft_motor': 40.0, 'small_turbines': 0.1}
    waits, helped = (Built(replace(plan, lag=True), v) for v in (MIDDLE | {'shaft_motor': 0.0, 'small_turbines': 0.0}, asks))
    a, b, c = (judge(q, detail=True) for q in (at_once, waits, helped))
    assert b['lap'] > a['lap'] and c['lap'] > a['lap'] and c['lap_run']['drawn_j'] > 0 == b['lap_run']['drawn_j']
    assert helped.mass > waits.mass + 5 and any('motors on the turbochargers' in q.name for q in helped.parts)
    assert 'exhaust no hotter than the turbines stand' in b['misses'] and 'motors on the turbochargers stay cool' in c['misses'] and 'motors on the turbochargers stay cool' not in b['misses']
    assert set(search.TURBOS) <= set(search.inside(helped.plan)) and not set(search.TURBOS) & set(search.inside(plan))
    monkeypatch.setattr(search, 'steady', lambda step, rounds: {**step, 'value': 100.0 - step['numbers'][NAMES.index('shaft_motor')]})
    best = search.waiting({'plan': plan, 'numbers': encode(MIDDLE)})
    assert best['plan'].lag and best['value'] == pytest.approx(100 - 40 / 110)


def test_smaller_wheels_turn_up_sooner():
    assert Wheels().scaled(0.5).inertia == pytest.approx(Wheels().inertia / 32)
