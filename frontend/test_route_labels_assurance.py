"""J0: pure UI helpers for the assurance level (no streamlit)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))

import route_labels as R  # noqa: E402


def test_level_text_matches_the_server_ladder():
    from engineering import assurance
    assert R.LEVELS == assurance.LEVELS
    assert R.LEVEL_TEXT == assurance.LEVEL_TEXT


@pytest.mark.parametrize('level', ['L0', 'L1', 'L2', 'L3', 'L4'])
def test_level_label(level):
    assert R.level_label(level).startswith(f'Assurance {level}: ')


def test_level_label_none_and_unknown():
    assert R.level_label('none') == 'Assurance: none (no delivered geometry passed its checks)'
    for bad in (None, '', 'L5', 'checked_design', 3, ['L1']):
        assert R.level_label(bad) is None


def test_rows_and_blocked_from_a_server_detail():
    from engineering import assurance
    detail = assurance.freeform_fields(sandbox_execution='passed', geometry_certificate='passed')['assurance_detail']
    assert R.level_rows(detail) == [
        dict(check='sandbox execution', evidences='L0', state='passed'),
        dict(check='geometry certificate', evidences='L1', state='passed'),
        dict(check='intent check', evidences='L1', state='not evaluated')]
    assert R.blocked_text(detail) == 'L1 not earned: intent check did not pass.'
    full = assurance.freeform_fields(sandbox_execution='passed', geometry_certificate='passed',
                                     intent_check='passed')['assurance_detail']
    assert R.blocked_text(full) is None


def test_malformed_details_render_nothing():
    for bad in (None, [], {'checks': 'x'}, {'checks': [{'id': 3}]}, {'checks': [None]}):
        assert R.level_rows(bad) == []
    for bad in (None, {'blocked_by': 'L1'}, {'blocked_by': {'rung': 'L9', 'checks': []}},
                {'blocked_by': {'rung': 'L1', 'checks': 'x'}}):
        assert R.blocked_text(bad) is None
