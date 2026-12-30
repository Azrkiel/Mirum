"""R17 page regressions: what the list of tested sizes says after a timeout and when nothing is recorded."""
from types import SimpleNamespace

import pytest
import beam_stock_draft as stock
from test_beam_r15 import UI, _evidence


@pytest.mark.parametrize('verdict', ['pass', 'fail', 'inconclusive'])
def test_later_timeout_never_replaces_a_verdict(verdict):
    attempt = _evidence('2', 6, None, state='failed', audited=False, reason='deadline')['wide_beam']['attempts'][-1]
    size = dict(value=6, unit='mm')
    assert stock.outcome(attempt) == 'timeout'
    assert stock.with_current(attempt, [(size, verdict)]) == [(size, verdict)]
    assert stock.with_current(attempt, []) == [(size, 'timeout')]


def test_no_proposal_and_nothing_tested_says_none(monkeypatch):
    beam, ui = _evidence('2', 6, 'fail')['wide_beam'], UI('6')
    monkeypatch.setattr(stock, 'draft', lambda *args: SimpleNamespace(options=(), proposal=None, tested=()))
    stock.show_draft(ui, beam['selection'], beam['attempts'][-1], 8, 'h' * 32)
    assert any('No option is proposed. Tested so far: none.' in line for line in ui.said)


def test_empty_list_says_none():
    beam, ui = _evidence('2', 6, None, state='cancelled', audited=False)['wide_beam'], UI('')
    stock.show_draft(ui, beam['selection'], beam['attempts'][-1], 8, 'h' * 32)
    assert 'Tested so far: none.' in ui.said
