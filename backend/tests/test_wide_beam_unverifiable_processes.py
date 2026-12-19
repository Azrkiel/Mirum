"""F3 regression: lingering-process evidence must not claim "zero" when it could not be checked.

When /proc cannot be listed, the token/owner scans in process_runner cannot see any process, including a
solver that left the ProcessRunner session (the CLI starts it with start_new_session=True, so killpg cannot
reach it). That absence of evidence must surface as "unverifiable", never as a verified count of 0 or a
silent successful owner recovery. The adapter's own _sweep already returns None for this case.

These tests do not spawn processes: /proc is simulated as unreadable (or readable and empty) by patching
pathlib.Path.iterdir for exactly Path('/proc'), so they run on every platform. They pin no new numeric
threshold; they only require the existing evidence fields to distinguish "checked, none" from "not checked".
"""
from __future__ import annotations

import json
import logging
import pathlib

import pytest

import process_runner


def test_startup_retains_unverifiable_owner_until_successful_sweep(monkeypatch):
    import sqlite3
    from types import SimpleNamespace
    from engineering.jobs import JobController
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT)')
    db.execute("INSERT INTO metadata VALUES('process_owner', ?)", (OWNER,))
    controller = object.__new__(JobController)
    controller.store = SimpleNamespace(transaction=lambda: db)
    monkeypatch.setattr(process_runner, 'recover_process_owner', lambda owner: process_runner.UNVERIFIABLE)
    controller._recover_workers()
    assert db.execute("SELECT value FROM metadata WHERE key='unverified_owner:' || ?", (OWNER,)).fetchone() == (OWNER,)
    seen = []
    monkeypatch.setattr(process_runner, 'recover_process_owner', seen.append)
    controller._recover_workers()
    assert OWNER in seen
    assert not db.execute("SELECT key FROM metadata WHERE key LIKE 'unverified_owner:%'").fetchall()
    db.close()
from engineering.program import wide_beam_resources as wbr

RESOURCE_LOGGER = 'engineering.program.wide_beam_resources'
TOKEN = 'a' * 32
OWNER = 'e' * 32
UNVERIFIABLE = (None, 'unverifiable')  # the report's accepted encodings of "not checked"


def _proc(monkeypatch, *, readable):
    """Simulate a procfs in the same namespace, with or without readable process entries."""
    original = pathlib.Path.iterdir
    proc = pathlib.Path('/proc')

    def iterdir(self):
        if self == proc:
            if not readable:
                raise OSError('no /proc on this host')
            return iter(())
        return original(self)

    monkeypatch.setattr(pathlib.Path, 'iterdir', iterdir)
    monkeypatch.setattr(process_runner, '_same_pid_namespace', lambda: True)
    monkeypatch.setattr(process_runner, '_unrestricted_proc', lambda: True)


def _reaped(sample, token=TOKEN):
    sample.observe(token, 'spawned')
    sample.observe(token, 'cleanup')
    sample.observe(token, 'reaped')


# ---------------------------------------------------------------- per-stage process sample

def test_sample_without_proc_reports_unverifiable_not_zero(monkeypatch):
    _proc(monkeypatch, readable=False)
    sample = wbr._ProcessSample()
    _reaped(sample)
    value = sample.report()['owned_processes_after_cleanup']
    assert value != 0, 'no /proc: lingering processes were not checked, yet the report claims zero'
    assert value in UNVERIFIABLE


def test_sample_with_readable_empty_proc_still_reports_verified_zero(monkeypatch):
    """Guard against an over-fix: a scan that really ran and found nothing is a verified 0."""
    _proc(monkeypatch, readable=True)
    sample = wbr._ProcessSample()
    _reaped(sample)
    assert sample.report()['owned_processes_after_cleanup'] == 0


@pytest.mark.parametrize('order', ['verified_then_unverifiable', 'unverifiable_then_verified'])
def test_one_unverifiable_call_keeps_the_stage_unverifiable(monkeypatch, order):
    """Worst case over the stage's calls: a verified clean call must not mask an unchecked one."""
    sample = wbr._ProcessSample()
    for readable in ((True, False) if order == 'verified_then_unverifiable' else (False, True)):
        with monkeypatch.context() as m:
            _proc(m, readable=readable)
            _reaped(sample)
    value = sample.report()['owned_processes_after_cleanup']
    assert value != 0
    assert value in UNVERIFIABLE


def test_attempt_resource_log_never_says_zero_without_proc(monkeypatch, caplog):
    """End to end through AttemptResources.stage and the process observer, as the score stage uses it."""
    _proc(monkeypatch, readable=False)
    resources = wbr.AttemptResources('attempt-f3', 'revision-f3', 420, None, None)
    with caplog.at_level(logging.INFO, logger=RESOURCE_LOGGER):
        with resources.stage('score', worker=True):
            observe = process_runner.process_observer.get()
            assert observe is not None
            for event in ('spawned', 'cleanup', 'reaped'):
                observe(TOKEN, event)
        resources.finish(state='cancelled')
    [report] = [json.loads(r.getMessage().split(' ', 1)[1]) for r in caplog.records
                if r.name == RESOURCE_LOGGER and r.getMessage().startswith('wide_beam_resources ')]
    score = next(row for row in report['stages'] if row['stage'] == 'score')
    assert score['owned_processes_after_cleanup'] != 0, 'false R2/R7 evidence: "no lingering solver"'
    assert score['owned_processes_after_cleanup'] in UNVERIFIABLE


# ---------------------------------------------------------------- startup owner recovery

def test_owner_recovery_without_proc_does_not_report_silent_success(monkeypatch):
    _proc(monkeypatch, readable=True)
    verified = process_runner.recover_process_owner(OWNER)  # scan ran, nothing tagged: genuine success

    _proc(monkeypatch, readable=False)
    try:
        result = process_runner.recover_process_owner(OWNER)
    except Exception:
        return  # refusing is an acceptable way to say "could not verify"
    assert result != verified, 'unverifiable recovery is indistinguishable from verified recovery'
    assert 'unverifiable' in repr(result).lower()


def test_owner_recovery_with_readable_empty_proc_succeeds(monkeypatch):
    """Guard against an over-fix: a real scan that finds no tagged process must not raise."""
    _proc(monkeypatch, readable=True)
    result = process_runner.recover_process_owner(OWNER)
    assert 'unverifiable' not in repr(result).lower()
