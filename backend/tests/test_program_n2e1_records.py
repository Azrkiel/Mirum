"""N2e-1: records for the native equipment bay (registry v0_7, lock, declaration, claims, MEL, bridge).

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
