"""N2e-1: bytes and hashes that must not change when the native equipment bay is registered.

Every pin below was computed on main (67e13c8) BEFORE any N2e-1 change.

How the expected values were obtained (never from the code under test at check time):
- the registry file: hashlib.sha256 over the committed bytes (`git cat-file` agrees with the working tree);
- every IR and lock hash: hashlib.sha256 over `json.dumps(model_dump(mode='json'), sort_keys=True,
  separators=(',', ':'), ensure_ascii=True, allow_nan=False)`, spelled out in `_independent` below, not the
  program package's `canonical_json`. The same value is then required from the package's own hash function;
- the semantic hash has no independent spelling (it hashes the package's semantic payload); its pin is the
  value computed on main, and it equals the pin already frozen in test_program_n1c1_frozen.py.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from engineering.language.semantic import compile_source
from engineering.program import schema_export as se
from engineering.program.hashing import (
    canonical_json, execution_lock_sha256, execution_lock_v0_3_sha256, semantic_sha256,
)
from engineering.program.ir import execution_lock, execution_lock_v0_3
from engineering.program.kernel import (
    NativeVersion, ProbeResult, ToleranceConvention, backend_lock, make_description,
)

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / 'backend' / 'engineering' / 'fixtures'

REGISTRY_V0_6_SHA256 = '37cff71e789967ebce931d73cb0eda293163af7586ab57f819038138da518547'

# The native plate fixture is edge.mir with backend = "mirum-native"; the backend lock is synthetic.
NATIVE_PLATE_LOCK_V0_3_SHA256 = 'd215fa3d5babdeef0d1870d07374a633ecbdcb561ca46be62f9b6e1f21c4d215'

# nominal.mir: the OCCT equipment bay.
BAY_IR_SHA256 = '7611c2e9a79b32a4c2b828b997ec73723fd63b73781df51081e62e1fbb91cc18'
BAY_SEMANTIC_SHA256 = '6e721d2fcbef9e0fd5b15e88b582b8829747049390c8d790b76f457a6f43314e'
BAY_LOCK_V0_1_SHA256 = '0d6c98568c3b9c7539bd44af8dc98df65da5c3abf03d7602a7eba71f804c83c1'


def _independent(record) -> str:
    text = json.dumps(record.model_dump(mode='json'), sort_keys=True, separators=(',', ':'),
                      ensure_ascii=True, allow_nan=False)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def native_plate_ir():
    raw = (FIXTURES / 'editable_plate' / 'edge.mir').read_bytes()
    assert raw.count(b'backend = "occt"') == 1
    return compile_source(raw.replace(b'backend = "occt"', b'backend = "mirum-native"')).ir


def native_plate_lock():
    tolerances = (ToleranceConvention(name='length', value=1e-6, unit='mm', source='n2-frozen'),)
    description = make_description('mirum-native', mode='native', adapter_version='native_1',
                                   tolerances=tolerances)
    probe = ProbeResult(backend='mirum-native', mode='native', available=True,
                        native_versions=(NativeVersion(name='mirum-native', version='0.1.0'),))
    return execution_lock_v0_3(native_plate_ir(), backend_lock(description, probe))


def test_registry_v0_6_is_byte_identical():
    raw = (se.SCHEMA_DIR / 'mirum_operation_registry_v0_6.json').read_bytes()
    assert hashlib.sha256(raw).hexdigest() == REGISTRY_V0_6_SHA256


def test_native_plate_ir_is_native_and_compiles():
    assert native_plate_ir().execution.backend == 'mirum-native'


def test_native_plate_lock_v0_3_hash_is_unchanged():
    lock = native_plate_lock()
    assert lock.registry_version == 'mirum_operation_registry_v0_6'
    assert _independent(lock) == NATIVE_PLATE_LOCK_V0_3_SHA256
    assert execution_lock_v0_3_sha256(lock) == NATIVE_PLATE_LOCK_V0_3_SHA256
    assert hashlib.sha256(canonical_json(lock).encode()).hexdigest() == NATIVE_PLATE_LOCK_V0_3_SHA256


def test_occt_bay_ir_semantic_and_lock_hashes_are_unchanged():
    ir = compile_source((FIXTURES / 'equipment_bay' / 'nominal.mir').read_bytes()).ir
    assert ir.execution.backend == 'occt'
    assert _independent(ir) == BAY_IR_SHA256
    assert semantic_sha256(ir) == BAY_SEMANTIC_SHA256
    assert _independent(execution_lock(ir)) == BAY_LOCK_V0_1_SHA256
    assert execution_lock_sha256(ir) == BAY_LOCK_V0_1_SHA256
