"""A restored head carries the evidence of the revision it names, and only that evidence."""
from copy import deepcopy
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock
from hashlib import sha256
import json

import pytest
from beam_download import _verify, bound_origin, verified_download
from beam_preview import preview
from test_beam_download import records

HEAD = '6'*32


def restored():
    history, evidence, pid = records()
    origin = history['revisions'][0]
    rid = origin['revision_id']
    origin.update(kind='edit', evidence_revision_id=rid)
    row = dict(deepcopy(origin), revision_id=HEAD, kind='restore', derived_from=rid)
    origin['is_current'] = False
    history['revisions'].append(row)
    history['head_revision_id'] = HEAD
    evidence['revision'] = deepcopy(row)
    return history, evidence, pid


@pytest.mark.parametrize('change', ['none', 'unknown origin', 'origin is a restore', 'other program', 'brief differs'])
def test_origin_binding_decides_on_its_own(change):
    history, _, _ = restored()
    origin, row = history['revisions']
    if change == 'unknown origin':
        row['evidence_revision_id'] = '9'*32
    elif change == 'origin is a restore':
        origin.update(kind='restore', evidence_revision_id='9'*32)
    elif change == 'other program':
        origin['program_id'] = '9'*32
    elif change == 'brief differs':
        origin['brief_sha256'] = '0'*64
    assert bound_origin(history, row) == (origin['revision_id'] if change == 'none' else None)


def test_restored_head_offers_its_verified_step():
    assert verified_download(*restored()) == ('a'*64, 8.)


@pytest.mark.parametrize('change', ['not a restore', 'other origin', 'origin missing', 'origin unpublished',
                                    'origin bundle differs', 'evidence names another origin'])
def test_restored_head_refuses_unbound_evidence(change):
    history, evidence, pid = restored()
    origin, row = history['revisions']
    if change == 'not a restore':
        row['kind'] = evidence['revision']['kind'] = 'edit'
    elif change == 'other origin':
        row['evidence_revision_id'] = evidence['revision']['evidence_revision_id'] = '9'*32
    elif change == 'origin missing':
        history['revisions'].remove(origin)
    elif change == 'origin unpublished':
        origin['state'] = 'failed'
    elif change == 'origin bundle differs':
        origin['bundle']['manifest_sha256'] = '0'*64
    else:
        evidence['revision']['evidence_revision_id'] = '9'*32
    assert verified_download(history, evidence, pid) is None


@pytest.mark.parametrize('foreign', [False, True])
def test_restored_revision_preview(foreign):
    history, evidence, pid = restored()
    selection = evidence['wide_beam']['selection']
    selection['permitted'] = dict(kind='range', low_mm=6., high_mm=8.)
    if foreign:
        selection['revision_id'] = '9'*32
    del selection['sha256']
    selection['sha256'] = sha256(json.dumps(selection, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    if foreign:
        with pytest.raises(ValueError):
            preview(history, HEAD, evidence, selection['case_sha256'])
    else:
        assert any('8 mm' in line for line in preview(history, HEAD, evidence, selection['case_sha256']))


def test_restored_head_refusals_are_decisions_not_errors():
    for change in ('program', 'origin is a restore', 'brief_sha256', 'fixed_requirements_sha256', 'selection program',
                   'earlier attempt'):
        history, evidence, pid = restored()
        origin = history['revisions'][0]
        beam = evidence['wide_beam']
        if change == 'program':
            origin['program_id'] = '9'*32
        elif change == 'origin is a restore':
            origin.update(kind='restore', evidence_revision_id='9'*32)
        elif change == 'selection program':
            beam['selection']['program_id'] = '9'*32
        elif change == 'earlier attempt':
            beam['attempts'].insert(0, dict(beam['attempts'][0], attempt_id='5'*32, state='failed', revision_id=HEAD))
        else:
            origin[change] = '0'*64
        assert _verify(history, evidence, pid) is None, change


def _seal(selection):
    selection.pop('sha256', None)
    selection['sha256'] = sha256(json.dumps(selection, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


@pytest.mark.parametrize('change', ['missing', 'unpublished', 'bundle'])
def test_restored_preview_refuses_an_unbound_origin(change):
    history, evidence, pid = restored()
    selection = evidence['wide_beam']['selection']
    selection['permitted'] = dict(kind='range', low_mm=6., high_mm=8.)
    _seal(selection)
    origin = history['revisions'][0]
    if change == 'missing':
        history['revisions'].remove(origin)
    elif change == 'unpublished':
        origin['state'] = 'failed'
    else:
        origin['bundle']['manifest_sha256'] = '0'*64
    with pytest.raises(ValueError):
        preview(history, HEAD, evidence, selection['case_sha256'])


@pytest.mark.parametrize('bound', [True, False])
def test_volume_comparison_with_a_restored_parent(bound):
    history, parent, pid = restored()
    child = '7'*32
    row = dict(deepcopy(history['revisions'][0]), revision_id=child, evidence_revision_id=child, parent=HEAD,
               state='failed', is_current=False)
    history['revisions'].append(row)
    selection = dict(deepcopy(parent['wide_beam']['selection']), revision_id=child, expected_parent=HEAD,
                     selected_mm=7.25, permitted=dict(kind='catalogue', values_mm=[7.25, 8.]))
    _seal(selection)
    if not bound:
        parent['wide_beam']['attempts'][0]['revision_id'] = HEAD
    evidence = dict(revision=deepcopy(row), wide_beam=dict(selection=selection, attempts=[], journal=[]))
    lines = preview(history, child, evidence, selection['case_sha256'], parent)
    assert any('Nominal volume saved' in line for line in lines) is bound


@pytest.mark.parametrize('change', ['none', 'missing', 'unpublished', 'bundle'])
def test_session_page_shows_metrics_only_for_bound_evidence(change, monkeypatch):
    history, evidence, pid = restored()
    for i, row in enumerate(history['revisions']):
        row.update(created_at=str(i), reason=None, parent=None)
    evidence['wide_beam']['attempts'][0].update(signed_margin_mm=.2, grade_reason=None, reason=None)
    origin = history['revisions'][0]
    if change == 'missing':
        history['revisions'].remove(origin)
    elif change == 'unpublished':
        origin['state'] = 'failed'
    elif change == 'bundle':
        origin['bundle']['manifest_sha256'] = '0'*64

    class Stopped(Exception):
        pass

    ui = MagicMock()
    ui.selectbox.return_value = HEAD
    ui.columns.return_value = (MagicMock(), MagicMock())
    ui.button.return_value = ui.toggle.return_value = False
    ui.stop.side_effect = Stopped
    client = MagicMock()
    client.request.side_effect = lambda method, path: history if path.endswith('/history') else evidence
    workspace = SimpleNamespace(WorkspaceClient=lambda *a: client, render_program=None, _show_error=None,
                                WorkspaceError=type('WorkspaceError', (Exception,), {}))
    monkeypatch.setitem(sys.modules, 'streamlit', ui)
    monkeypatch.setitem(sys.modules, 'program_workspace', workspace)
    monkeypatch.setenv('MIRUM_STUDY_API', 'http://fixture')
    monkeypatch.setenv('MIRUM_STUDY_PROGRAM', pid)
    page = str(Path(__file__).with_name('wide_beam_session.py'))
    if change == 'none':
        runpy.run_path(page)
        assert ui.metric.called and ui.download_button.called
    else:
        with pytest.raises(Stopped):
            runpy.run_path(page)
        assert not ui.metric.called and not ui.download_button.called
        ui.error.assert_called_once_with('Revision mismatch. Evidence withheld.')
