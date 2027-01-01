"""Smooth bodies: the law between sections, the CAD skin through it, and the air estimate against known answers."""
import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from backend.tests.hypothesis_profiles import examples
from smooth.law import Body, LawError, Station


def car_like():
    return Body([Station(0, 0, 14, 14, 14), Station(40, 35, 21, 7, 14), Station(120, 30, 36, 10, 20), Station(185, 42, 51, 5, 28), Station(255, 30, 51, 21, 36)])


def ellipsoid(length=300.0, wide=50.0, z=5000.0, n=13):
    out = []
    for x in np.linspace(0, length, n):
        r = wide / 2 * math.sqrt(max(0.0, 1 - (2 * x / length - 1) ** 2))
        out.append(Station(float(x), 2 * r, z + r, z - r, z) if 0 < x < length else Station(float(x), 0, z, z, z))
    return Body(out, round_tail=True)


@settings(max_examples=examples(100))
@given(st.data())
def test_goes_through_every_section_and_never_swells_past_its_neighbours(data):
    count = data.draw(st.integers(2, 7))
    number = st.floats(5, 60)
    stations, x = [], 0.0
    for _ in range(count):
        low, high = data.draw(st.floats(-20, 20)), data.draw(number)
        stations.append(Station(x, data.draw(number), low + high, low, low + high * data.draw(st.floats(.2, .8))))
        x += data.draw(st.floats(10, 80))
    body = Body(stations, round_nose=False)
    for q in stations:
        found = body.at(q.x)
        assert float(found['width']) == pytest.approx(q.width, abs=1e-6)
        assert float(found['top']) == pytest.approx(q.top, abs=1e-6)
        assert float(found['bottom']) == pytest.approx(q.bottom, abs=1e-6)
    for name in ('width', 'top', 'bottom'):
        values = [getattr(q, name) for q in stations]
        room = 0.05 * (max(values) - min(values)) + 1e-6
        for a, b in zip(stations, stations[1:]):
            seen = body.at(np.linspace(a.x, b.x, 40))[name]
            low, high = sorted((getattr(a, name), getattr(b, name)))
            assert seen.min() >= low - room and seen.max() <= high + room


def test_volume_of_an_ellipsoid():
    # 13 sections of it: the law between them is not the ellipsoid itself, but close
    assert ellipsoid().volume() == pytest.approx(math.pi / 6 * 300 * 50 * 50, rel=2e-3)


@pytest.mark.parametrize('stations, says', [
    ([Station(0, 0, 5, 5, 5)], 'two sections'),
    ([Station(1, 0, 5, 5, 5), Station(9, 5, 9, 1, 5)], 'at 0'),
    ([Station(0, 0, 5, 5, 5), Station(9, 5, 1, 9, 5)], 'widest line'),
    ([Station(0, 4, 5, 5, 5), Station(9, 5, 9, 1, 5)], 'rounded end'),
    ([Station(0, 0, 5, 5, 5), Station(9, float('nan'), 9, 1, 5)], 'ordinary number'),
])
def test_says_what_is_wrong(stations, says):
    with pytest.raises(LawError, match=says):
        Body(stations)


def test_the_skin_is_one_solid_with_the_law_s_size_volume_and_sections():
    pytest.importorskip('cadquery')
    import cadquery as cq
    from smooth.skin import solid
    body = car_like()
    made = solid(body)
    assert made.isValid() and len(made.Faces()) == 3
    assert made.Volume() == pytest.approx(body.volume(), rel=2e-4)
    assert made.Center().y == pytest.approx(0, abs=1e-6)
    for x in (20.0, 40.0, 85.0, 120.0, 150.0, 185.0, 220.0, 250.0):
        cut = made.intersect(cq.Solid.makeBox(1e-3, 200, 200, cq.Vector(x, -100, -50)))
        assert cut.Volume() / 1e-3 == pytest.approx(float(body.areas(x)[0]), rel=2e-3)


