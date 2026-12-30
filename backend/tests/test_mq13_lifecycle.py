"""H3 lifecycle fault injection with synthetic grades and local storage."""
import asyncio
import dataclasses
import json
import os
import pathlib
import secrets
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import process_runner
from engineering.contracts import Lifecycle
from engineering.jobs import JobController
from engineering.program import wide_beam_attempts as wba
from engineering.program import wide_beam_resources
from engineering.program.transactions import _await_owned
from engineering.program.wide_beam_attempts import CliGrader
from tests.test_wide_beam_attempts import (  # noqa: F401
    CLIENT, GEOMETRY_BUILT, H, bundle, bundle_with, compiled, configure_run, digest_doc, hexid, lock, sha, step_bytes,
    world)
from tests.test_wide_delivered_product import native_versions, store  # noqa: F401  (fixtures)

_REAL_PIDFDS = (os.name == 'posix' and process_runner._pidfds_available()
                and process_runner._same_pid_namespace())
real_kernel = pytest.mark.skipif(not _REAL_PIDFDS, reason='needs Linux pidfds and /proc in this PID namespace')


@pytest.fixture
def proc_mount(monkeypatch):
    read, text = pathlib.Path.read_bytes, pathlib.Path.read_text
    proc = pathlib.Path('/proc')

    def mount(option='hidepid=0', namespace=None):
        pids = str(os.getpid()) if namespace is None else namespace

        def status(path):
            if path == proc / 'self' / 'status':
                return f'NSpid:\t{pids}\n'.encode()
            return read(path)

        def mountinfo(path, *args, **kwargs):
            if path == proc / 'self' / 'mountinfo':
                return f'24 16 0:20 / /proc rw,nosuid - proc proc rw,{option}\n'
            return text(path, *args, **kwargs)

        monkeypatch.setattr(pathlib.Path, 'read_bytes', status)
        monkeypatch.setattr(pathlib.Path, 'read_text', mountinfo)

    return mount


def capture_archive(w, monkeypatch):
    captured = {}
    w.svc.publication_archive = SimpleNamespace(
        save=lambda revision, *_args: captured.update({revision.revision_id: revision}),
        discard=lambda revision: captured.pop(revision.revision_id, None))
    monkeypatch.setattr(w.svc, '_verified_publication', lambda *_args: (None, 'verified'))
    monkeypatch.setattr('engineering.program.transactions.evidence_sha256', lambda evidence: evidence)
    return captured


def test_close_serializes_with_commit_after_final_shutdown_check(world, monkeypatch):
    w = world()
    rid = w.candidate(1, thickness='8')
    w.grade(rid)
    captured = capture_archive(w, monkeypatch)
    ready, release = threading.Event(), threading.Event()
    committing = False
    transaction = w.host.transaction

    @contextmanager
    def delayed_commit():
        with transaction() as db:
            yield db
            if committing and not ready.is_set():
                ready.set()
                assert release.wait(5)

    def before_commit(point):
        nonlocal committing
        committing = point == 'before_settle_commit'

    async def job_done(_job):
        pass

    w.svc.jobs.wait = job_done
    monkeypatch.setattr(w.host, 'transaction', delayed_commit)
    monkeypatch.setattr(w.svc, '_crash_point', before_commit)

    async def run():
        w.svc._own_settle(rid, w.attempt(rid).job_id)
        assert await asyncio.to_thread(ready.wait, 5)
        close_entered = asyncio.Event()

        async def close():
            close_entered.set()
            await w.svc.close()

        closing = asyncio.create_task(close())
        try:
            await close_entered.wait()
            assert not w.svc._closing
            assert not closing.done()
        finally:
            release.set()
            await closing

    asyncio.run(run())
    assert w.head() == rid
    assert captured[rid].state == 'published'
    assert w.events(rid).count('published') == 1


@pytest.mark.parametrize('action', ['settle', 'close'])
def test_active_step_reader_is_owned(world, monkeypatch, action):
    w = world()
    rid = w.candidate(1, thickness='8')
    entered, release, lease_closed = (threading.Event() for _ in range(3))
    lease = w.pub.lease

    @contextmanager
    def blocked_lease(*args, **kwargs):
        with lease(*args, **kwargs) as download:
            entered.set()
            assert release.wait(5)
            yield download
        lease_closed.set()

    async def job_done(_job):
        pass

    w.svc.jobs.wait = job_done
    monkeypatch.setattr(w.pub, 'lease', blocked_lease)

    async def run():
        w.svc._own_settle(rid, w.attempt(rid).job_id)
        assert await asyncio.to_thread(entered.wait, 5)
        closing = None
        try:
            if action == 'settle':
                assert w.svc.settle(rid).state == 'running'
            else:
                closing = asyncio.create_task(w.svc.close())
                for _ in range(8):
                    await asyncio.sleep(0)
                assert not closing.done()
        finally:
            release.set()
            if closing is not None:
                await closing
            else:
                await w.svc.wait(rid)
        assert lease_closed.is_set()

    asyncio.run(run())
    assert w.head() == (rid if action == 'settle' else None)


def test_close_drains_in_flight_admission_before_returning(world, monkeypatch):
    w = world()
    rev = w.stage(1)
    rid = rev.revision_id
    w.select(rid, '8')
    brief, _ = configure_run(w, monkeypatch, rev)
    entered, release = threading.Event(), threading.Event()
    cancelled, drained = [], []
    admit = w.svc.jobs.admit
    w.svc.jobs.cancel = cancelled.append

    async def wait(job):
        drained.append(job)

    def delayed_admit(*args, **kwargs):
        admitted = admit(*args, **kwargs)
        entered.set()
        assert release.wait(5)
        return admitted

    w.svc.jobs.wait = wait
    w.svc.jobs.admit = delayed_admit

    async def run():
        pending = asyncio.create_task(w.svc.run(rid, brief, client=CLIENT))
        assert await asyncio.to_thread(entered.wait, 5)
        closing = asyncio.create_task(w.svc.close())
        try:
            for _ in range(8):
                await asyncio.sleep(0)
            assert not closing.done()
        finally:
            release.set()
            await closing
            await asyncio.gather(pending, return_exceptions=True)

    asyncio.run(run())
    assert cancelled == drained and len(drained) == 1
    with w.host.transaction() as db:
        assert w.rs.get(db, rid)[0].state == 'staged'
    assert not w.grader.calls


@pytest.mark.parametrize('failure', ['transaction', 'reap'])
def test_executor_drains_after_cancellation_bookkeeping_raises(world, monkeypatch, failure):
    w = world()
    rid = w.candidate(1, thickness='8')
    attempt = w.attempt(rid)
    with w.host.transaction() as db:
        job_id = w.rs.get(db, rid)[0].job_id
    entered, release = threading.Event(), threading.Event()
    score = w.grader.score
    transaction = w.host.transaction
    failing = False

    def block(*args):
        entered.set()
        assert release.wait(5)
        return score(*args)

    def broken():
        raise RuntimeError('cancellation bookkeeping failed')

    def maybe_broken():
        if failing and threading.current_thread() is threading.main_thread():
            broken()
        return transaction()

    monkeypatch.setattr(w.grader, 'score', block)
    if failure == 'transaction':
        monkeypatch.setattr(w.host, 'transaction', maybe_broken)
    else:
        monkeypatch.setattr(w.attempts, 'reap', lambda _rid, **_kwargs: broken())

    async def run():
        nonlocal failing
        task = asyncio.create_task(w.attempts.execute(attempt.attempt_id, w.steps[job_id], job_id=job_id))
        assert await asyncio.to_thread(entered.wait, 5)
        try:
            failing = True
            for _ in range(2):
                task.cancel()
                await asyncio.sleep(0)
            assert not task.done()
        finally:
            failing = False
            release.set()
            with pytest.raises(RuntimeError, match='cancellation bookkeeping failed'):
                await task
        assert attempt.attempt_id not in w.attempts._workers

    asyncio.run(run())


