"""H4: wide-beam workspace state model and isolated renderer (mirum-cad-wide-beam-v1).

Every attempt record below is a synthetic fixture shaped like the proposed H3 attempt contract. No test here
represents a solver run, an audit, or a review. The borderline numbers are copied from the published receipt only
to check display and the comparator; a test also proves that receipt cannot be reused for a different candidate.
"""
from decimal import Decimal
from hashlib import sha256
import math
from pathlib import Path
import subprocess
import sys

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

import wide_beam_workspace as wb  # noqa: E402

CASE_SHA = '8f18af1208e73733b9c3aaf07d4b3ed83d9c959f47e368f32d935b13684e0820'
REQ_SHA = 'f' * 64
HEAD = 'a' * 32
CAND = 'b' * 32
OTHER = 'c' * 32
BORDERLINE_STEP = '992f3e3bd8d6f57db31f8d4fd7c3d96a719d46b709658f25ba2c3d3db6183351'


def step_of(label):
    return sha256(label.encode()).hexdigest()


def measurement(d, r, dp, dr, status):
    u = max(0.001, 2 * abs(dp), 2 * abs(dr), abs(d - r))
    return {'displacement_mm': d, 'reference_displacement_mm': r, 'last_primary_change_mm': dp,
            'last_reference_change_mm': dr, 'cross_solver_difference_mm': abs(d - r),
            'numerical_uncertainty_mm': u, 'displacement_interval_mm': [d - u, d + u],
            'signed_margin_mm': 0.5 - d, 'limit_mm': 0.5, 'status': status}


def receipt(h, numbers, status, step, case_sha=CASE_SHA):
    return {'schema': 'mirum-cad-wide-beam-score/1', 'status': status,
            'binding': {'contract': 'mirum-cad-wide-beam-v1', 'case_id': 'wide-cantilever-50n',
                        'case_sha256': case_sha, 'step_sha256': step},
            'geometry': {'dimensions_mm': [100.0, 20.0, h]},
            'measurement': measurement(*numbers, status)}


FAIL_6 = (0.653306, 0.6533, 0.0017, 0.001)
PASS_8 = (0.276495, 0.2765, 0.0006, 0.0005)
PASS_725 = (0.371041, 0.371, 0.0009, 0.0008)
BORDER = (0.4999505380001198, 0.49976679444444444, 0.000797276823376325, 0.0013141027777776593)


def attempt(rid, h, numbers, status, *, selected=None, unit='mm', step=None, audit='passed', op='completed',
            case_sha=CASE_SHA, measured=None):
    step = step or step_of(f'{rid}-{h}')
    return {'attempt_id': 'att-' + rid[:6], 'revision_id': rid, 'parent_revision_id': HEAD,
            'operational_status': op, 'audit': audit, 'candidate_step_sha256': step,
            'selection': {'value': h if selected is None else selected, 'unit': unit},
            'receipt': receipt(h if measured is None else measured, numbers, status, step, case_sha),
            'reason': None}


def history(head=HEAD, *, candidate_state='rejected', candidate_current=False):
    rows = [{'revision_id': HEAD, 'state': 'published', 'is_current': head == HEAD, 'artifacts': 'available',
             'bundle': {'payloads': [{'path': 'model.step', 'sha256': step_of('head-8')}]}},
            {'revision_id': CAND, 'state': candidate_state, 'is_current': candidate_current,
             'artifacts': 'available' if candidate_current else 'none',
             'bundle': ({'payloads': [{'path': 'model.step', 'sha256': step_of(f'{CAND}-7.25')}]}
                        if candidate_current else None)}]
    return {'head_revision_id': head, 'revisions': rows}


def view(record, hist=None, rid=CAND):
    return wb.build_view(hist or history(), record, revision_id=rid, reviewed_case_sha256=CASE_SHA)


# --- comparator ---------------------------------------------------------------------------------------------

def test_exact_contact_with_either_interval_boundary_is_inconclusive():
    assert wb.decide(0.375, 0.125) == 'inconclusive'
    assert wb.decide(math.nextafter(0.375, 0), 0.125) == 'pass'
    assert wb.decide(0.625, 0.125) == 'inconclusive'
    assert wb.decide(math.nextafter(0.625, 1), 0.125) == 'fail'


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), True, '0.4', None])
def test_comparator_refuses_non_finite_or_non_numeric_input(bad):
    with pytest.raises(wb.WideBeamStateError):
        wb.decide(bad, 0.001)


