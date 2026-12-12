"""Exercise delivered evidence with committed, genuine STEP controls."""
import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from types import SimpleNamespace

import pytest

from engineering.contracts import (WIDE_BEAM_BUILD_PAYLOADS, PrivateBuildBundleIdentity, WideBeamGeometryCheck,
                                   wide_beam_geometry_limits, AttemptRecord, EngineeringRun, Measurement)
from engineering.contracts import ArtifactIdentity, Outcome, Lifecycle
from engineering.language.semantic import compile_source
from engineering.program import wide_beam_bridge as wide
from engineering.program.delivered import (
    DELIVERED_CHECK_FAILED, DELIVERED_EVIDENCE_UNAVAILABLE, DeliveredVerifier, method_version,
)
from engineering.program.hashing import canonical_json, execution_lock_v0_2_sha256, semantic_sha256
from engineering.program.ir import execution_lock_v0_2
from engineering.program.kernel import NativeVersion, ProbeResult, backend_lock
from engineering.program.revisions import ProgramRevision


ROOT = Path(__file__).resolve().parents[2]
CONTROL = ROOT / 'docs/cad-evaluations/wide-beam-evidence'
SOURCE = ROOT / 'backend/engineering/fixtures/wide_beam/beam.mir'
STEP = 'model.step'
JOB_ID = 'a' * 32
REVISION_ID = 'b' * 32


@pytest.fixture
def store():
    with sqlite3.connect(':memory:') as db:
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE jobs (id TEXT PRIMARY KEY, record TEXT NOT NULL)')

        @contextmanager
        def transaction():
            with db:
                yield db

        yield SimpleNamespace(transaction=transaction)


@pytest.fixture
def native_versions(monkeypatch):
    cq = pytest.importorskip('cadquery', exc_type=ImportError)
    ocp = pytest.importorskip('OCP', exc_type=ImportError)
    if os.name == 'nt':
        from process_runner import ProcessRunner

        async def run(self, command, *, input=b'', env=None):
            # Run the same native worker on Windows, where ProcessRunner requires POSIX process groups.
            result = await asyncio.to_thread(subprocess.run, command, input=input, capture_output=True,
                                             timeout=self.timeout, env=env)
            return dict(returncode=result.returncode, stdout=result.stdout.decode(), code=None)

        monkeypatch.setattr(ProcessRunner, 'run', run)
    return (NativeVersion(name='cadquery', version=cq.__version__),
            NativeVersion(name='OCP', version=ocp.__version__))


