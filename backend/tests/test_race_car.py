"""Whole CO2 race cars: the rules, weight and balance, the run against closed forms, the search and the finished files."""
import json
import math
from dataclasses import replace

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from backend.tests.hypothesis_profiles import examples
from dragsters.race.car import CarSpec, Hardware, Wheel
from dragsters.race.rules import SEASONS
from dragsters.race.run import AIR, G, Car, Cartridge, race
from smooth.law import Station as S


def plain_car(**changes) -> CarSpec:
    """A simple legal car to measure, made up for the tests."""
    car = CarSpec('2025', (S(0, 0, 14, 14, 14), S(30, 30, 25, 5.2, 12, 2.2, 3), S(95, 36.5, 39, 5, 16, 2.6, 3.5), S(155, 38, 47, 5, 20, 2.6, 3.5), S(222, 41.8, 51, 5.4, 20, 3, 4),
                           S(289, 29.8, 50.8, 20.9, 35.8, 2, 2.2)),
                  front_axle_x=95, rear_axle_x=221, front=Wheel(30.1, 1.6, rim=1.5, disc=.7), rear=Wheel(35.1, 12.1), eyes=(40, 250))
    return replace(car, **changes)


# ------------------------------------------------------------------ the run

def test_a_car_without_air_or_friction_goes_as_newton_says():
    push = Cartridge(peak_n=5.0, decay_s=1e9, lasts_s=10.0, gas_g=0.0, shell_g=0.0)  # a steady push
    car = Car(mass_g=50, rolling_mass_g=0, drag_area=0, rolling=0, bearing=0, line_n=0)
    found = race(car, push)
    assert found['time_s'] == pytest.approx(math.sqrt(2 * 20 / (5.0 / 0.050)), rel=2e-3)


def test_top_speed_against_the_air_is_where_push_and_drag_are_equal():
    push = Cartridge(peak_n=2.0, decay_s=1e9, lasts_s=10.0, gas_g=0.0, shell_g=0.0)
    car = Car(mass_g=20, rolling_mass_g=0, drag_area=5000, friction_share=0, rolling=0, bearing=0, line_n=0)
    assert race(car, push, track_m=60)['top_speed_m_s'] == pytest.approx(math.sqrt(2.0 / (AIR / 2 * 5000e-6)), rel=2e-3)


def test_the_axles_carry_the_whole_weight_and_share_it_by_the_lever_rule():
    calm = Cartridge(peak_n=1e-6, decay_s=1.0, lasts_s=1.0, gas_g=8.0, shell_g=20.5)
    car = Car(mass_g=40, rolling_mass_g=0, drag_area=0, cg_x=140, front_axle_x=60, wheelbase=150, cartridge_x=250)
    found = race(car, calm, longest_s=0.002)
    total, middle = 68.5e-3 * G, (40 * 140 + 28.5 * 250) / 68.5
    assert found['least_front_n'] + found['least_rear_n'] == pytest.approx(total, rel=1e-3)
    assert found['least_rear_n'] == pytest.approx(total * (middle - 60) / 150, rel=1e-3)


def test_a_push_above_the_balance_point_takes_load_off_the_rear():
    low, high = (race(Car(mass_g=40, rolling_mass_g=3, drag_area=400, cg_z=25, thrust_z=z))['least_rear_n'] for z in (30, 45))
    assert high < low


@settings(max_examples=examples(60))
@given(mass=st.floats(30, 120), area=st.floats(100, 3000), turning=st.floats(0, 15), more=st.floats(1.02, 1.5))
def test_more_of_anything_that_holds_a_car_back_makes_it_slower(mass, area, turning, more):
    car = Car(mass_g=mass, rolling_mass_g=turning + 0.1, drag_area=area)
    time = race(car, step=1e-3)['time_s']
    for worse in (replace(car, mass_g=mass * more), replace(car, drag_area=area * more), replace(car, rolling_mass_g=(turning + .1) * more), replace(car, rolling=0.01 * more)):
        assert race(worse, step=1e-3)['time_s'] > time
    assert race(car, Cartridge(peak_n=9.2 * more), step=1e-3)['time_s'] < time


def test_many_races_at_once_are_the_same_races():
    masses = np.array([35.0, 50.0, 80.0])
    together = race(Car(mass_g=masses, rolling_mass_g=3, drag_area=500), step=1e-3)['time_s']
    assert together == pytest.approx([race(Car(mass_g=m, rolling_mass_g=3, drag_area=500), step=1e-3)['time_s'] for m in masses], rel=1e-12)


def test_published_record_car_of_another_contest():
    """F1 in Schools: about 50 g without cartridge, 20 m; portfolios give 0.19 to 0.25 N of drag, and the record before launch aids was
    1.003 s (constructorsf1.com, 2015). Nothing in the model was fitted to it."""
    from dragsters.race.spread import races, summary
    area = 0.21 / (AIR / 2 * 400) * 1e6
    found = summary(races(Car(mass_g=50, rolling_mass_g=2, drag_area=area), rough=area, calm=area, days=200))
    assert found['low_s'] < 1.003 < found['high_s'] and found['middle_s'] == pytest.approx(1.003, abs=0.05)


