"""Screen one synthetic §20.1 tray case with scalar, caller-supplied evidence.

The case covers one mounting pattern, one connector component, and one gap at
one declared thermal state. It confers no solver or assembly qualification.
"""

from dataclasses import dataclass, replace
from math import isfinite


@dataclass(frozen=True)
class TrayCase:
    """Supply each allowance explicitly, in the units indicated by its suffix.

    The offset is the worst mounting-hole offset in the fixed pattern. Connector
    endpoints bound the signed displacement component over the synthetic stiffness
    sensitivity cases. Chassis displacement uses the same frame and is fixed
    across those cases. All four temperatures refer to the two gap sites, with
    an independent registration error for the mapping. Tray and neighbor motion
    are projected along the same axis, positive from tray toward neighbor.
    Heat out is net outward power. Supply zero storage explicitly at steady state.
    """

    hole_offset_mm: float | None = None
    hole_limit_mm: float | None = None
    connector_low_mm: float | None = None
    connector_high_mm: float | None = None
    chassis_displacement_mm: float | None = None
    connector_limit_mm: float | None = None

    heat_in_w: float | None = None
    heat_out_w: float | None = None
    storage_rate_w: float | None = None
    energy_limit_w: float | None = None
    tray_source_k: float | None = None
    tray_mapped_k: float | None = None
    neighbor_source_k: float | None = None
    neighbor_mapped_k: float | None = None
    transfer_limit_k: float | None = None
    registration_error_mm: float | None = None
    registration_limit_mm: float | None = None

    initial_gap_mm: float | None = None
    tray_displacement_mm: float | None = None
    neighbor_displacement_mm: float | None = None
    coupling_limit_mm: float | None = None
    minimum_gap_mm: float | None = None


@dataclass(frozen=True)
class Check:
    """A synthetic disposition with its value and margin when defined.

    ``contact_rule`` records how exact contact with the limit (margin == 0) was
    decided: ``'inclusive'`` means contact passes; ``'exclusive'`` means it does
    not. Tray limit checks are inclusive, unlike the beam rule.
    """

    status: str
    value: float | None = None
    margin: float | None = None
    interval: tuple[float, float] | None = None
    reason: str | None = None
    fields: tuple[str, ...] = ()
    scope: str = 'scalar_control'
    contact_rule: str | None = None


@dataclass(frozen=True)
class TrayScreen:
    fit: Check
    stiffness: Check
    energy: Check
    transfer: Check
    registration: Check
    one_way: Check
    clearance: Check


def _finite(value: object) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return isfinite(value)
    except OverflowError:
        return False


def _input_issue(case: TrayCase, *fields: str,
                 nonnegative: tuple[str, ...] = ()) -> Check | None:
    values = {name: getattr(case, name) for name in (*fields, *nonnegative)}
    missing = tuple(name for name, value in values.items() if value is None)
    if missing:
        return Check('missing', fields=missing)
    invalid = tuple(name for name, value in values.items()
                    if not _finite(value) or (name in nonnegative and value < 0))
    if invalid:
        return Check('invalid', fields=invalid)
    return None


def _upper_limit(value: float, limit: float) -> Check:
    if not _finite(value):
        return Check('invalid', reason='nonfinite_result')
    margin = limit - abs(value)
    return Check('pass' if margin >= 0 else 'fail', value, margin, contact_rule='inclusive')


def _nonnegative_gate(case: TrayCase, value_field: str, limit_field: str) -> Check:
    issue = _input_issue(case, nonnegative=(value_field, limit_field))
    return issue or _upper_limit(getattr(case, value_field), getattr(case, limit_field))


