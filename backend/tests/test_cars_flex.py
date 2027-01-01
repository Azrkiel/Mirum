"""The body in the wind: plates as in the textbook and as finite elements give them, a wing as a beam, and every panel held."""
from dataclasses import replace

import numpy as np
import pytest
from cars import deliver, flex, shells
from cars.car import NAMES, PLACES, Built, decode
from cars.judge import judge
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples
from tests.made_engines import plan

MIDDLE = Built(plan('star-of-12'), decode(np.full(len(NAMES), 0.5)))
CUBE = st.lists(st.floats(0, 1), min_size=len(NAMES), max_size=len(NAMES)).map(np.array)


@pytest.mark.parametrize('long, moves, bends', [(1.0, 0.00406, 0.0479), (1.2, 0.00564, 0.0627), (1.5, 0.00772, 0.0812), (2.0, 0.01013, 0.1017), (3.0, 0.01223, 0.1189), (12.0, 0.01302, 0.1250)])
def test_a_plate_gives_way_as_in_timoshenkos_table(long, moves, bends):
    wide, press, core = 0.5, 9e3, 0.010
    moved, pull = flex.plate(press, wide, long * wide, core)
    assert moved == pytest.approx(moves * press * wide**4 / flex.stiff(core), rel=0.005)
    assert pull * flex.FACE * (core + flex.FACE) == pytest.approx(bends * press * wide**2, rel=0.005)


def pressed(wide, long, core, press, n=8):
    """The same plate as finite elements, resting on its edges."""
    points, faces, _ = shells.lattice([(2, 0.0, (0, long), (0, wide), 'plate')], wide / n)
    edge = np.isclose(points[:, 0] % long, 0) | np.isclose(points[:, 0], long) | np.isclose(points[:, 1] % wide, 0) | np.isclose(points[:, 1], wide)
    area = np.linalg.norm(np.cross(points[faces[:, 1]] - points[faces[:, 0]], points[faces[:, 2]] - points[faces[:, 0]]), axis=1) / 2
    each = np.zeros(len(points))
    np.add.at(each, faces.ravel(), np.repeat(area / 3, 3))
    fixed = [6 * k + 2 for k in np.flatnonzero(edge)] + [0, 1, 6 * (len(points) - 1) + 1]
    moved, _ = shells.solve(points, faces, flex.FACE, core, fixed, {6 * k + 2: press * q for k, q in enumerate(each)})
    return float(moved[:, 2].max())


@pytest.mark.parametrize('long', [0.5, 0.9])
def test_finite_elements_say_the_same(long):
    assert pressed(0.5, long, 0.010, 5e3) == pytest.approx(float(flex.plate(5e3, 0.5, long, 0.010)[0]), rel=0.03)


@settings(max_examples=examples(80))
@given(press=st.floats(500, 30e3), wide=st.floats(0.1, 1.5), long=st.floats(0.1, 2.5), core=st.sampled_from(list(flex.CORES)), more=st.floats(1.05, 3))
def test_more_air_moves_it_more_and_more_core_less(press, wide, long, core, more):
    moved, pull = flex.plate(press, wide, long, core)
    assert flex.plate(press, long, wide, core)[0] == pytest.approx(moved)  # which side is called wide does not matter
    assert flex.plate(press * more, wide, long, core)[0] == pytest.approx(moved * more) and flex.plate(press, wide * more, long * more, core)[0] == pytest.approx(moved * more**4)
    assert flex.plate(press, wide, long, core * more)[0] < moved and flex.plate(press, wide, long, core * more)[1] < pull
    sail = flex.bulges(press, wide, long, core)
    assert 0 < sail <= moved * 1.0001  # a sail only helps
    assert flex.bulges(press * more, wide, long, core) > sail


def test_the_plain_skin_is_as_heavy_as_the_car_weighs_it():
    assert flex.FACE * 2 + flex.MAT == pytest.approx(0.0025)  # as solids_body.py draws it
    mat = (flex.SKIN - 2 * flex.FACE * 1550) / flex.MAT
    assert 400 < mat < 700  # kg/m3: a mat full of resin, neither foam nor solid carbon
    solid = flex.YOUNG / (1 - flex.NU**2) * 0.0025**3 / 12
    assert flex.stiff(flex.MAT) == pytest.approx(solid, rel=0.25)


