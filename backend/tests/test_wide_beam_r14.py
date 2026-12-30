"""R14 regressions: published v0_1 schemas stay as published, a cancel caught at the head update is recorded as
cancelled, a restored revision shows its evidence, and a cancelled grade is reported as cancelled."""
import asyncio
import hashlib
import json
import logging
import os
import sys
import threading
from types import SimpleNamespace

import jsonschema
import pytest

import process_runner
from engineering.program import facade
from engineering.program import interface as api
from engineering.program.revisions import ProgramRevision
from engineering.program import retention
from engineering.program.revisions import load_revision
from engineering.program.schema_export import SCHEMA_DIR, generated
from tests.test_mq13_lifecycle import _record_passing_settings
from tests.test_wide_beam_attempts import CLIENT, bundle, compiled, hexid, lock, world  # noqa: F401

# Schema files as published at 2d64f4d3338f44287b6e5b9c3e68f06c589fadfa.
PUBLISHED = {
    'mirum_program_revision_v0_1.schema.json': 'e444fe2264d88f53b9d5af72a32ad9edd5f066bd710043bf203c37ad0dc9578d',
    'mirum_program_journal_v0_1.schema.json': 'fcc6ba526685df98afedcab7ca2c5773a6e40b6c731a1c2026b303b400d53d3c',
    'mirum_program_api_v0_1_inspect_bundle.schema.json': '21747d32b7a8008991628e6cb46756c17388dea1211445e38862dce9ba04f19a',
    'mirum_program_api_v0_1_journal_line.schema.json': '424cb9c0bfb5a9f040f7cd0a9d514114cabcb493165a42129ddb568cf517f2ba'
}
REVISION_V0_2 = 'mirum_program_revision_v0_2'
ELIGIBILITY_KEY = 'wide_beam_eligibility_digest'  # fits the published v0_1 journal key pattern


def _errors(name, record):
    schema = json.loads((SCHEMA_DIR / f'{name}.schema.json').read_text(encoding='utf-8'))
    return [e.message[:200] for e in jsonschema.Draft202012Validator(schema).iter_errors(record)]


def _published(w, n, parent, thickness):
    rid = w.candidate(n, parent, thickness=thickness)
    w.grade(rid)
    _record_passing_settings(w, rid)
    out = w.svc.settle(rid)
    assert out.state == 'published', out.reason
    return out


def _restore(w, monkeypatch, target, head):
    monkeypatch.setattr(w.svc, '_restore_record_problem', lambda revision, payload: None)
    monkeypatch.setattr(w.svc, '_validate_pinned', w.pub.validate)
    out = asyncio.run(w.svc.restore(target, expected_head=head, client=CLIENT))
    assert isinstance(out, ProgramRevision), out
    return out


def _inspect(service, rid):
    face = facade.ProgramInterface.__new__(facade.ProgramInterface)
    face.service = service
    return asyncio.run(face.inspect(api.InspectRequest(revision_id=rid), client=CLIENT))


# ---- D-7: a changed record shape takes the next version

@pytest.mark.parametrize('name', PUBLISHED)
def test_published_v0_1_schema_is_unchanged(name):
    assert hashlib.sha256((SCHEMA_DIR / name).read_bytes()).hexdigest() == PUBLISHED[name]
    assert hashlib.sha256(generated()[name].encode()).hexdigest() == PUBLISHED[name]  # the models, not only the file


def test_wide_beam_publication_is_written_as_v0_2(world):
    w = world()
    rev = _published(w, 1, None, '8')
    assert rev.schema_version == REVISION_V0_2
    assert _errors(REVISION_V0_2, rev.model_dump(mode='json')) == []


def test_wide_beam_journal_satisfies_the_published_schema(world):
    w = world()
    rev = _published(w, 1, None, '8')
    entries = w.svc.journal(w.pid, client=CLIENT)
    assert [_errors('mirum_program_journal_v0_1', e.model_dump(mode='json')) for e in entries] == [[]] * len(entries)
    entry, = [e for e in entries if e.event == 'published' and e.revision_id == rev.revision_id]
    assert len(entry.detail[ELIGIBILITY_KEY]) == 64


def test_v0_1_revision_refuses_a_private_build_bundle(world):
    w = world()
    rev = _published(w, 1, None, '8')
    with pytest.raises(ValueError):
        ProgramRevision.model_validate(dict(rev.model_dump(), schema_version='mirum_program_revision_v0_1'))


def test_wide_beam_rows_written_before_v0_2_stay_readable(world, monkeypatch):
    w = world()
    first = _published(w, 1, None, '8')
    second = _published(w, 2, first.revision_id, '7.25')
    with w.host.transaction() as db:
        record = json.loads(db.execute('SELECT record FROM program_revisions WHERE id=?',
                                       (first.revision_id,)).fetchone()['record'])
        record['schema_version'] = 'mirum_program_revision_v0_1'
        db.execute('UPDATE program_revisions SET record=? WHERE id=?', (json.dumps(record), first.revision_id))
        db.execute('INSERT INTO program_journal(program_id, revision_id, event, detail, created) VALUES (?,?,?,?,?)',
                   (w.pid, first.revision_id, 'published', json.dumps({'wide_beam_eligibility_sha256': 'a' * 64}), 1.0))
    w.start()
    old = w.svc.view(first.revision_id, client=CLIENT).revision
    assert old.schema_version == 'mirum_program_revision_v0_1' and old.bundle == first.bundle
    assert w.svc.journal(w.pid, client=CLIENT)[-1].detail == {ELIGIBILITY_KEY: 'a' * 64}
    restored = _restore(w, monkeypatch, first.revision_id, second.revision_id)
    assert restored.schema_version == REVISION_V0_2 and restored.bundle == first.bundle


