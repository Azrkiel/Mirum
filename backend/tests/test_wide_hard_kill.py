"""H3/H5: wide-beam resource reports, and recovery after an actual hard kill of the service process.

Every grade here comes from the SYNTHETIC FixtureGrader of test_wide_beam_attempts; nothing is a native solver
result. The hard-kill tests run the ordinary RevisionService/WideBeamAttempts route in a separate OS process on
a file-backed SQLite store, kill that process without any chance to clean up (Popen.kill: SIGKILL on POSIX,
TerminateProcess on Windows) at a chosen point inside grading, then reopen the same database and files in this
process through the normal constructor-time recovery. No live service, port or provider is involved.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from threading import RLock
from types import SimpleNamespace

import pytest

from engineering.contracts import ArtifactIdentity, BundleIdentity, Lifecycle
from engineering.program import transactions
from engineering.program import wide_beam_attempts as wba
from tests.test_program_revisions import Clock, HostStore, hexid
from tests.test_wide_beam_attempts import (
    CLIENT, GEOMETRY_BUILT, FixtureGrader, World, bundle_with, sha, step_bytes,
)
from tests.test_wide_beam_attempts import bundle, compiled, lock, world  # noqa: F401
from tests import test_program_revision_records as records

ROOT = Path(__file__).resolve().parents[2]
OWNER = 'e' * 32  # durable controller process owner used by the hard-killed service
RESOURCE_LOGGER = 'engineering.program.wide_beam_resources'
_posix_proc = pytest.mark.skipif(os.name != 'posix' or not Path('/proc').is_dir(),
                                 reason='Linux /proc process accounting and POSIX process groups')


# ---------------------------------------------------------------- shared builders (parent and killed child)

class FileHost(HostStore):
    """HostStore on a file, so committed state survives a hard kill of the process that wrote it."""

    def __init__(self, path):  # noqa: D107 - deliberately does not call HostStore.__init__ (':memory:')
        self._lock = RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS briefs(id TEXT PRIMARY KEY, record TEXT);
            CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, brief TEXT, record TEXT,
                FOREIGN KEY(brief) REFERENCES briefs(id));
            CREATE TABLE IF NOT EXISTS publications(job TEXT PRIMARY KEY, record TEXT, expires REAL);
        ''')

    def close(self):
        self.db.close()


def lock_and_bundle():
    """The same values as the module-scoped ``lock`` and ``bundle`` fixtures, buildable outside pytest."""
    compiled_ = records.compile_source((records.P03 / 'beam.mir').read_bytes())
    desc = records.make_description('occt', mode='native', adapter_version='adapter_1', tolerances=())
    probe = records.ProbeResult(backend='occt', mode='native', available=True,
                                native_versions=(records.NativeVersion(name='cadquery', version='2.6.1'),
                                                 records.NativeVersion(name='OCP', version='7.8.1')))
    lock_ = records.execution_lock_v0_2(compiled_.ir, records.backend_lock(desc, probe))
    names = ('brief.json', 'selected_spec.json', 'model.py', 'model.step', 'preview.glb',
             'attempts.json', 'report.json', 'report.md')
    bundle_ = BundleIdentity(payloads=tuple(ArtifactIdentity(path=n, sha256=records.H, bytes=10) for n in names),
                             manifest_sha256=records.H, manifest_bytes=10, zip_sha256=records.H, zip_bytes=10,
                             stored_bytes=200)
    return lock_, bundle_


# The killed service. It drives the ordinary route (land 8 mm, stage a 7.25 mm candidate, grade it) and blocks at
# the requested point after writing ready.json; it never exits by itself.
CHILD = r'''
import asyncio, contextvars, json, os, sys, threading, time
from pathlib import Path

import pytest

scenario, root = sys.argv[1], Path(sys.argv[2])
import tests.test_wide_beam_attempts as twba
from tests.test_wide_hard_kill import OWNER, FileHost, lock_and_bundle

twba.HostStore = lambda: FileHost(root / 'state.sqlite3')
lock, bundle = lock_and_bundle()
w = twba.World(root, pytest.MonkeyPatch(), lock, bundle)
base = w.land(1)
assert base.state == 'published', base
rid = w.candidate(2, base.revision_id)
attempt_id = w.attempt(rid).attempt_id
w.svc.jobs.process_owner = OWNER


def ready(**extra):
    info = dict(program_id=w.pid, base=base.revision_id, rid=rid, attempt_id=attempt_id, pid=os.getpid(),
                attempt_state=w.attempt(rid).state, **extra)
    scratch = sorted(str(p) for p in (root / 'work').rglob('*'))
    info['scratch'] = scratch
    temporary = root / 'ready.tmp'
    temporary.write_text(json.dumps(info))
    os.replace(temporary, root / 'ready.json')
    while True:
        time.sleep(60)


if scenario == 'score':
    w.grader.on_score = lambda order: ready()
elif scenario == 'score_tree':
    def on_score(order):
        from process_runner import ProcessRunner
        pidfile = root / 'solver.pid'
        code = ('import os, pathlib, time; pathlib.Path(%r).write_text(str(os.getpid())); time.sleep(600)'
                % str(pidfile))

        async def solve():
            await ProcessRunner(max_processes=1, timeout=600, memory_mb=512).run([sys.executable, '-c', code])
        # copy_context: the solver inherits process_owner exactly as a native grade would.
        context = contextvars.copy_context()
        threading.Thread(target=context.run, args=(lambda: asyncio.run(solve()),), daemon=True).start()
        for _ in range(3000):
            if pidfile.exists() and pidfile.read_text():
                break
            time.sleep(0.01)
        ready(solver_pid=int(pidfile.read_text()))
    w.grader.on_score = on_score
elif scenario == 'archive':
    original = w.archive.seal

    def seal(location, directory):
        identity = original(location, directory)
        ready(location=identity.location)
    w.archive.seal = seal
elif scenario == 'cancel':
    def on_score(order):
        result = w.svc._cancel_sync(rid, client=twba.CLIENT)
        ready(cancel_state=result.state)
    w.grader.on_score = on_score
else:
    raise SystemExit('unknown scenario ' + scenario)

w.grade(rid)
(root / 'returned').write_text('grading returned without being killed')
sys.exit(3)
'''


def _alive(pid: int) -> bool:
    if os.name != 'posix':
        return False
    try:
        return Path(f'/proc/{pid}/stat').read_text().split(') ', 1)[1][0] != 'Z'
    except (FileNotFoundError, IndexError):
        return False


def _wait_dead(pid: int, seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.02)
    return not _alive(pid)


def _hard_kill_at(tmp_path: Path, scenario: str) -> dict:
    """Run CHILD until it reports ready, then kill it without warning. Returns ready.json."""
    state = tmp_path / 'state'
    state.mkdir()
    script = tmp_path / 'killed_service.py'
    script.write_text(CHILD, encoding='utf-8')
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT / 'backend'), str(ROOT)]))
    with (tmp_path / 'child.err').open('wb') as err:
        process = subprocess.Popen([sys.executable, str(script), scenario, str(state)], cwd=str(ROOT), env=env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)
        try:
            deadline = time.monotonic() + 120
            while not (state / 'ready.json').exists():
                if process.poll() is not None or time.monotonic() > deadline:
                    raise AssertionError('killed service never reached the kill point: '
                                         + (tmp_path / 'child.err').read_text(errors='replace'))
                time.sleep(0.02)
            info = json.loads((state / 'ready.json').read_text())
            assert process.poll() is None, 'service exited before the kill'
        finally:
            process.kill()  # SIGKILL / TerminateProcess: no finally blocks, no atexit, no cleanup in the child
            process.wait(timeout=60)
    assert process.returncode != 0
    assert not (state / 'returned').exists()
    info['state'] = state
    return info


def _restart(state: Path, monkeypatch, lock_, bundle_, program_id: str) -> World:
    """Reopen the killed service's database and files; RevisionService's constructor runs recovery."""
    w = World.__new__(World)
    w.tmp, w.bundle, w.lock = state, bundle_, lock_
    w.wlock = type(lock_).model_validate(dict(lock_.model_dump(), capability_id=wba.WIDE_BEAM_CAPABILITY))
    w.grader, w.host, w.clock = FixtureGrader(), FileHost(state / 'state.sqlite3'), Clock()
    w.runs, w.steps = {}, {}
    for n, thickness in ((1, '8'), (2, '7.25')):  # exactly what CHILD built; job bytes are deterministic
        job, data = hexid(0x1000 + n), step_bytes(thickness)
        w.steps[job] = data
        w.runs[job] = SimpleNamespace(job_id=job, lifecycle=Lifecycle.COMPLETED, outcome=GEOMETRY_BUILT,
                                      bundle=bundle_with(bundle_, data, wide=True), brief_sha256=records.H,
                                      fixed_requirements_sha256=records.H)
    monkeypatch.setattr(transactions, 'parse_run', lambda value: w.runs[value])
    w.pub = SimpleNamespace(quick_check=lambda job, b: None, expires_at=lambda job: 1e12,
                            validate=lambda job, b: None, lease=w.lease, open_lease=w.open_lease)
    w.archive = wba.DirectoryArchive(state / 'archive')
    w.wide = True
    w.pid = program_id
    w.start()
    return w


def _revision(w, rid):
    return w.svc.view(rid, client=CLIENT).revision


def _assert_head_kept(w, base, rid):
    assert w.head() == base
    with w.svc.open_artifact(base, 'step', client=CLIENT).file as step:
        assert sha(step.read()) == sha(w.steps[hexid(0x1001)])
    with pytest.raises(KeyError):
        w.svc.open_artifact(rid, 'step', client=CLIENT)
    assert 'published' not in w.events(rid)


def _assert_only_base_archive(w, base):
    """The published base keeps its intact evidence; no other archive (orphan or refused) remains."""
    kept = w.attempt(base).archive
    assert w.archive.locations() == [kept.location]
    assert w.archive.validate(kept) is None


def _work_entries(state: Path):
    work = state / 'work'
    return sorted(work.iterdir()) if work.is_dir() else []


# ---------------------------------------------------------------- hard kill: recovery is real, not simulated

@pytest.mark.parametrize('scenario', ['score', 'archive'])
def test_hard_kill_inside_grading_recovers_as_interrupted_without_grading(tmp_path, monkeypatch, scenario):
    lock_, bundle_ = lock_and_bundle()
    info = _hard_kill_at(tmp_path, scenario)
    state, rid, base = info['state'], info['rid'], info['base']
    expected = {'score': 'dispatched', 'archive': 'graded'}[scenario]
    assert info['attempt_state'] == expected
    assert info['scratch'], 'the killed grade left no scratch, so reclamation would be vacuous'
    if scenario == 'archive':  # sealed on disk, but the killed process never recorded it
        assert info['attempt_id'] in wba.DirectoryArchive(state / 'archive').locations()

    w = _restart(state, monkeypatch, lock_, bundle_, info['program_id'])
    attempt = w.attempt(rid)
    assert (attempt.state, attempt.reason) == ('interrupted', 'interrupted_' + expected)
    assert attempt.archive is None and attempt.audit is None
    outcome = _revision(w, rid)
    assert (outcome.state, outcome.reason) == ('failed', 'wide_beam_interrupted')
    assert _work_entries(state) == []                       # scratch reclaimed
    _assert_only_base_archive(w, base)                      # sealed-then-killed archive discarded
    assert w.grader.calls == []                             # recovery never grades
    _assert_head_kept(w, base, rid)

    events = w.events(rid)
    w.host.close()
    again = _restart(state, monkeypatch, lock_, bundle_, info['program_id'])  # a second restart is a no-op
    assert again.events(rid) == events and events.count('interrupted') == 1
    assert again.grader.calls == []
    again.host.close()


def test_hard_kill_after_durable_cancel_keeps_cancel_and_reclaims_scratch(tmp_path, monkeypatch):
    lock_, bundle_ = lock_and_bundle()
    info = _hard_kill_at(tmp_path, 'cancel')
    state, rid, base = info['state'], info['rid'], info['base']
    assert info['cancel_state'] == 'cancelled' and info['attempt_state'] == 'cancelled'
    assert info['scratch']

    w = _restart(state, monkeypatch, lock_, bundle_, info['program_id'])
    attempt = w.attempt(rid)
    assert attempt.state == 'cancelled' and attempt.grade is None and attempt.archive is None
    assert 'graded' not in w.events(rid) and 'completed' not in w.events(rid)
    assert (_revision(w, rid).state, _revision(w, rid).reason) == ('cancelled', 'cancelled')
    assert _work_entries(state) == []
    _assert_only_base_archive(w, base)
    assert w.grader.calls == []
    _assert_head_kept(w, base, rid)
    w.host.close()


@_posix_proc
def test_hard_kill_orphans_solver_until_owner_recovery_reaps_it(tmp_path, monkeypatch):
    """The killed service cannot reap its solver session. Startup owner recovery (as JobController runs it) must."""
    from process_runner import recover_process_owner

    lock_, bundle_ = lock_and_bundle()
    info = _hard_kill_at(tmp_path, 'score_tree')
    solver = info['solver_pid']
    try:
        assert _alive(solver), 'solver died with the service, so the orphan path was not exercised'
        environ = Path(f'/proc/{solver}/environ').read_bytes().split(b'\0')
        assert b'MIRUM_ENGINEERING_OWNER=' + OWNER.encode() in environ
        recover_process_owner(OWNER)
        assert _wait_dead(solver), f'solver {solver} survived owner recovery'
    finally:
        if _alive(solver):
            os.kill(solver, 9)

    w = _restart(info['state'], monkeypatch, lock_, bundle_, info['program_id'])
    assert (w.attempt(info['rid']).state, _revision(w, info['rid']).reason) == ('interrupted', 'wide_beam_interrupted')
    assert _work_entries(info['state']) == []
    _assert_head_kept(w, info['base'], info['rid'])
    w.host.close()


# ---------------------------------------------------------------- resource report on the product grade path

def _reports(caplog):
    return [json.loads(r.getMessage().split(' ', 1)[1]) for r in caplog.records
            if r.name == RESOURCE_LOGGER and r.getMessage().startswith('wide_beam_resources ')]


def test_grade_logs_one_report_with_every_stage(world, caplog):
    w = world()
    rid = w.candidate(1)
    with caplog.at_level(logging.INFO, logger=RESOURCE_LOGGER):
        w.grade(rid)
    [report] = _reports(caplog)
    attempt = w.attempt(rid)
    assert (report['attempt_id'], report['revision_id'], report['job_id']) == (attempt.attempt_id, rid,
                                                                             attempt.job_id)
    assert (report['state'], report['grade_outcome'], report['native_slot_busy']) == ('complete', 'graded', False)
    assert [row['stage'] for row in report['stages']] == ['read_step', 'grade', 'score', 'audit', 'archive',
                                                          'cleanup']
    assert all(row['wall_seconds'] >= 0 for row in report['stages'])
    assert report['budget_seconds'] == 420 and report['budget_remaining_seconds'] <= 420
    assert report['archive_bytes'] == attempt.archive.bytes > 0
    assert report['archive_used_bytes_after_cleanup'] >= report['archive_bytes']
    assert report['bundle_bytes'] == w.runs[attempt.job_id].bundle.stored_bytes
    assert report['peak_scratch_bytes_sampled'] >= len(w.steps[attempt.job_id])
    assert report['scratch_bytes_after_cleanup'] == 0
    assert report['admission_age_seconds'] == 0
    assert w.svc.last_resource_error is None


def test_busy_native_slot_is_reported_and_never_scored(world, caplog):
    from engineering.admission import native_slot
    w = world()
    rid = w.candidate(1)
    owner = object()
    native_slot.claim(owner)
    try:
        with caplog.at_level(logging.INFO, logger=RESOURCE_LOGGER):
            w.grade(rid)
    finally:
        native_slot.release(owner)
    [report] = _reports(caplog)
    assert (report['state'], report['reason']) == ('failed', 'native_capacity_busy')
    assert report['native_slot_busy'] is True and report['grade_outcome'] == 'native_capacity_busy'
    assert [row['stage'] for row in report['stages']] == ['read_step']
    assert not w.grader.calls


def test_expired_admission_reports_without_any_worker_stage(world, caplog):
    w = world()
    rid = w.candidate(1)
    w.clock.t += 421
    with caplog.at_level(logging.INFO, logger=RESOURCE_LOGGER):
        w.grade(rid)
    [report] = _reports(caplog)
    assert report['grade_outcome'] == 'deadline_before_grade' and report['admission_age_seconds'] == 421
    assert [row['stage'] for row in report['stages']] == ['read_step']
    assert not w.grader.calls


def test_cancel_during_score_report_shows_cancelled_and_clean_scratch(world, caplog):
    w = world()
    rid = w.candidate(1)
    w.grader.on_score = lambda order: w.svc._cancel_sync(rid, client=CLIENT)
    with caplog.at_level(logging.INFO, logger=RESOURCE_LOGGER):
        w.grade(rid)
    [report] = _reports(caplog)
    assert report['state'] == 'cancelled' and report['archive_bytes'] is None
    stages = [row['stage'] for row in report['stages']]
    assert 'archive' not in stages and 'audit' not in stages and stages[-1] == 'cleanup'
    assert report['scratch_bytes_after_cleanup'] == 0
    assert not list((w.tmp / 'work').glob('*/*'))


def test_broken_resource_report_never_changes_the_grade(world, monkeypatch):
    from engineering.program import wide_beam_resources as wbr
    original = wbr.AttemptResources.finish

    def broken(self, **result):
        original(self, **result)  # stop the sampler first; then the log sink fails
        raise RuntimeError('log sink unavailable')

    monkeypatch.setattr(wbr.AttemptResources, 'finish', broken)
    w = world()
    rid = w.candidate(1)
    w.grade(rid)
    assert w.attempt(rid).state == 'complete'
    assert isinstance(w.svc.last_resource_error, RuntimeError)
    assert w.svc.settle(rid).state == 'published'


@_posix_proc
def test_worker_processes_are_sampled_and_none_survive_cleanup(world, caplog):
    """Real child process under ProcessRunner inside the score stage (synthetic grade, real process accounting)."""
    import asyncio
    from process_runner import ProcessRunner

    w = world()
    rid = w.candidate(1)
    burn = 'import time\nend = time.process_time() + 0.6\nwhile time.process_time() < end: pass\n'

    def on_score(order):
        result = asyncio.run(ProcessRunner(max_processes=1, timeout=30, memory_mb=512).run(
            [sys.executable, '-c', burn]))
        assert result['returncode'] == 0, result

    w.grader.on_score = on_score
    with caplog.at_level(logging.INFO, logger=RESOURCE_LOGGER):
        w.grade(rid)
    [report] = _reports(caplog)
    score = next(row for row in report['stages'] if row['stage'] == 'score')
    assert score['worker_processes_sampled'] >= 1
    assert score['peak_worker_rss_bytes_sampled'] > 0
    assert score['worker_cpu_seconds_sampled'] is not None
    assert score['owned_processes_after_cleanup'] == 0
    assert w.attempt(rid).state == 'complete'
