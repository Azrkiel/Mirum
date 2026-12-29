"""How hot the metal gets: conservation, known answers, and the quick formula against the piston's whole section. OpenFOAM's part is in docs/engines/heat.md."""
import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from backend.engines import cycle, heat, motion
from backend.tests.hypothesis_profiles import examples


@settings(max_examples=examples(30))
@given(st.floats(200, 2500), st.floats(700, 1500), st.floats(0.055, 0.12), st.integers(1, 4))
def test_what_the_gas_gives_the_piston_goes_out_again(h, T, bore, jets):
    p = heat.Piston(bore, float(heat.crown_thickness(bore, 120e5)), cell=0.001)
    r = p.solve(heat.Film(h, T), jets=jets)
    assert sum(r['heat'].values()) == pytest.approx(0, abs=1e-6 * r['heat']['gas']) and r['heat']['gas'] > 0 > r['heat']['oil']
    field = r['T'][p.solid]
    assert heat.OIL_T < field.min() and field.max() < T
    assert p.solve(heat.Film(h * 1.2, T), jets=jets)['hottest'] > r['hottest'] and p.solve(heat.Film(h, T), jets=jets + 1)['hottest'] < r['hottest']


def test_a_wall_without_sides_is_one_dimension():
    """Films above and below and nothing round it: the closed answer of a flat wall."""
    p = heat.Piston(0.08, 0.02, height=0.02, cell=0.001)
    nothing = (np.full(p.nz, 1e-9), np.full(p.nz, 400.0))
    r = p.solve(heat.Film(0, 0), films=((800.0, 1000.0), nothing, (np.full(p.nr, 300.0), heat.OIL_T), (300.0, heat.OIL_T)))
    flux = (1000.0 - heat.OIL_T) / (1 / 800.0 + 0.02 / heat.ALLOY_K + 1 / 300.0)
    assert r['face'] == pytest.approx(np.full(p.nr, 1000.0 - flux / 800.0), rel=1e-6)


def test_the_quick_crown_repeats_the_slow_one():
    rng = np.random.default_rng(5)
    middle, mean = [], []
    for _ in range(25):
        h, T, bore, p = rng.uniform(300, 2200), rng.uniform(950, 1400), rng.uniform(.055, .12), rng.uniform(60e5, 180e5)
        thick = float(heat.crown_thickness(bore, p))
        slow = heat.Piston(bore, thick, cell=0.001).solve(heat.Film(h, T))
        quick = heat.crown(*(np.array([x]) for x in (h, T, bore, thick)))
        middle.append(quick[0][0] - slow['hottest'])
        mean.append(quick[1][0] - slow['mean'])
    assert np.sqrt(np.mean(np.square(middle))) < 14 and np.sqrt(np.mean(np.square(mean))) < 16


@settings(max_examples=examples(100))
@given(st.floats(0.01, 8))
def test_the_series_for_the_disc_are_bessels(x):
    special = pytest.importorskip('scipy.special')
    assert heat._bessel(x) == pytest.approx((special.iv(0, x), special.iv(1, x)), rel=1e-9)


@settings(max_examples=examples(100))
@given(st.floats(0, 3e6), st.floats(1.01, 2))
def test_a_wetted_wall_gets_hotter_with_heat_and_boiling_holds_it_back(flux, more):
    a, b = heat.behind(np.array([flux, flux * more]))
    assert heat.COOLANT_T - 1e-3 <= a <= b + 1e-6 and b < heat.BOILS_T + 40
    assert a <= heat.COOLANT_T + flux / heat.coolant() + 1e-3


def test_the_cycle_and_the_metal_agree_with_each_other():
    """After some cycles the walls that the gas feels are the walls that its heat makes; with cold walls held, more heat is lost."""
    e = dict(bore=.092, stroke=.080, rod=.144, ratio=9.5, valve_in=.037, valve_ex=.031, lift_in=.0115, lift_ex=.0105, open_in=250, open_ex=250, mid_in=108, mid_ex=112, length_in=.15, pipe_in=.052, port_in=7e-5, length_ex=.4,
             pipe_ex=.042, port_ex=4e-5, phi=1.12, p_back=1.2e5, p_plenum=2.5e5, T_plenum=318.0, boost=1.0)
    e = {k: np.full(2, float(v)) for k, v in e.items()}
    e.update(walls=np.array([1.0, 0.0]), T_crown=np.array([450.0, 450.0]), T_head=np.array([420.0, 420.0]), T_liner=np.array([400.0, 400.0]))
    r = cycle.run(motion.four_stroke(e), e, 8000.0, cycles=9)
    metal = heat.walls(e, r['film'], r['film_T'], r['p_max'])
    again = cycle.run(motion.four_stroke(e), {**e, 'walls': np.zeros(2), 'T_crown': metal['crown'], 'T_head': metal['head'], 'T_liner': metal['liner']}, 8000.0, cycles=9)
    assert r['heat'][0] == pytest.approx(again['heat'][0], rel=0.01) and r['heat'][1] > r['heat'][0]
    assert 480 < metal['crown_middle'][0] < 680 and metal['crown_middle'][0] > metal['crown'][0] > metal['crown_edge'][0] and 400 < metal['head'][0] < metal['head_spot'][0] < 540


def test_the_sphere_that_openfoam_is_tried_on_has_the_exact_answer():
    from engines.tools import openfoam
    for t, (middle, surface) in openfoam.VPCS.items():
        assert openfoam.series(0, t) == pytest.approx(middle, rel=0.035) and openfoam.series(openfoam.SPHERE['radius'], t) == pytest.approx(surface, rel=0.035)
    assert openfoam.series(0.05, 1e-3) == pytest.approx(openfoam.SPHERE['start'], abs=1.0)


@pytest.mark.parametrize('h, T, bore, p_max, hottest, coldest', [(450, 1014, 0.086, 90e5, 461.71, 409.96), (1300, 1250, 0.100, 150e5, 662.33, 457.58)])
def test_the_piston_is_as_hot_as_openfoam_makes_it(h, T, bore, p_max, hottest, coldest):
    """chtMultiRegionSimpleFoam (v1912) on the same cells and films, by ``python -m engines.tools.openfoam``."""
    p = heat.Piston(bore, float(heat.crown_thickness(bore, p_max)))
    field = p.solve(heat.Film(h, T))['T'][p.solid]
    assert field.max() == pytest.approx(hottest, abs=0.1) and field.min() == pytest.approx(coldest, abs=0.1)