def test_borderline_is_inconclusive_with_full_interval_and_margin_before_formatting():
    v = view(attempt(CAND, 6.56162, BORDER, 'inconclusive', step=step_of('fresh-borderline')))
    c = v.candidate
    assert c.kind == 'inconclusive' and c.displacement_mm < 0.5 and c.reference_mm < 0.5
    assert c.allowance_mm == pytest.approx(0.0026282055555553185, abs=1e-15)
    assert c.interval_mm[0] < 0.5 < c.interval_mm[1]
    assert c.signed_margin_mm == pytest.approx(4.946199988020705e-05, abs=1e-15)
    text = ' '.join(wb.summary_lines(v))
    assert 'Mean tip deflection 0.499951 mm' in text
    assert 'Calculated interval 0.497322–0.502579 mm' in text
    assert 'Limit 0.500 mm. Inconclusive. The interval crosses the requirement.' in text
    assert 'The previously accepted revision remains available.' in text
    assert not c.may_publish


# --- candidate diagnostics versus the accepted head --------------------------------------------------------

def test_failed_candidate_keeps_the_exact_accepted_revision_and_its_step_identity():
    v = view(attempt(CAND, 6, FAIL_6, 'fail'))
    assert v.candidate.kind == 'fail' and v.candidate.signed_margin_mm < 0
    assert v.candidate.revision_id == CAND
    assert v.accepted.revision_id == HEAD and v.accepted.step_sha256 == step_of('head-8')
    assert v.accepted.revision_id != v.candidate.revision_id and not v.candidate_is_head
    assert v.candidate.step_sha256 != v.accepted.step_sha256


def test_audited_pass_that_is_not_yet_head_is_not_shown_as_published_or_downloadable():
    v = view(attempt(CAND, 7.25, PASS_725, 'pass'), history(candidate_state='running'))
    assert v.candidate.kind == 'pass' and v.candidate.may_publish
    assert not v.candidate_is_head and v.accepted.revision_id == HEAD
    text = ' '.join(wb.summary_lines(v)).lower()
    assert 'published' not in text.replace('not yet published', '')
    assert 'settlement' in text


def test_published_pass_head_binds_candidate_step_to_accepted_download():
    rec = attempt(CAND, 7.25, PASS_725, 'pass', step=step_of(f'{CAND}-7.25'))
    v = view(rec, history(head=CAND, candidate_state='published', candidate_current=True))
    assert v.candidate_is_head and v.publication_consistent
    assert v.accepted.step_sha256 == v.candidate.step_sha256


def test_head_revision_without_an_audited_pass_is_flagged_inconsistent():
    rec = attempt(CAND, 6, FAIL_6, 'fail', step=step_of(f'{CAND}-7.25'))
    v = view(rec, history(head=CAND, candidate_state='published', candidate_current=True))
    assert v.candidate_is_head and not v.publication_consistent


def test_no_accepted_head_is_reported_explicitly():
    hist = {'head_revision_id': None, 'revisions': []}
    v = wb.build_view(hist, attempt(CAND, 6, FAIL_6, 'fail'), revision_id=CAND, reviewed_case_sha256=CASE_SHA)
    assert v.accepted is None
    assert any('No accepted revision' in line for line in wb.summary_lines(v))


def test_head_record_that_is_not_published_is_reported_not_trusted():
    hist = history()
    hist['revisions'][0]['state'] = 'staged'
    v = view(attempt(CAND, 6, FAIL_6, 'fail'), hist)
    assert v.accepted is None and v.head_problem


# --- selected versus measured thickness --------------------------------------------------------------------

def test_genuine_pass_for_the_wrong_size_is_a_delivery_mismatch():
    v = view(attempt(CAND, 8, PASS_8, 'pass', selected=7.25))
    c = v.candidate
    assert c.kind == 'delivery_mismatch' and not c.may_publish
    assert c.dimension.selected_mm == Decimal('7.25') and c.dimension.measured_mm == 8.0
    assert c.dimension.difference_mm == Decimal('0.75')
    text = ' '.join(wb.summary_lines(v))
    assert '7.25 mm' in text and '8 mm' in text and HEAD in text


