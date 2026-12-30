"""R15 process, storage and accounting regressions: aggregate CPU is capped while a stage runs, killed descendants
are collected without an init process, the run budget is held through the solve, generator and transport time are
reported, and a cancel that lands at a head check is a cancel."""
import asyncio
import ctypes
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

import process_runner
from engineering.program.adapters import wide_beam as wb
from tests.test_wide_beam_attempts import CASE, CLIENT, bundle, compiled, hexid, lock, settings_rows, world  # noqa: F401
from tests.test_wide_beam_r15 import _check

POSIX = pytest.mark.skipif(os.name != 'posix', reason='needs /proc and POSIX processes')
MIB = 1024 ** 2


# ---- G-9: aggregate CPU is stopped, not only judged afterwards

@POSIX
def test_aggregate_cpu_of_finished_children_counts_toward_the_cap():
    burn = 'import time\nwhile time.process_time() < 0.7: pass'
    parent = ('import subprocess, sys, time\n'
              f'for _ in range(3): subprocess.run([sys.executable, "-c", {burn!r}])\n'
              'time.sleep(60)')
    result = asyncio.run(process_runner.ProcessRunner(timeout=40, cpu_seconds=1.5).run([sys.executable, '-c', parent]))
    assert result['code'] == 'CPU_LIMIT'


@POSIX
def test_work_under_the_cpu_cap_is_untouched():
    result = asyncio.run(process_runner.ProcessRunner(timeout=40, cpu_seconds=30).run([sys.executable, '-c', 'print(1)']))
    assert (result['code'], result['returncode'], result['stdout'].strip()) == (None, 0, '1')


def test_score_stage_carries_the_registered_cpu_limit(monkeypatch, tmp_path):
    seen = []

    class Runner:
        def __init__(self, **kwargs):
            seen.append(kwargs)

        async def run(self, *args, **kwargs):
            return dict(returncode=0, code=None, stdout='', stderr='')

        async def close(self):
            pass

    monkeypatch.setattr(process_runner, 'ProcessRunner', Runner)
    ctx = wb._context(None, tmp_path)
    for name in ('score', 'verify'):
        asyncio.run(wb._stage(ctx, name, seconds=5))
    limit = wb.load_reviewed_case()['runtime']['cpu_limit_seconds']
    assert [k.get('cpu_seconds') for k in seen] == [limit, None]
    assert wb._process_problem({'code': 'CPU_LIMIT'}, 'score') == ('timeout', 'score_cpu_limit')


# ---- O-8: a killed descendant is collected even when this process stands in for init

@POSIX
def test_killed_descendant_is_collected_without_an_init_process():
    prctl = ctypes.CDLL(None, use_errno=True).prctl
    assert prctl(36, 1, 0, 0, 0) == 0  # PR_SET_CHILD_SUBREAPER: orphans come to us, as they do to PID 1
    try:
        code = ('import subprocess, sys, time\n'
                'c = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)\n'
                'print(c.pid, flush=True)\ntime.sleep(60)')
        result = asyncio.run(process_runner.ProcessRunner(timeout=3).run([sys.executable, '-c', code]))
        assert result['code'] == 'TIMEOUT'
        assert not Path('/proc', result['stdout'].strip()).exists()
    finally:
        prctl(36, 0, 0, 0, 0)


def test_owner_recovery_waits_for_a_process_that_is_still_exiting(monkeypatch):
    scans = [([], [], False)] * 3 + [([], [], True)]
    monkeypatch.setattr(process_runner, 'sweep_process_tag', lambda needle: scans.pop(0) if len(scans) > 1 else scans[0])
    monkeypatch.setattr(process_runner.ProcessRunner, '_scan_can_settle', staticmethod(lambda: True))
    assert process_runner.recover_process_owner('a' * 32) is None


# ---- O-7: the run budget is held until the solve is over

