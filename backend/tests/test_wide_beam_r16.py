"""R16 regressions from the R15 evidence reviews: malformed receipts, and what the resource report accounts for."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging

import pytest

from engineering.capabilities import CAPABILITY
from engineering.program.wide_beam_attempts import EligibilityRefused
from tests.test_wide_beam_attempts import bundle, compiled, hexid, lock, world  # noqa: F401


@pytest.mark.parametrize('receipt, reason', [
    (None, 'receipt_invalid'), ({'status': 'excellent'}, 'unknown_status'),
    ({'status': 'pass', 'measurement': {}}, 'measurement_invalid')])
def test_malformed_receipt_names_its_stage_and_runtime(world, receipt, reason):
    w = world()
    w.grader.score = lambda order, step, out: receipt
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    grade = w.attempt(rid).grade
    assert (grade.status, grade.reason, grade.stage) == ('grader_failure', reason, 'score')
    assert grade.runtime and grade.runtime['grader']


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


def test_remaining_budget_counts_from_admission(world, caplog, monkeypatch):
    w = world()
    clock, score = w.svc.clock, w.grader.score

    def later(order, step, out):
        monkeypatch.setattr(w.svc, 'clock', lambda: clock() + 30)
        return score(order, step, out)

    w.grader.score = later
    report = _report(w, caplog)
    assert report['budget_remaining_seconds'] == pytest.approx(report['budget_seconds'] - report['admission_age_seconds'])
    assert report['admission_age_seconds'] >= 30


def test_delivered_reread_is_accounted_for(world, caplog, monkeypatch):
    w = world()

    async def reread(revision_id):
        await asyncio.sleep(.05)

    monkeypatch.setattr(w.svc, 'verifier', object())
    monkeypatch.setattr(w.svc, '_verify_if_accepted', reread)
    report = _report(w, caplog)
    row, = [r for r in report['stages'] if r['stage'] == 'reread']
    assert report['accounting_seconds']['reread'] == row['wall_seconds'] >= .04


def test_remaining_budget_survives_another_report_fault(world, caplog, monkeypatch):
    w = world()
    clock, score = w.svc.clock, w.grader.score

    def later(order, step, out):
        monkeypatch.setattr(w.svc, 'clock', lambda: clock() + 30)
        return score(order, step, out)

    def broken(*args):
        raise RuntimeError('accounting')

    w.grader.score = later
    monkeypatch.setattr(w.svc, '_accounting', broken)
    report = _report(w, caplog)
    assert report['reason'] == 'resource_report_incomplete'
    assert report['budget_remaining_seconds'] <= report['budget_seconds'] - 30


def test_unreadable_clock_leaves_the_remaining_budget_empty(world, caplog, monkeypatch):
    w = world()
    remaining, finish = w.svc._remaining_study_time, w.svc._finish_resources

    def broken(attempt):
        raise RuntimeError('clock')

    def late(*args):
        monkeypatch.setattr(w.svc, '_remaining_study_time', broken)
        try:
            return finish(*args)
        finally:
            monkeypatch.setattr(w.svc, '_remaining_study_time', remaining)

    monkeypatch.setattr(w.svc, '_finish_resources', late)
    report = _report(w, caplog)
    assert report['budget_remaining_seconds'] is None and report['reason'] == 'resource_report_incomplete'
    assert report['accounting_seconds']['score'] is not None and report['state'] is not None


def test_absent_step_is_missing_and_names_no_failed_stage(world):
    w = world()
    w.svc._read_candidate_step = lambda job_id, bundle: b''
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    grade = w.attempt(rid).grade
    assert (grade.status, grade.reason, grade.stage) == ('missing', 'empty_or_absent_step', None)
    assert w.svc.settle(rid).state == 'failed' and w.head() is None


def test_valid_and_missing_results_name_no_failed_stage(world):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    grade = w.attempt(rid).grade
    assert (grade.status, grade.stage, grade.runtime) == ('pass', None, None)
    w = world()
    w.grader.score = lambda order, step, out: {'status': 'missing', 'reason': 'empty_or_absent_step'}
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    grade = w.attempt(rid).grade
    assert (grade.status, grade.reason, grade.stage) == ('missing', 'empty_or_absent_step', None)


def test_report_states_the_admitted_concurrency(world, caplog):
    assert _report(world(), caplog)['admitted_concurrency'] == CAPABILITY.resources.active_jobs > 0


def test_cancel_recorded_during_a_failing_settlement_is_a_cancel(world, monkeypatch):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)

    def refused(db, rev, run, validation_problem):
        w.rs.set_cancel(db, rid)
        return 'wide_beam_deadline', None

    monkeypatch.setattr(w.svc, '_verified_publication', refused)
    out = w.svc.settle(rid)
    assert (out.state, out.reason) == ('cancelled', 'cancelled') and w.head() is None


@pytest.mark.parametrize('cancel, ended', [(True, ('cancelled', 'cancelled')), (False, None)])
@pytest.mark.parametrize('path, plain', [
    ('moved head', ('conflict', 'stale_parent')), ('job missing', ('failed', 'job_missing')),
    ('job unreadable', ('failed', 'job_record_invalid')), ('evidence changed', ('failed', 'wide_beam_evidence_changed')),
    ('not eligible', ('failed', 'wide_beam_unevaluated')), ('no archive', ('failed', 'wide_beam_archive_missing')),
    ('deadline', ('failed', 'wide_beam_deadline'))])
def test_unpublished_ends_yield_to_a_late_cancel(world, monkeypatch, path, plain, cancel, ended):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')
    w.grade(rid)
    decide, program = w.svc._decide, w.rs.program

    def late(db, rev, cancelled, run, problem, archived, validated):
        if path == 'moved head':
            monkeypatch.setattr(w.rs, 'program', lambda d, p: dict(program(d, p), head=hexid(9)))
        if path == 'job missing':
            run = None
        if path == 'no archive':
            validated = None
        if path == 'deadline':
            monkeypatch.setattr(w.svc, '_remaining_study_time', lambda attempt: 0)
        if path == 'job unreadable':
            run = False
        if path == 'evidence changed':
            monkeypatch.setattr(w.svc, '_unchanged', lambda *args: False)
            monkeypatch.setattr(w.svc, '_archive_fault', lambda attempt: None)
        if path == 'not eligible':
            def refuse(*args):
                raise EligibilityRefused('wide_beam_unevaluated')
            monkeypatch.setattr(w.attempts, 'record_eligibility', refuse)
        if cancel:
            w.rs.set_cancel(db, rev.revision_id)
        return decide(db, rev, cancelled, run, problem, archived, validated)

    monkeypatch.setattr(w.svc, '_decide', late)
    out = w.svc.settle(rid)
    assert (out.state, out.reason) == (ended or plain)
    monkeypatch.setattr(w.rs, 'program', program)
    assert w.head() == hexid(1)


def test_failing_settlement_without_a_cancel_stays_failed(world, monkeypatch):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    monkeypatch.setattr(w.svc, '_verified_publication', lambda *args: ('wide_beam_deadline', None))
    out = w.svc.settle(rid)
    assert (out.state, out.reason) == ('failed', 'wide_beam_deadline')
