"""§19.1: optional linear uncertainty arithmetic, not a physical validation gate.

Caller supplies a common input ordering, consistent units, a justified coverage
factor and an approved comparison tolerance. No default coverage, tolerance or
independence assumption. Shared biases belong in the joint covariance, not in
independent per-reading terms. Mesh allowance is reported, never pooled.
"""
from math import isfinite, sqrt

import numpy as np

_MAX_EXACT_TERMS = 256


def disposition(low, high, tolerance_mm):
    if not all(map(isfinite, (low, high, tolerance_mm))) or low > high or tolerance_mm <= 0:
        raise ValueError('invalid discrepancy interval or tolerance')
    if -tolerance_mm <= low and high <= tolerance_mm:
        return 'within'
    if high < -tolerance_mm or low > tolerance_mm:
        return 'outside'
    return 'inconclusive'


def validate_covariance(covariance, size):
    cov = np.asarray(covariance, dtype=float)
    if cov.shape != (size, size) or not np.isfinite(cov).all() or not np.array_equal(cov, cov.T):
        raise ValueError('expected a finite symmetric covariance matching the gradients')
    if np.any(cov.diagonal() < 0):
        raise ValueError('negative variance')
    scale = np.sqrt(cov.diagonal())
    if np.any(cov[scale == 0] != 0):
        raise ValueError('zero variance with nonzero covariance')
    scale[scale == 0] = 1
    correlation = cov / scale[:, None] / scale[None, :]
    if not np.isfinite(correlation).all() or np.linalg.eigvalsh(correlation).min() < -np.finfo(float).eps * size * 8:
        raise ValueError('covariance is not positive semidefinite')
    return cov


def require_independent_floors(covariance, floor_variances):
    """Refuse correlations that cancel per-reading resolution noise.

    ``floor_variances`` maps a source index to the variance of that reading's
    quantization, which is independent between readings. The covariance must
    remain positive semidefinite after removing that independent part, so the
    propagated variance is at least the sum of gradient² × floor variance.
    """
    cov = validate_covariance(covariance, len(covariance)).copy()
    for i, floor in _floors(floor_variances, len(cov)).items():
        if cov[i, i] < floor * (1 - 4 * np.finfo(float).eps):
            raise ValueError('variance below the independent resolution floor')
        if cov[i, i] - floor == cov[i, i]:
            # Removing the floor would not change the matrix, so this check
            # could not see a correlation that cancels it.
            raise ValueError('variance exceeds its resolution floor beyond float resolution')
        cov[i, i] = max(cov[i, i] - floor, 0.0)
    try:
        validate_covariance(cov, len(cov))
    except ValueError as error:
        raise ValueError('declared correlation cancels the independent resolution floor') from error


def _floors(floor_variances, size):
    floors = dict(floor_variances or {})
    for i, floor in floors.items():
        if (type(i) is not int or not 0 <= i < size or type(floor) not in (int, float)
                or not isfinite(floor) or floor <= 0):
            raise ValueError('invalid independent resolution floor')
    return floors


def discrepancy_interval(predicted, observed, prediction_gradient, observation_gradient, covariance,
                         *, coverage_factor, floor_variances=None):
    """Propagate the joint covariance to a discrepancy interval.

    ``floor_variances`` maps a source index to its independent quantization
    variance. The propagated variance must be at least Σ gradient² × floor,
    which declared correlations cannot cancel. Near the rounding bound of the
    float quadratic form, the decision is made in exact rational arithmetic.
    """
    if not all(map(isfinite, (predicted, observed, coverage_factor))) or coverage_factor < 1:
        raise ValueError('invalid comparison inputs')
    p, o = (np.asarray(x, dtype=float) for x in (prediction_gradient, observation_gradient))
    if p.ndim != 1 or not p.size or p.shape != o.shape or not all(np.isfinite(x).all() for x in (p, o)):
        raise ValueError('expected matched, finite gradients')
    cov = validate_covariance(covariance, p.size)
    floors = _floors(floor_variances, p.size)
    eps = np.finfo(float).eps
    with np.errstate(over='ignore', invalid='ignore', under='ignore'):
        gradient = p - o
        variance = float(gradient @ cov @ gradient)
        # |fl(gᵀCg) − gᵀCg| ≲ 2n·eps·|g|ᵀ|C||g| ≤ 2n·eps·(Σ|gᵢ|σᵢ)² for |Cᵢⱼ| ≤ σᵢσⱼ.
        magnitude = float(np.sum(np.abs(gradient) * np.sqrt(cov.diagonal())))
        rounding = 4 * p.size * eps * magnitude * magnitude
        floor = float(sum(float(gradient[i])**2 * f for i, f in floors.items()))
    if (not all(map(isfinite, (variance, rounding, floor))) or variance < -rounding
            or not np.any(gradient[cov.diagonal() > 0])):
        raise ValueError('invalid propagated variance')
    if variance - rounding > floor * (1 + 4 * p.size * eps):
        standard = sqrt(variance)
    else:
        # The float form cannot decide its sign or its margin over the floor.
        from fractions import Fraction
        from decimal import Decimal, localcontext
        terms = int(np.count_nonzero(gradient))
        if terms > _MAX_EXACT_TERMS:
            raise ValueError(f'exact variance recheck limited to {_MAX_EXACT_TERMS} nonzero sensitivities')
        g = [Fraction(float(x)) for x in gradient]
        exact = sum(x * Fraction(float(cov[i, j])) * y
                    for i, x in enumerate(g) if x for j, y in enumerate(g) if y)
        if exact < 0:
            raise ValueError('covariance is not positive semidefinite for these sensitivities')
        if exact < sum(g[i] * g[i] * Fraction(f) for i, f in floors.items()):
            raise ValueError('propagated variance below the independent resolution floor')
        standard = 0.0
        if exact > 0:
            with localcontext() as ctx:
                ctx.prec = 50
                standard = float((Decimal(exact.numerator) / Decimal(exact.denominator)).sqrt())
            if not standard or not isfinite(standard):
                raise ValueError('unrepresentable standard uncertainty')
    discrepancy = predicted - observed
    radius = coverage_factor * standard
    interval = (discrepancy - radius, discrepancy + radius)
    if not all(map(isfinite, interval)) or (standard > 0 and interval[0] >= interval[1]):
        raise ValueError('nonfinite or collapsed discrepancy interval')
    return discrepancy, standard, interval


def compare(predicted_mm, observed_mm, prediction_gradient, observation_gradient, covariance,
            *, coverage_factor, mesh_mm, tolerance_mm, floor_variances):
    """Screen one comparison. ``floor_variances`` is required, even if empty,
    so every screened comparison states which readings carry a floor."""
    if not isfinite(mesh_mm) or mesh_mm < 0:
        raise ValueError('invalid numerical allowance')
    discrepancy, standard, interval = discrepancy_interval(
        predicted_mm, observed_mm, prediction_gradient, observation_gradient, covariance,
        coverage_factor=coverage_factor, floor_variances=floor_variances,
    )
    if standard == 0:
        # A screened comparison never rests on a point estimate.
        raise ValueError('zero propagated uncertainty refused for a screened comparison')
    envelope = (interval[0] - mesh_mm, interval[1] + mesh_mm)
    return dict(discrepancy_mm=discrepancy, standard_mm=standard, interval_mm=interval,
                mesh_mm=mesh_mm, decision_bounds_mm=envelope,
                disposition=disposition(*envelope, tolerance_mm))
