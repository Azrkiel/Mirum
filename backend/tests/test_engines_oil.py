"""The oil film at every speed: against Raimondi and Boyd, against Reynolds' equation solved on a grid, and against itself."""
from types import SimpleNamespace

import numpy as np
import pytest
from backend.engines import life, oil
from backend.engines.layout import Layout
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples

V8, STAR = Layout(2, 4, gap=90), Layout(4, 3)


def floats(aspect, sommerfeld, *, d=0.05, rpm=3000.0, **how):
    """Eccentricity of bearings of these widths under a steady load with these Sommerfeld numbers."""
    aspect, sommerfeld = np.broadcast_arrays(np.atleast_1d(np.asarray(aspect, float)), np.atleast_1d(np.asarray(sommerfeld, float)))
    n, w, c, T = len(aspect), aspect * d, life.CLEARANCE * d, np.full(len(aspect), 400.0)
    for _ in range(8):  # the load that makes this number depends on how warm the oil gets
        load = np.zeros((n, 120, 2))
        load[..., 1] = -(life.viscosity(T) * (rpm / 60) / sommerfeld * (d / 2 / c) ** 2 * w * d)[:, None]
        thin, warm = life.film(load, np.full(n, rpm), np.full(n, d), w, eases=oil.easing(aspect), turns=6, **how)
        T = 0.4 * T + 0.6 * warm
    return 1 - thin / c


def test_bearings_of_any_width_float_as_raimondi_and_boyd_say():
    aspect, e = np.meshgrid(oil.ASPECTS, oil.ECCENTRIC, indexing='ij')
    assert floats(aspect.ravel(), oil.SOMMERFELD.ravel()) == pytest.approx(e.ravel(), abs=0.008)


def reynolds(e, aspect, around=181, across=25):
    """Sommerfeld's number of a steady bearing from Reynolds' equation on a grid, oil that tears where it is pulled: nothing of it is used by ``oil.py``."""
    turn, z = np.linspace(0, 2 * np.pi, around)[:-1], np.linspace(-aspect, aspect, across)  # both over the radius
    dt, dz, h = turn[1], z[1] - z[0], 1 + e * np.cos(turn)
    half = (1 + e * np.cos(turn + dt / 2)) ** 3
    back = np.roll(half, 1)
    push = 6 * e * np.sin(turn) * dt**2  # of speed x viscosity / (clearance over radius)^2
    side = h**3 * (dt / dz) ** 2
    whole = half + back + 2 * side
    p = np.zeros((around - 1, across))
    kind = (np.add.outer(np.arange(around - 1), np.arange(across)) % 2).astype(bool)
    for _ in range(1500):
        for now in (kind, ~kind):
            new = (half[:, None] * np.roll(p, -1, 0) + back[:, None] * np.roll(p, 1, 0) + side[:, None] * (np.roll(p, 1, 1) + np.roll(p, -1, 1)) + push[:, None]) / whole[:, None]
            p = np.where(now, np.maximum(p + 1.85 * (new - p), 0), p)
            p[:, 0] = p[:, -1] = 0
    along, over = (p * np.cos(turn)[:, None]).sum() * dt * dz, (p * np.sin(turn)[:, None]).sum() * dt * dz
    return 2 * aspect / np.hypot(along, over) / np.pi  # load per length and width, in the number's own units


@pytest.mark.parametrize('e, aspect', [(0.4, 0.5), (0.8, 0.5), (0.6, 1.0), (0.8, 0.35), (0.9, 0.25), (0.6, 0.7)])
def test_reynolds_equation_on_a_grid_says_the_same_between_the_rows_too(e, aspect):
    assert oil.narrow(e, aspect) * oil.easing(aspect)(np.array([e]))[0] == pytest.approx(reynolds(e, aspect), rel=0.10)


@settings(max_examples=examples(60))
@given(a=st.floats(0.0, 1.0), b=st.floats(0.0, 1.0), e=st.floats(0.05, 0.998), f=st.floats(0.05, 0.998))
def test_wider_bearings_and_thinner_films_are_further_from_the_narrow_ones(a, b, e, f):
    (a, b), (e, f) = sorted((a, b)), sorted((e, f))
    at = lambda w, x: float(oil.easing(w)(np.array([x]))[0])  # noqa: E731
    assert 1 <= at(a, e) <= at(b, e) + 1e-9 and at(a, e) <= at(a, f) * 1.001
    assert at(0.0, f) == pytest.approx(1)


