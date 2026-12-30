"""R15 page and stock regressions: every recorded outcome reaches the ranking, tested sizes are listed, attempt
problems are told apart in words, and the page states the frame, contact rule, material and claim limits."""
import json
from hashlib import sha256

import pytest
import beam_stock_draft as stock
import wide_beam_workspace as workspace
from beam_preview import preview
from test_beam_download import records

REQ = 'a' * 64
CASE = 'c' * 64


def _evidence(rid, mm, verdict, *, state='withheld', audited=True, reason=None, req=REQ):
    selection = dict(revision_id=rid, selected_mm=mm, fixed_requirements_sha256=req, case_sha256=CASE,
                     permitted=dict(kind='range', low_mm=6, high_mm=8), sha256='b' * 64)
    attempt = dict(revision_id=rid, selected_mm=mm, verdict=verdict, state=state, audited=audited, reason=reason,
                   attempt_id=rid)
    return dict(wide_beam=dict(selection=selection, attempts=[attempt]))


def _program(*items):
    evidence = {e['wide_beam']['selection']['revision_id']: e for e in items}
    rows = [dict(revision_id=rid, kind='edit', created_at=str(i),
                 fixed_requirements_sha256=e['wide_beam']['selection']['fixed_requirements_sha256'])
            for i, (rid, e) in enumerate(evidence.items())]
    return dict(revisions=rows), evidence


# ---- O-3: the shipped draft ranks with every recorded outcome

def test_outcomes_collects_each_recorded_result_for_the_same_requirements():
    history, evidence = _program(
        _evidence('1', 8, 'pass', state='published'), _evidence('2', 6, 'fail'),
        _evidence('3', 6.56162, 'inconclusive'),
        _evidence('4', 7, None, state='interrupted', audited=False, reason='deadline_dispatched'),
        _evidence('5', 7.5, 'pass', state='failed', audited=False, reason='wide_beam_audit_failed'),
        _evidence('6', 7.75, 'fail', req='d' * 64), _evidence('7', 7.8, None, state='cancelled', audited=False))
    found = stock.outcomes(history, evidence, evidence['2']['wide_beam']['selection'])
    assert [(s['value'], kind) for s, kind in found] == [
        (8, 'pass'), (6, 'fail'), (6.56162, 'inconclusive'), (7, 'timeout'), (7.5, 'unresolved')]


def test_later_attempt_of_a_revision_does_not_hide_its_audited_verdict():
    history, evidence = _program(_evidence('1', 7, 'fail'))
    beam = evidence['1']['wide_beam']
    beam['attempts'].append(dict(beam['attempts'][0], verdict=None, state='interrupted', audited=False,
                                 reason='deadline_dispatched'))
    assert [kind for _, kind in stock.outcomes(history, evidence, beam['selection'])] == ['fail']


@pytest.mark.parametrize('code, kind', [('timeout', 'timeout'), ('scoring_runtime_budget', 'timeout'),
                                        ('unavailable', None), ('evidence_invalid', 'unresolved')])
def test_grade_code_decides_what_a_failed_attempt_says(code, kind):
    assert stock.outcome(dict(state='failed', verdict='grader_failure', audited=False,
                              reason='wide_beam_grader_failure', grade_reason=code)) == kind


def test_revision_of_another_case_is_left_out_of_the_ranking():
    old, current = _evidence('1', 8, 'pass', state='published'), _evidence('2', 6, 'fail')
    old['wide_beam']['selection']['case_sha256'] = 'd' * 64
    history, evidence = _program(old, current)
    assert [s['value'] for s, _ in stock.outcomes(history, evidence, current['wide_beam']['selection'])] == [6]


def _draft(text, current, *others):
    history, evidence = _program(*others, current)
    beam = current['wide_beam']
    return stock.draft(text, beam['selection'], beam['attempts'][-1], 8,
                       stock.outcomes(history, evidence, beam['selection']))


