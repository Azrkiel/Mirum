"""N2e-1: records for the native equipment bay (registry v0_7, lock, declaration, claims, Reverie, bridge).

No adapter and no routing here: nothing builds geometry (that is N2e-2). The frozen counterparts are in
test_program_n2_frozen.py.
"""
from __future__ import annotations

import json

import pytest

from engineering.program.errors import ProgramError
from engineering.program import schema_export as se
from engineering.program.hashing import canonical_json
from engineering.program.kernel import canonical_entries, check_plan, make_description, plan_for
from engineering.program.planning import generator_candidates
from engineering.program.registry import (
    BAY_REGISTRY, NATIVE_REGISTRY, THERMAL_REGISTRY, OpStream, load_artifact_graph_json, registry_for_capability,
)
from engineering.language.semantic import compile_source
from pathlib import Path

NATIVE = 'mirum-native'
REPO = Path(__file__).resolve().parents[2]
BAY = REPO / 'backend' / 'engineering' / 'fixtures' / 'equipment_bay' / 'nominal.mir'


def _native_bay_registry():
    from engineering.program.registry import NATIVE_BAY_REGISTRY
    return NATIVE_BAY_REGISTRY


@pytest.fixture(scope='module')
def bay_candidate():
    return generator_candidates(compile_source(BAY.read_bytes()).brief_content)[0]


# ------------------------------------------------------------------ step 2: registry v0_7

def test_registry_v0_7_is_a_strict_superset_of_v0_6_plus_three_bay_operations():
    registry = _native_bay_registry()
    assert registry.version == 'mirum_operation_registry_v0_7'
    for d in NATIVE_REGISTRY.descriptors():
        assert registry.get(d.id, d.version) == d
    new = [d for d in registry.descriptors() if d.version == '0.7.0']
    assert sorted(d.id for d in new) == ['capability.build', 'capability.export', 'capability.inspect']
    assert len(registry.descriptors()) == len(NATIVE_REGISTRY.descriptors()) + 3
    for d in new:
        assert d.executable and d.backend_requirements == (NATIVE,)
        assert d.capability_versions == ('equipment_bay@1.0.0',)
    export = registry.get('capability.export', '0.7.0')
    assert [(a.name, a.allowed) for a in export.args] == [('format', ('step',))]
    for d in NATIVE_REGISTRY.descriptors():
        assert NATIVE in d.backend_requirements or d.version != '0.7.0'


def test_registry_selection_for_the_native_bay_only():
    assert registry_for_capability('equipment_bay', NATIVE) is _native_bay_registry()
    assert registry_for_capability('editable_plate', NATIVE) is NATIVE_REGISTRY
    assert registry_for_capability('equipment_bay') is BAY_REGISTRY
    assert registry_for_capability('equipment_bay', 'occt') is BAY_REGISTRY
    assert registry_for_capability('thermal_bar', NATIVE) is THERMAL_REGISTRY


def test_registry_v0_7_schema_file_exists_and_matches_generated():
    name = 'mirum_operation_registry_v0_7.json'
    assert name in se.generated()
    assert se.check() == []
    data = json.loads((se.SCHEMA_DIR / name).read_text(encoding='utf-8'))
    assert data['registry_version'] == 'mirum_operation_registry_v0_7'
    assert len(data['operations']) == len(NATIVE_REGISTRY.descriptors()) + 3
    raw = (se.SCHEMA_DIR / name).read_bytes()
    assert b'\r' not in raw and raw.endswith(b'}\n')


def test_canonical_entries_use_0_7_0_only_for_the_native_bay():
    assert canonical_entries('equipment_bay', ('step',), NATIVE) == (
        ('capability.build', '0.7.0'), ('capability.inspect', '0.7.0'), ('capability.export', '0.7.0'))
    assert canonical_entries('equipment_bay', ('step',)) == (
        ('capability.build', '0.3.0'), ('capability.inspect', '0.3.0'), ('capability.export', '0.3.0'))
    assert canonical_entries('equipment_bay', ('step',), 'occt')[0] == ('capability.build', '0.3.0')
    assert canonical_entries('editable_plate', ('step',), NATIVE)[0] == ('capability.build', '0.6.0')


