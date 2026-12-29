"""How a car drives: tyres, top speed, sprints, stops and laps, against sums on paper and against what is published of real cars."""
from dataclasses import replace

import numpy as np
import pytest
from cars import published, road
from cars.tyres import RATED, ROAD, TRACK, Tyre, grip, rolling, stretch
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples

G = 9.81
WHEELS = Tyre(0.265, 0.69, 0.508), Tyre(0.325, 0.73, 0.533)


def runner(**more):
    about = dict(mass=1200.0, front=0.44, height=0.42, wheelbase=2.7, track=1.65, drag=0.60, down_front=0.3, down_rear=0.5, tyre_front=WHEELS[0], tyre_rear=WHEELS[1], power=1000e3, drive='rear')
    return road.Runner(**{**about, **more})


def test_top_speed_is_where_power_meets_air_and_rolling():
    car = runner(down_front=0.0, down_rear=0.0)
    v = road.top_speed(car, fast=False)
    given_ = road.BETWEEN * car.power * car.passes / v
    assert given_ == pytest.approx(0.6 * 0.60 * v**2 + float(rolling(v)) * car.mass * G, rel=0.01)


def test_a_loaded_tyre_holds_less_for_its_load_and_more_in_all():
    t = WHEELS[1]
    light, heavy = (float(grip(TRACK, n, t, 40.0)) for n in (3000.0, 8000.0))
    assert light > heavy and heavy * 8000 > light * 3000


def test_the_stretch_of_a_tyre_grows_with_the_square_of_its_speed():
    t = WHEELS[1]
    assert stretch(t, 100.0) / stretch(t, 50.0) == pytest.approx(4.0, rel=1e-6)
    assert stretch(t, RATED) > stretch(t, 100.0)


@pytest.mark.parametrize(('name', 'what', 'off'), [('Koenigsegg Jesko Absolut', '0 to 400 km/h, s', 0.05), ('Koenigsegg Jesko Absolut', '400 to 0 km/h, s', 0.08), ('Rimac Nevera', '0 to 300 km/h, s', 0.05), ('Rimac Nevera', '400 m, s', 0.03),
                                                   ('Koenigsegg Agera RS, 1 MW', 'top speed, km/h', 0.05), ('Bugatti Chiron Super Sport 300+', '0 to 100 km/h, s', 0.08), ('Bugatti Chiron Super Sport 300+', 'top speed, km/h', 0.07), ('McLaren P1', '0 to 200 km/h, s', 0.05), ('McLaren F1', 'top speed, km/h', 0.06)])
def test_real_cars_come_out_as_measured(name, what, off):
    car = next(c for c in published.CARS if c.name == name)
    found, said = published.compare(car)[what]
    assert found == pytest.approx(said, rel=off)


@settings(max_examples=examples(60))
@given(power=st.floats(400e3, 1600e3), mass=st.floats(800, 2200), drag=st.floats(0.35, 1.2), more=st.floats(1.03, 1.4))
def test_more_power_less_weight_and_less_drag_never_make_a_car_slower(power, mass, drag, more):
    car = runner(power=power, mass=mass, drag=drag, drive='all')
    v = road.top_speed(car, fast=False)
    assert road.top_speed(replace(car, power=power * more), fast=False) >= v
    assert road.top_speed(replace(car, drag=drag * more), fast=False) <= v
    run, heavy = road.sprint(car, to=200), road.sprint(replace(car, mass=mass * more, height=car.height), to=200)
    assume(200 in run['speed'])
    assert 200 not in heavy['speed'] or heavy['speed'][200] >= run['speed'][200] - 0.02


@settings(max_examples=examples(40))
@given(v=st.floats(30, 140), mass=st.floats(800, 2200), down=st.floats(0, 4))
def test_stopping_obeys_energy_and_grip(v, mass, down):
    car = runner(mass=mass, down_front=0.45 * down, down_rear=0.55 * down)
    t, x = road.stop(car, v)
    assert v / t < 10 * G and 0.4 * v * t < x < 0.62 * v * t  # downforce takes the most speed off early, so the way is shorter than half of v t at most a little
    assert road.stop(car, 1.1 * v)[1] > x


@settings(max_examples=examples(12))
@given(power=st.floats(500e3, 1400e3), down=st.floats(0, 3), mass=st.floats(900, 1900))
def test_a_lap_gets_faster_with_downforce_and_slower_with_weight(power, down, mass):
    s, bend = road.ring()
    car = runner(power=power, mass=mass, down_front=0.45 * down, down_rear=0.55 * down)
    here = road.lap(car, s, bend)
    assert road.lap(replace(car, mass=mass * 1.15), s, bend) > here
    assert road.lap(replace(car, down_front=0.45 * (down + 1), down_rear=0.55 * (down + 1)), s, bend) < here


def test_the_test_track_turns_once_and_ends_where_it_begins():
    s, bend = road.ring()
    heading = np.concatenate([[0], np.cumsum((bend[1:] + bend[:-1]) / 2 * np.diff(s))])
    assert abs(float(heading[-1])) == pytest.approx(2 * np.pi, rel=0.01)
    x, y = (np.concatenate([[0], np.cumsum((f(heading)[1:] + f(heading)[:-1]) / 2 * np.diff(s))]) for f in (np.cos, np.sin))
    assert np.hypot(x[-1], y[-1]) < 0.02 * s[-1]
    assert 2500 < s[-1] < 8000


def test_road_tyres_hold_less_than_track_tyres():
    assert ROAD.grip < TRACK.grip