def verify(store, monkeypatch, *, delivered, expected, native_versions=(), thickness=b"8"):
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1')
    compiled = compile_source(SOURCE.read_bytes().replace(b'thickness = 8 mm;', b'thickness = '+thickness+b' mm;'))
    candidate, = wide.candidates(compiled.brief_content)
    probe = ProbeResult(backend='occt', mode='native', available=True, native_versions=native_versions)
    lock = execution_lock_v0_2(compiled.ir, backend_lock(wide.wide_beam_description(), probe))
    now = datetime(2026, 12, 11, tzinfo=timezone.utc)
    revision = ProgramRevision(
        revision_id=REVISION_ID, program_id='c' * 32, kind='edit', evidence_revision_id=REVISION_ID,
        state='running', source_sha256=compiled.source_sha256, semantic_sha256=semantic_sha256(compiled.ir),
        brief_sha256=candidate.brief_sha256, fixed_requirements_sha256=candidate.fixed_requirements_sha256,
        lock=lock, lock_sha256=execution_lock_v0_2_sha256(lock), draft_id='d' * 32, draft_revision=1,
        brief_id='e' * 32, job_id=JOB_ID, created_at=now, updated_at=now)

    payloads = tuple(ArtifactIdentity(path=path, sha256=sha256(data).hexdigest(), bytes=len(data))
                     for path, data in {**dict.fromkeys(sorted(WIDE_BEAM_BUILD_PAYLOADS), b'{}'), STEP: expected}.items())
    manifest = canonical_json([item.model_dump() for item in payloads]).encode()
    bundle = PrivateBuildBundleIdentity(kind="private_build", payloads=payloads, manifest_sha256=sha256(manifest).hexdigest(),
                            manifest_bytes=len(manifest), zip_sha256='f' * 64, zip_bytes=1,
                            stored_bytes=sum(item.bytes for item in payloads) + len(manifest) + 1)
    # Simulate a private producer asserting the reviewed size; challenge it with the actual STEP below.
    names = ('origin_x_mm','origin_y_mm','origin_z_mm','length_mm','width_mm','thickness_mm','max_topology_tolerance_mm','volume_mm3')
    measures = tuple(Measurement(name=n, value=v, unit='mm3' if n=='volume_mm3' else 'mm')
                     for n,v in zip(names,(0,0,0,100,20,candidate.thickness_mm,1e-7,2000*candidate.thickness_mm)))
    check = WideBeamGeometryCheck(brief_sha256=candidate.brief_sha256, candidate_sha256=candidate.candidate_sha256,
                                  measurements=measures, limits=wide_beam_geometry_limits(candidate),
                                  artifacts=(next(a for a in payloads if a.path==STEP),))
    attempt = AttemptRecord(ordinal=0,candidate=candidate,outcome=Outcome.GEOMETRY_BUILT,checks=(check,))
    run = EngineeringRun(schema_version='engineering_run_v1', job_id=JOB_ID, capability=candidate.content.capability.model_dump(),
               created_at=now,updated_at=now,attempts=(attempt,),lifecycle=Lifecycle.COMPLETED, outcome=Outcome.GEOMETRY_BUILT, brief_sha256=candidate.brief_sha256,
               fixed_requirements_sha256=candidate.fixed_requirements_sha256,
               selected_candidate_sha256=candidate.candidate_sha256, bundle=bundle).model_dump(mode='json')
    with store.transaction() as db:
        db.execute('INSERT INTO jobs VALUES (?,?)', (JOB_ID, json.dumps(run)))

    class Publisher:
        def validate(self, job_id, envelope):
            assert (job_id, envelope) == (JOB_ID, bundle)

        def open_lease(self, job_id, format, *, envelope):
            assert (job_id, format, envelope) == (JOB_ID, 'step', bundle)
            file = BytesIO(delivered)
            return SimpleNamespace(file=file, close=file.close, size=len(delivered))

    verifier = DeliveredVerifier(store, Publisher())
    record = asyncio.run(verifier.verify(revision, compiled.ir))
    assert verifier.evidence.get(None, REVISION_ID) == record
    assert record.claim_scope == 'geometry_checks_only'
    assert (record.job_id, record.candidate_sha256, record.manifest_sha256) == (
        JOB_ID, candidate.candidate_sha256, bundle.manifest_sha256)
    assert verifier.evidence.match_problem(None, REVISION_ID, job_id=JOB_ID, bundle=bundle,
                                           method_version=method_version()) == {
        'verified': None, 'failed': DELIVERED_CHECK_FAILED, 'unavailable': DELIVERED_EVIDENCE_UNAVAILABLE,
    }[record.verdict]
    if record.verdict == 'verified':
        from engineering.program.replay import check_plan
        plan = check_plan(compiled.ir, lock, revision.model_dump(mode='json'))
        assert sha256(canonical_json(plan).encode()).hexdigest() == record.check_plan_sha256
    return record


def test_exact_wide_beam_candidate_verifies(store, monkeypatch, native_versions):
    step = (CONTROL / '8mm.step').read_bytes()
    record = verify(store, monkeypatch, delivered=step, expected=step, native_versions=native_versions)
    assert record.verdict == 'verified', record
    assert record.step_sha256 == sha256(step).hexdigest()
    assert record.glb_sha256 is None
    assert {check.category for check in record.checks} == {'geometry'}


def test_genuine_step_with_wrong_thickness_fails(store, monkeypatch, native_versions):
    step = (CONTROL / '6mm.step').read_bytes()
    record = verify(store, monkeypatch, delivered=step, expected=step, native_versions=native_versions)
    assert record.verdict == 'failed', record
    assert record.step_sha256 == sha256(step).hexdigest()
    check, = record.checks
    assert check.reason == 'limit_exceeded'
    thickness = next(row for row in check.measurements if row.name == 'thickness_error')
    assert thickness.value == pytest.approx(2.0)


def test_digest_mismatch_is_rejected_before_native_inspection(store, monkeypatch):
    from process_runner import ProcessRunner

    def unexpected(*args, **kwargs):
        pytest.fail('STEP digest must be checked before starting the native worker')

    monkeypatch.setattr(ProcessRunner, 'run', unexpected)
    step = (CONTROL / '8mm.step').read_bytes()
    delivered = step.replace(b'ISO-10303-21;\n', b'ISO-10303-21;\r', 1)
    assert len(delivered) == len(step) and delivered != step
    record = verify(store, monkeypatch, delivered=delivered, expected=step)
    assert record.verdict == 'unavailable'
    assert record.step_sha256 is None


def test_passing_8mm_control_is_wrong_for_725_review(store, monkeypatch, native_versions):
    step = (CONTROL / '8mm.step').read_bytes()
    record = verify(store, monkeypatch, delivered=step, expected=step, native_versions=native_versions, thickness=b'7.25')
    assert record.verdict == 'failed'
    check, = record.checks
    assert check.reason == 'limit_exceeded'
    assert next(row.value for row in check.measurements if row.name == 'thickness_error') == pytest.approx(.75)
