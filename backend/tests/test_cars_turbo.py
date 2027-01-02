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


@pytest.fixture(scope='module')
def driven():
    car, (s, bend), m = runner(), road.ring(), made_up()
    cases = {'instant': Setup(instant=True), 'plain': Setup(), 'small turbines': Setup(wheels=replace(Wheels(), throat=0.6)), 'motors': Setup(drives=40e3, holds=0.6, shared=True), 'light': Setup(wheels=replace(Wheels(), inertia=0.5e-3))}
    return car, s, bend, {k: turbo.lap(car, s, bend, u, m, detail=True) for k, u in cases.items()}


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
    q = turbo.lap(car, s, bend, Setup(wheels=replace(Wheels(), throat=0.7), drives=40e3, makes=40e3, holds=0.6, shared=True), m)
    assert q['made_j'] > 0


def test_what_it_weighs():
    assert turbo.weighs(Setup()) == []
    own, shared = (sum(kg for _, kg, _ in turbo.weighs(Setup(drives=30e3, shared=k))) for k in (False, True))
    assert 5 < shared < own < 30
    assert Wheels().scaled(0.5).inertia == pytest.approx(Wheels().inertia / 32)