def test_equivalent_supported_unit_normalizes_exactly():
    v = view(attempt(CAND, 7.25, PASS_725, 'pass', selected='0.725', unit='cm'))
    d = v.candidate.dimension
    assert v.candidate.kind == 'pass'
    assert (d.selected_value, d.selected_unit, d.selected_mm, d.difference_mm) == ('0.725', 'cm', Decimal('7.25'),
                                                                                   Decimal('0'))


def test_digital_agreement_tolerance_is_inclusive_and_just_outside_fails():
    inside = view(attempt(CAND, 7.25, PASS_725, 'pass', measured=7.250001))
    outside = view(attempt(CAND, 7.25, PASS_725, 'pass', measured=7.2500011))
    assert inside.candidate.kind == 'pass' and inside.candidate.dimension.difference_mm == Decimal('0.000001')
    assert outside.candidate.kind == 'delivery_mismatch'


def test_unsupported_selection_unit_is_refused():
    with pytest.raises(wb.WideBeamStateError):
        wb.to_mm(7.25, 'furlong')
    assert view(attempt(CAND, 7.25, PASS_725, 'pass', unit='furlong')).candidate.kind == 'binding_mismatch'


# --- stale, foreign and tampered evidence ------------------------------------------------------------------

def test_current_schema_is_bound_to_solver_and_cannot_downgrade():
    current = 'cf3a0dcf5f15e32f9b1e155c68ba41f8e1f76b2f8680e90582e7b1e399ea1806'
    rec = attempt(CAND, 8, PASS_8, 'pass', case_sha=current)
    def status():
        return wb.build_view(history(), rec, revision_id=CAND, reviewed_case_sha256=current).candidate.kind
    assert status() == 'binding_mismatch'
    rec['receipt']['schema'] = 'mirum-cad-wide-beam-score/2'
    assert status() == 'binding_mismatch'
    rec['receipt']['binding']['solver_version'] = 'mirum-wide-beam-fea-solver/2-signed-affine-mapping-nonuniform-readout'
    assert status() == 'pass'
    rec['receipt']['binding']['solver_version'] = 'wrong'
    assert status() == 'binding_mismatch'


def test_historical_receipt_cannot_be_reused_for_a_new_candidate():
    rec = attempt(CAND, 6.56162, BORDER, 'inconclusive', step=step_of('fresh-export'))
    rec['receipt']['binding']['step_sha256'] = BORDERLINE_STEP
    assert view(rec).candidate.kind == 'binding_mismatch'


def test_attempt_for_another_revision_is_refused():
    assert view(attempt(OTHER, 8, PASS_8, 'pass')).candidate.kind == 'binding_mismatch'


def test_case_digest_differing_from_reviewed_case_is_refused():
    assert view(attempt(CAND, 8, PASS_8, 'pass', case_sha='0' * 64)).candidate.kind == 'binding_mismatch'


@pytest.mark.parametrize('audit', ['failed', 'not_run', None])
def test_receipt_pass_without_passed_audit_is_operational_not_a_design_pass(audit):
    c = view(attempt(CAND, 8, PASS_8, 'pass', audit=audit)).candidate
    assert c.kind == 'operational_failure' and not c.may_publish


def test_receipt_verdict_contradicting_its_own_numbers_is_inconsistent():
    rec = attempt(CAND, 6, FAIL_6, 'pass')
    assert view(rec).candidate.kind == 'inconsistent'
    rec = attempt(CAND, 8, PASS_8, 'pass')
    rec['receipt']['measurement']['numerical_uncertainty_mm'] = 0.0005
    assert view(rec).candidate.kind == 'inconsistent'


@pytest.mark.parametrize('op,kind', [('queued', 'pending'), ('running', 'pending'), ('cancelled', 'cancelled'),
                                     ('interrupted', 'interrupted'), ('unavailable', 'unavailable'),
                                     ('timeout', 'operational_failure'), ('grader_failure', 'operational_failure'),
                                     ('teleported', 'unknown')])
