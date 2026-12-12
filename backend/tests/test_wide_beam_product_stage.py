"""Stage the actual provider-free wide-beam MEL. No automated review on a human's behalf."""
from pathlib import Path
from tests.test_program_equipment_bay_native import CLIENT, stage
from tests.test_program_interface_parity import V1, http_headers, parity_app

SOURCE=Path(__file__).parents[1]/'engineering/fixtures/wide_beam/beam.mir'


def test_disable_study_preserves_staged_history_without_allowing_new_admission(tmp_path, monkeypatch):
    headers = http_headers(CLIENT)
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1')
    with parity_app(tmp_path, monkeypatch, 'native', strict=True) as w:
        pid = w.c.post(f'{V1}/programs', headers=headers).json()['program_id']
        staged = stage(w, pid, SOURCE.read_bytes())
        assert staged.status_code == 201, staged.text
        history = f'{V1}/programs/{pid}/history'
        before = w.c.get(history, headers=headers).json()
        assert staged.json()['revision']['revision_id'] in str(before)
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '0')
    with parity_app(tmp_path, monkeypatch, 'native', strict=True) as w:
        assert w.c.get(history, headers=headers).json() == before
        refused = stage(w, pid, SOURCE.read_bytes())
        assert refused.status_code in (400, 403, 409, 422), refused.text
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