def test_suctions_grow_towards_the_speed_of_sound():
    assert flex.pulls(20.0) == pytest.approx(0.6 * 400, rel=0.002)
    assert flex.pulls(530 / 3.6) == pytest.approx(0.6 * (530 / 3.6) ** 2 / np.sqrt(1 - (530 / 3.6 / 343) ** 2))


@settings(max_examples=examples(40))
@given(u=CUBE, place=st.sampled_from(PLACES), fan=st.booleans())
def test_every_panel_of_any_car_is_held_and_weighed(u, place, fan):
    car = Built(plan('star-of-12', place, fan=fan), decode(u))
    found = car.held
    assert {q['name'] for q in found['rows']} <= set(flex.PULLS) and len(found['rows']) >= 6
    for q in found['rows']:
        low, likely, high = q['moves']
        assert 0 < low < likely < high
        assert q['held'] and high <= q['free'] / flex.LEVEL * 1.0001 and q['pull'] <= flex.STANDS
        assert q['kg'] >= 0 and 0 <= q['lines'] <= flex.LINES
    assert found['kg'] == pytest.approx(sum(q['kg'] for q in found['rows']))
    assert found['kg'] == next(q.kg for q in car.parts if q.name.startswith('cores and stays'))
    assert any('floor' in q['name'] for q in found['rows']) != fan


@settings(max_examples=examples(40))
@given(wide=st.floats(0.2, 1.5), long=st.floats(0.2, 2.5), slow=st.floats(20, 100), name=st.sampled_from(sorted(flex.PULLS)))
def test_a_faster_car_needs_no_less_to_hold_its_skin(wide, long, slow, name):
    row = {'name': name, 'count': 1, 'wide': wide, 'long': long}
    assert flex.built(row, slow)['kg'] <= flex.built(row, slow * 1.4)['kg'] + 1e-9


def test_a_wing_bends_as_a_beam_on_two_struts():
    found = flex.wing(MIDDLE, 90.0)
    v = MIDDLE.v
    span, chord, each = found['span'], v['chord'], found['down'] / found['span']
    s = np.linspace(0, 1, 2000)
    half = 5 * 0.13 * (0.2969 * np.sqrt(s) - 0.1260 * s - 0.3516 * s**2 + 0.2843 * s**3 - 0.1036 * s**4) * chord
    second = 2 * 1e-3 * np.trapezoid(half**2, s * chord)
    over, between = span / 2 - found['foot'], 2 * found['foot']
    middle = each * between**2 * (5 * between**2 - 24 * over**2) / 384 / flex.YOUNG / second
    tip = each * over * (3 * over**3 + 6 * over**2 * between - between**3) / 24 / flex.YOUNG / second
    assert found['moves'] == pytest.approx(max(abs(middle), abs(tip)), rel=0.03)


def test_the_scorecard_tells_of_the_worst_panel():
    rows = MIDDLE.held['rows']
    found = {**MIDDLE.held, 'wing': flex.wing(MIDDLE), 'left': {'front': 0.03, 'rear': 0.005}, 'sinks': [0.0, 0.001, 0.002], 'top': 147.0, 'was': 147.1, 'speed': MIDDLE.make.rated}
    told = flex.checks(found)
    assert [q['passed'] for q in told] == [True, False, True]
    text = '\n'.join(deliver.bends({'bent': found}))
    assert all(q['name'] in text for q in rows) and '-0.4 km/h' in text and 'not measured' in text
    assert len(flex.table(found)) == len(rows)


def test_a_wing_that_bends_too_far_misses_a_limit_of_the_search():
    v, name = {**decode(np.full(len(NAMES), 0.5)), 'span': 0.9, 'lift_fast': 0.2}, 'wing that stays straight'
    for chord, lift, bends in ((0.12, 2.0, True), (0.44, 0.5, False)):
        car = Built(replace(plan('w15'), race=True), {**v, 'chord': chord, 'lift': lift})
        q = judge(car, detail=True)
        assert (flex.wing(car, q['lap_run']['fastest'])['moves'] > flex.WING) == bends == (q['misses'][name] > 0)