@pytest.mark.parametrize('archive', [False, True])
def test_settle_revalidates_attempt_completed_after_validation_snapshot(world, monkeypatch, archive):
    w = world()
    rid = w.candidate(1, thickness='8')
    if archive:
        capture_archive(w, monkeypatch)
    validate = w.svc._validated_attempt
    interleaved = False

    def complete_after_validation(revision_id):
        nonlocal interleaved
        snapshot = validate(revision_id)
        if not interleaved:
            interleaved = True
            w.grade(rid)
            assert w.attempt(rid).state == 'complete'
        return snapshot

    monkeypatch.setattr(w.svc, '_validated_attempt', complete_after_validation)
    assert w.svc.settle(rid).state == 'published'
    assert interleaved


@pytest.mark.parametrize('phase', ['save', 'rollback', 'after_commit'])
def test_prospective_capture_is_reconciled_on_error(world, monkeypatch, phase):
    w = world()
    rid = w.candidate(1, thickness='8')
    w.grade(rid)
    capture = capture_archive(w, monkeypatch)
    save, settle = w.svc.publication_archive.save, w.svc._settle

    def interrupted():
        raise RuntimeError('archive settlement interrupted')

    if phase == 'save':
        def save_then_fail(*args):
            save(*args)
            interrupted()

        monkeypatch.setattr(w.svc.publication_archive, 'save', save_then_fail)
    elif phase == 'rollback':
        monkeypatch.setattr(w.svc, '_crash_point', lambda _point: interrupted())
    else:
        def settle_then_fail(*args, **kwargs):
            assert settle(*args, **kwargs).state == 'published'
            interrupted()

        monkeypatch.setattr(w.svc, '_settle', settle_then_fail)
    with pytest.raises(RuntimeError, match='archive settlement interrupted'):
        w.svc.settle(rid)
    assert (rid in capture) == (phase == 'after_commit')
    assert w.head() == (rid if phase == 'after_commit' else None)
    assert w.archive.validate(w.attempt(rid).archive) is None


def test_recovery_uses_stable_handle_when_matched_pid_is_reused(monkeypatch, proc_mount):
    proc_mount()
    owner, pid = 'a' * 32, 424241
    proc = pathlib.Path('/proc')
    endpoint = proc / str(pid) / 'environ'
    environment = f'MIRUM_ENGINEERING_OWNER={owner}\0'.encode()
    bare_signals, handle_signals, opened, closed = [], [], [], []
    read_bytes = pathlib.Path.read_bytes
    iterdir = pathlib.Path.iterdir

    def read(path):
        nonlocal environment
        if path == endpoint:
            initial = environment
            environment = b'UNRELATED=1\0'
            return initial
        return read_bytes(path)

    monkeypatch.setattr(pathlib.Path, 'read_bytes', read)
    monkeypatch.setattr(pathlib.Path, 'iterdir', lambda p: iter([endpoint.parent]) if p == proc else iterdir(p))
    monkeypatch.setattr(os, 'getpgid', lambda child: child, raising=False)
    monkeypatch.setattr(os, 'getpgrp', lambda: 1, raising=False)
    monkeypatch.setattr(os, 'killpg', lambda child, sig: bare_signals.append(child), raising=False)
    monkeypatch.setattr(os, 'kill', lambda child, sig: bare_signals.append(child))
    monkeypatch.setattr(signal, 'SIGKILL', 9, raising=False)
    def open_handle(child):
        opened.append(child)
        return 101

    monkeypatch.setattr(os, 'pidfd_open', open_handle, raising=False)
    monkeypatch.setattr(os, 'close', closed.append)
    monkeypatch.setattr(signal, 'pidfd_send_signal', lambda fd, sig: handle_signals.append(fd), raising=False)

    process_runner.recover_process_owner(owner)

    assert bare_signals == handle_signals == []
    assert opened == [pid] and closed == [101]


@pytest.mark.parametrize('option', ['hidepid=1', 'hidepid=2', 'hidepid=invisible', 'hidepid=ptraceable'])
def test_recovery_cannot_verify_an_empty_restricted_proc(monkeypatch, proc_mount, option):
    proc_mount(option)
    proc = pathlib.Path('/proc')
    iterdir = pathlib.Path.iterdir
    monkeypatch.setattr(pathlib.Path, 'iterdir', lambda p: iter(()) if p == proc else iterdir(p))
    assert process_runner.recover_process_owner('a' * 32) == process_runner.UNVERIFIABLE


def test_cli_brief_subprocess_inherits_owner_and_is_cancelled_by_attempt(world):
    w = world()
    rid = w.candidate(1, thickness='8')
    owner = 'a' * 32
    w.svc.jobs.process_owner = owner
    script = (
        'import os, pathlib, sys, time; '
        'pathlib.Path(sys.argv[1]).write_text(os.getenv("MIRUM_ENGINEERING_OWNER", "")); '
        'time.sleep(15)'
    )
    ready = w.tmp / 'cli-ready'
    w.attempts.grader = CliGrader(command=[sys.executable, '-c', script, str(ready)], timeout_s=3)
    w.attempts.grader.env = {key: value for key, value in os.environ.items()
                             if key not in ('MIRUM_ENGINEERING_OWNER', 'MIRUM_PROCESS_TOKEN')}

    async def run():
        grading = asyncio.create_task(w.svc._grade_wide_beam(rid))
        try:
            async def wait_for_brief():
                while not ready.is_file():
                    await asyncio.sleep(0.01)

            await asyncio.wait_for(wait_for_brief(), 2)
            await w.svc.cancel(rid, client=CLIENT)
            await asyncio.wait_for(asyncio.shield(grading), 1)
        finally:
            await asyncio.gather(grading, return_exceptions=True)

    asyncio.run(run())
    assert ready.read_text() == owner
    assert w.attempt(rid).state == 'cancelled'


def test_audited_archive_without_receipt_contract_fails_closed(world):
    w = world()
    rid = w.candidate(1, thickness='8')
    w.grade(rid)
    w.attempts.archive = SimpleNamespace(root=w.archive.root, check=w.archive.check, validate=w.archive.validate)
    result = w.svc.settle(rid)
    assert result.reason == 'wide_beam_archive_invalid'
    assert w.head() is None


@pytest.mark.parametrize('phase', ['capture', 'commit'])
def test_shutdown_defers_publication_to_recovery(world, monkeypatch, phase):
    w = world()
    prior = w.land(1)
    rid = w.candidate(2, prior.revision_id)
    w.grade(rid)
    started, release = threading.Event(), threading.Event()
    captured = {}

    def block():
        started.set()
        assert release.wait(5)

    def save(revision, *_args):
        captured[revision.revision_id] = revision.bundle
        if phase == 'capture':
            block()

    def before_commit(point):
        if phase == 'commit' and point == 'before_settle_commit':
            block()

    async def job_done(_job):
        pass

    w.svc.jobs.wait = job_done
    w.svc.publication_archive = SimpleNamespace(
        save=save, discard=lambda revision: captured.pop(revision.revision_id, None))
    monkeypatch.setattr(w.svc, '_crash_point', before_commit)
    monkeypatch.setattr(w.svc, '_verified_publication', lambda *_args: (None, 'verified'))
    monkeypatch.setattr('engineering.program.transactions.evidence_sha256', lambda evidence: evidence)

    async def stop_during_save():
        w.svc._own_settle(rid, w.attempt(rid).job_id)
        try:
            assert await asyncio.to_thread(started.wait, 5)
            closing = asyncio.create_task(w.svc.close())
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            closing_again = asyncio.create_task(w.svc.close())
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert not closing.done()
            assert not closing_again.done()
        finally:
            release.set()
        await asyncio.gather(closing, closing_again)

    asyncio.run(stop_during_save())
    assert w.head() == prior.revision_id
    assert w.svc.current(w.pid, client=CLIENT).revision.bundle == prior.bundle
    assert w.attempt(rid).state == 'complete'
    assert 'published' not in w.events(rid)
    assert rid not in captured
    calls = list(w.grader.calls)
    w.start()
    assert w.head() == rid
    assert w.events(rid).count('published') == 1
    assert w.grader.calls == calls


