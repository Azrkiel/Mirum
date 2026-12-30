"""Exercise the real facade up to its durable selection seam. No job or review is issued."""
import asyncio
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from engineering.language.semantic import compile_source
from engineering.program.facade import ProgramInterface, InterfaceFailure
from engineering.program.wide_beam_attempts import to_mm

SOURCE = Path(__file__).parents[1]/'engineering/fixtures/wide_beam/beam.mir'


@pytest.mark.parametrize('authored', ['0.725 cm', '7.250 mm', '7250 um', '0.00725 m'])
@pytest.mark.parametrize('fault', ['none', 'substitution', 'wrong_size'])
def test_bound_authored_selection(monkeypatch, authored, fault):
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1')
    source = SOURCE.read_text().replace('thickness = 8 mm;', 'thickness = '+authored+';')
    compiled = compile_source(source.encode())
    content = compiled.brief_content
    assert content.specification.thickness_mm == 7.25
    payload = source if fault == 'none' else SOURCE.read_text()
    digest = compile_source(payload.encode()).source_sha256 if fault == 'wrong_size' else compiled.source_sha256
    rev = NS(state='staged', lock=NS(capability_id='wide_beam'), revision_id='1'*32,
             source_sha256=digest, brief_sha256=compiled.brief_sha256)
    brief = NS(content=content, brief_sha256=compiled.brief_sha256, review=NS(reviewed_by='fixture'))
    select = Mock(return_value=None)  # stop immediately at the handoff
    face = object.__new__(ProgramInterface)
    face._prelude = lambda: None
    face._view = lambda *_: NS(revision=rev)
    face._brief_for = lambda *_: 'fixture'
    face.briefs = NS(read_brief=lambda _: brief)
    face.service = NS(wide_beam=NS(select=select), source=lambda *a, **k: NS(source=payload))
    with pytest.raises(InterfaceFailure) as exc:
        asyncio.run(face.run(NS(revision_id=rev.revision_id), client='fixture'))
    if fault != 'none':
        select.assert_not_called()
        assert exc.value.error.code == 'record_altered'
    else:
        assert select.call_count == 1
        args = select.call_args.kwargs
        assert (args['value'], args['unit']) == tuple(authored.split())
        assert to_mm(args['value'], args['unit']) == 7.25


@pytest.mark.parametrize('mode', ['text', 'bytes', 'legacy', 'race', 'cancel_pending'])
def test_selection_sqlite_roundtrip_and_duplicate(tmp_path, monkeypatch, mode):
    import sqlite3
    from contextlib import contextmanager
    from engineering.program.wide_beam_attempts import WideBeamAttempts, Selection
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1')
    source = SOURCE.read_text().replace('thickness = 8 mm;', 'thickness = 0.725 cm;')
    compiled = compile_source(source.encode())
    spec = compiled.brief_content.specification
    rev = NS(state='staged', lock=NS(capability_id='wide_beam'), revision_id='1'*32,
             program_id='2'*32, parent='3'*32, source_sha256=compiled.source_sha256,
             fixed_requirements_sha256=compiled.brief_content.fixed_requirements_sha256,
             brief_sha256=compiled.brief_sha256)
    @contextmanager
    def transaction():
        db = sqlite3.connect(tmp_path/'store.db')
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()
    store = NS(transaction=transaction)
    attempts = WideBeamAttempts(store)
    def owned(db, rid, client):
        assert (rid, client) == (rev.revision_id, 'fixture')
        if mode == 'race':
            rev.state = 'running'
        return rev, mode == 'cancel_pending', None
    monkeypatch.setattr(attempts, '_owned_revision', owned)
    allowed = {'kind':'range', 'low_mm':6., 'high_mm':8.}
    if mode == 'legacy':
        old = attempts.select(rev.revision_id, client='fixture', value='7.25', unit='mm',
                              permitted=allowed, case_sha256=spec.case_sha256, reviewed_by='fixture')
        assert isinstance(old, Selection)
    brief = NS(content=compiled.brief_content, brief_sha256=compiled.brief_sha256, review=NS(reviewed_by='fixture'))
    face = object.__new__(ProgramInterface)
    face._prelude = lambda: None
    face._view = lambda *_: NS(revision=rev)
    face._response = lambda *_: rev.state
    face._brief_for = lambda *_: 'fixture'
    face.briefs = NS(read_brief=lambda _: brief)
    calls = []
    async def run(*args, **kw):
        calls.append(args)
        return 'admission seam'
    face._revision_result = lambda result, client: result
    face.service = NS(wide_beam=attempts, run=run,
                      source=lambda *a, **k: NS(source=source.encode() if mode == 'bytes' else source))
    def invoke():
        return asyncio.run(face.run(NS(revision_id=rev.revision_id), client='fixture'))
    if mode == 'race':
        assert invoke() == 'running' and not calls
        return
    if mode in ('legacy','cancel_pending'):
        with pytest.raises(InterfaceFailure) as exc:
            invoke()
        assert not calls
        if mode == 'legacy':
            assert attempts.selection_for(rev.revision_id) == old
            assert exc.value.error.code == 'selection_conflict' and exc.value.error.next_action == 'restage'
        return
    assert invoke() == 'admission seam'
    selected = WideBeamAttempts(store).selection_for(rev.revision_id)
    assert (selected.value, selected.unit, selected.selected_mm) == ('0.725','cm',7.25)
    assert selected.permitted == allowed and selected.case_sha256 == spec.case_sha256
    assert selected.reviewed_by == 'fixture' and selected.expected_parent == rev.parent
    assert invoke() == 'admission seam' and attempts.selection_for(rev.revision_id) == selected
    with transaction() as db:
        assert db.execute("select count(*) from wide_beam_attempt_journal where event='selected'").fetchone()[0] == 1
