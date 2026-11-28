"""N2e-2 step 6: the delivered verifier admits native locks for the equipment bay and always measures with OCCT.

Host test (no binary, no OCCT): a stub verifier serves the delivered STEP, BOM and report from memory and a fake
OCCT bay worker measures. The six real-binary variants are in test_program_adapter_native_bay.py.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
from types import SimpleNamespace

import pytest

from engineering.equipment_bay import KERNEL_REVISION
from engineering.equipment_bay_adapter import BOM, REPORT, STEP
from engineering.language.semantic import compile_source
from engineering.program import kernel
from engineering.program.adapters.native_bay import ADAPTER_VERSION, NativeBayAdapter
from engineering.program.adapters.native_pin import PIN, VERIFIABLE_PINS, NativePin
from engineering.program.delivered import DeliveredVerifier
from engineering.program.hashing import canonical_json, execution_lock_v0_2_sha256, semantic_sha256
from engineering.program.ir import execution_lock_v0_2, execution_lock_v0_3
from engineering.program.kernel import NativeVersion, ProbeResult
from engineering.program.planning import generator_candidates
from tests.bay_canned import NATIVE, NOMINAL, native_source, occt_output, rows

STEP_BYTES = b'ISO-10303-21;FAKE-BAY-STEP'


def _versions(pin):
    return (NativeVersion(name='mirum-native', version=pin.version),
            NativeVersion(name='mirum-native-commit', version=pin.commit),
            NativeVersion(name='mirum-native-sha256', version=pin.sha256))


class World:
    """A published bay revision served from memory, for either backend."""

    def __init__(self, backend, *, adapter_version=None, versions=None, shifted=False, ir_backend=None,
                 step=STEP_BYTES, output=None, source=None):
        source = source or (native_source() if backend == NATIVE else NOMINAL)
        self.compiled = compile_source(source)
        self.candidate = generator_candidates(self.compiled.brief_content)[0]
        # the IR the verifier is handed; it differs from the lock's backend only in the mismatch rows
        ir_source = source if ir_backend is None else (native_source() if ir_backend == NATIVE else NOMINAL)
        self.ir = compile_source(ir_source).ir
        lock_ir = self.compiled.ir
        if backend == NATIVE:
            probe = ProbeResult(backend=NATIVE, mode='native', available=True,
                                native_versions=_versions(PIN) if versions is None else versions)
            lock = kernel.backend_lock(NativeBayAdapter().describe(), probe)
            if adapter_version is not None:
                lock = lock.model_copy(update={'adapter_version': adapter_version})
            self.lock = execution_lock_v0_3(lock_ir, lock)
        else:
            from engineering.equipment_bay_adapter import describe
            probe = ProbeResult(backend='occt', mode='native', available=True,
                                native_versions=(NativeVersion(name='cadquery', version='2.7.0'),))
            lock = kernel.backend_lock(describe(), probe)
            if adapter_version is not None:
                lock = lock.model_copy(update={'adapter_version': adapter_version})
            self.lock = execution_lock_v0_2(lock_ir, lock)
        content = self.compiled.brief_content
        self.revision = SimpleNamespace(
            revision_id='a' * 32, job_id='b' * 32, brief_sha256=content.brief_sha256,
            fixed_requirements_sha256=content.fixed_requirements_sha256,
            semantic_sha256=semantic_sha256(lock_ir), lock=self.lock,
            lock_sha256=execution_lock_v0_2_sha256(self.lock), bundle=None)
        self.factory_calls, self.measured, self.stored = [], [], []
        self.step = step
        self.output = output or occt_output(step, correspondences=rows(shifted_module='module-01') if shifted else None)
        report = copy.deepcopy(self.output['report'])
        report.update(search=self.output['search'], kernel_revision=KERNEL_REVISION)
        self.blobs = {STEP: step, BOM: canonical_json(self.output['bom']).encode(),
                      REPORT: canonical_json(report).encode()}

    def verifier(self, adapter=None):
        """`adapter` replaces the fake OCCT bay worker (the real-binary rows pass the real OCCT adapter)."""
        world = self

        class Adapter:
            mode = 'native'

            async def measure_bay(self, step, plan):
                world.measured.append((hashlib.sha256(step).hexdigest(), plan.backend))
                return copy.deepcopy(world.output)

        def factory(backend, **options):
            world.factory_calls.append((backend, options))
            return adapter if adapter is not None else Adapter()

        verifier = DeliveredVerifier.__new__(DeliveredVerifier)
        verifier.adapter_factory, verifier.timeout_s = factory, 5
        verifier._semaphore = asyncio.Semaphore(1)
        verifier.publisher = SimpleNamespace(validate=lambda *a: None)
        verifier.evidence = SimpleNamespace(put=lambda record: world.stored.append(record) or record)
        run = SimpleNamespace(selected_candidate_sha256=self.candidate.candidate_sha256,
                              attempts=[SimpleNamespace(candidate=self.candidate)],
                              bundle=SimpleNamespace(manifest_sha256='c' * 64))
        verifier._read_run = lambda revision: run
        verifier._lease_all = lambda job_id, bundle, payloads=None: world.blobs
        return verifier

    def verify(self):
        return asyncio.run(self.verifier().verify(self.revision, self.ir))


def test_a_native_bay_lock_verifies_with_the_same_checks_as_occt_and_measures_with_occt_only():
    native, occt = World(NATIVE), World('occt')
    n, o = native.verify(), occt.verify()
    assert n.verdict == o.verdict == 'verified', (n.reasons, n.verdict)
    assert n.claim_scope == o.claim_scope == 'geometry_checks_only'
    assert [c.model_dump() for c in n.checks] == [c.model_dump() for c in o.checks]
    assert [c.check_id for c in n.checks] == ['bay.bay_envelope', 'bay.mounting_alignment', 'bay.occurrence_binding']
    assert [v.name for v in n.native_versions] == ['mirum-native', 'mirum-native-commit', 'mirum-native-sha256']
    # the native kernel never verifies: only the OCCT bay adapter was asked for, with the OCCT plan
    assert native.factory_calls == [('occt', {'capability': 'equipment_bay'})]
    assert native.measured == [(hashlib.sha256(STEP_BYTES).hexdigest(), 'occt')]
    assert occt.measured == [(hashlib.sha256(STEP_BYTES).hexdigest(), 'occt')]  # the OCCT call is unchanged


def test_the_shifted_native_step_fails_with_four_module_01_rows_and_the_same_checks_as_occt():
    native, occt = World(NATIVE, shifted=True), World('occt', shifted=True)
    n, o = native.verify(), occt.verify()
    assert n.verdict == o.verdict == 'failed', (n.reasons, n.verdict)
    assert [c.model_dump() for c in n.checks] == [c.model_dump() for c in o.checks]
    failed = {c.check_id for c in n.checks if c.state == 'failed'}
    assert failed == {'bay.mounting_alignment'}
    bad = [r for r in native.output['report']['mounting']['correspondences'] if r['outcome'] == 'fail']
    assert len(bad) == 4 and {r['occurrence_id'] for r in bad} == {'module-01'}


def test_the_adapter_version_is_checked_per_backend():
    for version in ('mirum-native-bay-0.0.9', KERNEL_REVISION, 'mirum-native-plate-0.1.0', 'x'):
        record = World(NATIVE, adapter_version=version).verify()
        assert record.verdict == 'unavailable' and 'lock_mismatch' in record.reasons, version
    record = World('occt', adapter_version=ADAPTER_VERSION).verify()
    assert record.verdict == 'unavailable' and 'lock_mismatch' in record.reasons


def test_a_lock_naming_either_reviewed_pin_verifies_and_an_unknown_pin_is_refused():
    for pin in VERIFIABLE_PINS:
        assert World(NATIVE, versions=_versions(pin)).verify().verdict == 'verified'
    unknown = NativePin(sha256='0' * 64, commit='1' * 40, version='0.3.0')
    record = World(NATIVE, versions=_versions(unknown)).verify()
    assert record.verdict == 'unavailable' and 'lock_mismatch' in record.reasons


def _replace(versions, name, value):
    return tuple(x.model_copy(update={'version': value}) if x.name == name else x for x in versions)


@pytest.mark.parametrize('mutate', [
    lambda v: _replace(v, 'mirum-native-sha256', '0' * 64),
    lambda v: _replace(v, 'mirum-native-commit', '1' * 40),
    lambda v: _replace(v, 'mirum-native', '9.9.9'),
    lambda v: tuple(x for x in v if x.name != 'mirum-native-sha256'),
    lambda v: v + (NativeVersion(name='extra', version='1'),),
    lambda v: (),
])
def test_native_versions_must_record_a_reviewed_binary(mutate):
    record = World(NATIVE, versions=mutate(_versions(PIN))).verify()
    assert record.verdict == 'unavailable' and 'lock_mismatch' in record.reasons


def test_the_ir_backend_must_equal_the_lock_backend_both_ways():
    record = World(NATIVE, ir_backend='occt').verify()
    assert record.verdict == 'unavailable' and 'lock_mismatch' in record.reasons
    record = World('occt', ir_backend=NATIVE).verify()
    assert record.verdict == 'unavailable' and 'lock_mismatch' in record.reasons


def test_the_backend_check_exists_in_the_bay_verifier_itself():
    # semantic hashes already differ across backends; the explicit check keeps the rule independent of that.
    import inspect
    from engineering.program import delivered
    source = inspect.getsource(delivered.DeliveredVerifier._verify_bay)
    assert 'ir.execution.backend != revision.lock.backend_lock.backend' in source
    assert '_native_versions_match_pin' in source and '_native_bay_adapter_version' in source


def test_other_native_capabilities_stay_out_of_scope():
    world = World(NATIVE)
    for capability in ('thermal_bar', 'regen_chamber', 'rectangular_cantilever'):
        ir = SimpleNamespace(capability=SimpleNamespace(id=capability))
        record = asyncio.run(world.verifier().verify(world.revision, ir))
        assert record.verdict == 'unavailable' and 'out_of_scope' in record.reasons, capability
    assert world.factory_calls == []


def test_the_method_version_covers_the_native_bay_adapter_and_changes_with_it():
    from engineering.program import delivered
    names = [p.name for p in delivered.METHOD_SOURCES]
    assert 'native_bay.py' in names and 'native_pin.py' in names
    assert all(p.is_file() for p in delivered.METHOD_SOURCES)
    path = next(p for p in delivered.METHOD_SOURCES if p.name == 'native_bay.py')
    others = tuple(p for p in delivered.METHOD_SOURCES if p.name != 'native_bay.py')
    assert delivered.compute_method_version(others) != delivered.compute_method_version(delivered.METHOD_SOURCES)
    assert path.read_bytes()