# ---- D-8: a cancel caught at the head update

def test_cancel_flag_at_the_head_update_is_recorded_as_cancelled(world, monkeypatch):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')
    w.grade(rid)
    promote = w.rs.promote

    def cancelled_first(db, revision, **fields):
        assert w.rs.set_cancel(db, revision.revision_id)
        return promote(db, revision, **fields)

    monkeypatch.setattr(w.rs, 'promote', cancelled_first)
    out = w.svc.settle(rid)
    assert (out.state, out.reason, w.head()) == ('cancelled', 'cancelled', hexid(1))
    assert w.attempt(rid).state == 'cancelled'


def test_moved_head_at_the_head_update_stays_a_conflict(world, monkeypatch):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')
    w.grade(rid)
    monkeypatch.setattr(w.rs, 'promote', lambda db, revision, **fields: None)
    out = w.svc.settle(rid)
    assert (out.state, out.reason, w.head()) == ('conflict', 'stale_parent', hexid(1))


# ---- D-9: a restored revision shows the evidence it names

def test_restored_revision_shows_its_wide_beam_evidence(world, monkeypatch):
    w = world()
    first = _published(w, 1, None, '8')
    second = _published(w, 2, first.revision_id, '7.25')
    before = _inspect(w.svc, first.revision_id).wide_beam
    restored = _restore(w, monkeypatch, first.revision_id, second.revision_id)
    shown = _inspect(w.svc, restored.revision_id)
    assert shown.revision.evidence_revision_id == first.revision_id
    assert shown.wide_beam['attempts'] and shown.wide_beam == before
    assert _inspect(w.svc, first.revision_id).wide_beam == before


# ---- D-10: resource report of a cancelled grade

def test_cancelled_grade_is_reported_as_cancelled(world, caplog):
    caplog.set_level(logging.INFO, logger='engineering.program.wide_beam_resources')
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')
    entered, release = threading.Event(), threading.Event()

    def slow(order):
        entered.set()
        assert release.wait(30)

    w.grader.on_score = slow

    async def go():
        task = asyncio.create_task(w.svc._grade_wide_beam(rid))
        try:
            assert await asyncio.to_thread(entered.wait, 30)
            await w.svc.cancel(rid, client=CLIENT)
        finally:
            release.set()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(go())
    reports = [json.loads(r.getMessage().split(' ', 1)[1]) for r in caplog.records
               if r.getMessage().startswith('wide_beam_resources ')]
    first, last = reports
    assert (first['state'], first['grade_outcome']) == ('complete', 'graded')
    assert (last['state'], last['grade_outcome']) == ('cancelled', 'cancelled')


def _reap(monkeypatch, scans, unrestricted=True):
    """Run the production reap over scripted /proc scans; return the process counts seen once it is reaped."""
    left = list(scans)
    monkeypatch.setattr(process_runner, '_scan_tagged_pids', lambda needle: left.pop(0) if len(left) > 1 else left[0])
    monkeypatch.setattr(process_runner, '_signal_tagged_pid', lambda pid, needle: True)
    monkeypatch.setattr(process_runner, '_collect_exited', lambda pids: set())  # scripted ids are not real processes
    monkeypatch.setattr(process_runner, '_same_pid_namespace', lambda: True)
    monkeypatch.setattr(process_runner, '_unrestricted_proc', lambda: unrestricted)
    seen = []

    async def exited():
        return -9

    async def go():
        token = process_runner.process_observer.set(
            lambda tag, event: seen.append(process_runner._token_pids(tag)) if event == 'reaped' else None)
        try:
            child = SimpleNamespace(stdin=SimpleNamespace(close=lambda: None), returncode=-9, wait=exited)
            await asyncio.wait_for(process_runner.ProcessRunner(drain_timeout=0.01)._reap(child, 'a' * 32), 10)
        finally:
            process_runner.process_observer.reset(token)

    asyncio.run(go())
    return seen


def test_reap_waits_for_a_killed_process_that_is_still_exiting(monkeypatch):
    # An exiting process denies its environment for a moment, so the scan is briefly incomplete.
    monkeypatch.setattr(process_runner, '_EXIT_SETTLE', 30)  # a slow host must not decide this test
    assert _reap(monkeypatch, [([7], True)] + [([], False)] * 12 + [([], True)]) == [[]]


def test_reap_never_reports_zero_when_the_scan_stays_incomplete(monkeypatch):
    assert _reap(monkeypatch, [([7], True), ([], False)]) == [None]