def test_inconclusive_option_leaves_the_confirmed_pass():
    ranking = _draft('6.56162, 8', _evidence('3', 6.56162, 'inconclusive'), _evidence('1', 8, 'pass', state='published'))
    assert ranking.proposal.basis == 'confirmed_pass' and float(ranking.proposal.option.thickness_mm) == 8
    assert dict(ranking.tested) == {'6.56162': 'inconclusive', '8': 'pass'}


def test_timed_out_option_is_not_proposed_again():
    ranking = _draft('7, 8', _evidence('2', 6, 'fail'),
                     _evidence('4', 7, None, state='interrupted', audited=False, reason='deadline_graded'))
    assert float(ranking.proposal.option.thickness_mm) == 8 and dict(ranking.tested)['7'] == 'timeout'


def test_later_timeout_does_not_replace_a_confirmed_pass_of_the_same_size():
    ranking = _draft('7, 8', _evidence('4', 7, None, state='interrupted', audited=False, reason='deadline_graded'),
                     _evidence('1', 7, 'pass', state='published'))
    assert dict(ranking.tested)['7'] == 'pass' and ranking.proposal.basis == 'confirmed_pass'
    assert float(ranking.proposal.option.thickness_mm) == 7


@pytest.mark.parametrize('state, audited, verdict, shown', [
    ('published', True, 'pass', True), ('withheld', True, 'fail', True), ('complete', True, 'pass', True),
    ('failed', True, 'pass', False), ('withheld', False, 'fail', False), ('withheld', True, 'invalid', False)])
def test_verdict_is_shown_only_when_its_evidence_stands(state, audited, verdict, shown):
    from beam_status import shows_verdict
    assert shows_verdict(dict(state=state, audited=audited, verdict=verdict)) is shown


# ---- G-2: the estimate decides the order

def test_options_are_ordered_by_the_estimate(monkeypatch):
    catalogue = [dict(value=v, unit='mm') for v in (7.25, 8)]
    order = lambda: [float(o.thickness_mm) for o in workspace.rank_stock(catalogue, requirements_sha256=REQ).options]
    assert order() == [7.25, 8]
    monkeypatch.setattr(workspace, 'estimate_mm', lambda h: float(h) / 100)
    assert order() == [8, 7.25]


# ---- G-3: tested sizes are listed even when they are not typed again

class UI:
    def __init__(self, text):
        self.typed, self.said = text, []

    def text_input(self, *args, **kwargs):
        return self.typed

    def __getattr__(self, name):
        return lambda *args, **kwargs: self.said.append(str(args[0]) if args else '')


def test_no_proposal_lists_the_sizes_already_tested():
    current = _evidence('2', 6, 'fail')
    history, evidence = _program(_evidence('1', 8, 'pass', state='published'), current)
    beam, ui = current['wide_beam'], UI('6.25, 6.5')
    assert stock.show_draft(ui, beam['selection'], beam['attempts'][-1], 8, 'h' * 32,
                            stock.outcomes(history, evidence, beam['selection'])) is None
    text = ' '.join(ui.said)
    assert '6 mm fail' in text and '8 mm pass' in text and '0.500 mm limit remains unresolved' in text


# ---- G-1: problems are told apart in words