@pytest.mark.parametrize('recovery', [False, True])
def test_foreign_archive_cannot_settle_another_attempt(world, recovery):
    w = world()
    prior = w.land(1)
    rid = w.candidate(2, prior.revision_id, thickness='8')
    w.grade(rid)
    attempt = w.attempt(rid)
    substituted = dataclasses.replace(attempt, archive=w.attempt(prior.revision_id).archive)
    with w.host.transaction() as db:
        db.execute('UPDATE wide_beam_attempts SET record=? WHERE id=?',
                   (json.dumps(substituted.to_dict()), attempt.attempt_id))
    if recovery:
        w.start()
    else:
        w.svc.settle(rid)
    assert w.head() == prior.revision_id
    assert w.attempt(rid).state == 'failed'
    assert w.archive.validate(substituted.archive) is None


def test_resealed_archive_must_contain_the_audited_receipt(world):
    w = world()
    prior = w.land(1)
    rid = w.candidate(2, prior.revision_id, thickness='8')
    w.grade(rid)
    attempt = w.attempt(rid)
    other_archive = w.archive.root / w.attempt(prior.revision_id).archive.location
    source = w.tmp / 'copied'
    source.mkdir()
    for path in other_archive.iterdir():
        if path.name != 'manifest.json':
            (source / path.name).write_bytes(path.read_bytes())
    w.archive.discard(attempt.attempt_id)
    resealed = w.archive.seal(attempt.attempt_id, source)
    with w.host.transaction() as db:
        db.execute('UPDATE wide_beam_attempts SET record=? WHERE id=?',
                   (json.dumps(dataclasses.replace(attempt, archive=resealed).to_dict()), attempt.attempt_id))
    assert w.archive.validate(resealed) is None
    w.svc.settle(rid)
    assert w.head() == prior.revision_id
    assert w.attempt(rid).state == 'failed'


def test_archive_rejects_raw_bytes_replaced_after_audit(world, monkeypatch):
    w = world()
    prior = w.land(1)
    rid = w.candidate(2, prior.revision_id)
    original_score, original_verify, original_seal = w.grader.score, w.grader.verify, w.archive.seal

    def score(order, step, out):
        receipt = original_score(order, step, out)
        receipt.pop('receipt_sha256')
        receipt['worker_log'] = {'path': 'worker.log', 'sha256': sha((out / 'worker.log').read_bytes())}
        receipt['receipt_sha256'] = digest_doc(receipt)
        (out / 'receipt.json').write_text(json.dumps(receipt), encoding='utf-8')
        return receipt

    def verify(step, receipt, artifacts):
        log = json.loads(receipt.read_bytes())['worker_log']
        assert sha((artifacts / log['path']).read_bytes()) == log['sha256']
        return original_verify(step, receipt, artifacts)

    def seal(location, directory):
        (directory / 'worker.log').write_bytes(b'replacement after raw audit')
        return original_seal(location, directory)

    monkeypatch.setattr(w.grader, 'score', score)
    monkeypatch.setattr(w.grader, 'verify', verify)
    monkeypatch.setattr(w.archive, 'seal', seal)
    w.grade(rid)
    attempt = w.attempt(rid)
    assert attempt.audit.ok
    assert w.archive.validate(attempt.archive) is None
    w.svc.settle(rid)
    assert w.head() == prior.revision_id
    assert w.attempt(rid).state == 'failed'


@pytest.mark.parametrize('committed', [False, True])
def test_interrupted_completion_keeps_only_referenced_archive(world, monkeypatch, committed):
    w = world()
    prior = w.land(1)
    used = w.archive.used_bytes()
    rid = w.candidate(2, prior.revision_id)
    complete = w.attempts.record_completion

    def interrupted(order, audit, archive):
        assert w.archive.validate(archive) is None
        if committed:
            assert complete(order, audit, archive).state == 'complete'
        raise RuntimeError('completion interrupted')

    def crashed(*_args, **_kwargs):
        raise RuntimeError('process crashed before the stage diagnostic')

    monkeypatch.setattr(w.attempts, 'record_completion', interrupted)
    # A crash cannot write the in-process diagnostic, so the original failure propagates to recovery.
    monkeypatch.setattr(w.attempts, 'record_stage_failure', crashed)
    with pytest.raises(RuntimeError, match='completion interrupted'):
        w.grade(rid)
    assert w.head() == prior.revision_id
    if committed:
        assert w.attempt(rid).state == 'complete'
        assert w.archive.validate(w.attempt(rid).archive) is None
    else:
        assert w.attempt(rid).state == 'graded'
        assert w.archive.used_bytes() == used
    w.start()
    assert w.attempt(rid).state == ('published' if committed else 'interrupted')
    assert w.head() == (rid if committed else prior.revision_id)


def test_incomplete_process_scan_sweeps_visible_process_and_retains_owner(monkeypatch, proc_mount):
    proc_mount()
    owner = 'a' * 32
    token = 'b' * 32
    proc = pathlib.Path('/proc')
    blocked, visible = proc / '424241', proc / '424242'
    unreadable, alive = True, True
    original_iterdir = pathlib.Path.iterdir
    original_read = pathlib.Path.read_bytes

    def iterdir(path):
        if path == proc:
            return iter([blocked, visible] if alive else [blocked])
        return original_iterdir(path)

    def read(path):
        if path == blocked / 'environ':
            if unreadable:
                raise PermissionError('process environment unreadable')
            raise FileNotFoundError('process gone')
        if path == blocked / 'status':
            uid = getattr(os, 'geteuid', lambda: 0)()
            return f'Uid:\t{uid}\t{uid}\t{uid}\t{uid}\n'.encode()
        if path == visible / 'environ':
            return f'MIRUM_ENGINEERING_OWNER={owner}\0MIRUM_PROCESS_TOKEN={token}\0'.encode()
        return original_read(path)

    def kill(fd, sig):
        nonlocal alive
        assert (fd, sig) == (int(visible.name), signal.SIGKILL)
        alive = False

    monkeypatch.setattr(pathlib.Path, 'iterdir', iterdir)
    monkeypatch.setattr(pathlib.Path, 'read_bytes', read)
    monkeypatch.setattr(os, 'pidfd_open', lambda pid: pid, raising=False)
    monkeypatch.setattr(os, 'close', lambda fd: None)
    monkeypatch.setattr(signal, 'SIGKILL', 9, raising=False)
    monkeypatch.setattr(signal, 'pidfd_send_signal', kill, raising=False)
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT)')
        db.execute("INSERT INTO metadata VALUES('process_owner', ?)", (owner,))
        controller = object.__new__(JobController)
        controller.store = SimpleNamespace(transaction=lambda: db)
        controller._recover_workers()
        assert not alive
        key = 'unverified_owner:' + owner
        assert db.execute('SELECT value FROM metadata WHERE key=?', (key,)).fetchone() == (owner,)
        sample = wide_beam_resources._ProcessSample()
        sample.observe(token, 'reaped')
        assert sample.report()['owned_processes_after_cleanup'] is None
        assert sample.report()['cleanup_unverifiable']
        unreadable = False
        controller._recover_workers()
        assert db.execute('SELECT value FROM metadata WHERE key=?', (key,)).fetchone() is None


# ---------------------------------------------------------------- R14: child env, ownership and races