def test_reap_waits_when_the_process_was_already_exiting(monkeypatch):
    assert _reap(monkeypatch, [([], False)] * 3 + [([], True)]) == [[]]


def test_reap_does_not_wait_when_the_scan_can_never_be_complete(monkeypatch):
    # The second scan would be complete, so waiting for it would show up as a verified count.
    left = [([], False)] * 2 + [([], True)]
    assert _reap(monkeypatch, left, unrestricted=False) == [None]


@pytest.mark.skipif(os.name != 'posix', reason='needs a POSIX process group')
def test_cancelled_real_process_reports_a_verified_zero():
    seen = []

    async def go():
        spawned = asyncio.Event()

        def observe(tag, event):
            if event == 'spawned':
                spawned.set()
            elif event == 'reaped':
                seen.append(process_runner._token_pids(tag))

        token = process_runner.process_observer.set(observe)
        try:
            task = asyncio.create_task(process_runner.ProcessRunner().run(
                [sys.executable, '-c', 'import time; x = bytearray(200_000_000); time.sleep(60)']))
            await asyncio.wait_for(spawned.wait(), 20)
            await asyncio.sleep(1)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        finally:
            process_runner.process_observer.reset(token)

    asyncio.run(go())
    assert seen == [[]]


def test_cancel_takes_precedence_over_a_moved_head(world):
    w = world()
    w.land(1, None, '8')
    rid = w.candidate(2, hexid(1), thickness='7.25')
    w.grade(rid)
    other = w.land(3, hexid(1), '7.25')
    assert w.head() == other.revision_id
    with w.host.transaction() as db:
        assert w.rs.set_cancel(db, rid)
    out = w.svc.settle(rid)
    assert (out.state, out.reason, w.head()) == ('cancelled', 'cancelled', other.revision_id)


@pytest.mark.parametrize('version', ['mirum_program_revision_v0_1', REVISION_V0_2])
@pytest.mark.parametrize('change', ['none', 'state', 'capability'])
def test_private_build_record_loads_only_as_a_published_wide_beam_revision(world, version, change):
    w = world()
    record = dict(_published(w, 1, None, '8').model_dump(mode='json'), schema_version=version)
    if change == 'none':
        assert load_revision(json.dumps(record)).schema_version == version
        return
    if change == 'state':
        record.update(state='failed', published_seq=None)
    else:
        record['lock']['capability_id'] = w.lock.capability_id
    with pytest.raises(ValueError, match='requires a published wide-beam revision'):
        load_revision(json.dumps(record))


def _snapshot(w, program_id):
    evidence = SimpleNamespace(get=lambda db, rid: None)
    now = 1e11  # past the retention age of every fixture record, whatever clock wrote it
    with w.host.transaction() as db:
        return retention._snapshot(db, w.rs, evidence, program_id, now)


def test_history_with_wide_beam_records_takes_the_next_version(world):
    w = world()
    plain = _snapshot(w, w.svc.create_program(CLIENT))
    _published(w, 1, None, '8')
    wide = _snapshot(w, w.pid)
    assert plain['schema_version'] == 'mirum_program_history_v0_1' and 'wide_beam' not in plain
    assert wide['schema_version'] == 'mirum_program_history_v0_2' and wide['wide_beam']['attempts']


@pytest.mark.parametrize('version, readable', [('mirum_program_history_v0_1', True), ('mirum_program_history_v0_2', True),
                                               ('mirum_program_history_v0_3', False)])
def test_history_reader_accepts_only_known_versions(world, tmp_path, version, readable):
    w = world()
    pid = w.svc.create_program(CLIENT)
    folder = tmp_path / 'history' / pid
    folder.mkdir(parents=True)
    saved = dict(_snapshot(w, pid), schema_version=version, replays={})
    (folder / 'history.json').write_text(json.dumps(saved), encoding='utf-8')
    if readable:
        assert retention._checked_archive(folder, pid) == saved
    else:
        with pytest.raises(ValueError):
            retention._checked_archive(folder, pid)


def test_history_with_an_older_private_build_row_takes_the_next_version(world, monkeypatch):
    w = world()
    first = _published(w, 1, None, '8')
    record = dict(first.model_dump(mode='json'), schema_version='mirum_program_revision_v0_1')
    with w.host.transaction() as db:
        db.execute('UPDATE program_revisions SET record=? WHERE id=?', (json.dumps(record), first.revision_id))
    monkeypatch.setattr(retention, '_scientific_history', lambda db, program_id: {})
    assert _snapshot(w, w.pid)['schema_version'] == 'mirum_program_history_v0_2'


def test_v0_2_label_needs_a_private_build_bundle(world):
    w = world()
    record = _published(w, 1, None, '8').model_dump(mode='json')
    del record['bundle']['kind']
    with pytest.raises(ValueError):
        load_revision(json.dumps(record))


def test_reap_checks_the_proc_mount_once(monkeypatch):
    calls = []
    monkeypatch.setattr(process_runner.ProcessRunner, '_scan_can_settle', staticmethod(lambda: calls.append(1) or True))
    assert _reap(monkeypatch, [([], False)] * 5 + [([], True)]) == [[]]
    assert calls == [1]
