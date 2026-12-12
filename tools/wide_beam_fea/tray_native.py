"""Bind bounded kernel controls and declared measurements to one tray study.

Bay fit rereads the study STEP with the equipment-bay inspector. The bay
definition revision is the catalog's only supplier revision identifier.
The beam and bar solve idealized controls. Readings and their instrument and
calibration identifiers are caller declarations. All results are local.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
from math import fsum, isclose

from backend.vendor.mirum_kernel import structural, thermal
from backend.vendor.mirum_kernel.design import Design, tray_hole_id

from .tray_study import (
    FitEvidence, Mount, MountOffset, Region, StiffnessEvidence, TrayStudy,
    _canonical_bytes, _finite, _named, _nonnegative,
)
from .tray_thermal import TemperatureField


MAX_REPORT_BYTES = 1024 ** 2
MAX_SENSITIVITY_CASES = 8
MAX_READINGS = 64
BEAM_SCHEMA = 'mirum-tray-beam-stiffness-control/2'
MEASURED_FIT_SCHEMA = 'mirum-tray-measured-fit/1'
MEASURED_STIFFNESS_SCHEMA = 'mirum-tray-measured-stiffness/1'
_BINDING_RELATIVE_TOLERANCE = 1e-9


def _refuse(subject: str, detail: str) -> None:
    raise ValueError(f'{subject} refused: {detail}')


def _record_bytes(record: object, subject: str) -> bytes:
    try:
        data = _canonical_bytes(record)
    except (TypeError, ValueError) as error:
        raise ValueError(f'{subject} refused: not canonical JSON') from error
    if len(data) > MAX_REPORT_BYTES:
        _refuse(subject, f'record exceeds {MAX_REPORT_BYTES} bytes')
    return data


def _content_id(prefix: str, data: bytes) -> str:
    return f'{prefix}:{sha256(data).hexdigest()}'


def _require_study(study: object, subject: str) -> TrayStudy:
    if not isinstance(study, TrayStudy):
        _refuse(subject, 'expected a TrayStudy')
    return study


# --------------------------------------------------------------------------- assembly fit


@dataclass(frozen=True, init=False)
class InspectedBayFit(FitEvidence):
    """Construction always derives the evidence from a fresh read of the candidate."""

    scope = 'inspected_bay_fit'

    def __init__(self, study: TrayStudy, design: Design, report: dict | None = None):
        subject = 'bay fit report'
        study = _require_study(study, subject)
        case = study.case
        if not isinstance(design, Design):
            _refuse(subject, 'expected a parsed equipment-bay Design')
        if (case.bay_spec_sha256 != design.source_sha256
                or case.bay_substitution_sha256 != design.substitution_sha256
                or case.bay_rotation_override_deg != design.rotation_override_deg):
            _refuse(subject, 'design, substitution or rotation differs from the study')
        if case.fit_limit_mm != design.alignment_tolerance:
            _refuse(subject, 'fit limit differs from the design tolerance')
        if case.tray_occurrence != design.tray.id:
            _refuse(subject, 'tray occurrence')

        declared = {row.id: row for row in case.occurrences}
        for occurrence in design.occurrences:
            row = declared.get(occurrence.id)
            if row is None or (row.part_revision, row.supplier_revision) != (
                    '@'.join(occurrence.definition), occurrence.definition[1]):
                _refuse(subject, f'declared revisions for occurrence {occurrence.id!r}')

        # Only the declared bay bores and envelope have a geometry witness.
        pattern = {Mount(Region(module.id, hole), Region(design.tray.id, tray_hole_id(module.id, hole)))
                   for module in design.modules for hole, _ in design.module_holes}
        if set(case.mounts) != pattern:
            _refuse(subject, 'study mounts differ from the design mounting pattern')

        from backend.vendor.mirum_kernel.inspection import inspect_step

        inspected = inspect_step(design, study.step)
        raw = _record_bytes(inspected, subject)
        if report is not None and _record_bytes(report, subject) != raw:
            _refuse(subject, 'submitted report differs from fresh STEP inspection')

        rows = inspected['mounting']['correspondences']
        offsets = {Mount(Region(row['occurrence_id'], row['module_hole_id']),
                         Region(design.tray.id, row['tray_hole_id'])): row['offset_mm'] for row in rows}
        if len(rows) != len(pattern) or offsets.keys() != pattern:
            _refuse(subject, 'inspected mount coverage')

        reason = None
        if inspected['diagnostics']:
            reason = f"native_diagnostic:{inspected['diagnostics'][0]['code']}"
        elif inspected['envelope']['outcome'] != 'pass':
            reason = f"envelope_{inspected['envelope']['outcome']}"
        elif inspected['outcome'] != 'pass':
            reason = 'mount_alignment_failed'
        super().__init__(study.binding, tuple(MountOffset(m, offsets[m]) for m in case.mounts),
                         _content_id('equipment-bay-report', raw), reason, raw)


def bay_fit_evidence(study: TrayStudy, design: Design, report: dict | None = None) -> FitEvidence:
    """Inspect the exact STEP and optionally reconcile a submitted inspection report."""
    return InspectedBayFit(study, design, report)


# --------------------------------------------------------------------------- thermal control


@dataclass(frozen=True)
class BarControl:
    """Kernel verdict, the bound field only when every stage passed, and the raw run."""

    verdict: str
    field: TemperatureField | None
    raw_report: bytes


def solve_bar_control(study: TrayStudy, source: Region, case: thermal.Case, *, origin_mm: float) -> BarControl:
    """Run the bounded axial bar and place its finest field on a declared thermal source.

    Bar +X (cold end at x=0) is placed along the study's thermal axis with its
    cold end at origin_mm. The run is a solver control and does not solve the
    declared exposure.
    """
    subject = 'bar control'
    study = _require_study(study, subject)
    declared = study.case.thermal
    if declared is None or source not in (declared.tray.source, declared.neighbor.source):
        _refuse(subject, 'source is not a declared thermal source region')
    if not isinstance(case, thermal.Case):
        _refuse(subject, 'expected a thermal.Case')
    if not _finite(origin_mm):
        _refuse(subject, 'origin must be finite')
    exposure = declared.exposure
    if (exposure.time_s is not None or case.power_w != exposure.heat_in_w
            or case.sink_k != exposure.sink_temperature_k):
        _refuse(subject, 'bar requires matching steady exposure power and sink temperature')
    report = thermal.run(case)
    raw = _record_bytes(report, subject)
    if report.get('verdict') != 'passed':
        return BarControl(str(report.get('verdict')), None, raw)

    conduction = report['stages']['conduction']
    record = conduction['result']['samples'][-1]['field']
    body = {key: value for key, value in record.items() if key != 'sha256'}
    if (structural.digest(body) != record.get('sha256')
            or record.get('producer_sha256') != conduction['dependency_sha256']
            or (record.get('unit'), record.get('coordinate_unit'), record.get('frame')) != ('K', 'm', thermal.FRAME)):
        _refuse(subject, 'finest field does not match its producer, units or frame')
    x_mm = tuple(origin_mm + 1000.0 * x for x in record['x_m'])
    if not all(map(_finite, x_mm)) or any(left >= right for left, right in zip(x_mm, x_mm[1:])):
        _refuse(subject, 'placed coordinates are not finite and strictly increasing')
    field = TemperatureField(study.binding, source, x_mm, tuple(float(t) for t in record['temperature_k']),
                             f"{thermal.SCHEMA}:{record['sha256']}")
    return BarControl('passed', field, raw)


# --------------------------------------------------------------------------- stiffness control


class BeamStiffnessEvidence(StiffnessEvidence):
    scope = 'beam_idealization'


@dataclass(frozen=True)
class StiffnessControl:
    """Kernel verdict over all sensitivity cases, evidence only when all passed, and the raw run."""

    verdict: str
    evidence: StiffnessEvidence | None
    raw_report: bytes


def solve_beam_stiffness_control(study: TrayStudy, cases: tuple[structural.Case, ...], *,
                                 chassis_displacement_mm: float) -> StiffnessControl:
    """Bound the connector component over cantilever sensitivity cases.

    Requirements: gravity along Z only, a ±Z connector axis, each case force
    equal to the payload weight and each case depth equal to the selected stock
    thickness. The beam force acts along gravity. Joints act as parallel axial
    springs in series with the beam, so their displacement adds along gravity.
    Euler-Bernoulli sections stay rigid, so the tip centroid value stands in for
    the connector area mean. The beam tip and springs already give chassis-relative motion.
    Record the supplied datum translation separately and evaluate in the chassis frame.
    """
    subject = 'beam stiffness control'
    study = _require_study(study, subject)
    case = study.case
    if (not isinstance(cases, tuple) or not 1 <= len(cases) <= MAX_SENSITIVITY_CASES
            or not all(isinstance(row, structural.Case) for row in cases)):
        _refuse(subject, f'expected 1 to {MAX_SENSITIVITY_CASES} structural.Case sensitivity cases')
    if not _finite(chassis_displacement_mm):
        _refuse(subject, 'chassis displacement must be finite')
    gx, gy, gz = case.payload.gravity_m_s2
    if gx != 0 or gy != 0 or gz == 0 or case.connector.axis not in ('+Z', '-Z'):
        _refuse(subject, 'requires gravity along Z and a Z connector component')
    weight = case.payload.mass_kg * abs(gz)
    thickness_m = case.stock.thickness_mm / 1000.0
    for row in cases:
        if not isclose(row.force_n, weight, rel_tol=_BINDING_RELATIVE_TOLERANCE, abs_tol=0.0):
            _refuse(subject, f'case force {row.force_n} N differs from payload weight {weight} N')
        if not isclose(row.depth_m, thickness_m, rel_tol=_BINDING_RELATIVE_TOLERANCE, abs_tol=0.0):
            _refuse(subject, 'case depth differs from the selected stock thickness')

    compliances = [joint.compliance_mm_per_n for joint in case.joints]
    effective = 0.0 if any(value == 0 for value in compliances) else 1.0 / fsum(1.0 / value for value in compliances)
    joint_mm = weight * effective
    # Displacement is along gravity; project onto the declared connector component.
    sign = (1.0 if gz > 0 else -1.0) * (1.0 if case.connector.axis == '+Z' else -1.0)

    rows, signed = [], []
    for row in cases:
        try:
            result = structural.analyze(structural.prepare(row))
        except ValueError as error:
            rows.append(dict(case=asdict(row), state='refused', diagnostic=str(error)))
            continue
        along = result['samples'][-1]['tip_displacement_mm'] + joint_mm
        rows.append(dict(case=asdict(row), state=result['state'], result=result, signed_relative_connector_mm=sign * along))
        if result['state'] == 'passed' and _finite(sign * along):
            signed.append(sign * along)
    verdict = 'passed' if len(signed) == len(cases) else 'failed'
    report = dict(schema=BEAM_SCHEMA, binding=asdict(study.binding), connector_axis=case.connector.axis,
                  gravity_m_s2=list(case.payload.gravity_m_s2), weight_n=weight,
                  joint_effective_compliance_mm_per_n=effective, joint_displacement_mm=joint_mm,
                  chassis_displacement_mm=chassis_displacement_mm,
                  idealization='euler_bernoulli_cantilever_plus_parallel_joint_springs', cases=rows,
                  verdict=verdict)
    raw = _record_bytes(report, subject)
    if verdict != 'passed':
        return StiffnessControl(verdict, None, raw)
    evidence = BeamStiffnessEvidence(study.binding, (min(signed), max(signed)), 0.0,
                                     _content_id('beam-stiffness-control', raw), raw)
    return StiffnessControl(verdict, evidence, raw)


# --------------------------------------------------------------------------- declared measurements


class DeclaredFitReading(FitEvidence):
    scope = 'declared_reading'


class DeclaredStiffnessReading(StiffnessEvidence):
    scope = 'declared_reading'


@dataclass(frozen=True)
class Reading:
    """One caller-declared reading in mm with its stated expanded uncertainty."""

    value_mm: float
    expanded_uncertainty_mm: float
    instrument_id: str
    calibration_id: str


def _valid_reading(reading: object, *, signed: bool) -> bool:
    return (isinstance(reading, Reading) and _finite(reading.value_mm) and (signed or reading.value_mm >= 0)
            and _nonnegative(reading.expanded_uncertainty_mm)
            and _named(reading.instrument_id) and _named(reading.calibration_id))


def measured_fit_evidence(study: TrayStudy, readings: tuple[tuple[Mount, Reading | None], ...]) -> FitEvidence:
    """Adapt declared per-mount offset magnitudes using value plus stated uncertainty.

    A None reading records an unmeasured mount. The study reports it as a fit failure.
    """
    subject = 'measured fit'
    study = _require_study(study, subject)
    mounts = study.case.mounts
    if (not isinstance(readings, tuple) or len(readings) != len(mounts)
            or not all(isinstance(row, tuple) and len(row) == 2 and isinstance(row[0], Mount) for row in readings)):
        _refuse(subject, 'expected one (mount, reading) pair per declared mount')
    by_mount = dict(readings)
    if len(by_mount) != len(mounts) or set(by_mount) != set(mounts):
        _refuse(subject, 'readings must cover each declared mount exactly once')
    offsets = []
    for mount in mounts:
        reading = by_mount[mount]
        if reading is None:
            offsets.append(MountOffset(mount, None))
            continue
        if not _valid_reading(reading, signed=False):
            _refuse(subject, 'reading requires finite nonnegative value, uncertainty and named instrument')
        bound = reading.value_mm + reading.expanded_uncertainty_mm
        if not _finite(bound):
            _refuse(subject, 'offset bound is not finite')
        offsets.append(MountOffset(mount, bound))
    raw = _record_bytes(dict(schema=MEASURED_FIT_SCHEMA, binding=asdict(study.binding),
                             readings=[dict(mount=asdict(mount),
                                            reading=None if by_mount[mount] is None else asdict(by_mount[mount]))
                                       for mount in mounts]), subject)
    return DeclaredFitReading(study.binding, tuple(offsets), _content_id('declared-measurement', raw), None, raw)


def measured_stiffness_evidence(study: TrayStudy, connector: tuple[Reading, ...],
                                chassis: Reading) -> StiffnessEvidence:
    """Adapt declared signed readings of the connector component and the chassis datum.

    Every reading is in the declared datum frame and connector component. The
    connector interval spans each reading widened by its uncertainty, then by the
    chassis uncertainty. Its difference from the nominal chassis value therefore
    bounds every relative motion consistent with the stated uncertainties.
    """
    subject = 'measured stiffness'
    study = _require_study(study, subject)
    if (not isinstance(connector, tuple) or not 1 <= len(connector) <= MAX_READINGS
            or not all(_valid_reading(row, signed=True) for row in connector)
            or not _valid_reading(chassis, signed=True)):
        _refuse(subject, f'expected 1 to {MAX_READINGS} valid connector readings and one chassis reading')
    low = min(row.value_mm - row.expanded_uncertainty_mm for row in connector) - chassis.expanded_uncertainty_mm
    high = max(row.value_mm + row.expanded_uncertainty_mm for row in connector) + chassis.expanded_uncertainty_mm
    if not (_finite(low) and _finite(high)):
        _refuse(subject, 'interval is not finite')
    raw = _record_bytes(dict(schema=MEASURED_STIFFNESS_SCHEMA, binding=asdict(study.binding),
                             connector=[asdict(row) for row in connector], chassis=asdict(chassis)), subject)
    return DeclaredStiffnessReading(study.binding, (low, high), chassis.value_mm,
                             _content_id('declared-measurement', raw), raw)