def test_cli_grader_default_env_excludes_parent_secrets(monkeypatch):
    monkeypatch.setenv('GEMINI_API_KEY_HEAVY', 'parent-secret-value')
    monkeypatch.setenv('DATABASE_URL', 'postgres://user:parent-secret@host/db')
    monkeypatch.setenv('PYTHONHASHSEED', '0')
    script = 'import json, os; print(json.dumps(dict(os.environ)))'
    spawned = _record_popen_env(monkeypatch)
    grader = CliGrader(command=[sys.executable, '-c', script], timeout_s=30)
    if os.name == 'posix':
        code, out, _err = grader._run('a' * 32, [])
        child = json.loads(out)
        assert code == 0
        assert 'parent-secret' not in out
    else:
        # No tagged descendant cleanup off POSIX: the call fails closed, but only after the child ran.
        with pytest.raises(RuntimeError, match='wide_beam_cli_cleanup_unverified'):
            grader._run('a' * 32, [])
    [child_env] = spawned
    for env in ((child, child_env) if os.name == 'posix' else (child_env,)):
        assert 'GEMINI_API_KEY_HEAVY' not in env and 'DATABASE_URL' not in env
        assert 'parent-secret' not in json.dumps(env)
        assert len(env['MIRUM_PROCESS_TOKEN']) == 32 and env['PYTHONHASHSEED'] == '0'


def _record_popen_env(monkeypatch):
    spawned = []
    real_popen = subprocess.Popen

    class Recording(real_popen):
        def __init__(self, *args, **kwargs):
            spawned.append(dict(kwargs['env']))
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(subprocess, 'Popen', Recording)
    return spawned


def test_cli_grader_scrubs_secrets_from_an_explicit_env(monkeypatch):
    spawned = _record_popen_env(monkeypatch)
    explicit = {name: os.environ[name] for name in ('PATH', 'SYSTEMROOT', 'WINDIR') if name in os.environ}
    explicit.update(PYTHONPATH='repo-root', OPENAI_API_KEY='explicit-secret', DATABASE_URL='postgres://u:p@h/db',
                    MIRUM_SESSION_COOKIE='explicit-secret', MIRUM_PROCESS_TOKEN='f' * 32)
    grader = CliGrader(command=[sys.executable, '-c', 'pass'], env=explicit, timeout_s=30)
    monkeypatch.setattr(grader, '_cleanup', lambda process, token: ([], [], True))
    assert grader._run('a' * 32, [])[0] == 0
    [env] = spawned
    assert not {'OPENAI_API_KEY', 'DATABASE_URL', 'MIRUM_SESSION_COOKIE'} & set(env)
    assert env['PYTHONPATH'] == 'repo-root'
    assert len(env['MIRUM_PROCESS_TOKEN']) == 32 and env['MIRUM_PROCESS_TOKEN'] != 'f' * 32
    assert explicit['OPENAI_API_KEY'] == 'explicit-secret'  # the caller's mapping is not mutated


@pytest.mark.parametrize('line', [
    '24 16 0:20 / /proc rw,nosuid shared:1 master:2 - proc\n',
    '24 16 0:20 / /proc rw,nosuid - proc proc rw,hidepid=0 unexpected\n',
])
def test_malformed_mountinfo_is_unverifiable_not_an_exception(monkeypatch, proc_mount, line):
    proc_mount()
    proc = pathlib.Path('/proc')
    read_text, iterdir = pathlib.Path.read_text, pathlib.Path.iterdir
    monkeypatch.setattr(pathlib.Path, 'read_text', lambda p, *a, **kw: (
        line if p == proc / 'self' / 'mountinfo' else read_text(p, *a, **kw)))
    monkeypatch.setattr(pathlib.Path, 'iterdir', lambda p: iter(()) if p == proc else iterdir(p))
    assert process_runner.sweep_process_tag(b'MIRUM_PROCESS_TOKEN=' + b'b' * 32) == ([], [], False)
    assert process_runner.recover_process_owner('a' * 32) == process_runner.UNVERIFIABLE


@real_kernel
def test_real_kernel_sweep_kills_only_the_tagged_process():
    token = secrets.token_hex(16)
    base = {key: value for key, value in os.environ.items() if key != 'MIRUM_PROCESS_TOKEN'}
    sleeper = [sys.executable, '-c', 'import time; time.sleep(30)']
    tagged = subprocess.Popen(sleeper, env=dict(base, MIRUM_PROCESS_TOKEN=token))
    bystander = subprocess.Popen(sleeper, env=base)
    try:
        deadline = time.monotonic() + 5
        needle = b'MIRUM_PROCESS_TOKEN=' + token.encode()
        while needle not in pathlib.Path(f'/proc/{tagged.pid}/environ').read_bytes().split(b'\0'):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        signalled, remaining, _complete = process_runner.sweep_process_tag(needle)
        assert tagged.wait(5) == -signal.SIGKILL
        assert signalled == [tagged.pid] and remaining == []
        assert bystander.poll() is None
    finally:
        for child in (tagged, bystander):
            if child.poll() is None:
                child.kill()  # test-owned, unreaped child: its PID cannot be reused yet
            child.wait(5)


@pytest.mark.skipif(os.name != 'posix', reason='POSIX tagged cancellation')
def test_cli_cancel_signals_once_without_sleeping_on_the_caller(monkeypatch):
    scans, signalled = [], []

    def scan(needle):
        scans.append(needle)
        return [4242], True

    monkeypatch.setattr(process_runner, '_scan_tagged_pids', scan)
    monkeypatch.setattr(process_runner, '_signal_tagged_pid', lambda pid, needle: signalled.append(pid) or True)
    grader = CliGrader()
    grader._procs['a' * 32] = (SimpleNamespace(), 'b' * 32)
    grader.cancel('a' * 32)
    assert scans == [b'MIRUM_PROCESS_TOKEN=' + b'b' * 32]
    assert signalled == [4242]


def test_reap_closes_subprocess_transport_only_after_the_child_exits(monkeypatch):
    monkeypatch.setattr(process_runner, '_scan_tagged_pids', lambda needle: ([], True))
    events = []

    class Transport:
        def get_pipe_transport(self, fd):
            return SimpleNamespace(close=lambda: events.append('pipe'))

        def close(self):
            events.append(('transport', process.returncode))

    class Process:
        returncode = None
        stdin = SimpleNamespace(close=lambda: None)
        _transport = Transport()

        async def wait(self):
            await exited.wait()
            self.returncode = -9
            return -9

    process = Process()
    exited = None

    async def run():
        nonlocal exited
        exited = asyncio.Event()
        runner = process_runner.ProcessRunner(drain_timeout=0.01)
        await runner._reap(process, 'a' * 32)
        assert [e for e in events if e != 'pipe'] == []  # never closed while the child may be live
        exited.set()
        for _ in range(10):
            await asyncio.sleep(0)
        assert ('transport', -9) in events

    asyncio.run(run())


