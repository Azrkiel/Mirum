"""Parts that ring: every formula and the elements against known answers. Where the numbers come from is in docs/engines/vibration.md."""
import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from backend.engines import deliver, engine, motion, parts, shake
from backend.engines.layout import Layout
from backend.engines.section import Section
from backend.engines.tools import throw
from tests.hypothesis_profiles import examples

# ---------------------------------------------------------------- valve springs
MARTI = ((3, 36, 9, 104), (4, 38, 12.5, 85), (4.5, 38, 9.5, 114), (5.5, 40, 9, 141), (6, 40, 4, 318), (6, 38, 11, 135), (6, 42, 14, 87), (6.5, 44, 9, 152), (7, 43, 7, 198), (8, 40, 15, 119))  # wire, coil (mm), turns, measured Hz


def test_valve_springs_ring_as_measured():
    """Marti 1937 (NACA TM 818), ten springs on a bench; and a racing spring that is worked out elsewhere at 583 Hz."""
    off = np.array([shake.coil(wire / 1e3, across / 1e3, turns) / hz - 1 for wire, across, turns, hz in MARTI])
    assert abs(off).max() < 0.13 and np.sqrt(np.mean(off**2)) < 0.07 and abs(off.mean()) < 0.04
    assert shake.coil(0.185 * 0.0254, 1.05 * 0.0254, 4) == pytest.approx(583, rel=0.02)


@settings(max_examples=examples(100))
@given(st.floats(2e-3, 6e-3), st.floats(5, 9), st.floats(3, 12), st.floats(0.004, 0.02))
def test_the_stress_over_the_lift_alone_says_how_high_a_spring_rings(wire, index, turns, lift):
    """Shear stress G d x / (pi D2 n) of any spring that is pressed by ``lift``, put into the short formula, gives the frequency of the long one."""
    across = index * wire
    stress = shake.SPRING_G * wire * lift / (np.pi * across**2 * turns)
    assert shake.spring(lift, stress) == pytest.approx(shake.coil(wire, across, turns), rel=1e-9)


def test_a_spring_that_is_moved_slowly_only_passes_its_force_on_and_one_in_step_rings():
    x = np.arange(0, 720, 0.5) - 360
    lift = 0.011 * motion.lift_shape(x / 125)
    slow, fast = shake.surge(lift, 720, [60.0], 800.0), shake.surge(lift, 720, np.linspace(4000, 9000, 400), 800.0)
    assert slow == pytest.approx([1.0], abs=0.01) and fast.max() > 1.3
    wave = 0.005 * (1 - np.cos(np.radians(x)))  # one order, twice a cycle: z / sin z
    z = np.pi * 2 * (3000 / 120) / 200.0
    assert shake.surge(wave, 720, [3000.0], 200.0, loss=1e-6) == pytest.approx([z / np.sin(z)], rel=1e-3)
    tame, wild = (shake.surge(lift, 720, np.linspace(0.5, 1, 300) * 120 * 800 / turns, 800.0).max() for turns in (12, 6))
    assert tame < 2 < 4 < wild  # why 8 to 13 turns are asked


# ---------------------------------------------------------------- one mass on one spring, beams, plates
@settings(max_examples=examples(100))
@given(st.integers(1, 12), st.floats(0.05, 3.0), st.floats(0.01, 0.2))
def test_one_order_is_raised_as_the_textbook_says(order, ratio, loss):
    x = np.arange(1024) * 720 / 1024
    got = shake.ring_up(5 + np.cos(np.radians(order * x / 2)), 720, 6000.0, order / 2 * 100 / ratio, loss=loss)
    assert np.ptp(got) / 2 == pytest.approx(1 / np.hypot(1 - ratio**2, loss), rel=2e-3) and got.mean() == pytest.approx(5 / (1 + loss**2))


def test_a_rods_section_has_the_area_that_the_load_asks():
    h = shake.rod_section(330e-6, 0.018, 0.092)
    assert h['area'] == pytest.approx(330e-6, rel=0.12) and h['swing'] > 4 * h['along'] > 0
    steel = shake.beam(0.01**4 * np.pi / 64, 0.01**2 * np.pi / 4, 0.2, 206e9, 7850.0)
    assert steel == pytest.approx(np.pi / 2 * np.sqrt(206e9 / 7850) * 0.0025 / 0.04)  # a round bar: radius of gyration d / 4


