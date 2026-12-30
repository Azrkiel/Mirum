"""Ensure the staged checker and the independently shipped Reverie registries never share an identity."""
import re
from pathlib import Path


def test_registry_identifiers_are_disjoint():
    source = (Path(__file__).parents[1] / 'engineering/program/registry.py').read_text(encoding='utf8')
    versions = dict(re.findall(r"^(\w+)_REGISTRY_VERSION = '([^']+)'", source, re.M))
    assert versions['CONSTRUCT'] == 'mirum_operation_registry_v0_8'
    assert versions['IMPORT'] == 'mirum_operation_registry_v0_9'
    assert versions['WIDE_BEAM'] not in {v for k, v in versions.items() if k != 'WIDE_BEAM'}


def test_retained_beam_lock_is_not_a_construction_or_import_lock():
    import hashlib
    import json
    import pytest
    from engineering.program.ir import load_execution_lock_json
    from engineering.program.errors import ProgramError
    from engineering.program.registry import WIDE_BEAM_REGISTRY_VERSION

    data = (Path(__file__).parent / 'fixtures/r18/legacy-beam.lock.json').read_bytes()
    assert hashlib.sha256(data).hexdigest() == '9ecfa306a0a1a357abb6f1eda222d8870d9de972095b4afa970f0f805ee09f02'
    old = load_execution_lock_json(data)
    assert old.capability_id == 'wide_beam' and old.registry_version == 'mirum_operation_registry_v0_8'
    row = json.loads(data)
    row['registry_version'] = WIDE_BEAM_REGISTRY_VERSION
    assert load_execution_lock_json(json.dumps(row)).registry_version == 'mirum_operation_registry_v0_10'
    for field, change in [('registry_version', 'mirum_operation_registry_v0_9'),
                          ('capability_id', 'editable_plate'), ('backend', 'picogk')]:
        with pytest.raises(ProgramError):
            load_execution_lock_json(json.dumps({**row, field: change}))
    for field, change in [('capability_id', 'editable_plate'), ('program_ir_version', 'mirum_program_ir_v0_2')]:
        with pytest.raises(ProgramError):
            load_execution_lock_json(json.dumps({**json.loads(data), field: change}))
