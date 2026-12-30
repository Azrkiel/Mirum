"""H1: the reviewed wide-beam stiffness capability as a distinct MEL capability (local study, opt-in).

Covers compile (canonical units, fixed review fields, permitted thickness), the opt-in gate, the reviewed
plan with case identities, the versioned registry v0_10, and that historical fixtures and registries are
unchanged. Nothing here builds geometry, probes a kernel or runs a solver: these are record and planning
tests, not numerical evidence.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from engineering.contracts import is_reviewable_field
from engineering.language.diagnostics import ReverieError
from engineering.language.semantic import compile_source
from engineering.program import wide_beam_bridge as wb
from engineering.program.kernel import (
    BuildPlan, OCCT_DECLARATION, ProbeResult, canonical_entries, check_plan, make_description,
)
from engineering.program.planning import PlanRefusal, ProgramPlan, lock_program, plan_program
from engineering.program.registry import (
    NATIVE_BAY_REGISTRY, THERMAL_REGISTRY, OpStream, registry_for_capability,
)

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / 'backend' / 'engineering' / 'fixtures' / 'wide_beam' / 'beam.mir'
M3 = REPO / 'backend' / 'engineering' / 'fixtures' / 'structural' / 'cantilever.mir'
CASE_JSON = REPO / 'backend' / 'cad_evaluations' / 'wide-beam-v1.json'
SCHEMAS = REPO / 'backend' / 'engineering' / 'program' / 'schemas'


@pytest.fixture(autouse=True)
def study(monkeypatch):
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1')


def _source(**fields) -> bytes:
    text = FIXTURE.read_text(encoding='utf-8')
    for name, value in fields.items():
        text, count = re.subn(rf'^(\s*){name} = .*;$', rf'\g<1>{name} = {value};', text, flags=re.M)
        assert count == 1, name
    return text.encode('utf-8')


def _code(source: bytes) -> tuple[str, str | None]:
    with pytest.raises(ReverieError) as info:
        compile_source(source)
    return info.value.diagnostic.code, info.value.diagnostic.field


# ------------------------------------------------------------------ opt-in

def test_wide_beam_is_refused_unless_the_local_study_is_enabled(monkeypatch):
    monkeypatch.delenv('MIRUM_WIDE_BEAM_STUDY')
    assert _code(FIXTURE.read_bytes())[0] == 'MEL-S011'
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', 'true')  # only the exact value 1 opts in
    assert _code(FIXTURE.read_bytes())[0] == 'MEL-S011'


def test_planning_refuses_when_the_study_is_disabled_after_compile(monkeypatch):
    compiled = compile_source(FIXTURE.read_bytes())
    monkeypatch.delenv('MIRUM_WIDE_BEAM_STUDY')
    refusal = plan_program(compiled)
    assert isinstance(refusal, PlanRefusal)
    assert refusal.outcome == 'unsupported' and refusal.reasons == ('capability_not_supported_by_backend',)


# ------------------------------------------------------------------ compile and canonical units

def test_fixture_compiles_to_the_case_in_canonical_units():
    compiled = compile_source(FIXTURE.read_bytes(), source_id='wide_beam/beam.mir')
    ir = compiled.ir
    assert (ir.capability.id, ir.capability.version) == ('wide_beam', '1.0.0')
    assert ir.capability.numerical_policy_version == 'mirum-cad-wide-beam-v1'
    assert ir.execution.backend == 'occt' and ir.execution.exports == ('step',)
    values = {r.id: r.value for r in ir.requirements.requirements}
    assert (values['beam.length'].value, values['beam.length'].unit) == (100.0, 'mm')
    assert (values['beam.width'].value, values['beam.width'].unit) == (20.0, 'mm')
    assert (values['load.tip_force'].value, values['load.tip_force'].unit) == (50.0, 'N')
    assert (values['material.youngs_modulus'].value, values['material.youngs_modulus'].unit) == (70000.0, 'MPa')
    assert (values['material.poisson_ratio'].value, values['material.poisson_ratio'].unit) == (0.3, '1')
    assert values['limit.max_tip_deflection'].value == 0.5
    assert values['support.region'].text == 'clamp' and values['load.region'].text == 'tip'
    assert values['measurement.readout'].text == 'area_weighted_mean_tip_uz'
    assert values['wide_beam.case_id'].text == 'wide-cantilever-50n'
    # The case identity is the grader's own digest rule over the checked-in JSON.
    case = json.loads(CASE_JSON.read_text(encoding='utf-8'))
    expected = hashlib.sha256(json.dumps(case, sort_keys=True, separators=(',', ':'),
                                         allow_nan=False).encode()).hexdigest()
    assert values['wide_beam.case_sha256'].text == expected
    (param,) = ir.candidates.parameters
    assert param.id == 'beam.thickness' and param.values[0].value == 8.0 and param.span is not None
    assert all(r.span is not None for r in ir.requirements.requirements if not r.id.startswith('wide_beam.c'))
    assert compiled.brief_content.specification.thickness_mm == 8.0


def test_equivalent_dimensioned_inputs_lower_to_the_same_canonical_program():
    base = compile_source(_source(thickness='7.25 mm'))
    other = compile_source(_source(thickness='0.725 cm', length='0.1 m', youngs_modulus='70000 MPa',
                                   tip_force='0.05 kN', max_tip_deflection='500 um'))
    assert other.semantic_sha256 == base.semantic_sha256
    assert other.brief_sha256 == base.brief_sha256
    assert other.source_sha256 != base.source_sha256


# ------------------------------------------------------------------ fixed review fields

@pytest.mark.parametrize('field,value,code', [
    ('tip_force', '60 N', 'MEL-S015'),             # unapproved load change
    ('max_tip_deflection', '0.6 mm', 'MEL-S015'),  # acceptance limit cannot be relaxed
    ('youngs_modulus', '69 GPa', 'MEL-S015'),
    ('poisson_ratio', '0.25', 'MEL-S015'),
    ('length', '200 mm', 'MEL-S015'),
    ('width', '100 mm', 'MEL-S015'),               # a rotated / reoriented prism is not this case
    ('case', '"wide-cantilever-60n"', 'MEL-S015'),  # unknown case
    ('readout', '"max_tip_uz"', 'MEL-S015'),
    ('material_model', '"aluminium_6061_t6"', 'MEL-S015'),
    ('numerical_policy', '"mirum-cad-wide-beam-v2"', 'MEL-S015'),
    ('load_region', '"clamp"', 'MEL-S022'),         # swapped boundaries
    ('support_region', '"root"', 'MEL-S023'),
    ('poisson_ratio', '0.3 MPa', 'MEL-S008'),
    ('tip_force', '50 mm', 'MEL-S005'),
    ('backend', '"mirum-native"', 'MEL-S012'),
    ('exports', '["step", "glb"]', 'MEL-S013'),
])
def test_fixed_case_fields_cannot_change(field, value, code):
    got, where = _code(_source(**{field: value}))
    assert got == code
    assert where == field


def test_missing_and_unknown_fields_fail_without_defaults():
    text = FIXTURE.read_text(encoding='utf-8')
    missing = re.sub(r'^\s*tip_force = .*;\n', '', text, flags=re.M).encode()
    assert _code(missing) == ('MEL-S003', 'tip_force')
    missing_region = re.sub(r'^\s*load_region = .*;\n', '', text, flags=re.M).encode()
    assert _code(missing_region)[0] == 'MEL-S023'
    extra = text.replace('  exports', '  bolt_count = 2;\n  exports').encode()
    assert _code(extra)[0] == 'MEL-S002'


def test_review_fields_are_the_fixed_tuple_and_reviewable():
    content = compile_source(FIXTURE.read_bytes()).brief_content
    assert content.review_fields == wb.REVIEW_FIELDS
    assert len(set(content.review_fields)) == len(content.review_fields)
    assert all(is_reviewable_field(name) for name in content.review_fields)
    for name in ('specification.tip_force_n', 'specification.support_region', 'specification.load_region',
                 'specification.readout', 'specification.youngs_modulus_mpa', 'specification.poisson_ratio',
                 'specification.max_tip_deflection_mm', 'specification.thickness_mm',
                 'specification.thickness_min_mm', 'specification.thickness_max_mm'):
        assert name in content.review_fields
    summary = wb.review_summary(content)
    assert summary['load'] == {'region': 'tip', 'resultant_n': [0.0, 0.0, 50.0],
                               'distribution': 'full_face_uniform_traction'}
    assert summary['support']['region'] == 'clamp' and summary['limit_mm'] == 0.5
    assert summary['selected_thickness_mm'] == 8.0
    assert summary['permitted_thickness_mm'] == [6.0, 8.0]
    assert summary['claim'] == 'calculated_deflection_under_registered_case'


# ------------------------------------------------------------------ permitted thickness

@pytest.mark.parametrize('fields', [
    {'thickness': '9 mm'},
    {'thickness': '5.999 mm'},
    {'thickness_max': '9 mm'},
    {'thickness_min': '5 mm'},
    {'thickness_min': '8 mm', 'thickness_max': '7 mm'},
    {'thickness_min': '7.25 mm', 'thickness': '7 mm'},
])
def test_thickness_outside_the_permitted_or_qualified_range_is_refused(fields):
    got, where = _code(_source(**fields))
    assert got == 'MEL-S014'
    assert where in fields


def test_a_permitted_thickness_edit_keeps_the_fixed_requirements_digest():
    a = compile_source(_source(thickness='8 mm')).brief_content
    b = compile_source(_source(thickness='7.25 mm')).brief_content
    narrowed = compile_source(_source(thickness_min='7.25 mm', thickness='7.25 mm')).brief_content
    assert a.fixed_requirements_sha256 == b.fixed_requirements_sha256
    assert a.brief_sha256 != b.brief_sha256
    # The permitted range is reviewed at brief review: changing it is a new fixed requirement.
    assert narrowed.fixed_requirements_sha256 != b.fixed_requirements_sha256


# ------------------------------------------------------------------ plan

@pytest.mark.parametrize('thickness', ['6 mm', '6.56162 mm', '7.25 mm', '8 mm'])
def test_candidates_across_the_range_plan_with_case_identities(thickness):
    compiled = compile_source(_source(thickness=thickness))
    plan = plan_program(compiled)
    assert isinstance(plan, ProgramPlan), plan
    assert plan.backend == 'occt' and plan.mode == 'native'
    (build,) = plan.plans
    assert isinstance(build, BuildPlan)
    assert (build.capability_id, build.capability_version) == ('wide_beam', '1.0.0')
    assert [(e.operation, e.operation_version) for e in build.op_stream.entries] == [
        ('capability.build', '0.8.0'), ('capability.inspect', '0.8.0'), ('capability.export', '0.8.0')]
    candidate = build.candidate
    assert isinstance(candidate, wb.WideBeamCandidate)
    assert candidate.thickness_mm == float(thickness.split()[0])
    assert candidate.brief_sha256 == compiled.brief_sha256
    case = plan.case
    assert case is not None
    assert case.contract == 'mirum-cad-wide-beam-v1' and case.case_id == 'wide-cantilever-50n'
    assert case.receipt_schema == 'mirum-cad-wide-beam-score/2'
    assert case.protocol == 'docs/cad-evaluations/wide-beam-cli-protocol.md'
    protocol = REPO / case.protocol
    assert case.protocol_sha256 == hashlib.sha256(protocol.read_bytes()).hexdigest()
    assert case.case_sha256 == compiled.brief_content.specification.case_sha256


def test_wide_beam_plans_are_refused_by_the_cantilever_occt_declaration():
    plan = plan_program(compile_source(FIXTURE.read_bytes())).plans[0]
    occt = make_description('occt', mode='native', adapter_version='test')
    decision = check_plan(occt, plan)
    assert not decision.supported and decision.reasons == ('capability_not_supported_by_backend',)
    assert 'wide_beam@1.0.0' not in OCCT_DECLARATION['capabilities']
    assert check_plan(wb.wide_beam_description('native'), plan).supported


def test_candidate_must_match_its_reviewed_content():
    content = compile_source(FIXTURE.read_bytes()).brief_content
    (good,) = wb.candidates(content)
    with pytest.raises(ValidationError):
        wb.WideBeamCandidate(content=content, brief_sha256=good.brief_sha256,
                             fixed_requirements_sha256=good.fixed_requirements_sha256,
                             candidate_sha256='0' * 64, thickness_mm=8.0)
    with pytest.raises(ValidationError):
        wb.WideBeamCandidate(content=content, brief_sha256=good.brief_sha256,
                             fixed_requirements_sha256=good.fixed_requirements_sha256,
                             candidate_sha256=good.candidate_sha256, thickness_mm=7.25)


def test_lock_is_refused_before_any_probe_when_no_adapter_declares_the_worker():
    plan = plan_program(compile_source(FIXTURE.read_bytes()))

    class CantileverOnly:
        backend, mode = 'occt', 'native'

        def describe(self):
            return make_description('occt', mode='native', adapter_version='test')

        async def probe(self):  # pragma: no cover - must not be reached
            raise AssertionError('probed a backend that does not declare wide_beam')

    refusal = asyncio.run(lock_program(plan, adapter=CantileverOnly()))
    assert isinstance(refusal, PlanRefusal)
    assert refusal.outcome == 'unavailable' and refusal.reasons == ('runtime_missing',)

    class Declared(CantileverOnly):
        def describe(self):
            return wb.wide_beam_description('native')

        async def probe(self):
            return ProbeResult(backend='occt', mode='native', available=False, reasons=('runtime_missing',))

    refusal = asyncio.run(lock_program(plan, adapter=Declared()))
    assert isinstance(refusal, PlanRefusal) and refusal.reasons == ('runtime_missing',)


# ------------------------------------------------------------------ registry v0_10

def test_registry_v0_10_is_v0_7_plus_three_wide_beam_operations():
    registry = registry_for_capability('wide_beam')
    assert registry.version == 'mirum_operation_registry_v0_10'
    for d in NATIVE_BAY_REGISTRY.descriptors():
        assert registry.get(d.id, d.version) == d
    new = [d for d in registry.descriptors() if d.version == '0.8.0']
    assert sorted(d.id for d in new) == ['capability.build', 'capability.export', 'capability.inspect']
    assert len(registry.descriptors()) == len(NATIVE_BAY_REGISTRY.descriptors()) + 3
    for d in new:
        assert d.executable and d.capability_versions == ('wide_beam@1.0.0',)
        assert d.backend_requirements == ('occt',)
    assert [(a.name, a.allowed) for a in registry.get('capability.export', '0.8.0').args] == [('format', ('step',))]
    assert canonical_entries('wide_beam', ('step',))[0] == ('capability.build', '0.8.0')


def test_registry_v0_10_file_is_the_generated_export():
    registry = registry_for_capability('wide_beam')
    expected = json.dumps({'registry_version': registry.version,
                           'operations': [d.model_dump(mode='json') for d in registry.descriptors()]},
                          indent=2, sort_keys=True, ensure_ascii=True) + '\n'
    raw = (SCHEMAS / 'mirum_operation_registry_v0_10.json').read_bytes()
    assert b'\r' not in raw
    assert raw == expected.encode('utf-8')


def test_wide_beam_op_stream_records_load_and_other_capabilities_keep_their_registry():
    plan = plan_program(compile_source(FIXTURE.read_bytes())).plans[0]
    text = json.dumps(plan.op_stream.model_dump(mode='json'))
    assert OpStream.model_validate_json(text) == plan.op_stream
    for capability, version in (('rectangular_cantilever', 'mirum_operation_registry_v0_2'),
                                ('equipment_bay', 'mirum_operation_registry_v0_3'),
                                ('editable_plate', 'mirum_operation_registry_v0_4'),
                                ('thermal_bar', 'mirum_operation_registry_v0_5')):
        assert registry_for_capability(capability).version == version
    assert registry_for_capability('equipment_bay', 'mirum-native').version == 'mirum_operation_registry_v0_7'
    with pytest.raises(Exception):
        THERMAL_REGISTRY.get('capability.build', '0.8.0')


# ------------------------------------------------------------------ historical behaviour

def test_historical_m3_fixture_is_unchanged_by_the_study_flag(monkeypatch):
    on = compile_source(M3.read_bytes())
    monkeypatch.delenv('MIRUM_WIDE_BEAM_STUDY')
    off = compile_source(M3.read_bytes())
    assert on.semantic_sha256 == off.semantic_sha256 and on.brief_sha256 == off.brief_sha256
    plan = plan_program(off)
    assert isinstance(plan, ProgramPlan) and plan.case is None
    assert [e.operation_version for e in plan.plans[0].op_stream.entries] == ['0.1.0'] * 4