def test_the_rings_of_elements_ring_like_a_plate():
    """Leissa's round plate, clamped and supported; 1 mm cells, 4 mm thick, 40 mm radius. Thin plate theory leaves out some 2 % of give in a plate like this."""
    metal = Section(np.ones((40, 4), bool), 0.001, young=72e9, density=2770.0, poisson=0.3)
    edge, middle = metal.near(r=0.040), metal.near(r=0.040, z=0.002)
    assert metal.lowest(np.r_[2 * edge, 2 * edge + 1])[0] == pytest.approx(shake.plate(0.004, 0.040), rel=0.03)
    hz, way = metal.lowest(2 * middle + 1)
    assert hz == pytest.approx(shake.plate(0.004, 0.040, clamped=False), rel=0.02) and abs(way[:, 1]).argmax() in metal.near(r=0.0)


@settings(max_examples=examples(15))
@given(st.integers(6, 14), st.integers(2, 5), st.floats(0.5, 3))
def test_the_rings_weigh_what_they_should_and_move_freely_along(wide, thick, size):
    metal = Section(np.ones((wide, thick), bool), 0.001 * size, young=70e9, density=2700.0)
    along = np.tile([0.0, 1.0], len(metal.r))
    assert along @ (metal.M @ along) == pytest.approx(2700.0 * np.pi * (wide * 0.001 * size) ** 2 * thick * 0.001 * size)
    assert abs(metal.K @ along).max() < 1e-6 * abs(metal.K.diagonal()).max()
    small = Section(np.ones((wide, thick), bool), 0.001, young=70e9, density=2700.0)
    hz = [m.lowest(2 * m.near(r=m.r.max(), z=0.0) + 1)[0] for m in (metal, small)]
    assert hz[0] * size == pytest.approx(hz[1], rel=1e-5)


def test_the_boxes_bend_like_a_bar_on_two_bearings():
    d, long = 0.02, 0.20
    k, kg = throw.twist(lambda x, y, z: x * x + y * y < d * d / 4, d / 2, -d / 2, d / 2, [-long / 2, 0, long / 2], d / 10, bend=True)
    area, inertia = np.pi / 4 * d * d, np.pi / 64 * d**4
    give = long**3 / 48 / throw.E / inertia + long / 4 / 0.9 / throw.G / area
    assert k == pytest.approx(1 / give, rel=0.05) and kg == pytest.approx(17 / 35 * throw.DENSITY * area * long, rel=0.03)


# ---------------------------------------------------------------- whole engines
@settings(max_examples=examples(5))
@given(st.integers(0, 10**6), st.sampled_from([Layout(1, 3), Layout(3, 5, gap=60), Layout(5, 2), Layout(1, 4, 2, kind='opposed'), Layout(7, 1, kind='ring')]))
def test_any_engine_can_be_asked_which_parts_ring(seed, q):
    brief = engine.Brief()
    u = np.random.default_rng(seed).random((1, len(engine.OPEN[q.kind])))
    found = engine.judge(engine.decode(u, q, brief, True), q, True, brief, second=False, detail=True, cycles=3, trace=True)
    rows = {r['part']: r for r in shake.study(q, found, 0, parts.GRADES[brief.grade])}
    assert all(np.isfinite(r['hz']) and r['hz'] > 50 and r['rise'] > 0.9 for r in rows.values())
    assert ('crankshaft, bending between two bearings' in rows) == (q.kind != 'ring') and any('valve spring' in n for n in rows) == (q.kind != 'opposed')
    crown = rows["piston's crown, like a drum"]['hz']
    thick, bore = float(np.ravel(found['metal']['crown_thick'])[0]), float(np.ravel(found['chamber']['bore'])[0])
    assert 0.6 * shake.plate(thick, 0.43 * bore, clamped=False) < crown < 1.1 * shake.plate(thick, 0.43 * bore)
    assert len(deliver.ringing(list(rows.values()))) == len(rows) + 5


def test_a_slow_engine_may_have_steel_springs_and_a_fast_one_may_not():
    q, brief = Layout(1, 4), engine.Brief(grade='road', power=1.0, room=(9, 9, 9))
    u = np.full((1, len(engine.OPEN['crank'])), 0.5)
    v = engine.decode(u, q, brief, False)
    for speed, air in ((15.0, False), (27.0, True)):
        v['stroke'], v['speed'] = np.array([0.090 if not air else 0.045]), np.array([speed])
        found = engine.judge(v, q, False, brief, second=False, detail=True, cycles=3, trace=True)
        row = shake.study(q, found, 0, parts.GRADES['road'])[0]
        assert row['holds'] is (None if air else True) and ('air springs' in row['how']) == air and (row['turns'] * 2 > shake.SPRING_ORDERS) != air
