"""The crash, held against tubes that were really crushed, against sums on paper, and against itself."""
import numpy as np
import pytest
from cars import crash, deliver
from cars.car import NAMES, PLACES, Built, decode
from cars.judge import LIMITS
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples
from tests.made_engines import plan

MIDDLE = Built(plan('star-of-12'), decode(np.full(len(NAMES), 0.5)))
CUBE = st.lists(st.floats(0, 1), min_size=len(NAMES), max_size=len(NAMES)).map(np.array)
STEEL = crash.METALS['mild steel, Cape Town']
# University of Cape Town, tables 4.4: 340 kg dropped on square steel tubes of 50 mm with 1.6 mm of wall, 300 to 500 mm long: m/s, mm crushed
DROPPED = ((7.99, 255), (7.25, 238), (6.49, 190), (5.76, 145), (8.75, 323), (8.00, 285), (7.25, 229), (6.49, 192), (8.00, 292), (7.25, 235), (6.50, 184), (6.50, 165))


def dropped(speed):
    slow = crash.folds(0.050, 0.0016, STEEL['flow'])
    return crash.hit(340, speed, lambda x, v: slow * crash.quicker(v, 0.050, 0.0016, STEEL['rate']), 1.0, push=340 * crash.G)['used'] * 1e3


@pytest.mark.parametrize('speed, crushed', DROPPED)
def test_a_steel_tube_folds_as_far_as_it_did_on_the_drop_tower(speed, crushed):
    assert dropped(speed) == pytest.approx(crushed, rel=0.15)


def test_all_the_drops_together_are_neither_too_soft_nor_too_hard():
    assert np.mean([dropped(v) / mm for v, mm in DROPPED]) == pytest.approx(1, abs=0.03)


def test_slow_folding_as_printed():
    assert crash.folds(0.050, 0.0016, 328e6) == pytest.approx(34.5e3, rel=0.02)  # the thesis' own sum
    aluminium = [crash.folds(0.080, wall, 1.0) for wall in (0.0019, 0.00246)]
    assert aluminium[1] / aluminium[0] == pytest.approx(32.8 / 21.3, rel=0.01)  # whatever the strength


@settings(max_examples=examples(60))
@given(mass=st.floats(300, 3000), speed=st.floats(2, 30), other=st.sampled_from([np.inf, 500.0, 1100.0, 4000.0]), wanted=st.floats(5, 60))
def test_a_steady_force_stops_a_car_as_on_paper(mass, speed, other, wanted):
    pull = wanted * crash.G * mass
    shared = mass if np.isinf(other) else mass * other / (mass + other)
    run = crash.hit(mass, speed, lambda x, v: pull, 99.0, other=other)
    assert run['used'] == pytest.approx(shared * speed**2 / 2 / pull, rel=2e-3)
    assert run['time'] == pytest.approx(shared * speed / pull, rel=2e-3)
    assert run['work'] == pytest.approx(shared * speed**2 / 2, rel=2e-3) and run['left'] == 0


@settings(max_examples=examples(40))
@given(speed=st.floats(3, 25), stiff=st.floats(1e5, 3e6), length=st.floats(0.05, 1.5))
def test_no_energy_comes_or_goes(speed, stiff, length):
    run = crash.hit(1200, speed, lambda x, v: stiff * x, length)
    assert run['work'] == pytest.approx(0.5 * 1200 * speed**2, rel=5e-3)
    assert (np.diff(run['v']) <= 0).all() and (np.diff(run['x']) >= 0).all()
    within = speed * np.sqrt(1200 / stiff)  # what the spring alone needs
    assert (run['left'] > 0) == (within > length) or within == pytest.approx(length, rel=0.01)
    if run['left'] > 0 and within > 1.01 * length:
        assert run['left'] == pytest.approx(np.sqrt(speed**2 - stiff * length**2 / 1200), rel=0.02, abs=0.05)


@settings(max_examples=examples(40))
@given(speed=st.floats(8, 25), pull=st.floats(5, 45))
def test_what_the_belts_do_as_on_paper(speed, pull):
    a = pull * crash.G
    t = np.linspace(0, speed / a, 2000)
    given_ = crash.belted(t, speed - a * t)
    loose = np.sqrt(2 * a * crash.FLIES)  # how much faster than the car somebody is when the belt is tight
    together = np.sqrt(2 * crash.FLIES / a) + 2 * crash.GIVES / loose
    if loose < speed and together < speed / a:  # the car still slows down when both go equally fast
        assert given_ == pytest.approx((a + loose**2 / 2 / crash.GIVES) / crash.G, rel=0.01)
    else:  # the car stands before that: the people stop over the give of the belt and what the car still moved
        rest = 0.0 if loose >= speed else speed**2 / 2 / a - (speed * np.sqrt(2 * crash.FLIES / a) - crash.FLIES)
        assert given_ == pytest.approx(speed**2 / 2 / (crash.GIVES + rest) / crash.G, rel=0.01)


