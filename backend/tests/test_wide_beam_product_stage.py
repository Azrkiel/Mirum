"""Stage the actual provider-free wide-beam MEL. No automated review on a human's behalf."""
from pathlib import Path
from tests.test_program_equipment_bay_native import CLIENT, review, stage
from tests.test_program_interface_parity import V1, http_headers, parity_app

SOURCE=Path(__file__).parents[1]/'engineering/fixtures/wide_beam/beam.mir'


def test_disable_study_preserves_staged_history_without_allowing_new_admission(tmp_path, monkeypatch):
    headers = http_headers(CLIENT)
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1')
    with parity_app(tmp_path, monkeypatch, 'native', strict=True) as w:
        pid = w.c.post(f'{V1}/programs', headers=headers).json()['program_id']
        staged = stage(w, pid, SOURCE.read_bytes())
        assert staged.status_code == 201, staged.text
        rid = review(w, staged)
        history = f'{V1}/programs/{pid}/history'
        before = w.c.get(history, headers=headers).json()
        assert rid in str(before) and before['head_revision_id'] is None
        with w.service.store.transaction() as db:
            assert not db.execute('SELECT 1 FROM jobs').fetchone()
            assert not db.execute('SELECT 1 FROM wide_beam_attempts').fetchone()
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '0')
    with parity_app(tmp_path, monkeypatch, 'native', strict=True) as w:
        assert w.c.get(history, headers=headers).json() == before
        refused = stage(w, pid, SOURCE.read_bytes())
        assert refused.status_code == 422, refused.text
        assert (refused.json()['kind'], refused.json()['code']) == ('unsupported', 'MEL-S011')
        denied = w.c.post(f'{V1}/revisions/{rid}/run', headers=headers)
        assert denied.status_code == 503, denied.text
        assert (denied.json()['kind'], denied.json()['code']) == ('unavailable', 'runtime_missing')
        with w.service.store.transaction() as db:
            assert not db.execute('SELECT 1 FROM jobs').fetchone()
            assert not db.execute('SELECT 1 FROM wide_beam_attempts').fetchone()
        assert w.c.get(history, headers=headers).json() == before


def test_wide_beam_stage_is_reviewable_without_dispatch(tmp_path,monkeypatch):
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY','1')
    with parity_app(tmp_path,monkeypatch,'native',strict=True) as w:
        headers=http_headers(CLIENT)
        created=w.c.post(f'{V1}/programs',headers=headers)
        assert created.status_code==201,created.text
        pid=created.json()['program_id']
        assert SOURCE.is_file(), 'reviewable wide-beam MEL fixture must ship with the program'
        staged=stage(w,pid,SOURCE.read_bytes())
        assert staged.status_code==201,staged.text
        result=staged.json();assert result['review_fields'] and result['revision']['brief_sha256']
        assert w.c.get(f'{V1}/programs/{pid}/history',headers=headers).json()['head_revision_id'] is None
