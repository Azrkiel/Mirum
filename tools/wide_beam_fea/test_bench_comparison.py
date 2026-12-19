"""Synthetic arithmetic only, not measurements or an acceptance policy."""
from fractions import Fraction
from math import sqrt
import random

import numpy as np
import pytest
from tools.wide_beam_fea.bench_comparison import (
    compare, discrepancy_interval, disposition, require_independent_floors, validate_covariance,
)


def test_measured_force_enters_prediction_and_mesh_is_separate():
    result = compare(.5, .498, [.01, 0], [0, 1], [[.09, 0], [0, .000001]],
                     coverage_factor=2, mesh_mm=.002628, tolerance_mm=.01, floor_variances={})
    standard = (.003**2 + .001**2)**.5
    assert result['standard_mm'] == pytest.approx(standard)
    assert result['interval_mm'] == pytest.approx([.002 - 2*standard, .002 + 2*standard])
    assert result['mesh_mm'] == .002628
    assert result['disposition'] == 'inconclusive'


def test_handbook_examples():
    assert disposition(-.004, .007, .01) == 'within'
    assert disposition(.008, .014, .01) == 'inconclusive'
    assert disposition(-.02, -.011, .01) == 'outside'
    assert disposition(-.01, .01, .01) == 'within'
    assert disposition(.012, .018, .010) == 'outside'


@pytest.mark.parametrize('cov', [[[1,2],[2,1]], [[1,1],[0,1]], [[float('nan'),0],[0,1]], [[1]], [[-1e-22,0],[0,0]]])
def test_invalid_covariance_refused(cov):
    with pytest.raises(ValueError):
        compare(1, 1, [1,0], [1,0], cov, coverage_factor=2, mesh_mm=0, tolerance_mm=.01, floor_variances={})


def test_exact_cancellation_is_refused_for_a_screened_comparison():
    # Review finding: exact cancellation produced a point interval that could
    # screen 'within'. A screened comparison must not rest on zero uncertainty.
    assert discrepancy_interval(.5, .5, [1, 0], [0, 1], [[1, 1], [1, 1]], coverage_factor=2)[1] == 0
    with pytest.raises(ValueError, match='zero propagated uncertainty'):
        compare(.5, .5, [1, 0], [0, 1], [[1, 1], [1, 1]],
                coverage_factor=2, mesh_mm=.002, tolerance_mm=.01, floor_variances={})


def test_exactly_negative_variance_within_rounding_tolerance_is_refused():
    # The eigenvalue tolerance admits this matrix, the float quadratic form is
    # within rounding of zero, but its exact value is negative.
    off = 1 + 2.0**-52
    with pytest.raises(ValueError, match='not positive semidefinite'):
        discrepancy_interval(0, 0, [1, -1], [0, 0], [[1, off], [off, 1]], coverage_factor=2)


def test_exact_variance_recheck_is_bounded():
    size = 300
    covariance = [[0.0] * size for _ in range(size)]
    gradient = [1.0] * size
    for i in range(size):
        covariance[i][i] = 1.0
    for i in range(0, size, 2):
        covariance[i][i + 1] = covariance[i + 1][i] = -1.0  # pairs cancel exactly
    with pytest.raises(ValueError, match='exact variance recheck limited'):
        discrepancy_interval(0, 0, gradient, [0] * size, covariance, coverage_factor=2)


def test_correlation_cannot_cancel_independent_resolution_floors():
    floors = {0: 1e-4, 1: 1e-4}
    require_independent_floors([[1, .5], [.5, 1]], floors)
    with pytest.raises(ValueError, match='cancels the independent resolution floor'):
        require_independent_floors([[1, 1], [1, 1]], floors)
    with pytest.raises(ValueError, match='below the independent resolution floor'):
        require_independent_floors([[1e-5, 0], [0, 1]], floors)


@pytest.mark.parametrize('gradient, covariance', [
    ([1e-200], [[1e-200]]),
    ([1, -1, 1e-200], [[1, 1, 0], [1, 1, 0], [0, 0, 1e-200]]),
])
def test_tiny_standard_uncertainty_survives_variance_underflow(gradient, covariance):
    result = compare(0, 0, gradient, [0] * len(gradient), covariance,
                     coverage_factor=2, mesh_mm=0, tolerance_mm=1e-310, floor_variances={})
    assert result['standard_mm'] == pytest.approx(1e-300, abs=0)
    assert result['disposition'] == 'inconclusive'