def test_operational_states_are_distinct_and_never_publishable(op, kind):
    c = view(attempt(CAND, 7.25, PASS_725, 'pass', op=op)).candidate
    assert c.kind == kind and not c.may_publish


def test_pending_shows_only_a_labelled_estimate():
    v = view(attempt(CAND, 7.25, PASS_725, 'pass', op='running'))
    assert v.candidate.estimate_mm == pytest.approx(0.374876, abs=1e-6)
    assert v.candidate.displacement_mm is None
    assert any('estimate' in line.lower() and 'not a grade' in line.lower() for line in wb.summary_lines(v))


@pytest.mark.parametrize('status', ['missing', 'invalid'])
def test_missing_and_invalid_keep_their_reason(status):
    rec = attempt(CAND, 9, PASS_8, status)
    rec['receipt'].pop('measurement')
    rec['reason'] = 'depth outside admitted range'
    c = view(rec).candidate
    assert c.kind == status and 'depth outside' in c.reason and not c.may_publish


def test_unknown_receipt_status_is_unknown_and_missing_attempt_is_missing():
    assert view(attempt(CAND, 8, PASS_8, 'excellent')).candidate.kind == 'unknown'
    assert view(None).candidate.kind == 'missing'


# --- stock review ------------------------------------------------------------------------------------------

CATALOGUE = [{'value': 8, 'unit': 'mm'}, {'value': 7.25, 'unit': 'mm'}]


def test_stock_ranking_proposes_smallest_volume_by_labelled_estimate():
    r = wb.rank_stock(CATALOGUE, requirements_sha256=REQ_SHA, accepted_thickness_mm=8)
    assert [o.thickness_mm for o in r.options] == [Decimal('7.25'), Decimal('8')]
    assert r.options[0].volume_mm3 == 14500 and r.options[1].volume_mm3 == 16000
    p = r.proposal
    assert p.option.thickness_mm == Decimal('7.25') and p.basis == 'estimate'
    assert p.volume_saving_mm3 == 1500


def test_inconclusive_or_removed_option_moves_to_next_and_exhaustion_is_unresolved():
    tested = [({'value': 7.25, 'unit': 'mm'}, 'inconclusive')]
    assert wb.rank_stock(CATALOGUE, requirements_sha256=REQ_SHA, tested=tested).proposal.option.thickness_mm == 8
    assert wb.rank_stock(CATALOGUE[:1], requirements_sha256=REQ_SHA).proposal.option.thickness_mm == 8
    tested.append(({'value': 8, 'unit': 'mm'}, 'fail'))
    r = wb.rank_stock(CATALOGUE, requirements_sha256=REQ_SHA, tested=tested)
    assert r.proposal is None
    assert '7.25 mm inconclusive' in r.unresolved_reason and '8 mm fail' in r.unresolved_reason


def test_confirmed_pass_is_labelled_as_smallest_confirmed_pass():
    tested = [({'value': 7.25, 'unit': 'mm'}, 'inconclusive'), ({'value': 8, 'unit': 'mm'}, 'pass')]
    p = wb.rank_stock(CATALOGUE, requirements_sha256=REQ_SHA, tested=tested).proposal
    assert p.basis == 'confirmed_pass' and p.option.thickness_mm == 8


def test_out_of_domain_stock_is_listed_but_never_proposed():
    r = wb.rank_stock([{'value': 5, 'unit': 'mm'}, {'value': 9, 'unit': 'mm'}], requirements_sha256=REQ_SHA)
    assert [o.admissible for o in r.options] == [False, False] and r.proposal is None


def test_approval_requires_explicit_acknowledgement_reviewer_and_current_proposal():
    r = wb.rank_stock(CATALOGUE, requirements_sha256=REQ_SHA)
    pid = r.proposal.proposal_id
    for kwargs in ({'reviewer': 'R', 'acknowledged': False}, {'reviewer': ' ', 'acknowledged': True},
                   {'reviewer': 'R', 'acknowledged': 'yes'}):
        with pytest.raises(wb.WideBeamStateError):
            wb.approve_proposal(r, pid, **kwargs)
    newer = wb.rank_stock(CATALOGUE, requirements_sha256=REQ_SHA,
                          tested=[({'value': 6, 'unit': 'mm'}, 'fail')])
    assert newer.proposal.proposal_id != pid
    with pytest.raises(wb.WideBeamStateError):
        wb.approve_proposal(newer, pid, reviewer='R', acknowledged=True)
    ok = wb.approve_proposal(r, pid, reviewer=' Reviewer ', acknowledged=True)
    assert (ok.thickness_mm, ok.requirements_sha256, ok.reviewed_by) == ('7.25', REQ_SHA, 'Reviewer')
    assert ok.selection == {'value': '7.25', 'unit': 'mm'}