@real_kernel
def test_cli_timeout_reaps_child_and_closes_pipes_held_by_untagged_descendant(monkeypatch):
    escape = secrets.token_hex(16)
    script = (
        'import os, subprocess, sys, time; '
        'subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], '
        'env=dict(PATH=os.environ.get("PATH", ""), MIRUM_TEST_ESCAPE=sys.argv[1])); '
        'time.sleep(30)'
    )
    created = []
    real_popen = subprocess.Popen

    class Recording(real_popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            created.append(self)

    monkeypatch.setattr(subprocess, 'Popen', Recording)
    grader = CliGrader(command=[sys.executable, '-c', script, escape], timeout_s=0.5)
    try:
        with pytest.raises(TimeoutError):
            grader._run('a' * 32, [])
        process = created[0]
        deadline = time.monotonic() + 5
        while process.returncode is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert process.returncode == -signal.SIGKILL
        assert process.stdout.closed and process.stderr.closed
    finally:
        # The untagged descendant is outside token cleanup; the test removes it by its own tag.
        monkeypatch.undo()
        process_runner.sweep_process_tag(b'MIRUM_TEST_ESCAPE=' + escape.encode())


def test_cleanup_evidence_is_labelled_as_tagged_processes_only(monkeypatch):
    monkeypatch.setattr(wide_beam_resources, '_token_pids', lambda token: [])
    sample = wide_beam_resources._ProcessSample()
    sample.observe('a' * 32, 'reaped')
    report = sample.report()
    assert report['owned_processes_after_cleanup'] == 0
    assert report['cleanup_scope'] == process_runner.CLEANUP_SCOPE == 'tagged_processes_only'


def test_drained_work_failure_does_not_replace_cancellation():
    recorded = []

    async def run():
        release = asyncio.Event()

        async def work():
            await release.wait()
            raise RuntimeError('drained work failed')

        owned = asyncio.create_task(work())
        outer = asyncio.create_task(_await_owned(owned, record=recorded.append))
        await asyncio.sleep(0)
        outer.cancel()
        await asyncio.sleep(0)
        assert not outer.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await outer

    asyncio.run(run())
    assert [str(exc) for exc in recorded] == ['drained work failed']


def test_deadline_is_reported_when_drained_worker_fails(world, monkeypatch):
    w = world()
    rid = w.candidate(1, thickness='8')

    def failing_grade(order, grade):
        time.sleep(0.3)
        raise RuntimeError('worker failed after the deadline')

    facts = {}
    monkeypatch.setattr(w.attempts, 'record_grade', failing_grade)
    monkeypatch.setattr(w.svc, '_remaining_study_time', lambda attempt: 0.05)
    monkeypatch.setattr(w.svc, '_finish_resources', lambda resources, rev, attempt, bundle, f: facts.update(f))
    w.grade(rid)
    assert facts['outcome'] == 'deadline'
    assert isinstance(w.svc.last_settle_error, asyncio.TimeoutError)
    assert str(w.attempts.last_error) == 'worker failed after the deadline'
    assert w.attempt(rid).state == 'interrupted'


def test_completion_failure_settles_terminal_with_stage_diagnostic(world, monkeypatch):
    w = world()
    prior = w.land(1)
    used = w.archive.used_bytes()
    rid = w.candidate(2, prior.revision_id)
    w.svc.jobs.process_owner = 'f' * 32

    def interrupted(order, audit, archive):
        raise RuntimeError('completion interrupted')

    async def job_done(_job):
        pass

    monkeypatch.setattr(w.attempts, 'record_completion', interrupted)
    w.svc.jobs.wait = job_done

    async def run():
        w.svc._own_settle(rid, w.attempt(rid).job_id)
        await w.svc.wait(rid)

    asyncio.run(run())  # no restart
    view = w.svc.view(rid, client=CLIENT).revision
    assert (view.state, view.reason) == ('failed', 'wide_beam_stage_failed')
    assert w.head() == prior.revision_id
    attempt = w.attempt(rid)
    assert (attempt.state, attempt.reason) == ('failed', 'stage_failed')
    assert w.archive.used_bytes() == used
    [diagnostic] = [e['detail'] for e in w.attempts.journal(rid) if e['event'] == 'stage_failed']
    assert diagnostic == {'stage': 'grade', 'error_type': 'RuntimeError', 'error': 'completion interrupted',
                          'runtime_grader': 'FixtureGrader', 'runtime_owner': 'f' * 32,
                          'runtime_pid': os.getpid(), 'attempt_state': 'graded'}
    assert str(w.svc.last_settle_error) == 'completion interrupted'


def install_replaying_jobs(w, keys, cancelled):
    """JobController.admit semantics: a persisted key replays its job (no slot), whatever its state."""
    data = step_bytes('8')
    pending = SimpleNamespace(value='not_evaluated')

    def admit(bid, key, client):
        keys.append(key)
        scoped = client + '\x00' + key
        with w.host.transaction() as db:
            row = db.execute('SELECT id FROM jobs WHERE key=?', (scoped,)).fetchone()
            if row is not None:
                return SimpleNamespace(job=SimpleNamespace(job_id=row[0]), owner=None)
            job_id = hexid(0x1100 + len(keys))
            db.execute('INSERT OR IGNORE INTO briefs(id, record) VALUES (?,?)', (bid, '{}'))
            db.execute('INSERT INTO jobs(id, brief, record, key) VALUES (?,?,?,?)', (job_id, bid, job_id, scoped))
        w.runs[job_id] = SimpleNamespace(job_id=job_id, lifecycle=Lifecycle.ADMITTED, outcome=pending)
        return SimpleNamespace(job=SimpleNamespace(job_id=job_id), owner=object())

    def cancel(job_id):
        cancelled.append(job_id)
        if w.runs[job_id].lifecycle == Lifecycle.ADMITTED:
            w.runs[job_id] = SimpleNamespace(job_id=job_id, lifecycle=Lifecycle.CANCELLED, outcome=pending)

    def start(admitted):
        job_id = admitted.job.job_id
        if admitted.owner is None or w.runs[job_id].lifecycle != Lifecycle.ADMITTED:
            return admitted.job
        w.steps[job_id] = data
        w.runs[job_id] = SimpleNamespace(job_id=job_id, lifecycle=Lifecycle.COMPLETED, outcome=GEOMETRY_BUILT,
                                         bundle=bundle_with(w.bundle, data), brief_sha256=H,
                                         fixed_requirements_sha256=H)
        return admitted.job

    async def wait(_job_id):
        pass

    w.svc.jobs.admit, w.svc.jobs.cancel, w.svc.jobs.start, w.svc.jobs.wait = admit, cancel, start, wait


def test_rerun_after_shutdown_during_admission_runs_a_fresh_job(world, monkeypatch):
    w = world()
    rev = w.stage(1)
    rid = rev.revision_id
    w.select(rid, '8')
    brief, _ = configure_run(w, monkeypatch, rev)
    keys, cancelled = [], []
    install_replaying_jobs(w, keys, cancelled)
    entered, release = threading.Event(), threading.Event()
    admit = w.svc.jobs.admit

    def delayed_admit(*args, **kwargs):
        admitted = admit(*args, **kwargs)
        entered.set()
        assert release.wait(5)
        return admitted

    w.svc.jobs.admit = delayed_admit

    async def interrupted():
        pending = asyncio.create_task(w.svc.run(rid, brief, client=CLIENT))
        assert await asyncio.to_thread(entered.wait, 5)
        closing = asyncio.create_task(w.svc.close())
        try:
            await asyncio.sleep(0)
            assert w.svc._close_task is not None
        finally:
            release.set()
            await closing
            await asyncio.gather(pending, return_exceptions=True)

    asyncio.run(interrupted())
    with w.host.transaction() as db:
        assert w.rs.get(db, rid)[0].state == 'staged'
    assert len(cancelled) == 1

    w.start()
    configure_run(w, monkeypatch, rev)
    install_replaying_jobs(w, keys, cancelled)

    async def rerun():
        linked = await w.svc.run(rid, brief, client=CLIENT)
        assert linked.state == 'running'
        await w.svc.wait(rid)

    asyncio.run(rerun())
    assert len(keys) == 2 and keys[0] != keys[1]
    assert w.svc.view(rid, client=CLIENT).revision.state == 'published'
    assert w.head() == rid


# ---------------------------------------------------------------- R15: settings gate, eligibility, diagnostics

def _runtime(grader='FixtureGrader', owner=None):
    return {'grader': grader, 'owner': owner, 'pid': os.getpid()}


def test_cli_brief_rechecks_each_attempt(monkeypatch):
    grader = CliGrader(command=['unused-cli'])
    calls = []

    def brief(key, args):
        calls.append((key, args))
        return 0, '{"case_sha256":"' + key * 2 + '"}', ''

    monkeypatch.setattr(grader, '_run', brief)
    for key in ('a' * 32, 'b' * 32):
        assert grader.case_sha256_for_attempt(key) == key * 2
    assert calls == [('a' * 32, ['brief']), ('b' * 32, ['brief'])]


def test_nonfinite_settings_probe_releases_reservation(world, monkeypatch):
    from tests.test_wide_beam_attempts import CASE
    w = world()
    rev = w.stage(1)
    w.select(rev.revision_id, '8')
    brief, _ = configure_run(w, monkeypatch, rev)

    async def probe():
        return dict(outcome='ok', reviewed_case_sha256=CASE,
                    settings_check=dict(passed=True, mismatches=[], fields=[float('inf')]))

    w.grader.probe_settings = probe
    w.svc.jobs.admit = lambda *a, **kw: pytest.fail('invalid probe reached job admission')
    result = asyncio.run(w.svc.run(rev.revision_id, brief, client=CLIENT))
    assert result == wba.AttemptRefusal('settings_mismatch', 'settings_check')
    assert w.attempt(rev.revision_id).state == 'failed'
    assert w.events(rev.revision_id)[-2:] == ['settings_refused', 'failed']


def test_grader_without_settings_probe_is_refused_unless_declared_synthetic(world, monkeypatch):
    w = world()
    rev = w.stage(1)
    w.select(rev.revision_id, '8')
    brief, _ = configure_run(w, monkeypatch, rev)
    w.attempts.grader = CliGrader(command=['unused-cli'])
    w.svc.jobs.admit = lambda *a, **kw: pytest.fail('unprobed grader reached native job admission')
    result = asyncio.run(w.svc.run(rev.revision_id, brief, client=CLIENT))
    assert result == wba.AttemptRefusal('settings_unavailable', 'no_settings_probe')
    attempt = w.attempt(rev.revision_id)
    assert (attempt.state, attempt.reason, attempt.job_id) == ('failed', 'settings_unavailable', None)
    assert w.events(rev.revision_id)[-2:] == ['settings_refused', 'failed']


def test_publication_requires_a_recorded_settings_check_for_a_non_synthetic_grader(world):
    from tests.test_wide_beam_attempts import FixtureGrader
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)

    class Unprobed(FixtureGrader):
        synthetic = False

    w.attempts.grader = Unprobed()
    assert w.svc.settle(rid).reason == 'wide_beam_settings_unchecked'
    assert w.head() is None