def test_a_car_that_stops_dead_leaves_everything_to_the_belts():
    assert crash.belted([0, 1e-4], [15.56, 0.0]) == pytest.approx(15.56**2 / 2 / crash.GIVES / crash.G, rel=0.01)


@settings(max_examples=examples(60))
@given(wall=st.floats(0.001, 0.010), side=st.floats(0.06, 0.15))
def test_walls_are_found_again_from_their_force(wall, side):
    assert crash.laid_for(crash.crumbles(4 * side, wall, crash.EATS[1]), 4 * side, crash.EATS[1]) == pytest.approx(wall, rel=1e-6)
    assert crash.wall_for(crash.folds(side, wall, 188e6), side, 188e6) == pytest.approx(wall, rel=1e-4)


def test_a_wide_thin_or_long_tube_buckles_first():
    assert crash.buckles(0.1, 0.1, 0.001, 0.3) < crash.crumbles(0.4, 0.001, crash.EATS[2])  # a wall of a hundredth of its side goes into waves
    assert crash.buckles(0.1, 0.1, 0.005, 0.3) > crash.crumbles(0.4, 0.005, crash.EATS[2])
    assert crash.buckles(0.1, 0.1, 0.005, 4.0) == pytest.approx(crash.buckles(0.1, 0.1, 0.005, 2.0) / 4)  # Euler


@settings(max_examples=examples(60))
@given(u=CUBE, place=st.sampled_from(PLACES))
def test_tubes_hold_wherever_there_is_room_for_them(u, place):
    car = Built(plan('star-of-12', place), decode(u))
    c, found = car.crash, crash.crash(car)
    if c['crush'] >= 15.56**2 / 2 / crash.G / LIMITS['crash_g']:
        assert found['front']['cases'][1]['used'] <= 1
    if c['behind'] >= LIMITS['rear_m']:
        assert found['rear']['cases'][1]['used'] <= 1
    for end in ('front', 'rear'):
        weak, likely, strong = found[end]['cases']
        assert weak['used'] >= likely['used'] >= strong['used'] and weak['stands_kmh'] < likely['stands_kmh'] < strong['stands_kmh']
        for q in (weak, likely, strong):
            assert (q['left_kmh'] > 0) == (q['used'] > 1)
            assert (q['stands_kmh'] > found[end]['speed'] * 3.6) == (q['used'] <= 1) or q['used'] == pytest.approx(1, abs=0.01)  # the sum and the steps agree
            assert q['run']['work'] == pytest.approx((crash.energy_front if end == 'front' else crash.energy_rear)(car.mass), rel=0.01)
        assert c[f'{end}_wall'] <= crash.THICKEST and min(crash.upright(c).values()) > 0


def test_a_heavier_car_gets_stronger_tubes_and_a_longer_nose_weaker_ones():
    a, heavy, long = crash.tubes(1250, 0.55, 0.8, 0.4, 0.5), crash.tubes(1700, 0.55, 0.8, 0.4, 0.5), crash.tubes(1250, 0.70, 0.95, 0.5, 0.6)
    assert heavy['front_wall'] > a['front_wall'] > long['front_wall'] and heavy['rear_wall'] > a['rear_wall'] > long['rear_wall']
    assert heavy['front_kg'] > a['front_kg'] > 1


def test_the_block_from_behind_gives_the_car_what_it_has_to_take():
    assert crash.energy_rear(1100.0) == pytest.approx(0.25 * 1100 * (50 / 3.6) ** 2)
    assert crash.energy_rear(1e9) == pytest.approx(0.5 * 1100 * (50 / 3.6) ** 2, rel=1e-5)


def test_the_scorecard_tells_what_the_weakest_carbon_does():
    found = crash.crash(MIDDLE)
    checks = {q['name'].split(':')[0]: q for q in crash.checks(found)}
    assert len(checks) == 4 and all(q['passed'] for q in checks.values())
    text = '\n'.join(deliver.crashed({'car': MIDDLE, 'crash': found}))
    weak = found['front']['cases'][0]
    assert weak['left_kmh'] > 0 and f'{weak["left_kmh"]:.0f} km/h left' in text and 'can only be measured' in text
    rows = crash.rows(found)
    assert rows[0] == {'ms': 0, 'kmh': 56.0, 'crushed_mm': 0, 'g': 0.0} and rows[-1]['kmh'] < 2 and rows[-1]['crushed_mm'] <= found['front']['length'] * 1e3


def test_a_nose_that_is_too_short_fails():
    from types import SimpleNamespace
    short = {**MIDDLE.crash, 'crush': 0.25, 'behind': 0.15}
    found = crash.crash(SimpleNamespace(crash=short, mass=MIDDLE.mass))
    told = crash.checks(found)
    assert [q['passed'] for q in told[:3]] == [False, False, False]
