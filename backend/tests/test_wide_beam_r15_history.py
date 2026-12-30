"""R15 history and restore regressions left open by the last R14 code review."""
import json
from types import SimpleNamespace

import pytest

from engineering.program import retention
from engineering.program.revisions import load_revision
from engineering.program.wide_beam_attempts import AttemptRefusal
from tests.test_wide_beam_attempts import CLIENT, bundle, compiled, hexid, lock, world  # noqa: F401
from tests.test_wide_beam_r14 import REVISION_V0_2, _errors, _inspect, _published, _restore

V0_1 = 'mirum_program_revision_v0_1'


def _snapshot(w):
    with w.host.transaction() as db:
        ids = [row['id'] for row in db.execute('SELECT id FROM program_revisions').fetchall()]
    steps = {rid: w.attempt(rid).step_sha256 for rid in ids}  # read first: transactions do not nest

    def record(db, rid):
        return SimpleNamespace(model_dump=lambda mode: {'step_sha256': steps[rid]})

    with w.host.transaction() as db:
        return retention._snapshot(db, w.rs, SimpleNamespace(get=record), w.pid, 1e11)


def _relabel(w, rid):
    with w.host.transaction() as db:
        row = db.execute('SELECT record FROM program_revisions WHERE id=?', (rid,)).fetchone()
        db.execute('UPDATE program_revisions SET record=? WHERE id=?',
                   (json.dumps(dict(json.loads(row['record']), schema_version=V0_1)), rid))


def _archived(w, folder, **changes):
    folder.mkdir(parents=True)
    saved = dict(_snapshot(w), **changes)
    saved['replays'] = {rid: '0' * 64 for rid in retention._origins(saved)}
    retention._scientific_files(saved, folder, copy_from=w.archive.root)
    (folder / 'history.json').write_text(json.dumps(saved), encoding='utf-8')
    return saved


def test_archived_history_names_the_version_of_each_record(world):
    w = world()
    first = _published(w, 1, None, '8')
    _relabel(w, first.revision_id)
    row, = _snapshot(w)['revisions']
    assert row['schema_version'] == REVISION_V0_2 and _errors(REVISION_V0_2, row) == []


def test_archive_left_by_an_earlier_build_is_the_same_history(world, tmp_path, monkeypatch):
    w = world()
    first = _published(w, 1, None, '8')
    folder = tmp_path / 'history' / w.pid
    saved = _archived(w, folder)
    saved['revisions'][0]['schema_version'] = V0_1
    attempt = saved['wide_beam']['attempts'][0]
    del attempt['grade']['boundary'], attempt['audit']['stage'], attempt['audit']['runtime'], attempt['audit']['program']
    (folder / 'history.json').write_text(json.dumps(saved), encoding='utf-8')
    monkeypatch.setattr(retention, '_replay_bytes', lambda path, snapshot, rid: b'')
    monkeypatch.setattr(retention, '_check_replay', lambda data, snapshot: (first.revision_id, None))
    current = _snapshot(w)
    retention._verify_existing(folder, w.pid, current)
    with pytest.raises(ValueError, match='differs from active program history'):
        retention._verify_existing(folder, w.pid, dict(current, journal=[]))


def test_wide_history_under_the_earlier_name_is_still_read(world, tmp_path):
    w = world()
    _published(w, 1, None, '8')
    folder = tmp_path / 'history' / w.pid
    saved = _archived(w, folder, schema_version='mirum_program_history_v0_1')
    assert saved['wide_beam']['attempts'] and retention._checked_archive(folder, w.pid) == saved


@pytest.mark.parametrize('version', [V0_1, REVISION_V0_2])
def test_private_build_record_without_its_kind_is_refused(world, version):
    w = world()
    record = dict(_published(w, 1, None, '8').model_dump(mode='json'), schema_version=version)
    del record['bundle']['kind']
    with pytest.raises(ValueError):
        load_revision(json.dumps(record))


def test_restored_revision_reads_the_geometry_record_it_names(world, monkeypatch):
    w = world()
    first = _published(w, 1, None, '8')
    second = _published(w, 2, first.revision_id, '7.25')
    restored = _restore(w, monkeypatch, first.revision_id, second.revision_id)
    asked = []
    monkeypatch.setattr(w.svc, 'verifier', SimpleNamespace(
        evidence=SimpleNamespace(get=lambda db, rid: asked.append(rid))))
    _inspect(w.svc, restored.revision_id)
    assert asked == [first.revision_id]


def test_refused_grade_is_not_reread(world, monkeypatch):
    w = world()
    rid = w.candidate(1, None, thickness='8')
    reread, facts = [], {}

    async def refused(*args, **kwargs):
        return AttemptRefusal('stale_lease')

    async def verify(revision_id):
        reread.append(revision_id)

    monkeypatch.setattr(w.attempts, 'execute', refused)
    monkeypatch.setattr(w.svc, 'verifier', object())
    monkeypatch.setattr(w.svc, '_verify_if_accepted', verify)
    monkeypatch.setattr(w.svc, '_finish_resources', lambda resources, rev, attempt, bundle, f: facts.update(f))
    w.grade(rid)
    assert facts['outcome'] == 'stale_lease' and reread == []