def test_the_two_halves_meet_without_a_crease_or_a_step_in_curvature():
    pytest.importorskip('cadquery')
    from smooth.skin import control_net
    from scipy.interpolate import BSpline
    poles, _, tv = control_net(car_like())
    row = BSpline(tv, np.moveaxis(poles, 1, 0), 3)
    for end in (0.0, 1.0):
        first, second = row(end, 1), row(end, 2)
        assert np.abs(first[:, 2]).max() < 1e-6 and np.abs(first[:, 0]).max() < 1e-6  # flat across the middle
        assert np.abs(second[:, 1]).max() < 1e-3 * np.abs(first[:, 1]).max() + 1e-6


# ------------------------------------------------------------------ the air

def test_pressure_on_a_sphere_and_on_a_slender_body():
    from smooth.panels import air
    ball = air(ellipsoid(100, 100), trip_mm=2.0)
    assert ball.pressure.max() == pytest.approx(1.0, abs=0.07)  # where the air stops
    slim = air(ellipsoid(300, 50), trip_mm=2.0)
    # an ellipsoid six times as long as wide: the fastest air is 4.5 % faster (Lamb), so the pressure is 1 - 1.045^2
    assert slim.pressure[18:38].min() == pytest.approx(1 - 1.045**2, abs=0.012)


def test_friction_of_a_long_slender_body_is_close_to_a_flat_plate():
    from smooth.panels import NU, air
    speed, body = 20.0, ellipsoid(300, 20)
    rough, calm = air(body, trip_mm=1.0, speed=speed), air(body, speed=speed)
    re = speed * 0.3 / NU
    assert rough.friction / rough.wetted == pytest.approx(0.074 / re**0.2, rel=0.15)
    # laminar for most of its length: above a laminar plate, and well below a turbulent one
    assert 1.328 / re**0.5 < calm.friction / calm.wetted < 0.6 * 0.074 / re**0.2
    assert calm.drag_area < rough.drag_area


def test_air_that_turns_back_does_not_push():
    """The property below found this one: at a bulge of 56 mm in 15 mm of length the air came out at 180 times the free speed, some of it
    the wrong way round, and its rubbing there was booked as thrust."""
    from smooth.panels import air
    found = air(Body([Station(0, 0, 20, 20, 20), Station(15, 19, 16.8125, 5.34375, 11.078125), Station(30, 8, 63.5, 7.5, 35.5), Station(70, 8, 27, 19, 23), Station(100, 8, 10, 2, 6)]), along=32, around=9)
    assert found.friction > 0.0015 * found.wetted


@settings(max_examples=examples(40))
@given(st.data())
def test_no_body_gets_a_push_from_the_air(data):
    """A search over free shapes found bodies with deep waists whose estimated drag was below zero: the air had let go of nearly the
    whole skin, and the estimate booked the missing suction as thrust. Whatever the shape, the air costs at least the rubbing of
    most of a smooth skin, and none of it is negative."""
    from smooth.panels import air
    stations, x = [Station(0, 0, 20, 20, 20)], 0.0
    for _ in range(data.draw(st.integers(2, 6))):
        x += data.draw(st.floats(15, 90))
        low, high = data.draw(st.floats(2, 25)), data.draw(st.floats(8, 60))
        stations.append(Station(x, data.draw(st.floats(8, 60)), low + high, low, low + high * data.draw(st.floats(.2, .8))))
    found = air(Body(stations), along=32, around=9)
    assert found.form >= 0.15 * found.friction * (1 - 1e-9) and found.base >= 0 and found.vortex >= 0
    assert found.friction > 0.0015 * found.wetted  # a laminar plate of 0.3 m at 20 m/s: 0.0021
    assert found.drag_area == pytest.approx(found.friction + found.form + found.base + found.vortex)


@pytest.mark.parametrize('along', [28, 32, 36, 56])
def test_a_stub_with_a_folded_nose_costs_much_and_pushes_nobody(along):
    """The law folds the nose of this stub into slivers 0.04 mm long. The air there once came out at 500 times the free speed, and rubbed the wrong way."""
    from smooth.panels import FASTEST, air
    found = air(Body([Station(0, 0, 20, 20, 20), Station(15, 21, 16.25, 5.25, 10.75), Station(30, 8, 15, 2, 8.5)]), along=along, around=9)
    assert 0.003 * found.wetted < found.friction < 0.02 * found.wetted
    assert found.pressure.min() >= 1 - FASTEST**2 - 1e-9 and found.drag_area > ellipsoid_drag()


