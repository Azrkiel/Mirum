"""R17 regressions: the download window starts at publication (O-5), and resource-report faults stay separate (O-25)."""
import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import logging
import sqlite3
from types import SimpleNamespace

import pytest

from engineering.capabilities import CAPABILITY
from engineering.program.transactions import RevisionRefusal
from tests.test_wide_beam_attempts import CLIENT, bundle, compiled, hexid, lock, world  # noqa: F401

WINDOW = CAPABILITY.resources.bundle_retention_seconds


def _expiries(w, n):
    job = hexid(0x1000 + n)
    return (w.host.db.execute('SELECT expires FROM publications WHERE job=?', (job,)).fetchone()[0],
            w.host.db.execute('SELECT expires FROM jobs WHERE id=?', (job,)).fetchone()[0])


def _stored(w, n, parent=None, thickness='8', **kw):
    """A candidate whose bundle was stored now, so both records expire one window from now."""
    rid = w.candidate(n, parent, thickness=thickness, **kw)
    until = w.clock() + WINDOW
    w.host.db.execute('UPDATE publications SET expires=? WHERE job=?', (until, hexid(0x1000 + n)))
    w.host.db.execute('UPDATE jobs SET expires=? WHERE id=?', (until, hexid(0x1000 + n)))
    return rid, until


def test_download_window_starts_at_publication(world):
    w = world()
    rid, _ = _stored(w, 1)
    w.grade(rid)
    w.clock.t += 156
    assert w.svc.settle(rid).state == 'published'
    assert _expiries(w, 1) == (w.clock() + WINDOW,) * 2
    w.clock.t += WINDOW - 1
    assert w.svc.current(w.pid, client=CLIENT).artifacts == 'available'
    w.clock.t += 1
    assert w.svc.current(w.pid, client=CLIENT).artifacts == 'expired'


def test_ordinary_program_revision_gets_the_same_window(world, lock):
    w = world()
    rid, _ = _stored(w, 1, rev_lock=lock, select=False, admit=False)
    w.clock.t += 156
    assert w.svc.settle(rid).state == 'published'
    assert _expiries(w, 1) == (w.clock() + WINDOW,) * 2


@pytest.mark.parametrize('end', ['fail', 'cancelled', 'stale parent'])
def test_unpublished_result_keeps_its_storage_window(world, end):
    w = world()
    w.land(1, None, '8')
    rid, until = _stored(w, 2, hexid(1), '6' if end == 'fail' else '7.25')
    w.grade(rid)
    if end == 'cancelled':
        with w.host.transaction() as db:
            w.rs.set_cancel(db, rid)
    if end == 'stale parent':
        w.host.db.execute('UPDATE programs SET head=NULL')
    w.clock.t += 156
    assert w.svc.settle(rid).state == {'fail': 'failed', 'stale parent': 'conflict'}.get(end, end)
    assert _expiries(w, 2) == (until, until)


def test_package_that_expired_before_settlement_is_refused_and_not_renewed(world, lock, monkeypatch):
    w = world()
    monkeypatch.setattr(w.pub, 'expires_at', lambda job: w.host.db.execute(
        'SELECT expires FROM publications WHERE job=?', (job,)).fetchone()[0])
    rid, until = _stored(w, 1, rev_lock=lock, select=False, admit=False)
    w.clock.t = until
    out = w.svc.settle(rid)
    assert (out.state, out.reason) == ('failed', 'artifacts_expired')
    assert _expiries(w, 1) == (until, until) and w.head() is None


def test_settlement_that_does_not_commit_leaves_the_window(world, monkeypatch):
    w = world()
    rid, until = _stored(w, 1)
    w.grade(rid)

    def crash(name):
        if name == 'before_settle_commit':
            raise RuntimeError('crash')

    monkeypatch.setattr(w.svc, '_crash_point', crash)
    w.clock.t += 156
    with pytest.raises(RuntimeError):
        w.svc.settle(rid)
    assert _expiries(w, 1) == (until, until) and w.head() is None


def test_restore_and_repeated_settlement_do_not_renew_the_window(world, monkeypatch):
    w = world()
    monkeypatch.setattr(w.svc, '_restore_record_problem', lambda revision, payload: None)
    monkeypatch.setattr(w.svc, '_validate_pinned', w.pub.validate)
    w.land(1, None, '8')
    rid, _ = _stored(w, 2, hexid(1), '7.25')
    w.grade(rid)
    w.clock.t += 156
    assert w.svc.settle(rid).state == 'published'
    before = _expiries(w, 1), _expiries(w, 2)
    assert before == ((1000 + WINDOW,) * 2, (1156 + WINDOW,) * 2)
    w.clock.t += 600
    assert w.svc.settle(hexid(2)).state == 'published'
    restored = asyncio.run(w.svc.restore(hexid(1), expected_head=hexid(2), client=CLIENT))
    assert restored.state == 'published'
    assert (_expiries(w, 1), _expiries(w, 2)) == before


# ---------------------------------------------------------------- O-25

def _report(w, caplog):
    rid = w.candidate(1, None, thickness='8')
    job = w.runs[hexid(0x1001)]
    job.created_at = datetime.fromtimestamp(w.clock(), timezone.utc)
    job.updated_at = job.created_at + timedelta(seconds=5)
    with caplog.at_level(logging.INFO, logger='engineering.program.wide_beam_resources'):
        w.grade(rid)
    report, = [json.loads(r.getMessage().split(' ', 1)[1]) for r in caplog.records
               if r.getMessage().startswith('wide_beam_resources ')]
    return report


