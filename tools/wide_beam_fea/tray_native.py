"""Bind bounded kernel controls and declared measurements to one tray study.

Bay fit rereads the study STEP with the equipment-bay inspector. The bay
definition revision is the catalog's only supplier revision identifier.
The beam and bar solve idealized controls. Readings and their instrument and
calibration identifiers are caller declarations. All results are local.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from math import isclose

from backend.vendor.mirum_kernel import structural, thermal
from backend.vendor.mirum_kernel.design import Design, tray_hole_id

from .tray_screen import Check, TrayCase, _energy, _upper_limit
from .tray_study import (
    FitEvidence, Mount, MountOffset, Region, StiffnessEvidence, TrayStudy,
    _canonical_bytes, _finite, _named, _nonnegative,
)
from .tray_thermal import TemperatureField


MAX_REPORT_BYTES = 1024 ** 2
MAX_SENSITIVITY_CASES = 8
MAX_READINGS = 64
BEAM_SCHEMA = 'mirum-tray-beam-stiffness-control/3'
BAR_GAP_SCHEMA = 'mirum-tray-bar-gap-control/2'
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


def _bounds(bounds: tuple[float, float] | None, nominal: float, subject: str, field: str) -> tuple[float, float]:
    if bounds is None:
        return nominal, nominal
    if (not isinstance(bounds, tuple) or len(bounds) != 2 or not all(map(_nonnegative, bounds))
            or not bounds[0] <= nominal <= bounds[1]):
        _refuse(subject, f'{field} must be an ordered nonnegative interval containing the nominal value')
    return bounds


# --------------------------------------------------------------------------- assembly fit


def _inspect_bay(study: TrayStudy, design: Design, report: dict | None = None
                 ) -> tuple[tuple[MountOffset, ...], str, str | None, bytes]:
    """Read the study STEP against the original Design and derive every evidence field."""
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
    return (tuple(MountOffset(m, offsets[m]) for m in case.mounts),
            _content_id('equipment-bay-report', raw), reason, raw)


@dataclass(frozen=True, init=False)
class InspectedBayFit(FitEvidence):
    """Construction always derives the evidence from a fresh read of the candidate.

    A stored or deserialized record keeps inspected scope only through
    matches_inspection, which repeats the STEP read against the original Design.
    """

    scope = 'inspected_bay_fit'

    def __init__(self, study: TrayStudy, design: Design, report: dict | None = None):
        offsets, source_id, reason, raw = _inspect_bay(study, design, report)
        super().__init__(study.binding, offsets, source_id, reason, raw)

    def matches_inspection(self, study: TrayStudy, design: Design) -> bool:
        """Re-inspect the study STEP and require every field to equal the fresh derivation."""
        if type(self) is not InspectedBayFit or not isinstance(study, TrayStudy):
            return False
        try:
            offsets, source_id, reason, raw = _inspect_bay(study, design)
        except ValueError:
            return False
        return (self.binding == study.binding and type(self.raw_report) is bytes and self.raw_report == raw
                and self.source_id == source_id and self.failure_reason == reason
                and type(self.offsets) is tuple and self.offsets == offsets
                and all(type(row) is MountOffset for row in self.offsets))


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
    # Reconcile every stage and the verdict before the kernel field is trusted.
    _, _, verdict = _bar_stages(case, report, subject)
    if verdict != 'passed':
        return BarControl(str(verdict), None, raw)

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


@dataclass(frozen=True)
class BarMotion:
    alpha_per_k: float
    free_expansion_mm: float
    hot_displacement_mm: float
    cold_reaction_n: float
    hot_reaction_n: float


@dataclass(frozen=True)
class BarGapControl:
    energy: Check
    transfer: Check
    registration: Check
    one_way: Check
    clearance: Check
    hot_temperature_k: float | None
    motions: tuple[BarMotion, ...]
    raw_report: bytes


def _bar_stages(case: thermal.Case, report: dict, subject: str = 'bar gap control') -> tuple[dict, dict, str]:
    """Recompute each recorded stage and reconcile the kernel verdict before use."""
    case_record = {key: float(value) if type(value) in (int, float) else value
                   for key, value in asdict(case).items()}
    if report.get('schema') != thermal.SCHEMA or report.get('case_sha256') != structural.digest(case_record):
        _refuse(subject, 'inconsistent kernel case record')
    try:
        conduction = report['stages']['conduction']
        expansion = report['stages']['expansion']
        clearance = report['stages']['clearance']
        conducted = conduction.get('result', {})
        expanded = expansion.get('result', {})
        cleared = clearance.get('result', {})
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f'{subject} refused: inconsistent kernel stage records') from error

    def check_stage(name: str, stage: dict, inputs: dict | None) -> None:
        if ((inputs is not None and (stage.get('inputs') != inputs
                                     or stage.get('dependency_sha256') != structural.digest(inputs)))
                or stage.get('result_sha256') != structural.digest(stage['result'])):
            _refuse(subject, f'inconsistent {name} stage')

    def recompute(name: str, solve, *args) -> object:
        try:
            return solve(*args)
        except (KeyError, TypeError, IndexError, ArithmeticError, thermal.Diagnostic) as error:
            raise ValueError(f'{subject} refused: inconsistent {name} stage') from error

    # Mirror thermal.run's stage sequence: results form a prefix, a failed stage ends the
    # run without a diagnostic, and a diagnostic stops before the next stage's result.
    diagnostic = report.get('diagnostic')
    order = (conduction, expansion, clearance)
    present = [stage for stage in order if isinstance(stage, dict) and 'result' in stage]
    states = [stage['result'].get('state') if isinstance(stage['result'], dict) else None for stage in present]
    if (any(not isinstance(stage, dict) for stage in order) or present != list(order[:len(present)])
            or any(state not in ('passed', 'failed') for state in states)
            or any(state != 'passed' for state in states[:-1])
            or (diagnostic is not None and (len(present) == 3 or 'failed' in states))
            or (diagnostic is None and len(present) < 3 and states[-1:] != ['failed'])):
        _refuse(subject, 'inconsistent kernel stage sequence')

    # Every recorded result is re-derived from the case, so rehashed scalars cannot pass.
    if 'result' in conduction:
        inputs = recompute('conduction', thermal.conduction_inputs, case)
        check_stage('conduction', conduction, inputs)
        if conducted != recompute('conduction', thermal.solve_conduction, case, inputs):
            _refuse(subject, 'inconsistent conduction stage scalars or field')
    if 'result' in expansion:
        if conducted.get('state') != 'passed':
            _refuse(subject, 'inconsistent expansion stage without passed conduction')
        inputs = recompute('expansion', thermal.expansion_inputs, case, conduction)
        check_stage('expansion', expansion, inputs)
        if expanded != recompute('expansion', thermal.solve_expansion, case, inputs, conduction):
            _refuse(subject, 'inconsistent expansion stage transfer or integral')
    if 'result' in clearance:
        if expanded.get('state') != 'passed':
            _refuse(subject, 'inconsistent clearance stage without passed expansion')
        # Same clearance inputs thermal.run records, bound to the verified expansion stage.
        inputs = dict(expansion_sha256=expansion['result_sha256'],
                      expansion_dependency_sha256=expansion['dependency_sha256'],
                      plane=dict(stationary=True, frame=thermal.FRAME, normal=[-1, 0, 0],
                                 x_m=case.length_m + case.cold_gap_m),
                      definition='plane_x_minus_displaced_hot_end_x',
                      cold_gap_m=float(case.cold_gap_m), allowance_m=float(case.clearance_allowance_m),
                      limit_absolute_error_m=thermal.CLEARANCE_LIMIT_M)
        check_stage('clearance', clearance, inputs)
        if cleared != recompute('clearance', thermal._clearance, case, expansion):
            _refuse(subject, 'inconsistent clearance stage')

    # Mirror thermal.run: the first failed stage or a diagnostic decides the verdict.
    if diagnostic is not None:
        expected_verdict = diagnostic.get('code') if isinstance(diagnostic, dict) else None
        if not _named(expected_verdict) or expected_verdict in ('passed', 'failed'):
            _refuse(subject, 'inconsistent kernel verdict diagnostic')
    elif conducted.get('state') != 'passed' or expanded.get('state') != 'passed':
        expected_verdict = 'failed'
    else:
        expected_verdict = cleared.get('state')
    if report.get('verdict') != expected_verdict:
        _refuse(subject, 'inconsistent kernel verdict')
    return conducted, expanded, expected_verdict


def solve_bar_gap_control(study: TrayStudy, bar: thermal.Case, *, origin_mm: float,
                          alpha_range_per_k: tuple[float, float], restraint: str = thermal.FREE,
                          youngs_modulus_pa: float | None = None) -> BarGapControl:
    """Run steady insulated-side conduction and axial strain against a stationary plane.

    The existing kernel supplies heat flux and the integral of transferred temperature
    rise. The local restraint control uses either a free hot end or zero total axial
    elongation with a constant elastic modulus. Contact ends the one-way control.
    """
    subject = 'bar gap control'
    scope = 'bar_gap_control'
    declared = _require_study(study, subject).case.thermal
    if declared is None or not isinstance(bar, thermal.Case) or not _finite(origin_mm):
        _refuse(subject, 'requires a thermal case, reference bar and finite origin')
    exposure = declared.exposure
    tray_id = declared.tray.target.occurrence_id
    if (exposure.time_s is not None or exposure.material_model_id != 'constant-properties'
            or declared.tray.source.occurrence_id != tray_id
            or bar.power_w != exposure.heat_in_w or bar.sink_k != exposure.sink_temperature_k
            or bar.reference_k != declared.tray.reference_temperature_k or bar.restraint != thermal.FREE):
        _refuse(subject, 'requires a matching steady constant-property bar')
    hot_end = Region(tray_id, thermal.BOUNDARIES['heat_region'])
    cold_end = Region(tray_id, thermal.BOUNDARIES['sink_region'])
    if (exposure.heat_region != hot_end or exposure.sink_region != cold_end or declared.tray.target != hot_end
            or bar.heat_region != hot_end.name or bar.sink_region != cold_end.name):
        _refuse(subject, 'boundary placement requires the heater and tray gap face at the bar hot end and the sink at its cold end')
    if restraint == 'both_ends_fixed':
        if not _finite(youngs_modulus_pa) or youngs_modulus_pa <= 0:
            _refuse(subject, 'fixed ends require a finite positive Young modulus in Pa')
    elif restraint != thermal.FREE or youngs_modulus_pa is not None:
        _refuse(subject, 'unsupported restraint or elastic modulus for a free end')
    alpha_range = _bounds(alpha_range_per_k, bar.alpha_per_k, subject, 'expansion coefficient range')
    cases = {bar.alpha_per_k: bar}
    cases.update((alpha, replace(bar, alpha_per_k=alpha)) for alpha in dict.fromkeys(alpha_range)
                 if alpha != bar.alpha_per_k)
    runs = {alpha: thermal.run(case) for alpha, case in cases.items()}
    checked = {alpha: _bar_stages(case, runs[alpha]) for alpha, case in cases.items()}
    stages = {alpha: (conducted, expanded) for alpha, (conducted, expanded, _) in checked.items()}
    kernel_passed = all(verdict == 'passed' for _, _, verdict in checked.values())
    hot_mm = origin_mm + 1000 * bar.length_m
    modeled_gap_mm = 1000 * bar.cold_gap_m
    declared_gap_mm = declared.neighbor.coordinate_mm - declared.tray.coordinate_mm
    plane_mm = hot_mm + modeled_gap_mm
    minimum = max(declared.minimum_gap_mm, 1000 * bar.clearance_allowance_m)
    registration = _upper_limit(max(abs(hot_mm - declared.tray.coordinate_mm),
                                    abs(plane_mm - declared.neighbor.coordinate_mm)),
                                declared.registration_limit_mm)
    registration = replace(registration, scope=scope)
    hot_temperature = None
    motions = ()
    energy = transfer = Check('blocked', reason='conduction', scope=scope)
    if all(conduction.get('state') == 'passed' for conduction, _ in stages.values()):
        sample = stages[bar.alpha_per_k][0]['samples'][-1]
        hot_temperature = sample['hot_k']
        sink_fluxes = (conduction['samples'][-1]['sink_out_w'] for conduction, _ in stages.values())
        worst_flux = max(sink_fluxes, key=lambda flux: abs(exposure.heat_in_w - flux))
        energy = replace(_energy(TrayCase(heat_in_w=exposure.heat_in_w, heat_out_w=worst_flux,
                                         storage_rate_w=0., energy_limit_w=declared.energy_limit_w)), scope=scope)
        transfer = Check('blocked', reason='expansion', scope=scope)
    if all(expansion.get('state') == 'passed' for _, expansion in stages.values()):
        transfer = replace(_upper_limit(max(row['max_transfer_error_k'] for _, expansion in stages.values()
                                            for row in expansion['samples']),
                                        declared.transfer_limit_k), scope=scope)
        rows = []
        for alpha in alpha_range:
            free_m = stages[alpha][1]['samples'][-1]['expansion_m']
            elastic_strain = -free_m / bar.length_m if youngs_modulus_pa is not None else 0.
            reaction_n = (youngs_modulus_pa or 0.) * elastic_strain * bar.width_m * bar.depth_m
            displacement_mm = 0. if youngs_modulus_pa is not None else 1000 * free_m
            if not all(map(_finite, (reaction_n, displacement_mm))):
                _refuse(subject, 'axial motion or reaction is not finite')
            rows.append(BarMotion(alpha, 1000 * free_m, displacement_mm, -reaction_n, reaction_n))
        motions = tuple(rows)

    blocker = next((name for name, check in (('energy', energy), ('transfer', transfer),
                                            ('registration', registration)) if check.status != 'pass'), None)
    if blocker is not None:
        one_way = clearance = Check('blocked', reason=blocker, scope=scope)
    else:
        initial_low, initial_high = sorted((modeled_gap_mm, declared_gap_mm))
        growth = tuple(row.hot_displacement_mm for row in motions)
        low, high = initial_low - max(growth), initial_high - min(growth)
        worst_motion = max(map(abs, growth))
        one_way = _upper_limit(worst_motion, declared.coupling_limit_mm)
        if min(initial_low, low) <= 0:
            one_way = Check('outside_one_way', worst_motion, reason='predicted_contact')
        elif one_way.status == 'fail':
            one_way = replace(one_way, status='outside_one_way', reason='gap_change_exceeds_limit')
        if one_way.status != 'pass':
            clearance = Check('blocked', low, interval=(low, high), reason='one_way')
        else:
            status = 'pass' if low >= minimum else 'fail' if high < minimum else 'inconclusive'
            reason = 'interval_crosses_limit' if status == 'inconclusive' else None
            clearance = Check(status, low, low - minimum, (low, high), reason, contact_rule='inclusive')
            if status == 'pass' and not kernel_passed:
                # A pass needs every reconciled free-bar kernel verdict to have passed.
                clearance = Check('blocked', low, interval=(low, high), reason='kernel_verdict')
        one_way, clearance = replace(one_way, scope=scope), replace(clearance, scope=scope)

    report = dict(schema=BAR_GAP_SCHEMA, binding=asdict(study.binding), origin_mm=origin_mm,
                  boundaries=dict(heater=asdict(hot_end), sink=asdict(cold_end), tray_gap_face=asdict(hot_end),
                                  stationary_plane=asdict(declared.neighbor.target)),
                  modeled_gap_mm=modeled_gap_mm, declared_gap_mm=declared_gap_mm, clearance_limit_mm=minimum,
                  restraint=restraint, youngs_modulus_pa=youngs_modulus_pa,
                  alpha_range_per_k=alpha_range, motions=[asdict(row) for row in motions],
                  energy=asdict(energy), transfer=asdict(transfer), registration=asdict(registration),
                  one_way=asdict(one_way), clearance=asdict(clearance), reference_free_bar=runs[bar.alpha_per_k],
                  additional_alpha_runs=[dict(alpha_per_k=alpha, report=run) for alpha, run in runs.items()
                                         if alpha != bar.alpha_per_k])
    return BarGapControl(energy, transfer, registration, one_way, clearance, hot_temperature,
                         motions, _record_bytes(report, subject))


# --------------------------------------------------------------------------- stiffness control


class BeamStiffnessEvidence(StiffnessEvidence):
    scope = 'beam_idealization'

    def matches_report(self, study: TrayStudy) -> bool:
        """Re-solve the recorded cases and ranges against the study and require identical bytes.

        Recorded intervals, solver samples, weight and sensitivity inputs are never
        trusted on their own; only a report this module reproduces keeps beam scope.
        """
        raw = self.raw_report
        if (not isinstance(study, TrayStudy) or not isinstance(raw, bytes) or len(raw) > MAX_REPORT_BYTES
                or self.source_id != _content_id('beam-stiffness-control', raw)
                or not _finite(self.chassis_displacement_mm) or self.chassis_displacement_mm != 0):
            return False
        try:
            report = json.loads(raw)
            if (report['schema'] != BEAM_SCHEMA or report['verdict'] != 'passed'
                    or report['binding'] != asdict(self.binding) or _canonical_bytes(report) != raw):
                return False
            rows = report['cases']
            if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_SENSITIVITY_CASES:
                return False
            cases = tuple(structural.Case(**row['case']) for row in rows)
            load_range = report['load_position_range_mm']
            rerun = solve_beam_stiffness_control(
                study, cases, chassis_displacement_mm=report['chassis_displacement_mm'],
                load_position_range_mm=None if load_range is None else tuple(load_range),
                compliance_range_mm_per_n=tuple(report['compliance_range_mm_per_n']))
        except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError):
            return False
        return (rerun.evidence is not None and rerun.raw_report == raw
                and rerun.evidence.connector_interval_mm == self.connector_interval_mm)


@dataclass(frozen=True)
class StiffnessControl:
    """Kernel verdict over all sensitivity cases, evidence only when all passed, and the raw run."""

    verdict: str
    evidence: StiffnessEvidence | None
    raw_report: bytes


def solve_beam_stiffness_control(study: TrayStudy, cases: tuple[structural.Case, ...], *,
                                 chassis_displacement_mm: float,
                                 load_position_range_mm: tuple[float, float] | None = None,
                                 compliance_range_mm_per_n: tuple[float, float] | None = None) -> StiffnessControl:
    """Bound the connector component over cantilever sensitivity cases.

    Requirements: gravity along Z only, a ±Z connector axis, each case force
    equal to the payload weight and each case depth equal to the selected stock
    thickness. One spring at the root translates along gravity without rotation.
    The point load is transverse and centered laterally. Its longitudinal
    position is measured from the support toward the connector at the tip.
    Euler-Bernoulli sections stay rigid, so the tip centroid value stands in for
    the connector area mean. Deflection increases with both load position and
    spring compliance, so the two extreme endpoint pairs bound each beam case.
    Geometry and material are sampled by the explicitly supplied beam cases.

    With load_position_range_mm omitted, each case keeps the original tip-load
    response, which bounds any declared load arm inside the span; the report
    then records a null load range with load_position_basis 'tip_bound'. An
    explicit range applies the point-load response at each declared position.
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
    if not _finite(weight) or weight <= 0:
        _refuse(subject, 'payload weight must be finite and positive')
    thickness_m = case.stock.thickness_mm / 1000.0
    if len(case.joints) != 1:
        _refuse(subject, 'unsupported joint assumptions: requires one idealized root spring')
    joint = case.joints[0]
    if joint.model_id != 'axial-spring' or joint.preload_n != 0 or joint.friction_coefficient != 0:
        _refuse(subject, 'unsupported joint assumptions: requires axial-spring with zero preload and friction')
    load_x, load_y, _ = case.payload.center_of_gravity_mm
    root_x, root_y, _ = joint.position_mm
    if load_y != root_y:
        _refuse(subject, 'lateral eccentricity requires a torsional load path')
    load_arm_mm = load_x - root_x
    tip_bound = load_position_range_mm is None
    load_range = _bounds(load_position_range_mm, load_arm_mm, subject, 'load position range')
    compliance_range = _bounds(compliance_range_mm_per_n, joint.compliance_mm_per_n, subject, 'compliance range')
    for row in cases:
        if not isclose(row.force_n, weight, rel_tol=_BINDING_RELATIVE_TOLERANCE, abs_tol=0.0):
            _refuse(subject, f'case force {row.force_n} N differs from payload weight {weight} N')
        if not isclose(row.depth_m, thickness_m, rel_tol=_BINDING_RELATIVE_TOLERANCE, abs_tol=0.0):
            _refuse(subject, 'case depth differs from the selected stock thickness')
        if row.support_region != structural.ROOT or row.load_region != structural.TIP:
            _refuse(subject, 'requires the root-to-tip reference beam')
        if not 0 <= load_range[0] <= load_range[1] <= row.span_m * 1000.0:
            _refuse(subject, 'load position range must lie within every beam span')
    # Displacement is along gravity; project onto the declared connector component.
    sign = (1.0 if gz > 0 else -1.0) * (1.0 if case.connector.axis == '+Z' else -1.0)

    rows, signed = [], []
    for row in cases:
        try:
            result = structural.analyze(structural.prepare(row))
        except (ValueError, ArithmeticError) as error:
            rows.append(dict(case=asdict(row), state='refused', diagnostic=f'{type(error).__name__}: {error}'))
            continue
        tip_mm = result['samples'][-1]['tip_displacement_mm']
        def relative_connector(load_mm: float, compliance: float) -> float:
            fraction = 1.0 if tip_bound else load_mm / (row.span_m * 1000.0)
            # Free-end compliance for a point load at fraction a/L, normalized to a tip load.
            beam_mm = tip_mm * fraction**2 * (3 - fraction) / 2
            return sign * (beam_mm + weight * compliance)

        endpoints = [relative_connector(load_mm, compliance)
                     for load_mm, compliance in zip(load_range, compliance_range, strict=True)]
        if not all(map(_finite, (tip_mm, *endpoints))):
            state = 'nonfinite_response'
        elif tip_mm < 0:
            # The paired endpoints bound the range only for a nonnegative tip response:
            # f^2(3-f)/2 and the spring term then both increase with their inputs.
            state = 'unsupported_tip_sign'
        else:
            state = result['state']
        rows.append(dict(case=asdict(row), state=state, result=result,
                         signed_relative_connector_mm=relative_connector(load_arm_mm, joint.compliance_mm_per_n)
                         if state == 'passed' else None,
                         signed_relative_connector_interval_mm=sorted(endpoints) if state == 'passed' else None))
        if state == 'passed':
            signed.extend(endpoints)
    verdict = 'passed' if len(signed) == 2 * len(cases) else 'failed'
    if tip_bound:
        spans_mm = [row.span_m * 1000.0 for row in cases]
        moments = (weight * min(spans_mm), weight * max(spans_mm))
    else:
        moments = tuple(weight * arm for arm in load_range)
    if not all(map(_finite, moments)):
        _refuse(subject, 'root moment range is not finite')
    report = dict(schema=BEAM_SCHEMA, binding=asdict(study.binding), connector_axis=case.connector.axis,
                  gravity_m_s2=list(case.payload.gravity_m_s2), weight_n=weight,
                  joint_effective_compliance_mm_per_n=joint.compliance_mm_per_n,
                  joint_displacement_mm=weight * joint.compliance_mm_per_n,
                  load_position_basis='tip_bound' if tip_bound else 'declared_range',
                  load_position_range_mm=None if tip_bound else load_range,
                  compliance_range_mm_per_n=compliance_range,
                  analytical_root_moment_magnitude_range_n_mm=moments,
                  chassis_displacement_mm=chassis_displacement_mm,
                  idealization='centered_euler_bernoulli_cantilever_with_root_translation', cases=rows,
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