def test_published_eligibility_records_settings_and_dimension_decision(world, monkeypatch):
    from tests.test_wide_beam_attempts import CASE, settings_rows
    w = world()
    rev = w.stage(1)
    w.select(rev.revision_id, '8')
    brief_id, job_id = configure_run(w, monkeypatch, rev)
    check = {'passed': True, 'mismatches': [], 'fields': settings_rows()}

    async def probe():
        return {'outcome': 'ok', 'reviewed_case_sha256': CASE, 'settings_check': check}

    w.grader.probe_settings = probe

    async def run():
        assert (await w.svc.run(rev.revision_id, brief_id, client=CLIENT)).state == 'running'
        await w.svc.wait(rev.revision_id)

    asyncio.run(run())
    assert w.head() == rev.revision_id
    attempt = w.attempt(rev.revision_id)
    journal = w.attempts.journal(rev.revision_id)
    [settings] = [e for e in journal if e['event'] == 'settings_checked']
    assert settings['attempt_id'] == attempt.attempt_id
    assert settings['detail'] == {'basis': 'probe', 'passed': True, 'reviewed_case_sha256': CASE,
                                  'settings_check': check, 'settings_check_sha256': digest_doc(check)}
    [eligible] = [e for e in journal if e['event'] == 'eligible']
    record = eligible['detail']
    assert record['schema_version'] == wba.ELIGIBILITY_VERSION and eligible['attempt_id'] == attempt.attempt_id
    assert record['dimension'] == {'rule': wba.AGREEMENT_RULE, 'selected_mm': 8.0, 'measured_mm': 8.0,
                                   'difference_mm': 0.0, 'tolerance_mm': wba.AGREEMENT_TOLERANCE_MM,
                                   'agrees': True}
    assert record['settings'] == {'basis': 'probe', 'passed': True, 'settings_check_sha256': digest_doc(check),
                                  'journal_seq': settings['seq']}
    assert (record['selection_sha256'], record['case_sha256'], record['step_sha256']) == (
        attempt.selection_sha256, attempt.case_sha256, attempt.step_sha256)
    assert record['receipt_sha256'] == attempt.grade.receipt_sha256 == record['audit_receipt_sha256']
    assert record['archive_manifest_sha256'] == attempt.archive.manifest_sha256
    assert record['verdict'] == 'pass' and record['job_id'] == job_id and 'evidence_hash' in record
    with w.host.transaction() as db:
        [published] = [e for e in w.rs.journal(db, w.pid)
                       if e.event == 'published' and e.revision_id == rev.revision_id]
    assert published.detail['wide_beam_eligibility_digest'] == digest_doc(record)


def test_deadline_during_grade_leaves_a_durable_deadline_diagnostic(world, monkeypatch):
    w = world()
    rid = w.candidate(1, thickness='8')

    def slow_grade(order, grade):
        time.sleep(0.3)
        raise RuntimeError('worker failed after the deadline')

    monkeypatch.setattr(w.attempts, 'record_grade', slow_grade)
    monkeypatch.setattr(w.svc, '_remaining_study_time', lambda attempt: 0.05)
    w.grade(rid)
    attempt = w.attempt(rid)
    assert (attempt.state, attempt.reason) == ('interrupted', 'deadline_dispatched')
    [diagnostic] = [e['detail'] for e in w.attempts.journal(rid) if e['event'] == 'stage_failed']
    assert diagnostic['stage'] == 'deadline' and diagnostic['error_type'] == 'TimeoutError'
    assert diagnostic['attempt_state'] == 'interrupted'
    # The journal records the reclassification it made to the row, so row and journal agree.
    [interrupted] = [e['detail'] for e in w.attempts.journal(rid) if e['event'] == 'interrupted']
    assert interrupted['reason'] == diagnostic['previous_reason'] == 'interrupted_dispatched'
    assert diagnostic['attempt_reason'] == attempt.reason == 'deadline_dispatched'
    assert {k: diagnostic['runtime_' + k] for k in ('grader', 'owner', 'pid')} == _runtime()
    shown = [e['detail'] for e in w.attempts.report(rid, client=CLIENT)['journal'] if e['event'] == 'stage_failed']
    assert shown[0]['attempt_reason'] == 'deadline_dispatched'
    assert w.svc.settle(rid).reason == 'wide_beam_deadline'


def test_deadline_before_grade_names_the_deadline_durably(world, monkeypatch):
    w = world()
    rid = w.candidate(1, thickness='8')
    monkeypatch.setattr(w.svc, '_remaining_study_time', lambda attempt: 0.0)
    w.grade(rid)
    attempt = w.attempt(rid)
    assert (attempt.state, attempt.reason) == ('failed', 'deadline')
    [diagnostic] = [e['detail'] for e in w.attempts.journal(rid) if e['event'] == 'stage_failed']
    assert (diagnostic['stage'], diagnostic['attempt_state']) == ('deadline', 'admitted')
    assert diagnostic['runtime_grader'] == 'FixtureGrader'
    assert w.grader.calls == []