def _only_while_reporting(w, monkeypatch, owner, name, fault):
    finish, plain = w.svc._finish_resources, getattr(owner, name)

    def late(*args):
        monkeypatch.setattr(owner, name, fault)
        try:
            return finish(*args)
        finally:
            monkeypatch.setattr(owner, name, plain)

    monkeypatch.setattr(w.svc, '_finish_resources', late)


def _broken(*args):
    raise RuntimeError('fault')


def test_unreadable_clock_drops_only_the_times_that_need_it(world, caplog, monkeypatch):
    w = world()
    _only_while_reporting(w, monkeypatch, w.svc, 'clock', _broken)
    report = _report(w, caplog)
    assert report['budget_remaining_seconds'] is None and report['admission_age_seconds'] is None
    assert report['accounting_seconds']['score'] is not None and report['state'] is not None
    assert report['admitted_concurrency'] == CAPABILITY.resources.active_jobs
    assert report['reason'] == 'resource_report_incomplete'


def test_failed_accounting_or_record_read_drops_only_its_own_fields(world, caplog, monkeypatch):
    w = world()
    _only_while_reporting(w, monkeypatch, w.svc, '_accounting', _broken)
    report = _report(w, caplog)
    assert report['accounting_seconds'] is None and report['admission_age_seconds'] is not None
    assert report['admitted_concurrency'] == CAPABILITY.resources.active_jobs
    caplog.clear()
    w = world()
    w.host.db.execute('ALTER TABLE jobs ADD COLUMN reserved INTEGER DEFAULT 77')
    _only_while_reporting(w, monkeypatch, w.attempts, 'latest', _broken)
    report = _report(w, caplog)
    assert report['state'] is None and report['reason'] == 'resource_report_incomplete'
    assert report['job_reserved_bytes'] == 77
    assert report['accounting_seconds']['score'] is not None and report['admission_age_seconds'] is not None


def test_unreadable_archive_size_keeps_the_state(world, caplog, monkeypatch):
    w = world()
    latest = w.attempts.latest

    class Archive:
        @property
        def bytes(self):
            raise RuntimeError('fault')

    def damaged(db, revision_id):
        got = latest(db, revision_id)
        seen = SimpleNamespace(attempt_id=got[0].attempt_id, state=got[0].state, reason=got[0].reason, archive=Archive())
        return seen, got[1]

    _only_while_reporting(w, monkeypatch, w.attempts, 'latest', damaged)
    report = _report(w, caplog)
    assert report['state'] == 'complete' and report['archive_bytes'] is None
    assert report['reason'] == 'resource_report_incomplete'


@pytest.mark.parametrize('fault, reason', [('no such column: reserved', None),
                                           ('database is locked', 'resource_report_incomplete')])
def test_only_an_absent_reservation_column_is_silent(world, caplog, monkeypatch, fault, reason):
    w = world()
    transaction = w.host.transaction

    class Database:
        def __init__(self, db):
            self.db = db

        def execute(self, sql, *args):
            if sql.startswith('SELECT reserved'):
                raise sqlite3.OperationalError(fault)
            return self.db.execute(sql, *args)

    @contextmanager
    def faulty():
        with transaction() as db:
            yield Database(db)

    _only_while_reporting(w, monkeypatch, w.host, 'transaction', faulty)
    report = _report(w, caplog)
    assert report['job_reserved_bytes'] is None and report['reason'] == reason and report['state'] == 'complete'


def test_restore_after_the_window_is_refused_and_does_not_renew(world, monkeypatch):
    w = world()
    monkeypatch.setattr(w.svc, '_restore_record_problem', lambda revision, payload: None)
    monkeypatch.setattr(w.svc, '_validate_pinned', w.pub.validate)
    w.land(1, None, '8')
    w.land(2, hexid(1), '7.25')
    before = _expiries(w, 1)
    w.clock.t += WINDOW
    out = asyncio.run(w.svc.restore(hexid(1), expected_head=hexid(2), client=CLIENT))
    assert out == RevisionRefusal(('artifacts_expired',))
    assert _expiries(w, 1) == before and w.head() == hexid(2)


def test_bundle_without_a_step_stops_at_the_real_reader(world):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')
    run = w.runs[hexid(0x1002)]
    run.bundle = run.bundle.model_copy(update={
        'payloads': tuple(p for p in run.bundle.payloads if p.path != 'model.step')})
    w.grade(rid)
    attempt = w.attempt(rid)
    assert (attempt.state, attempt.reason, attempt.grade) == ('failed', 'step_unavailable', None)
    assert w.svc.settle(rid).state == 'failed' and w.head() == hexid(1)


@pytest.mark.parametrize('cancel, ended', [(True, ('cancelled', 'cancelled')), (False, ('failed', 'wide_beam_deadline'))])
def test_deadline_reached_after_the_evidence_check(world, monkeypatch, cancel, ended):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')
    w.grade(rid)
    decide, verified, checked = w.svc._decide, w.svc._verified_publication, []

    def passed(db, rev, run, problem):
        found = verified(db, rev, run, problem)
        checked.append(found[0])
        monkeypatch.setattr(w.svc, '_remaining_study_time', lambda attempt: 0)
        return found

    def late(db, rev, *args):
        if cancel:
            w.rs.set_cancel(db, rev.revision_id)
        return decide(db, rev, *args)

    monkeypatch.setattr(w.svc, '_verified_publication', passed)
    monkeypatch.setattr(w.svc, '_decide', late)
    out = w.svc.settle(rid)
    assert checked == [None] and (out.state, out.reason) == ended and w.head() == hexid(1)
