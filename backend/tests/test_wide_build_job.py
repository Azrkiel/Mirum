"""Private wide-beam build through the durable job controller."""
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from engineering.briefs import BriefService, MemoryBriefRepository
from engineering.bundles import BundlePublisher
from engineering.contracts import (ArtifactIdentity, EngineeringRun, Lifecycle, Outcome, PrivateBuildBundleIdentity,
                                   ReviewAcknowledgement, WideBeamRunCapability, WIDE_BEAM_BUILD_PAYLOADS)
from engineering.jobs import JobController
from engineering.language.semantic import compile_source
from engineering.program.wide_beam_bridge import candidates
from engineering.store import SQLiteBriefRepository, SQLiteStore
from engineering import wide_beam_build


SOURCE = Path(__file__).parents[1] / 'engineering/fixtures/wide_beam/beam.mir'
POSIX = pytest.mark.skipif(os.name != 'posix', reason='Job storage and ProcessRunner require POSIX')


def reviewed_brief(briefs, thickness='8'):
    compiled = compile_source(SOURCE.read_text().replace('thickness = 8 mm', f'thickness = {thickness} mm'))
    draft = briefs.create(compiled.brief_content.model_dump(mode='json')).draft
    return briefs.finalize(ReviewAcknowledgement(draft_id=draft.draft_id, draft_revision=draft.revision,
        brief_sha256=draft.content.brief_sha256, acknowledged_fields=draft.content.review_fields,
        reviewed_at=datetime.now(timezone.utc), reviewed_by='local-test'))


@pytest.fixture
def brief(monkeypatch):
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1')
    return reviewed_brief(BriefService(MemoryBriefRepository()), '6.56162')


def test_native_worker_generates_repeatable_geometry_and_inspects_snapshot(tmp_path, brief):
    pytest.importorskip('cadquery', exc_type=ImportError)
    candidate, = candidates(brief.content)
    requests = candidate.model_dump_json().encode()

    def run(operation):
        return subprocess.run([sys.executable, str(Path(wide_beam_build.__file__).resolve()), operation],
                              input=requests, cwd=tmp_path, capture_output=True, check=True, timeout=30).stdout

    run('generate')
    generated = tmp_path / 'generated.step'
    step = generated.read_bytes()
    run('generate')
    assert generated.read_bytes() == step
    (tmp_path / 'inspect.step').write_bytes(step)
    evidence = json.loads(run('inspect'))
    assert evidence['step_sha256'] == hashlib.sha256(step).hexdigest()
    assert evidence['step_bytes'] == len(step)
    assert evidence['geometry']['bounds_mm'] == pytest.approx([0, 0, 0, 100, 20, 6.56162])


@pytest.mark.parametrize('fault', [None, 'hash', 'size', 'thickness', 'datum', 'timeout', 'output_limit'])
def test_build_validates_inspection_and_worker_bounds(brief, monkeypatch, fault):
    step = b'simulated STEP bytes'
    calls = []

    class Runner:
        def __init__(self, **kwargs):
            assert kwargs == dict(max_processes=1, timeout=30, output_limit=65536, memory_mb=1536)

        async def run(self, command, *, input, cwd):
            calls.append(command[-1])
            candidate, = candidates(brief.content)
            assert json.loads(input) == candidate.model_dump(mode='json')
            if command[-1] == 'generate':
                (cwd / 'generated.step').write_bytes(step)
                return dict(returncode=0, code=None, stdout='')
            assert (cwd / 'inspect.step').read_bytes() == step
            if fault in ('timeout', 'output_limit'):
                return dict(returncode=None, code=fault.upper(), stdout='')
            evidence = dict(step_sha256=hashlib.sha256(step).hexdigest() if fault != 'hash' else 'f' * 64,
                            step_bytes=len(step) + (fault == 'size'),
                            geometry=dict(bounds_mm=[.01 if fault == 'datum' else 0, 0, 0, 100, 20,
                                                     7.25 if fault == 'thickness' else 6.56162],
                                          max_topology_tolerance_mm=1e-7, volume_mm3=13123.24))
            return dict(returncode=0, code=None, stdout=json.dumps(evidence))

        async def close(self):
            calls.append('close')

    monkeypatch.setattr(wide_beam_build, 'ProcessRunner', Runner)
    if fault:
        with pytest.raises((ValueError, RuntimeError)):
            asyncio.run(wide_beam_build.build_wide_beam(brief))
    else:
        build = asyncio.run(wide_beam_build.build_wide_beam(brief))
        assert build.step == step
        assert build.attempt.outcome is Outcome.GEOMETRY_BUILT
        with pytest.raises(ValueError):
            type(build.attempt).model_validate(dict(build.attempt.model_dump(), outcome=Outcome.ACCEPTED))
        admitted = EngineeringRun(schema_version='engineering_run_v1', job_id='a' * 32,
            capability=WideBeamRunCapability.model_validate(brief.content.capability.model_dump()),
            lifecycle=Lifecycle.RUNNING, outcome=Outcome.NOT_EVALUATED, attempts=(build.attempt,),
            created_at=brief.review.reviewed_at, updated_at=brief.review.reviewed_at,
            brief_sha256=brief.brief_sha256, fixed_requirements_sha256=brief.fixed_requirements_sha256)
        assert EngineeringRun.model_validate_json(admitted.model_dump_json()) == admitted
        step_identity, = build.attempt.checks[0].artifacts
        others = tuple(ArtifactIdentity(path=name, bytes=1, sha256='0' * 64)
                       for name in sorted(WIDE_BEAM_BUILD_PAYLOADS - {'model.step'}))
        bundle = PrivateBuildBundleIdentity(kind='private_build', payloads=(step_identity, *others),
                    manifest_sha256='a' * 64, zip_sha256='b' * 64, manifest_bytes=100, zip_bytes=100, stored_bytes=400)
        terminal = dict(admitted.model_dump(), lifecycle=Lifecycle.COMPLETED, outcome=Outcome.GEOMETRY_BUILT,
                        bundle=bundle, selected_candidate_sha256=build.attempt.candidate.candidate_sha256)
        committed = EngineeringRun.model_validate(terminal)
        assert EngineeringRun.model_validate_json(committed.model_dump_json()) == committed
        wrong_step = ArtifactIdentity(path='model.step', bytes=len(step), sha256='c' * 64)
        with pytest.raises(ValueError, match='Published STEP differs'):
            EngineeringRun.model_validate(dict(terminal, bundle=dict(bundle.model_dump(), payloads=(wrong_step, *others))))
    assert calls == ['generate', 'inspect', 'close']