# ------------------------------------------------------------------ the car

def test_the_plain_car_is_legal_and_breaking_a_rule_is_seen():
    car = plain_car().with_mass(35.4)
    assert car.weigh()['mass_g'] == pytest.approx(35.4, abs=1e-6)
    assert all(r['passed'] for r in car.judge())
    cases = {'mass': car.with_mass(34.9), 'pocket_height': replace(car, pocket_low=25.0), 'front_wheel_width': replace(car, front=Wheel(30.1, 1.4)), 'eyes_apart': replace(car, eyes=(60, 200)),
             'clips': replace(car, hardware=Hardware(clips=9)), 'front_axle_from_nose': replace(car, front_axle_x=104)}
    for rule, bad in cases.items():
        assert rule in [r['rule'] for r in bad.judge() if not r['passed']], rule


def test_the_2027_theme_wants_one_pair_of_wheels_in_and_one_out():
    row = [r for r in plain_car(season='2027').judge() if r['rule'] == 'inside_out'][0]
    assert not row['passed'] and SEASONS['2027'].unsure
    assert [r for r in plain_car(season='2027', front_inside=False).judge() if r['rule'] == 'inside_out'][0]['passed']


def test_a_wheel_s_inertia_lies_between_a_disc_and_a_hoop():
    for wheel in (Wheel(30, 1.5), Wheel(35, 12), Wheel(38, 14, rim=3)):
        assert 0.5 * wheel.mass(2) < wheel.turning(2) < wheel.mass(2)


def test_a_car_comes_back_from_its_record():
    car = plain_car()
    assert CarSpec.read(json.loads(json.dumps(car.record()))) == car


def test_the_belly_close_to_the_track_ahead_of_the_wheels_hides_them():
    from dragsters.race.score import shows
    car = plain_car()
    dipped = replace(car, stations=(*car.stations[:4], S(198, 41, 50, 2.4, 20, 3, 5), *car.stations[4:]))
    assert shows(dipped, dipped.wheels()[1]) < shows(car, car.wheels()[1]) - 1.5


# ------------------------------------------------------------------ the search

def test_no_car_is_given_to_the_search():
    """Every start is random, and the first cars tried are far from legal."""
    from dragsters.race.search import Layout, aim, open_numbers
    layout, rng = Layout('2025', True, True), np.random.default_rng(3)
    assert min(aim(rng.random(open_numbers(layout)), layout)[0] for _ in range(40)) > 10


def test_a_random_car_has_related_neighbours_and_no_favourite_shape():
    from dragsters.race.search import Layout, _bounds, random_car
    layout, rng = Layout('2025', False, True), np.random.default_rng(11)
    drawn = np.array([random_car(layout, rng) for _ in range(1500)])
    assert 0 < drawn.min() and drawn.max() < 1
    assert np.allclose(drawn.mean(axis=0), 0.5, atol=0.05) and np.allclose(drawn.std(axis=0), 12**-0.5, atol=0.03)  # even between the limits
    names = [b[0] for b in _bounds(layout)]
    alike = np.corrcoef(drawn.T)
    assert alike[names.index('width1'), names.index('width2')] > 0.75
    assert abs(alike[names.index('width1'), names.index('height1')]) < 0.12


def test_a_random_car_is_brought_near_the_rules():
    from dragsters.race.search import Layout, broken, decode, random_car, straighten, waviness
    layout, rng = Layout('2025', False, False), np.random.default_rng(3)
    first = min((random_car(layout, rng) for _ in range(20)), key=lambda u: broken(decode(u, layout))[0])
    near = straighten(first, layout, asks=10)
    assert broken(decode(first, layout))[0] > 10 and waviness(decode(first, layout)) > 40
    assert broken(decode(near, layout))[0] < 2 and waviness(decode(near, layout)) < 40


class Here:
    map = staticmethod(map)


def test_a_search_stops_on_time(tmp_path):
    import time

    from dragsters.race.search import Dragsters, search
    from evolution import log
    from evolution.ladder import Rules
    began, rules = time.monotonic(), Rules(first=2, rung=2, most=1, heats=((1, 1.0),), window=1, sigma=Dragsters.rules.sigma, restart=False)
    found = search('2025', minutes=0.05, seed=1, pool=Here, keep=tmp_path, rules=rules)
    assert time.monotonic() - began < 30 and found['tried'] > 100
    designs = log.read(tmp_path)
    assert len(designs['value']) == found['tried'] and designs['numbers'].shape[1] == 62
    assert all(name for name in designs['missed'][designs['value'] > 10][:, 0])  # every car that broke a rule says which