def test_receiptless_grader_failures_carry_stage_and_runtime(world):
    from tests.test_wide_beam_attempts import FixtureGrader
    w = world()
    rid = w.candidate(1, thickness='8')
    w.grader.raises = RuntimeError('solver vanished')
    w.grade(rid)
    grade = w.attempt(rid).grade
    assert (grade.status, grade.stage, grade.runtime) == ('grader_failure', 'score', _runtime())
    assert wba.Grade.from_dict(dataclasses.asdict(grade)) == grade
    other = world(grader=FixtureGrader(case='d' * 64))
    rid = other.candidate(2, thickness='8')
    other.grade(rid)
    grade = other.attempt(rid).grade
    assert (grade.reason, grade.stage, grade.runtime) == ('case_mismatch', 'case', _runtime())
    legacy = dict(dataclasses.asdict(grade))
    del legacy['stage'], legacy['runtime']
    assert wba.Grade.from_dict(legacy).stage is None  # records written before the fields existed


def test_read_step_failure_is_journaled_with_a_client_redacted_diagnostic(world, monkeypatch):
    from io import BytesIO
    w = world()
    rid = w.candidate(1, None, thickness='8')
    original = w.pub.open_lease

    def corrupted(*args, **kwargs):
        download = original(*args, **kwargs)
        download.file = BytesIO(download.file.getvalue().replace(b'h=8', b'h=6'))
        return download

    monkeypatch.setattr(w, 'open_lease', corrupted)
    w.grade(rid)
    attempt = w.attempt(rid)
    assert (attempt.state, attempt.reason) == ('failed', 'step_unavailable')
    [diagnostic] = [e['detail'] for e in w.attempts.journal(rid) if e['event'] == 'stage_failed']
    assert (diagnostic['stage'], diagnostic['error_type']) == ('read_step', 'ValueError')
    assert diagnostic['error'] == 'Candidate STEP identity changed'
    # The client read model never carries raw exception text or host identities.
    report = w.attempts.report(rid, client=CLIENT)
    [shown] = [e['detail'] for e in report['journal'] if e['event'] == 'stage_failed']
    assert shown == {'stage': 'read_step', 'error_type': 'ValueError', 'attempt_state': 'admitted',
                     'runtime_grader': 'FixtureGrader'}
    assert w.svc.settle(rid).reason == 'wide_beam_step_unavailable'


def test_client_report_redacts_grader_failure_text_but_keeps_the_durable_diagnostic(world):
    w = world()
    rid = w.candidate(1, thickness='8')
    marker = 'xyzzy-host-detail /srv/private/run'
    w.grader.raises = RuntimeError(marker)
    w.grade(rid)
    grade = w.attempt(rid).grade
    assert grade.status == 'grader_failure' and marker in grade.reason  # operator record keeps the text
    [graded] = [e['detail'] for e in w.attempts.journal(rid) if e['event'] == 'graded']
    assert marker in graded['reason']
    report = w.attempts.report(rid, client=CLIENT)
    assert 'xyzzy' not in json.dumps(report)
    [shown] = [e['detail'] for e in report['journal'] if e['event'] == 'graded']
    assert shown == {'status': 'grader_failure', 'reason': 'RuntimeError', 'receipt_sha256': None}
    [summary] = report['attempts']
    assert (summary['verdict'], summary['grade_reason']) == ('grader_failure', 'RuntimeError')


@pytest.mark.parametrize(('reason', 'shown'), [
    ('case_mismatch', 'case_mismatch'), ('case_unavailable: OSError', 'case_unavailable'),
    ('wide_beam_score_exit_1: Traceback (most recent call last)', 'wide_beam_score_exit_1'),
    ('Traceback (most recent call last): secret', 'grader_failure'), ('', 'grader_failure'), (None, None)])
def test_client_grade_reason_keeps_only_a_leading_code(reason, shown):
    assert wba._client_grade_reason('grader_failure', reason) == shown
    assert wba._client_grade_reason('invalid', 'empty_or_absent_step') == 'empty_or_absent_step'


def _record_passing_settings(w, rid):
    from tests.test_wide_beam_attempts import CASE, settings_rows
    attempt = w.attempt(rid)
    check = {'passed': True, 'mismatches': [], 'fields': settings_rows()}
    with w.host.transaction() as db:
        w.attempts.record_settings_check(db, attempt, {'settings_check': check, 'reviewed_case_sha256': CASE})


def test_refused_promotion_leaves_no_eligibility_record(world, monkeypatch):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    _record_passing_settings(w, rid)
    recorded = []
    original = w.attempts.record_eligibility
    monkeypatch.setattr(w.attempts, 'record_eligibility',
                        lambda *a, **kw: recorded.append(original(*a, **kw)) or recorded[-1])
    monkeypatch.setattr(w.rs, 'promote', lambda *a, **kw: None)
    out = w.svc.settle(rid)
    assert (out.state, out.reason) == ('conflict', 'stale_parent')
    assert len(recorded) == 1 and recorded[0] is not None  # eligibility was decided, then rolled back
    assert 'eligible' not in w.events(rid)
    assert w.head() is None