@POSIX
@pytest.mark.parametrize('thickness', ['6', '6.56162', '8'])
def test_reviewed_job_publishes_exact_private_step(tmp_path, monkeypatch, thickness):
    pytest.importorskip('cadquery', exc_type=ImportError)
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1')

    async def run():
        store = SQLiteStore(tmp_path)
        publisher = BundlePublisher(store)
        jobs = JobController(store, publisher=publisher)
        try:
            brief = reviewed_brief(BriefService(SQLiteBriefRepository(store)), thickness)
            job = jobs.submit(brief.brief_id, 'wide-beam')
            await jobs.wait(job.job_id)
            result = jobs.read(job.job_id)
            assert result.lifecycle == 'completed'
            assert result.outcome == 'geometry_built'
            assert EngineeringRun.model_validate_json(result.model_dump_json()) == result
            attempt, = result.attempts
            assert attempt.outcome == 'geometry_built'
            assert attempt.candidate.thickness_mm == float(thickness)
            check, = attempt.checks
            assert check.check_id == 'wide_beam_step_geometry'
            assert {m.name: m.value for m in check.measurements}['thickness_mm'] == pytest.approx(float(thickness))
            publication = publisher.quick_check(job.job_id, result.bundle)
            assert publication['kind'] == 'private_build'
            publisher.validate(job.job_id, result.bundle)
            with pytest.raises(KeyError, match='committed envelope'):
                publisher.open_lease(job.job_id, 'step')
            with publisher.lease(job.job_id, 'step', envelope=result.bundle) as leased:
                step = leased.file.read()
            identity, = check.artifacts
            assert (identity.sha256, identity.bytes) == (hashlib.sha256(step).hexdigest(), len(step))
            with zipfile.ZipFile(publisher.directory(job.job_id) / 'package.zip') as archive:
                assert archive.read('model.step') == step
                report = json.loads(archive.read('report.json'))
                assert report['claim'] == 'private_build_only'
                assert report['scientific_outcome'] == 'not_evaluated'
            assert jobs.submit(brief.brief_id, 'wide-beam') == result
        finally:
            await jobs.close()
            store.close()

    asyncio.run(run())


@POSIX
@pytest.mark.parametrize('stop', ['cancel', 'deadline'])
def test_stopped_wide_beam_job_releases_worker_and_publishes_nothing(tmp_path, monkeypatch, stop):
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1')

    async def run():
        started = asyncio.Event()
        closed = asyncio.Event()

        class SlowRunner:
            def __init__(self, **_):
                pass

            async def run(self, command, *, input, cwd):
                (cwd / 'generated.step').write_bytes(b'incomplete')
                started.set()
                await asyncio.Future()

            async def close(self):
                closed.set()

        monkeypatch.setattr(wide_beam_build, 'ProcessRunner', SlowRunner)
        store = SQLiteStore(tmp_path)
        publisher = BundlePublisher(store)
        jobs = JobController(store, publisher=publisher, overall_seconds=1)
        try:
            brief = reviewed_brief(BriefService(SQLiteBriefRepository(store)))
            job = jobs.submit(brief.brief_id, 'interrupted')
            await asyncio.wait_for(started.wait(), 2)
            if stop == 'cancel':
                jobs.cancel(job.job_id)
            await jobs.wait(job.job_id)
            result = jobs.read(job.job_id)
            assert closed.is_set()
            assert result.lifecycle == ('cancelled' if stop == 'cancel' else 'unavailable')
            assert result.bundle is None and result.outcome == 'not_evaluated'
            assert publisher.stored_bytes(job.job_id) == 0
            assert not publisher.directory(job.job_id).exists()
            assert not list(publisher.staging.iterdir())
        finally:
            await jobs.close()
            store.close()

    asyncio.run(run())