@settings(max_examples=examples(12), deadline=None)
@given(number=st.floats(0.05, 2.0), aspect=st.floats(0.25, 0.9), more=st.floats(1.1, 3.0))
def test_more_load_or_a_groove_make_a_thinner_film(number, aspect, more):
    usual, loaded, grooved = floats(np.full(3, aspect), [number, number / more, number], cut=np.array([[1.0], [1.0], [more]]))
    assert loaded > usual - 1e-6 and grooved > usual - 1e-6


def test_what_the_quick_question_of_the_search_answers_is_as_it_was():
    load = np.zeros((1, 360, 2))
    load[..., 1] = -4000.0
    d, w, rpm = np.array([0.045]), np.array([0.018]), np.array([6000.0])
    plain = life.film(load, rpm, d, w)
    assert life.film(load, rpm, d, w, eases=lambda e: 1.0, cut=np.ones((1, 360)), feed=1.0)[0] == pytest.approx(plain[0], rel=1e-12)
    assert life.film(load, rpm, d, w, eases=oil.easing(w / d))[0] < plain[0]
    assert life.film(load, rpm, d, w, feed=0.3)[1] > plain[1]  # less oil gets hotter


def test_the_groove_lies_over_the_upper_half():
    down, up = np.zeros((1, 4, 2)), np.zeros((1, 4, 2))
    first = np.radians(V8.directions()[0])  # the loads' second axis points along the first cylinder
    up[...] = (-np.sin(first), np.cos(first))
    down[...] = -up
    assert (oil.grooved(down, V8) == 1).all() and (oil.grooved(up, V8) > 4).all()
    assert (oil.grooved(up, STAR) == 1).all()


def test_an_engine_from_idling_to_its_highest_speed():
    sizes = {'pin': .042, 'pin_width': .030, 'rod_width': .0165, 'main': .052, 'main_width': .019, 'one_piston': .33, 'one_rod': .30}
    asked = []

    def run(load):
        rpm = oil.speeds(9000.0)
        asked.append(load)
        x = np.radians(np.arange(360) * 2.0)
        pressure = 1e5 + load * 70e5 * np.exp(-((np.degrees(x) - 370) / 28) ** 2)[None] * np.ones((len(rpm), 1))
        return {'rpm': rpm, 'chamber': {'stroke': np.full(len(rpm), .075), 'rod': np.full(len(rpm), .130), 'bore': np.full(len(rpm), .092)}, 'cycle': {'pressure': pressure}}
    found = oil.sweep(V8, {k: np.array([x]) for k, x in sizes.items()}, 0, run)
    assert asked == [1.0, oil.ROLLS] and found['rpm'][0] == 900 and found['rpm'][-1] == pytest.approx(9450)
    full, rolling, corner = (found[k]['big end'][0] for k in ('pulling', 'rolling', 'corner'))
    assert (full > 0).all() and (corner <= full).all() and full[0] < rolling[0]
    assert full.argmax() not in (0, len(full) - 1)  # thin where it turns slowly under full load, and thin again where pistons and rods pull hardest
    w = oil.worst(found)
    fast = found['rpm'] >= oil.PULLS * found['rpm'][-1]
    assert w['film'] == min(float(found[h][p][0][fast | (h == 'rolling')].min()) for h in oil.WORDS for p in ('big end', 'main'))
    told = oil.check(found)
    assert told['passed'] == (w['film'] >= oil.LIMIT) and f'{w["rpm"]:,.0f} rpm' in told['says']
    rows = oil.table(found)
    assert len(rows) == oil.SPEEDS and rows[0]['rpm'] == 900 and all(r['oil_c'] > 100 for r in rows)


def test_a_ring_of_cylinders_has_no_such_bearings():
    assert oil.sweep(SimpleNamespace(kind='ring'), {}, 0, None) is None
