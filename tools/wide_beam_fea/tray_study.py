"""Revision-bound digital tray study for one payload and connector observable.

The caller owns the reviewed declarations and the provenance of evidence supplied
to evaluate(). The result retains each submitted record, including failures.
This local path does not settle a product revision or establish assembly assurance.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
import json
from typing import TYPE_CHECKING, ClassVar

from .tray_screen import Check, TrayCase, _finite, _stiffness, _upper_limit

if TYPE_CHECKING:
    from backend.vendor.mirum_kernel.design import Design

    from .tray_thermal import ThermalCase, ThermalEvidence, ThermalResult


STUDY_SCHEMA = 'mirum-tray-study/2'
AXES = ('+X', '-X', '+Y', '-Y', '+Z', '-Z')
Vector = tuple[float, float, float]


@dataclass(frozen=True)
class Occurrence:
    id: str
    part_revision: str
    supplier_revision: str


@dataclass(frozen=True)
class Region:
    occurrence_id: str
    name: str


@dataclass(frozen=True)
class Datum:
    frame_id: str
    region: Region


@dataclass(frozen=True)
class Mount:
    part: Region
    tray: Region


@dataclass(frozen=True)
class Joint:
    tray: Region
    chassis: Region
    position_mm: Vector
    hardware_id: str
    model_id: str
    preload_n: float
    friction_coefficient: float
    compliance_mm_per_n: float


@dataclass(frozen=True)
class Stock:
    stock_id: str
    material_id: str
    thickness_mm: float


@dataclass(frozen=True)
class Payload:
    region: Region
    mass_kg: float
    center_of_gravity_mm: Vector
    gravity_m_s2: Vector


@dataclass(frozen=True)
class Connector:
    region: Region
    axis: str
    averaging: str
    limit_mm: float


def _canonical_bytes(record: dict) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _require(condition: bool, field_name: str) -> None:
    if not condition:
        raise ValueError(f'invalid tray declaration: {field_name}')


def _named(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _nonnegative(value: object) -> bool:
    return _finite(value) and value >= 0


def _vector(value: object) -> bool:
    return isinstance(value, tuple) and len(value) == 3 and all(map(_finite, value))


def _sha256_text(value: object) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(character in '0123456789abcdef' for character in value))


def _declared(region: Region, occurrences: set[str]) -> bool:
    return (isinstance(region, Region) and _named(region.occurrence_id)
            and region.occurrence_id in occurrences and _named(region.name))


@dataclass(frozen=True)
class AssemblyCase:
    occurrences: tuple[Occurrence, ...]
    tray_occurrence: str
    datum: Datum
    mounts: tuple[Mount, ...]
    fit_limit_mm: float
    joints: tuple[Joint, ...]
    stock: Stock
    payload: Payload
    connector: Connector
    thermal: ThermalCase | None = None
    bay_spec_sha256: str | None = None
    bay_substitution_sha256: str | None = None
    bay_rotation_override_deg: int | None = None

    def validate(self) -> None:
        _require(isinstance(self.occurrences, tuple) and all(
            isinstance(row, Occurrence) and all(map(_named, (row.id, row.part_revision, row.supplier_revision)))
            for row in self.occurrences), 'occurrence and supplier revisions')
        ids = {row.id for row in self.occurrences}
        _require(len(ids) == len(self.occurrences) and _named(self.tray_occurrence)
                 and self.tray_occurrence in ids, 'unique occurrences and tray')
        _require(isinstance(self.datum, Datum) and _named(self.datum.frame_id)
                 and _declared(self.datum.region, ids)
                 and self.datum.region.occurrence_id != self.tray_occurrence, 'chassis datum')
        chassis = self.datum.region.occurrence_id
        _require(isinstance(self.mounts, tuple) and bool(self.mounts) and all(
            isinstance(row, Mount) and _declared(row.part, ids) and _declared(row.tray, ids)
            and row.part.occurrence_id != self.tray_occurrence and row.tray.occurrence_id == self.tray_occurrence
            for row in self.mounts), 'mounting pairs')
        _require(len({row.part for row in self.mounts}) == len({row.tray for row in self.mounts}) == len(self.mounts),
                 'unique mounting regions')
        _require(isinstance(self.joints, tuple) and bool(self.joints) and all(
            isinstance(row, Joint) and _declared(row.tray, ids) and _declared(row.chassis, ids)
            and row.tray.occurrence_id == self.tray_occurrence and row.chassis.occurrence_id == chassis
            and _vector(row.position_mm) and _named(row.hardware_id) and _named(row.model_id)
            and all(map(_nonnegative, (row.preload_n, row.friction_coefficient, row.compliance_mm_per_n)))
            for row in self.joints), 'support joint locations and model inputs')
        _require(len({row.tray for row in self.joints}) == len({row.chassis for row in self.joints}) == len(self.joints),
                 'unique support regions')
        stock, load, connector = self.stock, self.payload, self.connector
        _require(isinstance(stock, Stock) and _named(stock.stock_id) and _named(stock.material_id)
                 and _finite(stock.thickness_mm) and stock.thickness_mm > 0, 'selected stock')
        _require(isinstance(load, Payload) and _declared(load.region, ids)
                 and _finite(load.mass_kg) and load.mass_kg > 0 and _vector(load.center_of_gravity_mm)
                 and _vector(load.gravity_m_s2) and any(load.gravity_m_s2), 'payload and gravity')
        _require(isinstance(connector, Connector) and _declared(connector.region, ids)
                 and connector.region.occurrence_id == self.tray_occurrence
                 and connector.axis in AXES and connector.averaging == 'area_mean'
                 and _nonnegative(connector.limit_mm), 'connector area mean and limit')
        _require(_nonnegative(self.fit_limit_mm), 'fit limit')
        _require(self.bay_spec_sha256 is None or _sha256_text(self.bay_spec_sha256), 'bay specification digest')
        _require(self.bay_substitution_sha256 is None or
                 (self.bay_spec_sha256 is not None and _sha256_text(self.bay_substitution_sha256)),
                 'bay substitution digest')
        _require(self.bay_rotation_override_deg is None or
                 (self.bay_spec_sha256 is not None and type(self.bay_rotation_override_deg) is int
                  and self.bay_rotation_override_deg in (0, 90)), 'bay rotation override')
        if self.thermal is not None:
            from .tray_thermal import ThermalCase

            _require(isinstance(self.thermal, ThermalCase), 'thermal case')
            self.thermal.validate(ids, self.tray_occurrence)


@dataclass(frozen=True)
class StudyBinding:
    revision_id: str
    parent_revision_id: str | None
    step_sha256: str
    step_size: int
    case_sha256: str


@dataclass(frozen=True)
class MountOffset:
    mount: Mount
    offset_mm: float | None


@dataclass(frozen=True)
class FitEvidence:
    scope: ClassVar[str] = 'declared_control'
    binding: StudyBinding
    offsets: tuple[MountOffset, ...]
    source_id: str
    failure_reason: str | None = None
    raw_report: bytes | None = None


@dataclass(frozen=True)
class StiffnessEvidence:
    """Signed interval and datum motion in the declared frame and component."""

    scope: ClassVar[str] = 'declared_control'
    binding: StudyBinding
    connector_interval_mm: tuple[float, float]
    chassis_displacement_mm: float
    source_id: str
    raw_report: bytes | None = None


def _evidence_scope(evidence: object) -> str | None:
    """Scope for an exact, module-defined evidence type; caller subclasses get none."""
    from .tray_native import (
        BeamStiffnessEvidence, DeclaredFitReading, DeclaredStiffnessReading, InspectedBayFit,
    )

    return {
        FitEvidence: 'declared_control', DeclaredFitReading: 'declared_reading',
        InspectedBayFit: 'inspected_bay_fit', StiffnessEvidence: 'declared_control',
        DeclaredStiffnessReading: 'declared_reading', BeamStiffnessEvidence: 'beam_idealization',
    }.get(type(evidence))


@dataclass(frozen=True)
class StudyResult:
    """Local diagnostics. Revision and parent IDs identify the caller's declared history."""
    binding: StudyBinding
    fit: Check
    stiffness: Check
    thermal: ThermalResult | None
    fit_evidence: FitEvidence | None
    stiffness_evidence: StiffnessEvidence | None
    thermal_evidence: ThermalEvidence | None
    schema: str = STUDY_SCHEMA


