"""The skin of a car: closed, smooth, over everything that is under it, and laid out so that nothing hides behind a fender."""
import numpy as np
import pytest
from cars.car import NAMES, Built, decode
from cars.flow import mesh, wheel
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples
from tests.made_engines import plan as with_engine

CUBE = st.lists(st.floats(0, 1), min_size=len(NAMES), max_size=len(NAMES)).map(np.array)
PLANS = st.sampled_from([with_engine('star-of-12'), with_engine('flat-12', 'front', 'stagger'), with_engine('w15', 'rear', 'line'), with_engine('w9', 'pair', 'side')])


@settings(max_examples=examples(40))
@given(CUBE, PLANS, st.booleans())
def test_points_of_the_skin_lie_on_the_skin(u, plan, fast):
    shell = Built(plan, decode(u)).shell(fast)
    s = np.linspace(0.02, 0.99, 15)
    y, z = shell.section(s, 41, rays=241)
    x = shell.x_of(s) / 1e3
    assert np.isfinite(y).all() and np.isfinite(z).all() and (y >= 0).all()
    deep = shell.depth(np.repeat(x[:, None], 39, 1), y[:, 1:-1] / 1e3, z[:, 1:-1] / 1e3)
    assert np.abs(deep - 1).max() < 0.10  # points between two columns lie on a chord
    assert (shell.depth(x, 0 * x, shell.hull(x)['wide']) < 1).all()


@settings(max_examples=examples(12))
@given(CUBE, PLANS)
def test_the_skin_is_closed_and_as_large_as_its_sections_say(u, plan):
    shell = Built(plan, decode(u)).shell()
    points, faces = mesh(shell, 120, 61)
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    _, count = np.unique(edges, axis=0, return_counts=True)
    assert (count == 2).all()  # every edge belongs to two triangles
    a, b, c = (points[faces[:, k]] / 1e3 for k in range(3))
    volume = abs(np.einsum('ij,ij->i', a, np.cross(b, c)).sum() / 6)
    assert volume == pytest.approx(shell.sized['volume'], rel=0.03)


@settings(max_examples=examples(30))
@given(CUBE, PLANS)
def test_for_top_speed_the_floor_stands_higher(u, plan):
    car = Built(plan, decode(u))
    x = np.linspace(car.at['front'], car.at['wall'], 9)
    assert np.allclose(car.floor_at(x, True) - car.floor_at(x, False), 0.020, atol=1e-9) or car.v['throat'] == 0
    assert car.shell(True).sized['length'] == pytest.approx(car.shell(False).sized['length'])


@settings(max_examples=examples(30))
@given(CUBE, PLANS)
def test_a_fender_covers_its_wheel_when_it_is_high_enough(u, plan):
    car = Built(plan, decode(u))
    shell = car.shell()
    for x, t, track in ((car.at['front'], car.tyres[0], car.tracks[0]), (car.at['rear'], car.tyres[1], car.tracks[1])):
        assert shell.depth(x, track / 2, t.outer + 0.03) < 1.01


def test_a_wheel_is_closed():
    car = Built(with_engine(), decode(np.full(len(NAMES), 0.5)))
    points, faces = wheel(1.0, 0.8, car.tyres[0])
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    index = np.unique(np.round(points, 3), axis=0, return_inverse=True)[1].reshape(-1)
    sides = np.sort(index[edges], axis=1)
    sides = sides[sides[:, 0] != sides[:, 1]]
    assert (np.unique(sides, axis=0, return_counts=True)[1] % 2 == 0).all()