def ellipsoid_drag():
    from smooth.panels import air
    return air(ellipsoid(300, 50)).drag_area


def test_a_body_near_the_track_is_pulled_down_and_one_far_from_it_is_not():
    from smooth.panels import air
    far, near = air(ellipsoid(300, 50, 5000)), air(ellipsoid(300, 50, 28))
    assert abs(far.lift_area) < 2 and near.lift_area < -50


def test_a_blunter_tail_costs_more():
    from smooth.panels import air
    def with_tail(size):
        return air(Body([Station(0, 0, 5000, 5000, 5000), Station(100, 40, 5020, 4980, 5000), Station(250, size, 5000 + size / 2, 5000 - size / 2, 5000)]), trip_mm=2.0)
    drags = [with_tail(size).drag_area for size in (12, 24, 36)]
    assert drags == sorted(drags)


# ------------------------------------------------------------------ the held loft

def _ring(r):
    return [{'kind': 'circle', 'center': (0.0, 0.0), 'radius': r}]


def _box(w, h):
    p = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    return [{'kind': 'line', 'start': p[k], 'end': p[(k + 1) % 4]} for k in range(4)]


def _up(place, p):
    return (p[0], p[1], place)


def _slice(shape, z):
    import cadquery as cq
    box = shape.intersect(cq.Solid.makeBox(500, 500, 1e-3, cq.Vector(-250, -250, z))).BoundingBox(1e-3)
    return box.xlen, box.ylen


def test_a_bottle_keeps_its_size_between_its_outlines():
    pytest.importorskip('cadquery')
    import cadquery as cq
    from smooth.fair import loft
    made = cq.Shape.cast(loft([_ring(r) for r in (35, 38, 38, 14, 14)], [0, 30, 130, 180, 210], _up))
    assert made.isValid()
    for z in (31, 60, 80, 100, 129):
        assert _slice(made, z)[0] == pytest.approx(76, abs=0.25)  # OpenCASCADE's own smooth loft is 94 wide between these
    for z in (181, 195, 209):
        assert _slice(made, z)[0] == pytest.approx(28, abs=0.25)


def test_corners_stay_and_a_tiny_end_becomes_a_round_tip():
    pytest.importorskip('cadquery')
    import cadquery as cq
    from smooth.fair import loft
    duct = cq.Shape.cast(loft([_box(60, 20), _box(30, 40), _box(30, 40)], [0, 80, 120], _up))
    assert duct.isValid() and len(duct.Faces()) == 6
    assert _slice(duct, 100) == pytest.approx((30, 40), abs=0.07)  # 0.2 % of the change on each side
    nose = cq.Shape.cast(loft([_ring(0.4), _ring(20), _ring(20)], [0, 60, 100], _up))
    assert nose.isValid()
    assert _slice(nose, 1.0)[0] > 5  # a cone would be 1.5 mm wide here


@settings(max_examples=examples(25))
@given(st.lists(st.tuples(st.floats(6, 60), st.floats(12, 60)), min_size=2, max_size=6))
def test_any_row_of_circles_gives_a_valid_body_that_stays_between_them(rows):
    pytest.importorskip('cadquery')
    import cadquery as cq
    from smooth.fair import loft
    radii, places = [r for r, _ in rows], list(np.cumsum([0] + [gap for _, gap in rows[1:]]))
    made = cq.Shape.cast(loft([_ring(r) for r in radii], places, _up))
    assert made.isValid()
    room = 0.06 * (max(radii) - min(radii)) + 0.05
    for k in range(len(rows) - 1):
        wide = _slice(made, (places[k] + places[k + 1]) / 2)[0] / 2
        assert min(radii[k:k + 2]) - room <= wide <= max(radii[k:k + 2]) + room