@dataclass(frozen=True)
class TrayStudy:
    case: AssemblyCase
    revision_id: str
    parent_revision_id: str | None
    step: bytes = field(repr=False)
    binding: StudyBinding = field(init=False)

    def __post_init__(self) -> None:
        _require(_named(self.revision_id) and (self.parent_revision_id is None
                 or (_named(self.parent_revision_id) and self.parent_revision_id != self.revision_id)),
                 'revision and expected parent')
        _require(isinstance(self.step, bytes) and bool(self.step), 'immutable STEP bytes')
        _require(isinstance(self.case, AssemblyCase), 'assembly case')
        self.case.validate()
        case_record = asdict(self.case)
        if self.case.thermal is not None and self.case.thermal.exposure.heat_input_window is None:
            # Preserve bindings issued before the optional accounting window was added.
            del case_record['thermal']['exposure']['heat_input_window']
        case_bytes = _canonical_bytes({'schema': STUDY_SCHEMA, 'case': case_record})
        object.__setattr__(self, 'binding', StudyBinding(self.revision_id, self.parent_revision_id,
                                                      sha256(self.step).hexdigest(), len(self.step),
                                                      sha256(case_bytes).hexdigest()))

    def evaluate(self, *, fit: FitEvidence | None = None, stiffness: StiffnessEvidence | None = None,
                 thermal: ThermalEvidence | None = None, design: Design | None = None) -> StudyResult:
        """Report mechanics independently so a failed fit retains both diagnoses.

        An inspected bay fit keeps its scope only after the study STEP is read
        again against the supplied original equipment-bay Design and reproduces
        every evidence field. Scope labels come from exact evidence types only.
        """
        fit_check = self._fit(fit, design)
        fit_scope = _evidence_scope(fit)
        if fit_scope is not None and (fit_scope != 'inspected_bay_fit' or fit_check.status not in (
                'invalid', 'stale', 'blocked')):
            fit_check = replace(fit_check, scope=fit_scope)
        mechanics = self._mechanics(stiffness)
        scope = _evidence_scope(stiffness)
        if scope is not None:
            if scope != 'beam_idealization' or mechanics.status not in ('invalid', 'stale'):
                mechanics = replace(mechanics, scope=scope)
            if mechanics.scope == 'beam_idealization' and mechanics.status == 'pass':
                mechanics = replace(mechanics, status='unsupported', reason='tray_load_path_unverified')
        thermal_result = None
        if self.case.thermal is not None or thermal is not None:
            from .tray_thermal import evaluate_thermal

            thermal_result = evaluate_thermal(self.case.thermal, self.binding, fit_check, thermal)
        return StudyResult(self.binding, fit_check, mechanics, thermal_result,
                           fit, stiffness, thermal)

    def _fit(self, evidence: FitEvidence | None, design: Design | None = None) -> Check:
        if evidence is None:
            return Check('missing', reason='fit_evidence_missing')
        if not isinstance(evidence, FitEvidence) or not _named(evidence.source_id):
            return Check('invalid', reason='invalid_fit_evidence')
        if _evidence_scope(evidence) is None:
            return Check('invalid', reason='unrecognized_fit_evidence_type')
        if evidence.binding != self.binding:
            return Check('stale', reason='fit_binding_mismatch')
        from .tray_native import InspectedBayFit

        if self.case.bay_spec_sha256 is not None and type(evidence) is not InspectedBayFit:
            return Check('blocked', reason='bay_step_inspection_required')
        if type(evidence) is InspectedBayFit:
            # The record is never trusted by type: read the STEP again on the original Design.
            if design is None:
                return Check('blocked', reason='bay_design_required')
            if not evidence.matches_inspection(self, design):
                return Check('invalid', reason='bay_report_mismatch')
        rows = evidence.offsets
        if (not isinstance(rows, tuple) or len(rows) != len(self.case.mounts)
                or any(not isinstance(row, MountOffset) or row.mount not in self.case.mounts for row in rows)
                or len({row.mount for row in rows}) != len(rows)):
            return Check('invalid', reason='mount_coverage_mismatch')
        measured = [row.offset_mm for row in rows if row.offset_mm is not None]
        if not all(map(_nonnegative, measured)):
            return Check('invalid', reason='invalid_mount_offset')
        check = _upper_limit(max(measured), self.case.fit_limit_mm) if measured else Check('missing')
        if evidence.failure_reason is not None or len(measured) != len(rows):
            return Check('fail', check.value, check.margin,
                         reason=evidence.failure_reason or 'mount_unresolved',
                         contact_rule=check.contact_rule)
        if self.case.bay_spec_sha256 is not None:
            # Inspection judges full precision with the kernel's alignment roundoff.
            # The report only retains eight decimal places for the displayed offsets.
            # A pass against a negative displayed margin states that reason.
            if check.margin is not None and check.margin < 0:
                # Half a display unit at eight decimals plus ALIGNMENT_ROUNDOFF_MM.
                if check.margin < -(5e-9 + 1e-9):
                    return replace(check, status='invalid', reason='inspector_disagrees_with_displayed_offsets')
                return replace(check, status='pass', reason='inspector_pass_displayed_margin_rounded')
            return replace(check, status='pass')
        return check

    def _mechanics(self, evidence: StiffnessEvidence | None) -> Check:
        if evidence is None:
            return Check('missing', reason='stiffness_evidence_missing')
        if not isinstance(evidence, StiffnessEvidence) or not _named(evidence.source_id):
            return Check('invalid', reason='invalid_stiffness_evidence')
        if _evidence_scope(evidence) is None:
            return Check('invalid', reason='unrecognized_stiffness_evidence_type')
        if evidence.binding != self.binding:
            return Check('stale', reason='stiffness_binding_mismatch')
        if type(evidence).scope == 'beam_idealization':
            from .tray_native import BeamStiffnessEvidence

            if type(evidence) is not BeamStiffnessEvidence or not evidence.matches_report(self):
                return Check('invalid', reason='beam_report_mismatch')
        interval = evidence.connector_interval_mm
        if not isinstance(interval, tuple) or len(interval) != 2:
            return Check('invalid', reason='invalid_connector_interval')
        check = _stiffness(TrayCase(connector_low_mm=interval[0], connector_high_mm=interval[1],
                                    chassis_displacement_mm=evidence.chassis_displacement_mm,
                                    connector_limit_mm=self.case.connector.limit_mm))
        if check.status == 'fail':
            return replace(check, reason='connector_deflection_exceeds_limit')
        return check