@pytest.mark.parametrize('attempt, words', [
    (dict(state='withheld', reason='wide_beam_invalid', verdict='invalid', grade_reason='boundary_missing'), 'Invalid geometry'),
    (dict(state='withheld', reason='wide_beam_missing', verdict='missing'), 'No STEP delivered'),
    (dict(state='failed', reason='wide_beam_audit_failed', verdict=None), 'Incomplete evidence'),
    (dict(state='failed', reason='wide_beam_archive_missing', verdict='pass'), 'Incomplete evidence'),
    (dict(state='failed', reason='native_capacity_busy', verdict=None), 'Checker unavailable'),
    (dict(state='failed', reason='wide_beam_worker_unavailable', verdict='grader_failure'), 'Checker unavailable'),
    (dict(state='failed', reason='wide_beam_grader_failure', verdict='grader_failure', grade_reason='evidence_invalid'), 'Checker failure'),
    (dict(state='failed', reason='wide_beam_grader_failure', verdict='grader_failure', grade_reason='timeout'), 'Time limit reached'),
    (dict(state='failed', reason='wide_beam_grader_failure', verdict='grader_failure', grade_reason='solver_wall_timeout'), 'Time limit reached'),
    (dict(state='failed', reason='wide_beam_grader_failure', verdict='grader_failure', grade_reason='unavailable'), 'Checker unavailable'),
    (dict(state='failed', reason='wide_beam_grader_failure', verdict='grader_failure', grade_reason='work_storage_limit'), 'Storage limit reached'),
    (dict(state='failed', reason='wide_beam_grader_failure', verdict='grader_failure', grade_reason='score_cpu_unmeasured'), 'CPU use could not be measured'),
    (dict(state='interrupted', reason='deadline_graded', verdict=None), 'Time limit reached'),
    (dict(state='withheld', reason='wide_beam_delivery_mismatch', verdict='delivery_mismatch'), 'Wrong thickness delivered'),
    (dict(state='cancelled', reason='cancelled', verdict=None), 'Cancelled'),
    (dict(state='interrupted', reason='interrupted_graded', verdict=None), 'Interrupted'),
    (dict(state='stale', reason='stale_parent', verdict=None), 'Out of date'),
    (dict(state='stale', reason='stale_parent', verdict='invalid', grade_reason='boundary_missing'), 'Invalid geometry'),
    (dict(state='stale', reason='stale_parent', verdict='missing'), 'No STEP delivered'),
    (dict(state='stale', reason='wide_beam_delivery_mismatch', verdict='delivery_mismatch'), 'Wrong thickness delivered'),
    (dict(state='stale', reason='stale_parent', verdict='grader_failure', grade_reason='case_mismatch'), 'Checker settings differ'),
    (dict(state='stale', reason='stale_parent', verdict='grader_failure', grade_reason='score_cpu_unmeasured'), 'Out of date'),
    (dict(state='failed', reason='wide_beam_grader_failure', verdict='grader_failure', grade_reason='score_cpu_limit'), 'Time limit reached'),
    (dict(state='failed', reason='settings_mismatch', verdict=None), 'Checker settings differ'),
    (dict(state='failed', reason='case_mismatch', verdict=None), 'Checker settings differ'),
    (dict(state='dispatched', reason=None, verdict=None), 'Check in progress')])
def test_attempt_problem_is_named(attempt, words):
    from beam_status import attempt_status
    text = attempt_status(dict(dict(grade_reason=None, audited=False), **attempt))
    assert text.startswith(words)
    code = attempt.get('grade_reason') or attempt['reason']
    assert code is None or code in text


# ---- G-4, G-5, G-6, O-19: what the page states about the case

def test_preview_states_frame_contact_rule_material_and_limits_of_the_claim():
    history, evidence, _ = records()
    selection = evidence['wide_beam']['selection']
    selection['permitted'] = dict(kind='range', low_mm=6., high_mm=8.)
    selection.pop('sha256')
    selection['sha256'] = sha256(json.dumps(selection, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    head = history['head_revision_id']
    text = ' '.join(preview(history, head, evidence, selection['case_sha256'])).lower()
    for words in ('right-handed', 'lower corner at the origin', 'touches or crosses', 'inconclusive',
                  'synthetic homogeneous linear elasticity', 'yield', 'fatigue', 'buckling', 'fastener strength',
                  'manufacturing tolerances', 'personal or equipment safety', 'no statistical coverage probability',
                  'clamp flexibility', 'material scatter', 'instrument uncertainty'):
        assert words in text, words


def test_accepted_pass_is_stated_with_its_interval():
    from beam_status import accepted_line
    _, evidence, _ = records()
    attempt = dict(evidence['wide_beam']['attempts'][-1], signed_margin_mm=.2)
    low, high = attempt['displacement_interval_mm']
    line = accepted_line(attempt, 8.)
    assert line.startswith('Current: 8 mm') and 'audited pass' in line
    assert f'{low:.8f}' in line and f'{high:.8f} mm' in line and '+0.20000000 mm' in line
