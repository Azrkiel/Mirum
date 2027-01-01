"""What the intake stirs up: against Honda's two ports, against how sizes have to scale, and that energy only goes one way."""
import numpy as np
import pytest
from backend.engines import cycle, flame, motion, stir, waves
from hypothesis import given, settings
from hypothesis import strategies as st
from tests.hypothesis_profiles import examples

# Honda R&D Technical Review 27-2, engine A: 81 by 121.6 mm, intake valves of 30 mm, 2,000 rpm. Ratio, lift and timing are not given there
HONDA = {**cycle.DEFAULTS, 'bore': .081, 'stroke': .1216, 'rod': .19, 'ratio': 14.0, 'valve_in': .030, 'valve_ex': .026, 'lift_in': .010, 'lift_ex': .009, 'open_in': 240.0, 'open_ex': 240.0, 'mid_in': 108.0, 'mid_ex': 108.0, 'length_in': .35, 'pipe_in': .038, 'port_in': 1e-4, 'length_ex': .6, 'pipe_ex': .036,
         'port_ex': 1e-4, 'p_plenum': 1.5e5, 'clear_height': .0094}
PISTON = 2 * .1216 * 2000 / 60  # m/s


def traced():
    """One cycle of it with pressure waves in the pipes, in steps of a quarter of a degree: the speed through the valves is wrong in coarser ones."""
    e = {k: np.broadcast_to(np.asarray(v, float), 1) for k, v in HONDA.items()}
    return {k: v[0] for k, v in cycle.run(motion.four_stroke(e, 0.25), e, np.array([2000.0]), cycles=3, trace=True, pipes=waves.Waves)['trace'].items()}


TRACE = traced()


def at(found, angle, key='turbulence'):
    return float(np.interp(angle, found['angle'], found[key]))


@pytest.mark.parametrize('port, rolls, rms', [(1.0, 3.96, (113.3 / 1.5) ** 0.5), (2.34 / 3.96, 2.34, (21.6 / 1.5) ** 0.5)])
def test_hondas_two_ports(port, rolls, rms):
    found = stir.stir(TRACE, .081, 2000.0, port)
    assert at(found, -30) == pytest.approx(rms, rel=0.25)  # one set of constants for both
    assert found['tumble'][TRACE['in_kg_s'] > 1e-4].mean() == pytest.approx(rolls, rel=0.25)


def test_without_tumble_the_old_rule_of_thumb_comes_out():
    assert at(stir.stir(TRACE, .081, 2000.0, 0.0), -5) / PISTON == pytest.approx(0.45, rel=0.35)


def test_the_roll_breaks_up_just_before_the_top():
    found = stir.stir(TRACE, .081, 2000.0)
    peak = found['angle'][(found['angle'] > -120) & (found['angle'] < 60)][np.argmax(found['turbulence'][(found['angle'] > -120) & (found['angle'] < 60)])]
    assert -35 < peak < 10
    assert at(found, 20, 'tumble') < 0.5 * at(found, -40, 'tumble')
    assert at(found, -15) > 2 * at(found, -90)


@settings(max_examples=examples(20))
@given(size=st.floats(0.5, 2.0), port=st.floats(0, 1.5))
def test_a_model_of_the_engine_that_turns_faster_by_as_much_as_it_is_smaller_is_stirred_alike(size, port):
    small = {**TRACE, 'V': TRACE['V'] * size**3, 'in_kg_s': TRACE['in_kg_s'] * size**2, 'out_kg_s': TRACE['out_kg_s'] * size**2}
    a, b = stir.stir(TRACE, .081, 2000.0, port), stir.stir(small, .081 * size, 2000.0 / size, port)
    assert b['turbulence'] == pytest.approx(a['turbulence'], rel=1e-6) and b['tumble'] == pytest.approx(a['tumble'], rel=1e-6, abs=1e-9)


@settings(max_examples=examples(20))
@given(port=st.floats(0, 1.2), more=st.floats(1.05, 2))
def test_a_better_port_turns_more_and_makes_more_turbulence(port, more):
    a, b = stir.stir(TRACE, .081, 2000.0, port), stir.stir(TRACE, .081, 2000.0, max(port, 0.1) * more)
    assert at(b, -60, 'tumble') > at(a, -60, 'tumble') and at(b, -15) > at(a, -15)
    for q in (a, b):
        assert np.isfinite(q['turbulence']).all() and (q['turbulence'] > 0).all() and (q['tumble'] >= 0).all()
        assert q['turbulence'].max() < q['jet'].max()  # eddies are never faster than the jet that made them


def test_what_nobody_stirs_comes_to_rest():
    still = {**TRACE, 'in_kg_s': 0 * TRACE['in_kg_s'], 'out_kg_s': 0 * TRACE['out_kg_s'], 'closed': 0 * TRACE['angle']}
    found = stir.stir(still, .081, 2000.0)
    assert (np.diff(found['turbulence']) <= 1e-12).all() and found['tumble'].max() == 0


def test_a_finer_step_says_the_same():
    a = TRACE['angle']
    fine = np.linspace(a[0], a[-1], 2 * len(a) - 1)
    b = stir.stir({k: fine if k == 'angle' else np.interp(fine, a, np.asarray(v, float)) for k, v in TRACE.items()}, .081, 2000.0)
    for angle in (-90, -45, -20, 20):
        assert at(b, angle) == pytest.approx(at(stir.stir(TRACE, .081, 2000.0), angle), rel=0.02)


@settings(max_examples=examples(50))
@given(before=st.floats(0.3e5, 5e5), share=st.floats(0.01, 1.2))
def test_a_jet_is_never_faster_than_sound(before, share):
    v = float(stir.jet(before, before * share))
    assert 0 <= v <= (stir.GAMMA * stir.R * stir.WARM * 2 / (stir.GAMMA + 1)) ** 0.5 * 1.001
    assert (v == 0) == (share >= 1)


def test_the_flame_takes_the_turbulence_that_it_is_given():
    roof = flame.pent_roof(0.086, np.pi / 4 * .086**2 * .086 / 9.5, 40.0)
    state = {'p': 1.1e5, 'T': 345.0, 'm': 6.0e-4, 'spent': 0.06, 'phi': 1.0, 'fuel': 0, 'angle': -140.0, 'opens': 130.0, 'way': lambda a: motion.crank(np.radians(a), .086, .143), 'area': np.pi / 4 * .086**2, 'piston_speed': 8.6, 'ca50': 8.0}
    angles = np.array([-360.0, 360.0])
    slow, fast = (flame.burn(roof, {**state, 'stir': (angles, np.full(2, v))}, rpm=3000, tumble=1.0) for v in (4.0, 9.0))
    assert fast['length'] < slow['length'] and np.allclose(fast['rows'][7], 9.0)
    assert np.allclose(flame.burn(roof, {**state, 'stir': (angles, np.full(2, 9.0))}, rpm=3000, tumble=0.7, spark=-20.0)['rows'][7], 6.3)