def test_a_search_gives_the_same_cars_again(monkeypatch):
    from functools import partial

    import dragsters.race.search as here
    from dragsters.race.search import Dragsters, search
    from evolution.ladder import Rules
    monkeypatch.setattr(here, 'straighten', partial(here.straighten, asks=3))  # a car this far from the rules will do here
    rules = Rules(first=2, rung=1, most=1, heats=((1, 1.0),), window=3, sigma=Dragsters.rules.sigma, restart=False)
    a, b = (search('2025', designs=200, seed=2, pool=Here, rules=rules) for _ in range(2))
    assert [(q.kind, q.value) for q in a['ladder'].bag] == [(q.kind, q.value) for q in b['ladder'].bag]
    assert all(c['car'] for c in a['cars'])


def test_no_kind_of_wheels_is_forgotten():
    from dragsters.race.search import Dragsters
    from evolution.ladder import Ladder
    problem = Dragsters('2025')
    assert all(len({problem.family(k) for k in Ladder(problem, budget=1, seed=seed).first()}) == 4 for seed in range(50))


def test_a_found_car_keeps_to_the_rules(season_car):
    from dragsters.race.search import broken
    assert all(r['passed'] for r in season_car.judge())
    assert broken(season_car)[0] == 0
    assert season_car.density >= 0.12 - 1e-9


def test_a_found_car_stays_on_its_wheels_and_the_quick_estimate_agrees_with_the_3d_solution(season_car):
    from dragsters.race import cars
    from dragsters.race.score import score, standing
    solved = cars.solved(season_car)
    assert solved and cars.solved(replace(season_car, front_axle_x=season_car.front_axle_x + .1)) is None
    assert standing(season_car) > 0.03
    with_it, alone = score(season_car, solved=solved), score(season_car)
    for found in (with_it['run'], race_of(season_car, with_it['rough'])):
        assert found['least_front_n'] > 0 and found['least_rear_n'] > 0
    eyes = alone['rough']['parts']['screw eyes']
    assert alone['rough']['drag_area'] - eyes == pytest.approx(solved['drag_area'], rel=0.2)
    assert sum(solved['parts'].values()) == pytest.approx(solved['drag_area'], abs=1)


def race_of(car, air):
    from dragsters.race.score import as_runner
    return race(as_runner(car, air))


def test_the_heavy_cartridge_can_set_a_car_on_its_tail():
    from dragsters.race.score import standing
    car = plain_car().with_mass(35.4)
    w, x = car.weigh(), car.length - car.pocket_depth + 31.0
    middle = (35.4 * w['x'] + 28.5 * x) / 63.9
    assert standing(car) == pytest.approx((221 - middle) / 126)
    assert standing(replace(car, rear_axle_x=205)) < 0 < standing(car)


@pytest.fixture(params=['2025', '2026', '2027'], scope='module')
def season_car(request):
    from dragsters.race.cars import load
    return load(request.param)


# ------------------------------------------------------------------ the files

def test_the_whole_car_as_files(tmp_path):
    pytest.importorskip('cadquery')
    import cadquery as cq
    from dragsters.race import deliver
    car = plain_car().with_mass(35.4)
    made = deliver.write(car, tmp_path, beat=0.95)
    assert all(c['passed'] for c in made['checks']) and len(made['solids']) == 13 + 1
    body = cq.importers.importStep(str(tmp_path / 'race-car-body.step')).val()
    assert body.Volume() == pytest.approx(car.weigh()['body_volume_mm3'], rel=0.005)
    assert 0 <= made['spread']['all_won'] <= made['spread']['races_won'] <= 1
    record = json.loads((tmp_path / 'race-car.json').read_text())
    assert CarSpec.read(record['car']) == car and 'nan' not in (tmp_path / 'scorecard.md').read_text().lower()


def test_sizes_are_measured_right_where_the_belly_curves():
    """At a curved belly the middle between both sides of the axle is not the belly at the axle: a good car was refused for that."""
    pytest.importorskip('cadquery')
    from dragsters.race import deliver, solids
    plain = plain_car()
    at, belly = plain.rear_axle_x, plain.body.at(plain.rear_axle_x)
    here = {k: float(belly[k]) for k in ('width', 'top', 'wide', 'top_power', 'bottom_power')}
    rows = [q for q in plain.stations if abs(q.x - at) > 26] + [S(at + d, bottom=float(belly['bottom']) + rise, **here) for d, rise in ((-14, 2.5), (0, 0), (14, 2.5))]
    car = replace(plain, stations=tuple(sorted(rows, key=lambda q: q.x)))
    beside = car.body.at([at - 4, at + 4])['bottom'].mean() - float(car.body.at(at)['bottom'])
    assert beside > 0.12
    planned, found = car.sizes(), deliver.measured(car, dict(solids.parts(car)))
    assert {k: round(found[k] - planned[k], 3) for k in found if abs(found[k] - planned[k]) > 0.05} == {}


def test_a_car_that_breaks_a_rule_is_not_written(tmp_path):
    pytest.importorskip('cadquery')
    from dragsters.race import deliver
    with pytest.raises(deliver.CarFailed, match='Lowest point of the cartridge hole'):
        deliver.write(replace(plain_car(), pocket_low=25.0).with_mass(35.4), tmp_path)
    assert not list(tmp_path.iterdir())