def test_promoted_publication_keeps_its_eligibility_record(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    _record_passing_settings(w, rid)
    assert w.svc.settle(rid).state == 'published'
    [eligible] = [e['detail'] for e in w.attempts.journal(rid) if e['event'] == 'eligible']
    with w.host.transaction() as db:
        [published] = [e for e in w.rs.journal(db, w.pid) if e.event == 'published' and e.revision_id == rid]
    assert published.detail['wide_beam_eligibility_digest'] == digest_doc(eligible)


def test_wide_beam_publication_matches_the_patchable_method_version_and_requires_its_check(world, monkeypatch):
    from engineering.program import delivered
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    seen = []

    def match_problem(db, revision_id, **kw):
        seen.append(kw)
        return delivered.DELIVERED_EVIDENCE_STALE

    w.svc.verifier = SimpleNamespace(evidence=SimpleNamespace(match_problem=match_problem))
    monkeypatch.setattr(w.svc, '_acceptance_problem', lambda rev, run: None)
    monkeypatch.setattr(w.attempts, 'publication_problem', lambda db, rev, bundle: None)
    monkeypatch.setattr(delivered, 'method_version', lambda: 'e' * 64)
    with w.host.transaction() as db:
        rev = w.rs.get(db, rid)[0]
        problem, evidence = w.svc._verified_publication(db, rev, w.runs[rev.job_id], None)
    assert (problem, evidence) == (delivered.DELIVERED_EVIDENCE_STALE, None)
    [kw] = seen
    assert kw['method_version'] == 'e' * 64 and kw['require_wide_beam_check'] is True


# ---------------------------------------------------------------- R18: R17 findings

def test_match_problem_default_method_version_follows_the_patchable_seam(monkeypatch):
    # R1(a): a caller that omits method_version must see the same call-time binding as publication.
    from engineering.program import delivered
    monkeypatch.setattr(delivered, 'method_version', lambda: 'e' * 64)
    assert delivered._current_method_version() == 'e' * 64


def test_real_delivered_verifier_emits_the_check_wide_beam_publication_requires(store, monkeypatch, native_versions):
    # R2: the real verifier's verified wide-beam record satisfies require_wide_beam_check (native OCCT only).
    from tests.test_wide_delivered_product import CONTROL, JOB_ID, REVISION_ID
    from tests.test_wide_delivered_product import verify as verify_delivered
    from engineering.program import delivered
    step = (CONTROL / '8mm.step').read_bytes()
    seen = []
    match_problem = delivered.EvidenceStore.match_problem

    def spy(self, db, revision_id, **kw):
        seen.append(kw.get('bundle'))
        return match_problem(self, db, revision_id, **kw)

    monkeypatch.setattr(delivered.EvidenceStore, 'match_problem', spy)
    record = verify_delivered(store, monkeypatch, delivered=step, expected=step, native_versions=native_versions)
    assert record.verdict == 'verified', record
    assert [c.check_id for c in record.checks] == [delivered._WIDE_BEAM_CHECK]
    evidence = delivered.EvidenceStore(store)
    assert evidence.match_problem(None, REVISION_ID, job_id=JOB_ID, bundle=seen[-1],
                                  method_version=delivered.method_version(), require_wide_beam_check=True) is None


def test_client_report_reduces_audit_failure_text_to_a_code(world, monkeypatch):
    # N2: verify stderr or exception text reaches the 'completed' event; the client sees only a code.
    w = world()
    rid = w.candidate(1, thickness='8')
    marker = 'xyzzy-verify-stderr /srv/private/run'

    def verify(step, receipt, artifacts):
        raise ValueError(marker)

    monkeypatch.setattr(w.grader, 'verify', verify)
    w.grade(rid)
    attempt = w.attempt(rid)
    assert not attempt.audit.ok and marker in attempt.audit.reason  # operator record keeps the text
    [completed] = [e['detail'] for e in w.attempts.journal(rid) if e['event'] == 'completed']
    assert marker in completed['audit_reason']
    report = w.attempts.report(rid, client=CLIENT)
    assert 'xyzzy' not in json.dumps(report)
    [shown] = [e['detail'] for e in report['journal'] if e['event'] == 'completed']
    assert shown == dict(completed, audit_reason='ValueError')
    assert w.svc.settle(rid).reason == 'wide_beam_audit_failed'


@pytest.mark.parametrize(('reason', 'shown'), [
    (None, None), ('audit_result_invalid', 'audit_result_invalid'),
    ('ValueError: wide_beam_verify_exit_2: Traceback secret', 'ValueError'),
    ('Traceback (most recent call last): secret', 'audit_failed'), ('', 'audit_failed')])
def test_client_audit_reason_keeps_only_a_leading_code(reason, shown):
    assert wba._client_audit_reason(reason) == shown


def test_cli_verify_failure_leads_with_its_exit_code(monkeypatch):
    grader = CliGrader(command=['unused-cli'])
    artifacts = pathlib.Path('work') / ('a' * 32) / ('b' * 32) / 'score'
    monkeypatch.setattr(grader, '_run', lambda attempt_id, args: (2, '', '  Traceback: secret\n'))
    with pytest.raises(ValueError) as failed:
        grader.verify('step', 'receipt', artifacts)
    assert str(failed.value) == 'wide_beam_verify_exit_2: Traceback: secret'
    monkeypatch.setattr(grader, '_run', lambda attempt_id, args: (3, '', ''))
    with pytest.raises(ValueError) as failed:
        grader.verify('step', 'receipt', artifacts)
    assert str(failed.value) == 'wide_beam_verify_exit_3'


@pytest.mark.parametrize('out', ['{"status": "pass", "status": "fail"}', '{"status": "pass", "x": NaN}'])
def test_cli_verify_output_is_parsed_strictly(monkeypatch, out):
    # N3: the audit reads status and digests from verify stdout; no last-wins keys, no non-finite constants.
    grader = CliGrader(command=['unused-cli'])
    monkeypatch.setattr(grader, '_run', lambda attempt_id, args: (0, out, ''))
    with pytest.raises(ValueError, match='duplicate JSON key|non-finite JSON constant'):
        grader.verify('step', 'receipt', pathlib.Path('work') / ('a' * 32) / ('b' * 32) / 'score')


def test_eligibility_records_the_tolerance_the_gate_applied(world, monkeypatch):
    # N1: record_eligibility decides agreement with the selection's own tolerance, as publication_problem does.
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    _record_passing_settings(w, rid)
    attempt = w.attempt(rid)
    with w.host.transaction() as db:
        selection = w.attempts.selection(db, rid)
    loose = SimpleNamespace(sha256=selection.sha256, selected_mm=selection.selected_mm, agreement_tolerance_mm=0.25)
    monkeypatch.setattr(w.attempts, 'selection', lambda db, revision_id: loose)
    off = dataclasses.replace(attempt, grade=dataclasses.replace(attempt.grade, measured_mm=attempt.selected_mm + 0.1))
    with w.host.transaction() as db:
        assert w.attempts.record_eligibility(db, off, 'f' * 64) is not None
    [eligible] = [e['detail'] for e in w.attempts.journal(rid) if e['event'] == 'eligible']
    assert eligible['dimension']['tolerance_mm'] == 0.25 and eligible['dimension']['agrees'] is True


def test_eligibility_refuses_an_attempt_bound_to_another_selection(world, monkeypatch):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    _record_passing_settings(w, rid)
    attempt = dataclasses.replace(w.attempt(rid), selection_sha256='0' * 64)
    with w.host.transaction() as db, pytest.raises(wba.EligibilityRefused) as refused:
        w.attempts.record_eligibility(db, attempt, 'f' * 64)
    assert refused.value.reason == 'wide_beam_selection_mismatch'


def test_refused_eligibility_settles_the_revision_instead_of_leaving_it_running(world, monkeypatch):
    # N1 liveness: a refusal inside settlement fails the revision closed; it is not retried forever.
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    _record_passing_settings(w, rid)

    def refuse(db, attempt, evidence_hash):
        w.attempts._journal(db, attempt.program_id, attempt.revision_id, attempt.attempt_id, 'eligible', {})
        raise wba.EligibilityRefused('wide_beam_delivery_mismatch')

    monkeypatch.setattr(w.attempts, 'record_eligibility', refuse)
    out = w.svc.settle(rid)
    assert (out.state, out.reason) == ('failed', 'wide_beam_delivery_mismatch')
    assert 'eligible' not in w.events(rid)  # the partial record was rolled back with the savepoint
    assert w.head() is None


def test_cli_grader_surfaces_cleanup_evidence_and_fails_closed_when_unverified(monkeypatch):
    events = []
    observer = process_runner.process_observer.set(lambda token, event: events.append(event))
    try:
        grader = CliGrader(command=[sys.executable, '-c', 'pass'], timeout_s=30)
        for result in (([], [4242], True), ([], [], False)):
            events.clear()
            monkeypatch.setattr(grader, '_cleanup', lambda process, token, result=result: result)
            with pytest.raises(RuntimeError, match='wide_beam_cli_cleanup_unverified'):
                grader._run('a' * 32, [])
            assert events == ['spawned', 'cleanup', 'reaped']
        events.clear()
        monkeypatch.setattr(grader, '_cleanup', lambda process, token: ([], [], True))
        assert grader._run('a' * 32, [])[0] == 0
        assert events == ['spawned', 'cleanup', 'reaped']
    finally:
        process_runner.process_observer.reset(observer)


@pytest.mark.skipif(os.name != 'posix', reason='POSIX tagged cleanup')
def test_cli_kill_returns_the_sweep_result(monkeypatch):
    monkeypatch.setattr(process_runner, 'sweep_process_tag', lambda needle: ([7], [8], False))
    monkeypatch.setattr(process_runner, 'signal_process_tag_once', lambda needle: ([7], False))
    assert CliGrader._kill(SimpleNamespace(), 'b' * 32) == ([7], [8], False)
    assert CliGrader._kill(SimpleNamespace(), 'b' * 32, blocking=False) == ([7], None, False)


def test_archived_receipt_with_duplicate_keys_is_not_bound(world, tmp_path):
    w = world()
    rid = w.candidate(1, thickness='8')
    w.grade(rid)
    attempt = w.attempt(rid)
    copy = tmp_path / 'duplicate-receipt'
    copy.mkdir()
    for path in (w.archive.root / attempt.attempt_id).iterdir():
        if path.name != 'manifest.json':
            (copy / path.name).write_bytes(path.read_bytes())
    text = (copy / 'receipt.json').read_text(encoding='utf-8')
    assert w.archive.matches_receipt(w.archive.seal(hexid(0xD0E), copy), attempt.grade) is True
    # Last-wins parsing would bind this file to the audited grade.
    (copy / 'receipt.json').write_text('{"status": "fail", ' + text[1:], encoding='utf-8')
    assert w.archive.matches_receipt(w.archive.seal(hexid(0xD0D), copy), attempt.grade) is False