# --- isolated renderer -------------------------------------------------------------------------------------

class FakeUI:
    def __init__(self, values=None):
        self.values = values or {}
        self.calls = []

    def _record(self, name):
        return lambda *args, **kwargs: self.calls.append((name, args, kwargs))

    def __getattr__(self, name):
        return self._record(name)

    def checkbox(self, label, key=None, **kwargs):
        self.calls.append(('checkbox', (label,), {'key': key, **kwargs}))
        return self.values.get(key, False)

    def text_input(self, label, key=None, **kwargs):
        self.calls.append(('text_input', (label,), {'key': key, **kwargs}))
        return self.values.get(key, '')

    def button(self, label, key=None, disabled=False, **kwargs):
        self.calls.append(('button', (label,), {'key': key, 'disabled': disabled, **kwargs}))
        return self.values.get(key, False)

    def text_of(self):
        return ' '.join(str(arg) for _, args, _ in self.calls for arg in args)


def keys(ranking):
    pid = ranking.proposal.proposal_id
    return (f'wb_stock_ack_{pid}', f'wb_stock_reviewer_{pid}', f'wb_stock_approve_{pid}')


def test_refresh_with_preserved_widgets_never_approves():
    r = wb.rank_stock(CATALOGUE, requirements_sha256=REQ_SHA)
    ack, who, button = keys(r)
    assert wb.render_stock_review(FakeUI({ack: True, who: 'R'}), r) is None
    assert wb.render_stock_review(FakeUI({button: True, who: 'R'}), r) is None
    assert wb.render_stock_review(FakeUI({ack: True, button: True}), r) is None
    approved = wb.render_stock_review(FakeUI({ack: True, who: 'R', button: True}), r)
    assert approved.thickness_mm == '7.25'


def test_acknowledgement_does_not_carry_to_a_changed_proposal():
    r = wb.rank_stock(CATALOGUE, requirements_sha256=REQ_SHA)
    stale = dict.fromkeys(keys(r), True) | {keys(r)[1]: 'R'}
    newer = wb.rank_stock(CATALOGUE[:1], requirements_sha256=REQ_SHA)
    assert wb.render_stock_review(FakeUI(stale), newer) is None


def test_renderer_labels_candidate_and_accepted_revisions_separately():
    v = view(attempt(CAND, 6, FAIL_6, 'fail'))
    ui = FakeUI()
    wb.render_wide_beam(ui, v)
    text = ui.text_of()
    assert f'Candidate revision {CAND}' in text and f'Accepted revision {HEAD}' in text
    assert step_of('head-8') in text
    assert any(name == 'error' for name, _, _ in ui.calls)
    assert '50 N' in text and '0.500 mm' in text and '70000 MPa' in text


def test_renderer_shows_unresolved_stock_without_an_approval_control():
    tested = [({'value': 7.25, 'unit': 'mm'}, 'fail'), ({'value': 8, 'unit': 'mm'}, 'fail')]
    ui = FakeUI()
    assert wb.render_stock_review(ui, wb.rank_stock(CATALOGUE, requirements_sha256=REQ_SHA, tested=tested)) is None
    assert not any(name == 'button' for name, _, _ in ui.calls)


# --- H3 gate: no global exposure ---------------------------------------------------------------------------

def test_module_is_pure_and_not_exposed_before_h3():
    probe = ('import sys; sys.path.insert(0, sys.argv[1]); import wide_beam_workspace; '
             'print(sorted(m for m in ("streamlit", "requests") if m in sys.modules))')
    out = subprocess.run([sys.executable, '-c', probe, str(HERE)], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == '[]'
    for name in ('app.py', 'program_workspace.py', 'workspace.py'):
        assert 'wide_beam_workspace' not in (HERE / name).read_text(encoding='utf-8')
