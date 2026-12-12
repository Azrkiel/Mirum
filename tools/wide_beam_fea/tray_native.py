"""Bind bounded kernel controls and declared measurements to one tray study.

Each adapter returns evidence for TrayStudy.evaluate() bound to the study's
exact binding, and retains the raw record it was built from. None of them is an
independent check of the source it adapts:

- bay_fit_evidence accepts offsets from a caller-supplied equipment-bay
  inspection report. It refuses reports for other STEP bytes, design inputs,
  occurrence revisions or mount coverage. It also refuses reports whose row or
  overall outcomes contradict their own offsets. The study then judges those same
  offsets against its own fit limit. That is a second disposition of one
  measurement, not a second measurement.
- solve_bar_control runs the vendored axial-bar conduction solver. Its field
  is a closed-form-referenced control placed on the declared axis. It does not
  solve the declared tray exposure.
- solve_beam_stiffness_control runs the vendored Euler-Bernoulli cantilever
  over caller sensitivity cases. The study's payload weight, stock thickness and
  joint compliances bind those cases. The cantilever is an idealization of the
  connector support path, not a tray model.
- The measured_* adapters accept caller-declared readings with stated expanded
  uncertainties and apply those uncertainties conservatively. Instrument and
  calibration identifiers are recorded, not verified.

No adapter establishes physical, assembly or product assurance.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
from math import fsum, isclose

from backend.vendor.mirum_kernel import structural, thermal
from backend.vendor.mirum_kernel.design import ALIGNMENT_ROUNDOFF_MM, Design, tray_hole_id

from .tray_study import (
    FitEvidence, Mount, MountOffset, Region, StiffnessEvidence, TrayStudy,
    _canonical_bytes, _finite, _named, _nonnegative,
)
from .tray_thermal import TemperatureField


MAX_REPORT_BYTES = 1024 ** 2
MAX_SENSITIVITY_CASES = 8
MAX_READINGS = 64
BAY_FRAME = 'assembly XY, projected along +Z'
BEAM_SCHEMA = 'mirum-tray-beam-stiffness-control/1'
MEASURED_FIT_SCHEMA = 'mirum-tray-measured-fit/1'
MEASURED_STIFFNESS_SCHEMA = 'mirum-tray-measured-stiffness/1'
_BINDING_RELATIVE_TOLERANCE = 1e-9
_ROW_KEYS = frozenset({'occurrence_id', 'module_hole_id', 'tray_hole_id', 'offset_mm', 'tolerance_mm',
                       'outcome', 'definition_id', 'revision'})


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


def bay_fit_evidence(study: TrayStudy, design: Design, report: dict) -> FitEvidence:
    """Adapt one equipment-bay inspection report for the study's exact candidate.

    Raises ValueError for any binding, coverage or self-consistency defect.
    Unresolved rows become missing offsets. The study reports them as fit failures.
    """
    subject = 'bay fit report'
    study = _require_study(study, subject)
    if not isinstance(design, Design):
        _refuse(subject, 'expected a parsed equipment-bay Design')
    if not isinstance(report, dict):
        _refuse(subject, 'report must be a record')
    raw = _record_bytes(report, subject)
    case = study.case

    if (type(report.get('schema_version')) is not int or report['schema_version'] != 1
            or report.get('units') != 'mm' or report.get('frame') != BAY_FRAME):
        _refuse(subject, 'schema version, units or frame')
    if (report.get('assembly_id') != design.id or report.get('tray_occurrence_id') != design.tray.id
            or case.tray_occurrence != design.tray.id):
        _refuse(subject, 'assembly or tray occurrence')
    if report.get('inputs') != design.inputs:
        _refuse(subject, 'design or substitution input digests')
    if report.get('step') != {'bytes': study.binding.step_size, 'sha256': study.binding.step_sha256}:
        _refuse(subject, 'STEP bytes differ from the study binding')

    declared = {row.id: row for row in case.occurrences}
    for occurrence in design.occurrences:
        row = declared.get(occurrence.id)
        expected = ('@'.join(occurrence.definition), occurrence.definition[1])
        if row is None or (row.part_revision, row.supplier_revision) != expected:
            _refuse(subject, f'declared revisions for occurrence {occurrence.id!r}')

    pattern = {Mount(Region(module.id, hole), Region(design.tray.id, tray_hole_id(module.id, hole)))
               for module in design.modules for hole, _ in design.module_holes}
    if set(case.mounts) != pattern:
        _refuse(subject, 'study mounts differ from the design mounting pattern')

    envelope, diagnostics, mounting = report.get('envelope'), report.get('diagnostics'), report.get('mounting')
    if not isinstance(envelope, dict) or envelope.get('outcome') not in ('pass', 'fail', 'unresolved'):
        _refuse(subject, 'envelope outcome')
    if not isinstance(diagnostics, list) or not all(
            isinstance(row, dict) and _named(row.get('code')) for row in diagnostics):
        _refuse(subject, 'diagnostics')
    rows = mounting.get('correspondences') if isinstance(mounting, dict) else None
    if not isinstance(rows, list) or len(rows) != len(pattern):
        _refuse(subject, 'correspondence coverage')

    modules = {module.id: module for module in design.modules}
    offsets: dict[Mount, float | None] = {}
    mismatched = False
    row_outcomes = []
    for row in rows:
        if not isinstance(row, dict) or not _ROW_KEYS <= row.keys():
            _refuse(subject, 'correspondence fields')
        if not all(_named(row[key]) for key in ('occurrence_id', 'module_hole_id', 'tray_hole_id')):
            _refuse(subject, 'correspondence identifiers')
        mount = Mount(Region(row['occurrence_id'], row['module_hole_id']),
                      Region(design.tray.id, row['tray_hole_id']))
        if mount not in pattern or mount in offsets:
            _refuse(subject, 'correspondence identity or duplicate')
        offset, outcome = row['offset_mm'], row['outcome']
        if row['tolerance_mm'] != design.alignment_tolerance:
            _refuse(subject, 'row tolerance differs from the design')
        if offset is None:
            consistent = outcome == 'unresolved'
        elif _nonnegative(offset):
            consistent = outcome == ('pass' if offset <= design.alignment_tolerance + ALIGNMENT_ROUNDOFF_MM
                                     else 'fail')
        else:
            _refuse(subject, 'offset must be finite and nonnegative or null')
        if not consistent:
            _refuse(subject, 'row outcome contradicts its offset')
        if (row['definition_id'], row['revision']) != modules[mount.part.occurrence_id].definition:
            mismatched = True
        offsets[mount] = offset
        row_outcomes.append(outcome)

    passed = (not diagnostics and envelope['outcome'] == 'pass' and not mismatched
              and all(outcome == 'pass' for outcome in row_outcomes))
    if report.get('outcome') != ('pass' if passed else 'fail'):
        _refuse(subject, 'overall outcome contradicts rows, envelope or diagnostics')

    reason = None
    if diagnostics:
        reason = f"native_diagnostic:{diagnostics[0]['code']}"
    elif envelope['outcome'] != 'pass':
        reason = f"envelope_{envelope['outcome']}"
    elif mismatched:
        reason = 'definition_revision_mismatch'
    return FitEvidence(study.binding, tuple(MountOffset(mount, offsets[mount]) for mount in case.mounts),
                       _content_id('equipment-bay-report', raw), reason, raw)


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
    the connector area mean. The chassis displacement is supplied by the caller
    in the same frame and component.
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
        rows.append(dict(case=asdict(row), state=result['state'], result=result, signed_connector_mm=sign * along))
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
    evidence = StiffnessEvidence(study.binding, (min(signed), max(signed)), chassis_displacement_mm,
                                 _content_id('beam-stiffness-control', raw), raw)
    return StiffnessControl(verdict, evidence, raw)


# --------------------------------------------------------------------------- declared measurements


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
    return FitEvidence(study.binding, tuple(offsets), _content_id('declared-measurement', raw), None, raw)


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
    return StiffnessEvidence(study.binding, (low, high), chassis.value_mm,
                             _content_id('declared-measurement', raw), raw)