# Review finding: a declared variance more than ~2^53 times its floor makes
# ``variance - floor`` a float no-op, so the preflight floor check cannot see a
# dyadic rank-1 covariance that cancels to 2^-40 in the quadratic form.
_HUGE = 2.0**20                       # v = (2^10, 2^10), v·vᵀ exact
_RANK_ONE = [[_HUGE, _HUGE], [_HUGE, _HUGE]]
_GRADIENT = [1, -1 + 2.0**-30]        # g·v = 2^-20, gᵀCg = 2^-40 exactly
_FLOORS = {0: 2.0**-36, 1: 2.0**-36}  # below half an ulp of 2^20


def test_large_dyadic_rank_one_construction_is_what_the_finding_describes():
    assert all(_HUGE - floor == _HUGE for floor in _FLOORS.values())
    exact = sum(Fraction(_GRADIENT[i]) * Fraction(_RANK_ONE[i][j]) * Fraction(_GRADIENT[j])
                for i in range(2) for j in range(2))
    assert exact == Fraction(1, 2**40)
    floor = sum(Fraction(_GRADIENT[i])**2 * Fraction(f) for i, f in _FLOORS.items())
    assert exact < floor


def test_compare_enforces_floor_when_subtraction_is_a_float_no_op():
    with pytest.raises(ValueError, match='below the independent resolution floor'):
        compare(0, 0, _GRADIENT, [0, 0], _RANK_ONE, coverage_factor=2, mesh_mm=0,
                tolerance_mm=.01, floor_variances=_FLOORS)


def test_preflight_refuses_variance_beyond_float_resolution_of_its_floor():
    with pytest.raises(ValueError, match='beyond float resolution'):
        require_independent_floors(_RANK_ONE, _FLOORS)


def test_compare_accepts_independent_floor_level_variances():
    floors = {0: 1e-4, 1: 1e-4}
    result = compare(0, 0, [1, -1], [0, 0], [[1e-4, 0], [0, 1e-4]], coverage_factor=2,
                     mesh_mm=0, tolerance_mm=.01, floor_variances=floors)
    assert result['standard_mm'] == pytest.approx(sqrt(2e-4))


@pytest.mark.parametrize('floors', [{2: 1e-4}, {0: 0}, {0: float('nan')}, {0: -1}])
def test_compare_refuses_invalid_floor_mapping(floors):
    with pytest.raises(ValueError, match='resolution floor'):
        compare(0, 0, [1, 0], [0, 0], [[1, 0], [0, 1]], coverage_factor=2, mesh_mm=0,
                tolerance_mm=.01, floor_variances=floors)


def test_exact_check_covers_positive_float_variance_within_rounding():
    # Review finding: the exact recheck ran only when the float quadratic form
    # was <= 0, so an exactly negative form that rounded slightly positive was
    # accepted with a tiny standard uncertainty.
    # Rounded rank-1 covariances fl(v_i·v_j) with g nearly orthogonal to v: the
    # exact form is rounding noise of either sign, independent of the float one.
    rng = random.Random(20261213)
    exercised = 0
    for _ in range(2000):
        v = [rng.uniform(.5, 2) for _ in range(3)]
        cov = [[v[i] * v[j] for j in range(3)] for i in range(3)]
        g = [v[1], v[2] - v[0], -v[1]]
        try:
            validate_covariance(cov, 3)
        except ValueError:
            continue
        arr = np.asarray(g)
        if float(arr @ np.asarray(cov) @ arr) <= 0:
            continue
        exact = sum(Fraction(g[i]) * Fraction(cov[i][j]) * Fraction(g[j])
                    for i in range(3) for j in range(3))
        if exact >= 0:
            continue
        exercised += 1
        with pytest.raises(ValueError, match='not positive semidefinite'):
            discrepancy_interval(0, 0, g, [0, 0, 0], cov, coverage_factor=2)
    assert exercised, 'no positive-float, exactly negative case generated'