def test_op_stream_and_artifact_graph_load_0_7_0_only_for_native(bay_candidate):
    plan = plan_for('equipment_bay', '1.0.0', NATIVE, bay_candidate, ('step',))
    assert [e.operation_version for e in plan.op_stream.entries] == ['0.7.0'] * 3
    text = canonical_json(plan.op_stream)
    assert OpStream.model_validate_json(text, native=True) == plan.op_stream
    graph = json.dumps({'schema_version': 'mirum_artifact_graph_v0_1', 'op_stream': json.loads(text), 'nodes': []})
    assert load_artifact_graph_json(graph, native=True).op_stream == plan.op_stream
    with pytest.raises(ProgramError) as exc:
        OpStream.model_validate_json(text)
    assert exc.value.code == 'IR001'
    with pytest.raises(ProgramError) as exc:
        load_artifact_graph_json(graph)
    assert exc.value.code == 'IR001'


def test_an_occt_program_naming_0_7_0_is_refused(bay_candidate):
    plan = plan_for('equipment_bay', '1.0.0', NATIVE, bay_candidate, ('step',))
    occt_plan = plan.model_copy(update={'backend': 'occt'})
    decision = check_plan(make_description('occt', mode='native', adapter_version='a'), occt_plan)
    assert not decision.supported
    assert decision.reasons == ('operation_not_supported',)


# ------------------------------------------------------------------ step 3: execution lock v0_3

def _native_bay_ir():
    from engineering.program.ir import program_from_dict
    ir = compile_source(BAY.read_bytes()).ir
    raw = json.loads(canonical_json(ir))
    raw['execution']['backend'] = NATIVE
    return program_from_dict(raw)


def _native_backend_lock():
    from engineering.program.kernel import NativeVersion, ProbeResult, ToleranceConvention, backend_lock
    tol = (ToleranceConvention(name='length', value=1e-6, unit='mm', source='n2e1-test'),)
    description = make_description(NATIVE, mode='native', adapter_version='native_1', tolerances=tol)
    probe = ProbeResult(backend=NATIVE, mode='native', available=True,
                        native_versions=(NativeVersion(name='mirum-native', version='0.1.0'),))
    return backend_lock(description, probe)


