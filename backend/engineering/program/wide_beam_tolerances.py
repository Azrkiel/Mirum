"""Tolerances of the recorded settings rows. Shared by the check that writes a row and the gate that rereads it,
so an altered row cannot bring its own tolerance."""
import math

# The solver's own applied-load gate: 1e-8 relative to 50 N and to 50 N x 100 mm.
FORCE_TOLERANCE_N = 5e-7
COUPLE_TOLERANCE_N_MM = 5e-5
READOUT_TOLERANCE_MM = 1e-9


_CONSUMED = ('load.resultant_n', 'material.youngs_modulus_mpa', 'material.poisson_ratio')
_APPLIED = ('load.resultant_n', 'load.tip_centroid_couple_n_mm', 'load.distribution', 'support', 'measurement.quantity')
# Every row a complete settings check has. A record with a missing, repeated or unknown row is not a passing check.
SETTINGS_ROWS = frozenset({
    'case_sha256', 'contract', 'case_id', 'receipt_schema', 'units', 'load.distribution', 'support',
    'equilibrium.load.resultant_n', 'calibration.load.magnitude_n', 'calibration.material.youngs_modulus_mpa',
    'decision.measurement.limit_mm', 'decision.verdict_binding', 'effective.consumed_summary',
    'receipt_settings.measurement.limit_mm', 'material.model', 'measurement.quantity',
    'geometry.dimension_tolerance_mm', 'measurement.comparator', 'measurement.minimum_allowance_mm',
    'measurement.limit_mm (comparator)', 'load_and_modulus (beam estimate at probe depth)',
    *(f'{path}.{name}' for path in ('primary', 'reference', 'receipt_settings') for name in _CONSUMED),
    *(f'applied.{path}.{name}' for path in ('primary', 'reference') for name in _APPLIED),
    *(f'applied.tensile_patch.{name}' for name in _CONSUMED)})


def row_tolerance(field):
    """Absolute tolerance per component for a summed load of the coarse solves; None means exact comparison."""
    if not isinstance(field, str) or not field.startswith('applied.'):
        return None
    if field.endswith('.load.resultant_n'):
        return FORCE_TOLERANCE_N
    if field.endswith('.load.tip_centroid_couple_n_mm'):
        return COUPLE_TOLERANCE_N_MM
    return None


def vectors_agree(reviewed, effective, tolerance) -> bool:
    if not all(isinstance(v, (list, tuple)) and len(v) == 3 for v in (reviewed, effective)):
        return False
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x)
           for x in (*reviewed, *effective)):
        return False
    return all(abs(a - b) <= tolerance for a, b in zip(reviewed, effective))