@POSIX
@pytest.mark.parametrize('owned', [True, False])
def test_revision_build_keeps_its_run_budget_until_released(tmp_path, monkeypatch, owned):
    pytest.importorskip('cadquery', exc_type=ImportError)
    from engineering.briefs import BriefService
    from engineering.bundles import BundlePublisher
    from engineering.jobs import JobController
    from engineering.store import WIDE_BEAM_JOB_KEY_PREFIX, SQLiteBriefRepository, SQLiteStore
    from tests.test_wide_build_job import reviewed_brief
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1')

    async def go():
        store = SQLiteStore(tmp_path)
        jobs = JobController(store, publisher=BundlePublisher(store))

        def reserved(job_id):
            with store.transaction() as db:
                return db.execute('SELECT reserved FROM jobs WHERE id=?', (job_id,)).fetchone()[0]

        try:
            brief = reviewed_brief(BriefService(SQLiteBriefRepository(store)))
            job = jobs.submit(brief.brief_id, WIDE_BEAM_JOB_KEY_PREFIX + 'a' * 32 if owned else 'direct')
            await jobs.wait(job.job_id)
            stored = jobs.read(job.job_id).bundle.stored_bytes
            assert reserved(job.job_id) == (32 * MIB if owned else stored)
            if owned:
                jobs.release_reservation(job.job_id)
                assert reserved(job.job_id) == stored
        finally:
            await jobs.close()
            store.close()

    asyncio.run(go())


def test_reservation_is_released_once_the_revision_has_settled(world):
    w = world()
    rid, job = w.candidate(1, None, thickness='8'), hexid(0x1001)
    seen = []

    async def done(job_id):
        pass

    w.svc.jobs.wait = done
    w.svc.jobs.release_reservation = lambda job_id: seen.append((job_id, w.attempt(rid).state))
    asyncio.run(w.svc._settle_when_done(rid, job))
    assert w.head() == rid and seen == [(job, 'published')]


# ---- O-23: generator and transport are accounted for by name

def test_resource_report_accounts_for_each_kind_of_work(world, caplog):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    start = datetime.fromtimestamp(w.clock(), timezone.utc)
    w.runs[hexid(0x1001)].created_at = start + timedelta(seconds=2)
    w.runs[hexid(0x1001)].updated_at = start + timedelta(seconds=7)
    with caplog.at_level(logging.INFO, logger='engineering.program.wide_beam_resources'):
        w.grade(rid)
    report, = [json.loads(r.getMessage().split(' ', 1)[1]) for r in caplog.records
               if r.getMessage().startswith('wide_beam_resources ')]
    spent = report['accounting_seconds']
    assert set(spent) == {'settings', 'generator', 'transport', 'score', 'audit', 'archive', 'reread'}
    assert (spent['settings'], spent['generator']) == (2, 5)
    wall = {row['stage']: row['wall_seconds'] for row in report['stages']}
    assert spent['transport'] == wall['read_step'] and spent['score'] == wall['score']


# ---- O-15 and code review 4: recorded method, and cancels at the head checks

def test_settings_record_names_the_method_that_reported_them(world):
    w = world()
    attempt = w.attempt(w.candidate(1, None, thickness='8'))
    with w.host.transaction() as db:
        w.attempts.record_settings_check(db, attempt, {
            'settings_check': _check(settings_rows()), 'reviewed_case_sha256': CASE,
            'adapter_version': 'adapter/1', 'solver_version': 'solver/2'})
    detail = [e for e in w.attempts.journal(attempt.revision_id) if e['event'] == 'settings_checked'][-1]['detail']
    assert (detail['adapter_version'], detail['solver_version']) == ('adapter/1', 'solver/2')


def test_cancel_that_lands_at_a_head_check_is_a_cancel(world, monkeypatch):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')
    w.grade(rid)
    program = w.rs.program

    def moved(db, program_id):
        w.rs.set_cancel(db, rid)
        return dict(program(db, program_id), head=hexid(9))

    monkeypatch.setattr(w.rs, 'program', moved)
    out = w.svc.settle(rid)
    assert (out.state, out.reason) == ('cancelled', 'cancelled')
