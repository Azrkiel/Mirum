"""Reviewed wide-beam stiffness capability (H1, local study): fixed case, permitted thickness, review
fields, candidate records and the ProgramIR round trip.

The operating case is the checked-in grader contract ``backend/cad_evaluations/wide-beam-v1.json`` and
stays authoritative for its own fields. This module reads that JSON directly (never the grader module,
which needs the native FEA environment), and refuses every authored value that differs from it: the load,
clamp, frame, readout, synthetic material and limit are fixed review fields. Only the selected thickness
may change, inside a reviewed permitted range that lies inside the qualified depth range of the case.

Opt-in: the capability compiles, plans and locks only while ``MIRUM_WIDE_BEAM_STUDY=1``.

Nothing here builds geometry, probes a kernel or runs a solver. A plan records which case and protocol a
later grade must use; it is not numerical evidence.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from .errors import IRModel, ProgramError, Str240
from .hashing import canonical_json, semantic_sha256
from .ir import (
    AnalysisPlanRef, CandidateParameter, CandidateSpace, CapabilityRef, ConstructionGraph,
    EvidenceExpectation, ExecutionSelection, ProgramIR, QuantityValue, Requirement, RequirementPlan,
    TextValue,
)
from .units import CANONICAL_UNIT, normalize
from .versions import CONSTRUCTION_GRAPH_VERSION, PROGRAM_IR_VERSION

__all__ = [
    'STUDY_ENV', 'CAPABILITY_ID', 'CAPABILITY_VERSION', 'CAPABILITY_KEY', 'RESOURCE_POLICY', 'BACKEND',
    'EXPORTS', 'CHECK', 'CLAIM', 'THICKNESS_ID', 'CANDIDATE_MODE', 'MEL_FIELDS', 'REVIEW_FIELDS',
    'PLAN_ADAPTER_VERSION', 'CaseIdentity', 'WideBeamRefusal', 'WideBeamSpecification',
    'WideBeamBriefContent', 'WideBeamCandidate', 'study_enabled', 'case_identity', 'capability_reference',
    'content_for', 'candidates', 'candidate_sha256', 'review_summary', 'program_for', 'content_from_program',
    'wide_beam_description',
]

STUDY_ENV = 'MIRUM_WIDE_BEAM_STUDY'
CAPABILITY_ID = 'wide_beam'
CAPABILITY_VERSION = '1.0.0'
CAPABILITY_KEY = f'{CAPABILITY_ID}@{CAPABILITY_VERSION}'
RESOURCE_POLICY = 'wide_beam_study_resources_v1'
BACKEND = 'occt'
EXPORTS = ('step',)
BRIEF_VERSION = 'mirum_wide_beam_brief_v1'
CANDIDATE_VERSION = 'mirum_wide_beam_candidate_v1'
CHECK = 'wide_beam_tip_deflection'
CLAIM = 'calculated_deflection_under_registered_case'
THICKNESS_ID = 'beam.thickness'
CANDIDATE_MODE = 'reviewed_thickness'
# Label of the pure plan-time declaration below; a lock always comes from a real adapter probe.
PLAN_ADAPTER_VERSION = 'wide-beam-plan-0.1.0'

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
CASE_PATH = _BACKEND_ROOT / 'cad_evaluations' / 'wide-beam-v1.json'
PROTOCOL = 'docs/cad-evaluations/wide-beam-cli-protocol.md'
_PROTOCOL_PATH = _BACKEND_ROOT.parent / PROTOCOL

Sha256 = Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]

# MEL field -> (kind, specification key, dimension). Order = review and diagnostic order. The capability,
# policy, backend and export fields are shared with every MEL capability and live in the compiler.
MEL_FIELDS: dict[str, tuple[str, str, str | None]] = {
    'case': ('string', 'case_id', None),
    'length': ('quantity', 'length_mm', 'length'),
    'width': ('quantity', 'width_mm', 'length'),
    'material_model': ('string', 'material_model', None),
    'youngs_modulus': ('quantity', 'youngs_modulus_mpa', 'pressure'),
    'poisson_ratio': ('ratio', 'poisson_ratio', 'dimensionless'),
    'support_region': ('string', 'support_region', None),
    'load_region': ('string', 'load_region', None),
    'tip_force': ('quantity', 'tip_force_n', 'force'),
    'readout': ('string', 'readout', None),
    'max_tip_deflection': ('quantity', 'max_tip_deflection_mm', 'length'),
    'thickness_min': ('quantity', 'thickness_min_mm', 'length'),
    'thickness_max': ('quantity', 'thickness_max_mm', 'length'),
    'thickness': ('quantity', 'thickness_mm', 'length'),
}

# Every field the reviewer acknowledges, in a fixed order (the generator-brief path prefix).
REVIEW_FIELDS: tuple[str, ...] = tuple('specification.' + key for key in (
    'contract', 'case_id', 'case_sha256', 'length_mm', 'width_mm', 'material_model', 'youngs_modulus_mpa',
    'poisson_ratio', 'support_region', 'load_region', 'tip_force_n', 'readout', 'max_tip_deflection_mm',
    'thickness_min_mm', 'thickness_max_mm', 'thickness_mm'))

# (requirement id, specification key, dimension or None for text). The selected thickness is the one
# candidate parameter; everything here is fixed for the reviewed brief.
_REQUIREMENTS: tuple[tuple[str, str, str | None], ...] = (
    ('wide_beam.contract', 'contract', None),
    ('wide_beam.case_id', 'case_id', None),
    ('wide_beam.case_sha256', 'case_sha256', None),
    ('beam.length', 'length_mm', 'length'),
    ('beam.width', 'width_mm', 'length'),
    ('material.model', 'material_model', None),
    ('material.youngs_modulus', 'youngs_modulus_mpa', 'pressure'),
    ('material.poisson_ratio', 'poisson_ratio', 'dimensionless'),
    ('support.region', 'support_region', None),
    ('load.region', 'load_region', None),
    ('load.tip_force', 'tip_force_n', 'force'),
    ('measurement.readout', 'readout', None),
    ('limit.max_tip_deflection', 'max_tip_deflection_mm', 'length'),
    ('permission.thickness_min', 'thickness_min_mm', 'length'),
    ('permission.thickness_max', 'thickness_max_mm', 'length'),
)
_FIXED_KEYS = ('case_id', 'length_mm', 'width_mm', 'material_model', 'youngs_modulus_mpa', 'poisson_ratio',
               'tip_force_n', 'readout', 'max_tip_deflection_mm')


def study_enabled(environ=None) -> bool:
    """True only for the exact opt-in value ``MIRUM_WIDE_BEAM_STUDY=1``."""
    env = os.environ if environ is None else environ
    return env.get(STUDY_ENV) == '1'


# ------------------------------------------------------------------ the registered case

class WideBeamRefusal(ValueError):
    """An authored value the registered case does not admit. ``key`` is the specification key and
    ``code`` one of fixed_value, boundary_missing, boundary_ambiguous, thickness_range."""

    def __init__(self, key: str, code: str, message: str):
        super().__init__(message)
        self.key, self.code, self.message = key, code, message


@dataclass(frozen=True)
class CaseIdentity:
    """Identities a grade of this plan must reproduce (grader contract, case digest, protocol)."""
    contract: str
    case_id: str
    receipt_schema: str
    case_sha256: str
    protocol: str
    protocol_sha256: str


def _document():
    """(case, case_sha256). Read fresh on every call so an edited case is never served from memory. The
    digest is the grader's rule: SHA-256 of the sorted, compact JSON of the parsed document."""
    case = json.loads(CASE_PATH.read_text(encoding='utf-8'))
    text = json.dumps(case, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return case, hashlib.sha256(text.encode()).hexdigest()


def stored_case_matches(digest, context) -> bool:
    """Read-only /1 compatibility: reconstruct the exact prior document, not a relaxed case."""
    if (not isinstance(context, dict) or context.get('stored_job') is not True
            or digest != '8f18af1208e73733b9c3aaf07d4b3ed83d9c959f47e368f32d935b13684e0820'):
        return False
    case, current = _document()
    if current != 'cf3a0dcf5f15e32f9b1e155c68ba41f8e1f76b2f8680e90582e7b1e399ea1806':
        return False
    old = dict(case, receipt_schema='mirum-cad-wide-beam-score/1')
    text = json.dumps(old, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(text.encode()).hexdigest() == digest


def _fixed(case) -> tuple[dict, tuple[float, float]]:
    geometry, material, load = case['geometry'], case['material'], case['load']
    fx, fy, fz = load['resultant_n']
    if fx != 0 or fy != 0 or any(load['tip_centroid_couple_n_mm']) or fz <= 0:
        raise ProgramError('IR010', 'the registered case is not a pure +Z tip resultant', 'case')
    lo, hi = (float(v) for v in geometry['depth_range_mm'])
    fixed = {
        'contract': case['contract'], 'case_id': case['case_id'],
        'length_mm': float(geometry['length_mm']), 'width_mm': float(geometry['width_mm']),
        'material_model': material['model'], 'youngs_modulus_mpa': float(material['youngs_modulus_mpa']),
        'poisson_ratio': float(material['poisson_ratio']),
        'support_region': case['support']['region'], 'load_region': load['region'],
        'tip_force_n': float(fz), 'readout': case['measurement']['quantity'],
        'max_tip_deflection_mm': float(case['measurement']['limit_mm']),
    }
    return fixed, (lo, hi)


def case_identity() -> CaseIdentity:
    case, digest = _document()
    return CaseIdentity(contract=case['contract'], case_id=case['case_id'],
                        receipt_schema=case['receipt_schema'], case_sha256=digest, protocol=PROTOCOL,
                        protocol_sha256=hashlib.sha256(_PROTOCOL_PATH.read_bytes()).hexdigest())


def capability_reference() -> CapabilityRef:
    case, _ = _document()
    return CapabilityRef(id=CAPABILITY_ID, version=CAPABILITY_VERSION,
                         numerical_policy_version=case['contract'], resource_policy_version=RESOURCE_POLICY)


def _check(spec: dict) -> WideBeamRefusal | None:
    """First refusal for a canonical specification dict, or None. Comparisons are exact on the canonical
    (mm, N, MPa) values: a fixed field is the case value or it is a different case."""
    case, digest = _document()
    fixed, (lo, hi) = _fixed(case)
    if spec['case_id'] != fixed['case_id']:
        return WideBeamRefusal('case_id', 'fixed_value', f'unknown case {spec["case_id"]!r}; the registered '
                               f'case is {fixed["case_id"]!r}')
    for key in ('contract', 'case_sha256'):
        expected = fixed['contract'] if key == 'contract' else digest
        if key in spec and spec[key] != expected:
            return WideBeamRefusal(key, 'fixed_value', f'{key} does not match the registered case')
    for key in _FIXED_KEYS[1:]:
        if spec[key] != fixed[key]:
            return WideBeamRefusal(key, 'fixed_value', f'{key} must equal the registered case value '
                                   f'{fixed[key]!r}; a different value needs its own reviewed case')
    for key, role, other, other_role in (('support_region', 'support', 'load_region', 'load'),
                                         ('load_region', 'load', 'support_region', 'support')):
        value = spec[key]
        if value == fixed[key]:
            continue
        if value == fixed[other]:
            return WideBeamRefusal(key, 'boundary_ambiguous', f'{value!r} is the registered {other_role} '
                                   f'boundary, not the {role} boundary')
        return WideBeamRefusal(key, 'boundary_missing', f'unknown {role} boundary {value!r}; the case '
                               f'defines {fixed[key]!r}')
    tmin, tmax, t = spec['thickness_min_mm'], spec['thickness_max_mm'], spec['thickness_mm']
    for key, value in (('thickness_min_mm', tmin), ('thickness_max_mm', tmax)):
        if not lo <= value <= hi:
            return WideBeamRefusal(key, 'thickness_range', f'{key} {value!r} mm is outside the qualified '
                                   f'range [{lo!r}, {hi!r}] mm')
    if tmin > tmax:
        return WideBeamRefusal('thickness_max_mm', 'thickness_range',
                               'thickness_max must not be below thickness_min')
    if not tmin <= t <= tmax:
        return WideBeamRefusal('thickness_mm', 'thickness_range', f'selected thickness {t!r} mm is outside '
                               f'the permitted range [{tmin!r}, {tmax!r}] mm')
    return None


# ------------------------------------------------------------------ records

class WideBeamSpecification(IRModel):
    """Canonical units: mm, N, MPa; poisson_ratio is dimensionless."""
    contract: Str240
    case_id: Str240
    case_sha256: Sha256
    length_mm: float
    width_mm: float
    material_model: Str240
    youngs_modulus_mpa: float
    poisson_ratio: float
    support_region: Str240
    load_region: Str240
    tip_force_n: float
    readout: Str240
    max_tip_deflection_mm: float
    thickness_min_mm: float
    thickness_max_mm: float
    thickness_mm: float


STOCK_KEYS = ('stock_mm', 'objective')
OBJECTIVE = 'minimum_nominal_volume_among_audited_passes'


class StockSpecification(WideBeamSpecification):
    # Canonical positive decimal strings avoid accepting a rounded out-of-range value.
    stock_mm: Str240
    objective: Literal['minimum_nominal_volume_among_audited_passes']

    @property
    def values_mm(self):
        return [float(x) for x in self.stock_mm.split(',')]

    @model_validator(mode='after')
    def _stock(self):
        import re
        from decimal import Decimal
        parts = self.stock_mm.split(',')
        if len(parts) > 16 or any(not re.fullmatch(r'[6-8](?:[.][0-9]{1,6})?', x) for x in parts):
            raise ValueError('expected 1–16 decimal thicknesses in mm, up to six decimals')
        values = [Decimal(x) for x in parts]
        if (values != sorted(set(values)) or Decimal(str(self.thickness_mm)) not in values
                or not Decimal(str(self.thickness_min_mm)) <= values[0] <= values[-1] <= Decimal(str(self.thickness_max_mm))):
            raise ValueError('stock must be sorted, unique, in range and include the selected thickness')
        return self


class WideBeamBriefContent(IRModel):
    """The reviewed wide-beam brief. Constructing one re-checks it against the current case file."""
    schema_version: Literal['mirum_wide_beam_brief_v1']
    capability: CapabilityRef
    specification: StockSpecification | WideBeamSpecification
    required_checks: Annotated[tuple[Literal['wide_beam_tip_deflection'], ...], Field(min_length=1, max_length=1)]

    @model_validator(mode='after')
    def _registered_case(self, info):
        if self.capability != capability_reference():
            raise ValueError('capability or policy version differs from the registered wide-beam case')
        spec = self.specification.model_dump()
        if stored_case_matches(spec['case_sha256'], info.context):
            spec['case_sha256'] = _document()[1]
        refusal = _check(spec)
        if refusal is not None:
            raise ValueError(refusal.message)
        return self

    @property
    def review_fields(self) -> tuple[str, ...]:
        if isinstance(self.specification, StockSpecification):
            return REVIEW_FIELDS + tuple('specification.' + key for key in STOCK_KEYS)
        return REVIEW_FIELDS

    def fixed_meaning(self) -> dict:
        """Everything but the selected thickness: the reviewed case and the permitted range."""
        spec = self.specification.model_dump(mode='json')
        del spec['thickness_mm']
        for key in STOCK_KEYS:
            spec.pop(key, None)
        return dict(schema_version=self.schema_version, capability=self.capability.model_dump(mode='json'),
                    specification=spec, required_checks=list(self.required_checks))

    @property
    def brief_sha256(self) -> str:
        return hashlib.sha256(canonical_json(self).encode()).hexdigest()

    @property
    def fixed_requirements_sha256(self) -> str:
        return hashlib.sha256(canonical_json(self.fixed_meaning()).encode()).hexdigest()


def candidate_sha256(content: WideBeamBriefContent) -> str:
    return hashlib.sha256(canonical_json(content.specification).encode()).hexdigest()


class WideBeamCandidate(IRModel):
    """The one selected thickness of a reviewed wide-beam brief."""
    schema_version: Literal['mirum_wide_beam_candidate_v1'] = CANDIDATE_VERSION
    content: WideBeamBriefContent
    brief_sha256: Sha256
    fixed_requirements_sha256: Sha256
    candidate_sha256: Sha256
    thickness_mm: float

    @model_validator(mode='after')
    def _bound(self):
        c = self.content
        if (self.brief_sha256 != c.brief_sha256 or self.fixed_requirements_sha256 != c.fixed_requirements_sha256
                or self.candidate_sha256 != candidate_sha256(c)
                or self.thickness_mm != c.specification.thickness_mm):
            raise ValueError('candidate does not match the complete reviewed wide-beam brief')
        return self


def content_for(authored: dict) -> WideBeamBriefContent:
    """Reviewed content from canonical authored values keyed by specification key. ``contract`` and
    ``case_sha256`` are derived from the case file (and, when present, must equal it). Raises
    WideBeamRefusal for anything the registered case does not admit."""
    case, digest = _document()
    spec = {key: authored[key] for _, (_, key, _) in MEL_FIELDS.items()}
    spec['contract'] = authored.get('contract', case['contract'])
    spec['case_sha256'] = authored.get('case_sha256', digest)
    refusal = _check(spec)
    if refusal is not None:
        raise refusal
    for key, value in spec.items():
        if isinstance(value, int) and not isinstance(value, bool):
            spec[key] = float(value)
    if any(k in authored for k in STOCK_KEYS):
        if authored.get('objective') != OBJECTIVE:
            raise WideBeamRefusal('objective', 'fixed_value', 'stock requires minimum nominal volume among audited passes')
        try:
            specification = StockSpecification(**spec, stock_mm=authored.get('stock_mm'), objective=OBJECTIVE)
        except ValueError:
            raise WideBeamRefusal('stock_mm', 'thickness_range', 'expected sorted, unique stock in range including selection') from None
    else:
        specification = WideBeamSpecification(**spec)
    return WideBeamBriefContent(schema_version=BRIEF_VERSION, capability=capability_reference(),
                                specification=specification, required_checks=(CHECK,))


def candidates(content: WideBeamBriefContent) -> tuple[WideBeamCandidate, ...]:
    return (WideBeamCandidate(content=content, brief_sha256=content.brief_sha256,
                              fixed_requirements_sha256=content.fixed_requirements_sha256,
                              candidate_sha256=candidate_sha256(content),
                              thickness_mm=content.specification.thickness_mm),)


def review_summary(content: WideBeamBriefContent) -> dict:
    """The fixed operating case shown at review, in canonical units (read model for the workspace)."""
    s = content.specification
    case, _ = _document()
    return {
        'capability': CAPABILITY_KEY, 'contract': s.contract, 'case_id': s.case_id, 'case_sha256': s.case_sha256,
        'frame': case['geometry']['frame'],
        'geometry': {'length_mm': s.length_mm, 'width_mm': s.width_mm},
        'material': {'model': s.material_model, 'youngs_modulus_mpa': s.youngs_modulus_mpa,
                     'poisson_ratio': s.poisson_ratio},
        'support': {'region': s.support_region, 'constraints': list(case['support']['constraints']),
                    'coverage': case['support']['coverage']},
        'load': {'region': s.load_region, 'resultant_n': [0.0, 0.0, s.tip_force_n],
                 'distribution': case['load']['distribution']},
        'readout': s.readout, 'limit_mm': s.max_tip_deflection_mm,
        'contact_rule': case['measurement']['contact'],
        'selected_thickness_mm': s.thickness_mm,
        'permitted_thickness_mm': [s.thickness_min_mm, s.thickness_max_mm],
        **({'stock_mm': s.values_mm, 'objective': s.objective} if isinstance(s, StockSpecification) else {}),
        'claim': CLAIM,
    }


# ------------------------------------------------------------------ ProgramIR

def program_for(content: WideBeamBriefContent, design, provenance, spans=None, source_span=None) -> ProgramIR:
    """``spans`` maps a specification key to its SourceSpan."""
    spans = spans or {}
    s = content.specification
    requirements = []
    for rid, key, dimension in _REQUIREMENTS:
        value = getattr(s, key)
        typed = (normalize(value, CANONICAL_UNIT[dimension], dimension, field=rid)
                 if dimension else TextValue(kind='text', text=value))
        requirements.append(Requirement(id=rid, value=typed, span=spans.get(key)))
    if isinstance(s, StockSpecification):
        for key in STOCK_KEYS:
            requirements.append(Requirement(id='permission.' + key, value=TextValue(kind='text', text=getattr(s, key)), span=spans.get(key)))
    refs = (*(rid for rid, _, _ in _REQUIREMENTS), THICKNESS_ID)
    thickness = normalize(s.thickness_mm, 'mm', 'length', field=THICKNESS_ID)
    return ProgramIR(
        schema_version=PROGRAM_IR_VERSION, design=design, capability=content.capability,
        requirements=RequirementPlan(requirements=tuple(requirements)),
        candidates=CandidateSpace(mode=CANDIDATE_MODE, parameters=(
            CandidateParameter(id=THICKNESS_ID, values=(thickness,), span=spans.get('thickness_mm')),)),
        analysis=(AnalysisPlanRef(id=f'check.{CHECK}', check=CHECK, requirement_refs=refs),),
        construction=ConstructionGraph(schema_version=CONSTRUCTION_GRAPH_VERSION),
        evidence=(EvidenceExpectation(id=f'evidence.{CHECK}', analysis_ref=f'check.{CHECK}', required=True),),
        execution=ExecutionSelection(backend=BACKEND, exports=EXPORTS), provenance=provenance,
        span=source_span)


def content_from_program(ir: ProgramIR) -> WideBeamBriefContent:
    """Rebuild the reviewed content; anything the canonical mapping cannot reproduce is refused."""
    try:
        values = {r.id: r.value for r in ir.requirements.requirements}
        spec = {}
        for rid, key, dimension in _REQUIREMENTS:
            value = values[rid]
            if dimension is None:
                if not isinstance(value, TextValue):
                    raise ValueError(rid)
                spec[key] = value.text
            else:
                if not isinstance(value, QuantityValue) or value.dimension != dimension:
                    raise ValueError(rid)
                spec[key] = value.value
        for key in STOCK_KEYS:
            if 'permission.' + key in values:
                spec[key] = values['permission.' + key].text
        (param,) = ir.candidates.parameters
        (thickness,) = param.values
        if param.id != THICKNESS_ID or not isinstance(thickness, QuantityValue) or thickness.dimension != 'length':
            raise ValueError(THICKNESS_ID)
        spec['thickness_mm'] = thickness.value
        content = content_for(spec)
        if ir.capability != content.capability or ir.execution != ExecutionSelection(backend=BACKEND, exports=EXPORTS):
            raise ValueError('capability or execution')
        if semantic_sha256(program_for(content, ir.design, ir.provenance)) != semantic_sha256(ir):
            raise ValueError('meaning differs')
    except (KeyError, AttributeError, TypeError, ValueError):
        raise ProgramError('IR010', 'wide-beam IR differs from its registered case', 'program') from None
    return content


# ------------------------------------------------------------------ plan-time declaration

def wide_beam_description(mode: str = 'native'):
    """The pure declaration a wide-beam BuildPlan is checked against at plan time. It is never locked:
    a lock needs a real adapter that declares ``wide_beam@1.0.0`` and passes its own probe."""
    from .kernel import WIDE_BEAM_DECLARATION, BackendDescription
    decl = WIDE_BEAM_DECLARATION
    return BackendDescription(backend=BACKEND, adapter_version=PLAN_ADAPTER_VERSION, mode=mode,
                              representations=decl['representations'], export_formats=decl['export_formats'],
                              tolerances=(), capabilities=decl['capabilities'], operations=decl['operations'])