def _stiffness(case: TrayCase) -> Check:
    issue = _input_issue(case, 'connector_low_mm', 'connector_high_mm',
                         'chassis_displacement_mm', nonnegative=('connector_limit_mm',))
    if issue:
        return issue
    if case.connector_low_mm > case.connector_high_mm:
        return Check('invalid', reason='reversed_interval',
                     fields=('connector_low_mm', 'connector_high_mm'))

    low = case.connector_low_mm - case.chassis_displacement_mm
    high = case.connector_high_mm - case.chassis_displacement_mm
    largest = max(abs(low), abs(high))
    smallest = 0.0 if low <= 0 <= high else min(abs(low), abs(high))
    check = _upper_limit(largest, case.connector_limit_mm)
    if check.status == 'invalid':
        return check
    if check.status == 'fail' and smallest <= case.connector_limit_mm:
        check = replace(check, status='inconclusive', reason='interval_crosses_limit')
    return replace(check, interval=(smallest, largest))


def _energy(case: TrayCase) -> Check:
    issue = _input_issue(case, 'heat_in_w', 'heat_out_w', 'storage_rate_w',
                         nonnegative=('energy_limit_w',))
    if issue:
        return issue
    residual = case.heat_in_w - case.heat_out_w - case.storage_rate_w
    return _upper_limit(residual, case.energy_limit_w)


def _transfer(case: TrayCase) -> Check:
    issue = _input_issue(case, nonnegative=(
        'tray_source_k', 'tray_mapped_k', 'neighbor_source_k', 'neighbor_mapped_k',
        'transfer_limit_k',
    ))
    if issue:
        return issue
    residual = max(abs(case.tray_mapped_k - case.tray_source_k),
                   abs(case.neighbor_mapped_k - case.neighbor_source_k))
    return _upper_limit(residual, case.transfer_limit_k)


def _clearance(case: TrayCase, fit: Check, energy: Check, transfer: Check,
               registration: Check) -> tuple[Check, Check]:
    for name, check in (('fit', fit), ('energy', energy), ('transfer', transfer),
                        ('registration', registration)):
        if check.status != 'pass':
            blocked = Check('blocked', reason=name)
            return blocked, blocked

    issue = _input_issue(case, 'initial_gap_mm', 'tray_displacement_mm',
                         'neighbor_displacement_mm')
    if issue:
        return issue, Check('blocked', reason='one_way')
    closure = case.tray_displacement_mm - case.neighbor_displacement_mm
    gap = case.initial_gap_mm - closure
    if not _finite(closure) or not _finite(gap):
        return Check('invalid', reason='nonfinite_result'), Check('blocked', reason='one_way')

    if min(case.initial_gap_mm, gap) <= 0:
        coupling = Check('outside_one_way', abs(closure), reason='predicted_contact')
    else:
        issue = _input_issue(case, nonnegative=('coupling_limit_mm',))
        coupling = issue or _upper_limit(closure, case.coupling_limit_mm)
        if coupling.status == 'fail':
            coupling = replace(coupling, status='outside_one_way',
                               reason='gap_change_exceeds_limit')
    if coupling.status != 'pass':
        return coupling, Check('blocked', value=gap, reason='one_way')

    issue = _input_issue(case, nonnegative=('minimum_gap_mm',))
    if issue:
        return coupling, replace(issue, value=gap)
    margin = gap - case.minimum_gap_mm
    return coupling, Check('pass' if margin >= 0 else 'fail', gap, margin, contact_rule='inclusive')


def screen_tray(case: TrayCase) -> TrayScreen:
    """Return per-check dispositions for the supplied fictional tray evidence."""
    fit = _nonnegative_gate(case, 'hole_offset_mm', 'hole_limit_mm')
    stiffness = _stiffness(case) if fit.status == 'pass' else Check('blocked', reason='fit')
    energy = _energy(case)
    transfer = _transfer(case)
    registration = _nonnegative_gate(case, 'registration_error_mm', 'registration_limit_mm')
    one_way, clearance = _clearance(case, fit, energy, transfer, registration)
    return TrayScreen(fit, stiffness, energy, transfer, registration, one_way, clearance)
