"""§19.1: optional linear uncertainty arithmetic, not a physical validation gate.

Caller supplies a common input ordering, consistent units, a justified coverage
factor and an approved comparison tolerance. No default coverage, tolerance or
independence assumption. Shared biases belong in the joint covariance, not in
independent per-reading terms. Mesh allowance is reported, never pooled.
"""
from math import isfinite, sqrt

import numpy as np


def disposition(low, high, tolerance_mm):
    if not all(map(isfinite, (low, high, tolerance_mm))) or low > high or tolerance_mm <= 0:
        raise ValueError('invalid discrepancy interval or tolerance')
    if -tolerance_mm <= low and high <= tolerance_mm:
        return 'within'
    if high < -tolerance_mm or low > tolerance_mm:
        return 'outside'
    return 'inconclusive'


def discrepancy_interval(predicted, observed, prediction_gradient, observation_gradient, covariance,
                         *, coverage_factor):
    if not all(map(isfinite, (predicted, observed, coverage_factor))) or coverage_factor < 1:
        raise ValueError('invalid comparison inputs')
    p, o, cov = (np.asarray(x, dtype=float) for x in (prediction_gradient, observation_gradient, covariance))
    if (p.ndim != 1 or not p.size or p.shape != o.shape or cov.shape != (p.size, p.size)
            or not all(np.isfinite(x).all() for x in (p, o, cov)) or not np.array_equal(cov, cov.T)):
        raise ValueError('expected matched gradients and a finite symmetric covariance')
    if np.any(cov.diagonal() < 0):
        raise ValueError('negative variance')
    scale = np.sqrt(cov.diagonal())
    if np.any(cov[scale == 0] != 0):
        raise ValueError('zero variance with nonzero covariance')
    scale[scale == 0] = 1
    correlation = cov / scale[:, None] / scale[None, :]
    if not np.isfinite(correlation).all() or np.linalg.eigvalsh(correlation).min() < -np.finfo(float).eps * p.size * 8:
        raise ValueError('covariance is not positive semidefinite')
    with np.errstate(over='ignore', invalid='ignore'):
        gradient = p - o
        variance = float(gradient @ cov @ gradient)
    if not isfinite(variance) or variance <= 0:
        raise ValueError('invalid propagated variance')
    standard = sqrt(variance)
    discrepancy = predicted - observed
    radius = coverage_factor * standard
    interval = (discrepancy - radius, discrepancy + radius)
    if not all(map(isfinite, interval)) or interval[0] >= interval[1]:
        raise ValueError('nonfinite or collapsed discrepancy interval')
    return discrepancy, standard, interval


def compare(predicted_mm, observed_mm, prediction_gradient, observation_gradient, covariance,
            *, coverage_factor, mesh_mm, tolerance_mm):
    if not isfinite(mesh_mm) or mesh_mm < 0:
        raise ValueError('invalid numerical allowance')
    discrepancy, standard, interval = discrepancy_interval(
        predicted_mm, observed_mm, prediction_gradient, observation_gradient, covariance,
        coverage_factor=coverage_factor,
    )
    envelope = (interval[0] - mesh_mm, interval[1] + mesh_mm)
    return dict(discrepancy_mm=discrepancy, standard_mm=standard, interval_mm=interval,
                mesh_mm=mesh_mm, decision_bounds_mm=envelope,
                disposition=disposition(*envelope, tolerance_mm))