def test_native_bay_lock_builds_hashes_deterministically_and_validates():
    import hashlib
    from engineering.program.hashing import execution_lock_v0_3_sha256
    from engineering.program.ir import execution_lock_v0_3, load_execution_lock_json
    from engineering.program.kernel import ExecutionLockV0_3
    lock = execution_lock_v0_3(_native_bay_ir(), _native_backend_lock())
    again = execution_lock_v0_3(_native_bay_ir(), _native_backend_lock())
    assert lock == again
    assert lock.capability_id == 'equipment_bay' and lock.backend == NATIVE
    assert lock.registry_version == 'mirum_operation_registry_v0_7'
    text = json.dumps(lock.model_dump(mode='json'), sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    assert execution_lock_v0_3_sha256(lock) == hashlib.sha256(text.encode()).hexdigest()
    assert execution_lock_v0_3_sha256(again) == execution_lock_v0_3_sha256(lock)
    loaded = load_execution_lock_json(canonical_json(lock))
    assert type(loaded) is ExecutionLockV0_3 and loaded == lock


def test_native_bay_lock_must_name_the_v0_7_registry():
    from engineering.program.ir import execution_lock_v0_3
    from engineering.program.kernel import ExecutionLockV0_3
    raw = json.loads(canonical_json(execution_lock_v0_3(_native_bay_ir(), _native_backend_lock())))
    for wrong in ('mirum_operation_registry_v0_6', 'mirum_operation_registry_v0_3'):
        with pytest.raises(ValueError):
            ExecutionLockV0_3.model_validate({**raw, 'registry_version': wrong})
    plate = json.loads(canonical_json(execution_lock_v0_3(_native_bay_ir(), _native_backend_lock())))
    plate['capability_id'] = 'editable_plate'
    with pytest.raises(ValueError):
        ExecutionLockV0_3.model_validate(plate)  # plate lock must keep naming v0_6


@pytest.mark.parametrize('capability', ['thermal_bar', 'rectangular_cantilever', 'regen_chamber', 'nonsense'])
def test_lock_naming_a_capability_outside_native_claims_is_refused(capability):
    from engineering.program.ir import execution_lock_v0_3
    from engineering.program.kernel import ExecutionLockV0_3
    raw = json.loads(canonical_json(execution_lock_v0_3(_native_bay_ir(), _native_backend_lock())))
    with pytest.raises(ValueError):
        ExecutionLockV0_3.model_validate({**raw, 'capability_id': capability})


# ------------------------------------------------------------------ step 4: declaration and claims

def test_native_declaration_gains_the_bay_and_its_0_7_0_operations():
    from engineering.program.kernel import NATIVE_DECLARATION
    assert NATIVE_DECLARATION['capabilities'] == ('editable_plate@1.0.0', 'equipment_bay@1.0.0')
    assert NATIVE_DECLARATION['operations'] == (
        'capability.build@0.6.0', 'capability.inspect@0.6.0', 'capability.export@0.6.0',
        'capability.build@0.7.0', 'capability.inspect@0.7.0', 'capability.export@0.7.0')
    assert NATIVE_DECLARATION['export_formats'] == ('step',)
    assert NATIVE_DECLARATION['representations'] == ('brep', 'report')
    description = make_description(NATIVE, mode='native', adapter_version='native_1')
    assert description.capabilities == NATIVE_DECLARATION['capabilities']


def test_native_bay_claim_equals_the_occt_bay_claim_taken_from_the_occt_adapter():
    from engineering.equipment_bay_adapter import CLAIM_SCOPE
    from engineering.program.kernel import NATIVE_CLAIMS
    assert NATIVE_CLAIMS['equipment_bay@1.0.0'] == CLAIM_SCOPE
    assert NATIVE_CLAIMS['editable_plate@1.0.0'] == 'geometry_checks_only'
    assert set(NATIVE_CLAIMS) == {'editable_plate@1.0.0', 'equipment_bay@1.0.0'}
    with pytest.raises(TypeError):
        NATIVE_CLAIMS['equipment_bay@1.0.0'] = 'checked_design'


def test_native_description_supports_a_native_bay_plan(bay_candidate):
    plan = plan_for('equipment_bay', '1.0.0', NATIVE, bay_candidate, ('step',))
    decision = check_plan(make_description(NATIVE, mode='native', adapter_version='native_1'), plan)
    assert decision.supported and decision.backend == NATIVE


def test_the_native_bay_plan_with_glb_is_export_not_supported(bay_candidate):
    plan = plan_for('equipment_bay', '1.0.0', NATIVE, bay_candidate, ('glb',))
    decision = check_plan(make_description(NATIVE, mode='native', adapter_version='native_1'), plan)
    assert decision.reasons == ('export_not_supported',)


# ------------------------------------------------------------------ step 5: Reverie and the bay bridge

def _native_bay_source():
    raw = BAY.read_bytes()
    assert raw.count(b'backend = "occt"') == 1
    return raw.replace(b'backend = "occt"', b'backend = "mirum-native"')


def test_reverie_accepts_mirum_native_for_the_bay_and_gives_all_three_hashes():
    from engineering.program.hashing import execution_lock_v0_3_sha256, semantic_sha256
    from engineering.program.ir import execution_lock_v0_3
    compiled = compile_source(_native_bay_source())
    ir = compiled.ir
    assert ir.execution.backend == NATIVE and ir.capability.id == 'equipment_bay'
    occt = compile_source(BAY.read_bytes())
    assert compiled.semantic_sha256 == semantic_sha256(ir) == occt.semantic_sha256  # meaning is backend-free
    assert canonical_json(ir) != canonical_json(occt.ir)  # the IR hash differs only by the backend
    lock = execution_lock_v0_3(ir, _native_backend_lock())
    assert lock.registry_version == 'mirum_operation_registry_v0_7'
    assert len(execution_lock_v0_3_sha256(lock)) == 64


def test_native_bay_ir_round_trips_through_the_bridge_with_its_backend():
    from engineering.program import bay_bridge
    compiled = compile_source(_native_bay_source())
    ir = compiled.ir
    content = bay_bridge.content_from_program(ir)
    assert content == compiled.brief_content
    again = bay_bridge.program_for(content, ir.design, ir.provenance, backend=NATIVE)
    assert again.execution.backend == NATIVE and again.execution == ir.execution
    assert bay_bridge.program_for(content, ir.design, ir.provenance).execution.backend == 'occt'
    occt_ir = compile_source(BAY.read_bytes()).ir
    assert bay_bridge.content_from_program(occt_ir) == content


def test_the_bridge_refuses_a_backend_the_bay_does_not_carry():
    from engineering.program import bay_bridge
    ir = compile_source(BAY.read_bytes()).ir
    content = bay_bridge.content_from_program(ir)
    with pytest.raises(ProgramError):
        bay_bridge.program_for(content, ir.design, ir.provenance, backend='picogk')
    picogk = ir.model_copy(update={'execution': ir.execution.model_copy(update={'backend': 'picogk'})})
    with pytest.raises(ProgramError):
        bay_bridge.content_from_program(picogk)


@pytest.mark.parametrize('backend', ['picogk', 'mock', 'OCCT', ''])
def test_reverie_still_refuses_other_backends_for_the_bay(backend):
    from engineering.language.diagnostics import ReverieError
    source = BAY.read_bytes().replace(b'backend = "occt"', f'backend = "{backend}"'.encode())
    with pytest.raises(ReverieError):
        compile_source(source)


def test_native_bay_source_is_refused_for_the_other_occt_only_capabilities():
    from engineering.language.diagnostics import ReverieError
    thermal = (REPO / 'backend' / 'engineering' / 'fixtures' / 'thermal' / 'bar.mir').read_bytes()
    assert b'backend = "occt"' in thermal
    with pytest.raises(ReverieError):
        compile_source(thermal.replace(b'backend = "occt"', b'backend = "mirum-native"'))


# ------------------------------------------------------------------ step 6: no native bay execution yet

def _bay_context():
    from engineering.program.kernel import ExecutionContext
    return ExecutionContext(deadline_s=5.0, max_artifact_bytes=1024, workspace='n2e1')


def test_the_native_adapter_refuses_a_native_bay_build_typed_and_runs_nothing(bay_candidate, monkeypatch):
    import asyncio
    import engineering.editable_plate_adapter as epa
    from engineering.program.adapters import adapter_for
    from engineering.program.adapters.native import NativePlateAdapter

    def boom(*args, **kwargs):
        raise AssertionError('a native bay build must not reach a kernel, OCCT or the mock')

    monkeypatch.setattr(epa, 'worker', boom)
    monkeypatch.setattr(NativePlateAdapter, '_native_plate', boom)
    monkeypatch.setattr(NativePlateAdapter, 'probe', boom)
    adapter = adapter_for(NATIVE)
    assert type(adapter) is NativePlateAdapter and 'occt' not in type(adapter).__module__
    plan = plan_for('equipment_bay', '1.0.0', NATIVE, bay_candidate, ('step',))
    assert not adapter.supports(plan).supported
    built = asyncio.run(adapter.build(plan, _bay_context()))
    assert built.result.outcome == 'unsupported' and built.artifacts == ()
    assert built.result.reasons == ('capability_not_supported_by_backend',)
    assert built.result.backend == NATIVE and built.result.mode == 'native'


def test_the_production_route_refuses_a_native_bay_plan_on_the_plate_adapter_and_runs_nothing(monkeypatch):
    # Security review of PR #159, H1. `adapter_for_program` passes capability='equipment_bay' to the native
    # factory. The plate adapter must still refuse the bay plan, whatever constructor option it got.
    # N2e-2: the factory now routes that capability to NativeBayAdapter (which builds the bay), so the route
    # itself no longer yields the plate adapter; the plate adapter's refusal is asserted directly below.
    import asyncio
    import engineering.editable_plate_adapter as epa
    from engineering.program.adapters import adapter_for
    from engineering.program.adapters.native import NativePlateAdapter
    from engineering.program.adapters.native_bay import NativeBayAdapter
    from engineering.program.planning import adapter_for_program, plan_program

    def boom(*args, **kwargs):
        raise AssertionError('a native bay build must not reach a kernel, OCCT or the mock')

    monkeypatch.setattr(epa, 'worker', boom)
    monkeypatch.setattr(NativePlateAdapter, '_native_plate', boom)
    monkeypatch.setattr(NativePlateAdapter, 'probe', boom)
    source = BAY.read_bytes().replace(b'backend = "occt"', b'backend = "mirum-native"')
    assert source != BAY.read_bytes()
    compiled = compile_source(source)
    adapter = adapter_for_program(adapter_for, compiled)
    assert type(adapter) is NativeBayAdapter  # the route builds the bay with the bay adapter
    planned = plan_program(compiled)
    assert getattr(planned, 'plans', ())  # and a native bay program now plans
    plate = NativePlateAdapter(capability='equipment_bay')  # what the old route produced
    for plan in planned.plans:
        decision = plate.supports(plan)
        assert not decision.supported and decision.reasons == ('capability_not_supported_by_backend',)
        built = asyncio.run(plate.build(plan, _bay_context()))
        assert built.result.outcome == 'unsupported' and built.artifacts == ()
    for capability in ('equipment_bay', 'thermal_bar', 'anything'):
        forged = NativePlateAdapter(capability=capability)
        plan = plan_for('equipment_bay', '1.0.0', NATIVE, next(iter(generator_candidates(compiled.brief_content))),
                        ('step',))
        assert not forged.supports(plan).supported


def test_a_native_bay_job_is_unavailable_without_a_native_generator_never_occt_and_never_the_mock():
    # N2e-1 pinned "unavailable" because nothing was registered for the native bay. N2e-2 registers the native bay
    # generator under (equipment_bay, mirum-native): with it the job routes there; without it the job is still
    # unavailable, never the OCCT generator and never the mock.
    from types import SimpleNamespace
    from engineering.jobs import JobController, UnavailableCapability

    class Boom:
        def __init__(self, *a, **k):
            raise AssertionError('another adapter was constructed for a native bay job')

    brief = SimpleNamespace(content=SimpleNamespace(capability=SimpleNamespace(id='equipment_bay')))
    from engineering.program.adapters.mock import MockKernelAdapter
    controller = SimpleNamespace(
        generators={'equipment_bay': Boom, ('equipment_bay', 'occt'): Boom,
                    ('editable_plate', NATIVE): MockKernelAdapter(NATIVE)},
        adapter=Boom)
    with pytest.raises(UnavailableCapability):
        JobController._adapter_for(controller, brief, NATIVE)
    routed = object()
    controller.generators[('equipment_bay', NATIVE)] = routed
    assert JobController._adapter_for(controller, brief, NATIVE) is routed
    assert JobController._adapter_for(controller, brief, 'occt') is Boom  # the OCCT path is untouched
