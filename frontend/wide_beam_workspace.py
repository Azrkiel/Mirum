"""Wide cantilever (mirum-cad-wide-beam-v1, case wide-cantilever-50n): pure state model and isolated renderer.

H4 scope. This module is deliberately not imported by app.py, workspace.py or program_workspace.py; the lead
wires it after H3 defines the durable attempt and evidence records. It performs no I/O, never approves a review on
its own, and never decides publication. It only explains server-side state and refuses to present evidence as more
than it is:

* Candidate diagnostics (one attempt for one candidate revision) are kept apart from the accepted head (the exact
  published revision ID and its STEP digest). Only the head is ever described as the current download.
* A design pass is shown only for a completed, audited, case-bound, byte-bound receipt whose own numbers reproduce
  its verdict and whose measured thickness agrees with the reviewed selection.
* A stock repair proposal is only a proposal. ``approve_proposal`` is the single constructor of an approval, and
  the renderer calls it only on an explicit click with a current acknowledgement and reviewer name.

The renderer takes any Streamlit-like ``ui`` object (subheader, caption, write, text, table, success, error, warning,
info, checkbox, text_input, button), so it can be exercised without a Streamlit session.
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import math
import re

__all__ = [
    'CONTRACT', 'CASE_ID', 'RECEIPT_SCHEMA', 'LIMIT_MM', 'DIMENSION_TOLERANCE_MM', 'KINDS',
    'WideBeamStateError', 'DimensionCheck', 'CandidateDiagnostics', 'AcceptedHead', 'WideBeamView',
    'StockOption', 'StockProposal', 'StockRanking', 'StockApproval',
    'decide', 'allowance', 'estimate_mm', 'to_mm', 'compare_thickness', 'candidate_diagnostics',
    'accepted_head', 'build_view', 'summary_lines', 'rank_stock', 'approve_proposal',
    'render_wide_beam', 'render_stock_review',
]

# Values of backend/cad_evaluations/wide-beam-v1.json. The reviewed case digest is supplied by the caller from the
# reviewed plan; these constants only drive display, the preview estimate and the consistency re-check.
CONTRACT = 'mirum-cad-wide-beam-v1'
CASE_ID = 'wide-cantilever-50n'
RECEIPT_SCHEMA = 'mirum-cad-wide-beam-score/2'
_HISTORICAL_CASE = '8f18af1208e73733b9c3aaf07d4b3ed83d9c959f47e368f32d935b13684e0820'
_SIGNED_CASE = 'cf3a0dcf5f15e32f9b1e155c68ba41f8e1f76b2f8680e90582e7b1e399ea1806'
_SIGNED_METHOD = 'mirum-wide-beam-fea-solver/2-signed-affine-mapping-nonuniform-readout'
LENGTH_MM = 100.0
WIDTH_MM = 20.0
DEPTH_RANGE_MM = (Decimal(6), Decimal(8))
FORCE_N = 50.0
YOUNGS_MODULUS_MPA = 70000.0
POISSON_RATIO = 0.3
LIMIT_MM = 0.5
MINIMUM_ALLOWANCE_MM = 0.001
DIMENSION_TOLERANCE_MM = Decimal('0.000001')
_RECHECK_ABS_MM = 1e-11  # Appendix B tolerance for recomputing the recorded allowance and interval.
_UNIT_TO_MM = {'mm': Decimal(1), 'cm': Decimal(10), 'm': Decimal(1000), 'in': Decimal('25.4')}
_REVISION = re.compile(r'[a-f0-9]{32}\Z')
_SHA256 = re.compile(r'[a-f0-9]{64}\Z')

# Every presentation outcome. Only 'pass' may be presented as satisfying the requirement.
KINDS = ('pending', 'pass', 'fail', 'inconclusive', 'missing', 'invalid', 'delivery_mismatch', 'binding_mismatch',
         'inconsistent', 'operational_failure', 'unavailable', 'cancelled', 'interrupted', 'unknown')
_PENDING = ('queued', 'running')
_OPERATIONAL = {'cancelled': 'cancelled', 'interrupted': 'interrupted', 'unavailable': 'unavailable',
                'timeout': 'operational_failure', 'grader_failure': 'operational_failure'}
_SOLVED = ('pass', 'fail', 'inconclusive')


class WideBeamStateError(ValueError):
    """A value could not be interpreted under the v1 case. Callers show it; nothing is assumed."""


# --- numerics --------------------------------------------------------------------------------------------------

def _number(value, name):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise WideBeamStateError(f'{name} must be a finite number.')
    return float(value)


def decide(displacement_mm, allowance_mm, limit_mm=LIMIT_MM):
    """Section 6 upper-limit rule at full precision. Contact with either boundary is inconclusive."""
    d = _number(displacement_mm, 'displacement_mm')
    u = _number(allowance_mm, 'allowance_mm')
    limit = _number(limit_mm, 'limit_mm')
    if u < 0:
        raise WideBeamStateError('allowance_mm must not be negative.')
    if d < limit - u:
        return 'pass'
    if d > limit + u:
        return 'fail'
    return 'inconclusive'


def allowance(displacement_mm, reference_mm, last_primary_change_mm, last_reference_change_mm):
    """U = max(0.001, 2|dp|, 2|dr|, |d - r|) in mm."""
    d = _number(displacement_mm, 'displacement_mm')
    r = _number(reference_mm, 'reference_displacement_mm')
    dp = _number(last_primary_change_mm, 'last_primary_change_mm')
    dr = _number(last_reference_change_mm, 'last_reference_change_mm')
    return max(MINIMUM_ALLOWANCE_MM, 2 * abs(dp), 2 * abs(dr), abs(d - r))


def estimate_mm(thickness_mm):
    """Slender-beam preview F L^3 / (3 E I). Used for ranking and progress only, never as a verdict."""
    h = float(thickness_mm)
    return 4 * FORCE_N * LENGTH_MM ** 3 / (YOUNGS_MODULUS_MPA * WIDTH_MM * h ** 3)


def _mm_text(value):
    return format(value.normalize(), 'f')


def to_mm(value, unit):
    """Exact decimal conversion of a reviewed length to mm. Floats are read at their recorded (repr) value."""
    if unit not in _UNIT_TO_MM:
        raise WideBeamStateError(f'Unsupported length unit {unit!r}.')
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise WideBeamStateError('Length must be finite.')
        text = repr(value)
    elif type(value) is str:
        text = value.strip()
    else:
        raise WideBeamStateError('Length must be a number or decimal string.')
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise WideBeamStateError(f'Length {value!r} is not a decimal number.') from None
    if not number.is_finite() or number <= 0:
        raise WideBeamStateError('Length must be finite and positive.')
    return number * _UNIT_TO_MM[unit]


def _value_text(value):
    return repr(value) if type(value) in (int, float) else str(value).strip()


@dataclass(frozen=True)
class DimensionCheck:
    selected_value: str
    selected_unit: str
    selected_mm: Decimal
    measured_mm: float
    difference_mm: Decimal
    tolerance_mm: Decimal
    selected_in_domain: bool
    agrees: bool


def compare_thickness(selection, measured_mm):
    """Section 5.1: reviewed selection versus the verifier's measured Z extent, inclusive digital tolerance.

    The measurement is compared at its recorded decimal value (the JSON/repr form the receipt carries)."""
    if not isinstance(selection, dict):
        raise WideBeamStateError('No reviewed thickness selection is recorded.')
    selected = to_mm(selection.get('value'), selection.get('unit'))
    measured = _number(measured_mm, 'measured thickness')
    difference = abs(selected - Decimal(repr(measured)))
    return DimensionCheck(_value_text(selection.get('value')), selection.get('unit'), selected, measured,
                          difference, DIMENSION_TOLERANCE_MM,
                          DEPTH_RANGE_MM[0] <= selected <= DEPTH_RANGE_MM[1], difference <= DIMENSION_TOLERANCE_MM)


# --- candidate diagnostics -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class CandidateDiagnostics:
    """Evidence about one analysis attempt of one candidate revision. Never the accepted head."""
    revision_id: str
    attempt_id: object
    kind: str
    reason: str
    operational_status: object = None
    audit: object = None
    receipt_status: object = None
    step_sha256: object = None  # sealed candidate bytes, as recorded by the server attempt
    estimate_mm: object = None  # preview only
    displacement_mm: object = None
    reference_mm: object = None
    allowance_mm: object = None
    interval_mm: object = None
    signed_margin_mm: object = None
    dimension: object = None

    @property
    def may_publish(self):
        return self.kind == 'pass'


def _selection_estimate(selection):
    try:
        thickness = to_mm(selection.get('value'), selection.get('unit'))
    except (WideBeamStateError, AttributeError):
        return None
    if not DEPTH_RANGE_MM[0] <= thickness <= DEPTH_RANGE_MM[1]:
        return None
    return estimate_mm(thickness)


def candidate_diagnostics(attempt, *, revision_id, reviewed_case_sha256):
    """Classify one server attempt record for ``revision_id`` (see module docstring for the caller contract)."""
    if not _REVISION.fullmatch(str(revision_id)):
        raise WideBeamStateError('revision_id must be a 32-character revision identifier.')
    if not _SHA256.fullmatch(str(reviewed_case_sha256)):
        raise WideBeamStateError('reviewed_case_sha256 must be a SHA-256 hex digest.')
    if not isinstance(attempt, dict):
        return CandidateDiagnostics(revision_id, None, 'missing', 'No analysis attempt is recorded for this revision.')
    selection = attempt.get('selection')
    base = {'revision_id': revision_id, 'attempt_id': attempt.get('attempt_id'),
            'operational_status': attempt.get('operational_status'), 'audit': attempt.get('audit'),
            'step_sha256': attempt.get('candidate_step_sha256'),
            'estimate_mm': _selection_estimate(selection) if isinstance(selection, dict) else None}

    def out(kind, reason, **extra):
        return CandidateDiagnostics(kind=kind, reason=reason, **{**base, **extra})

    if attempt.get('revision_id') != revision_id:
        return out('binding_mismatch', f"The attempt belongs to revision {attempt.get('revision_id')}, "
                                       f'not {revision_id}.')
    op = attempt.get('operational_status')
    server_reason = attempt.get('reason')
    if op in _PENDING:
        return out('pending', 'The analysis is in progress. No grade exists yet.')
    if op in _OPERATIONAL:
        return out(_OPERATIONAL[op], server_reason or f'The analysis ended operationally ({op}). '
                                                     'The requirement is unevaluated.')
    if op != 'completed':
        return out('unknown', f'Unrecognized operational status {op!r}. The requirement is unevaluated.')
    receipt = attempt.get('receipt')
    if not isinstance(receipt, dict):
        return out('operational_failure', 'The completed attempt has no receipt. The requirement is unevaluated.')
    status = receipt.get('status')
    base['receipt_status'] = status
    binding = receipt.get('binding') if isinstance(receipt.get('binding'), dict) else {}
    historical = (reviewed_case_sha256 == _HISTORICAL_CASE
                  and receipt.get('schema') == 'mirum-cad-wide-beam-score/1')
    current = (reviewed_case_sha256 == _SIGNED_CASE and receipt.get('schema') == RECEIPT_SCHEMA
               and binding.get('solver_version') == _SIGNED_METHOD)
    if not (historical or current) or binding.get('contract') != CONTRACT \
            or binding.get('case_id') != CASE_ID:
        return out('binding_mismatch', 'The receipt does not belong to the mirum-cad-wide-beam-v1 '
                                       'wide-cantilever-50n case.')
    if binding.get('case_sha256') != reviewed_case_sha256:
        return out('binding_mismatch', 'The receipt case digest differs from the reviewed case.')
    sealed = attempt.get('candidate_step_sha256')
    if status in ('missing', 'invalid'):
        if binding.get('step_sha256') is not None and binding.get('step_sha256') != sealed:
            return out('binding_mismatch', 'The receipt STEP digest differs from the sealed candidate bytes.')
        default = 'No STEP was delivered.' if status == 'missing' else 'The delivered STEP is not admissible.'
        return out(status, server_reason or receipt.get('reason') or default)
    if status == 'grader_failure':
        return out('operational_failure', server_reason or 'The grader failed. The requirement is unevaluated.')
    if status not in _SOLVED:
        return out('unknown', f'Unrecognized receipt status {status!r}. The requirement is unevaluated.')
    if not (isinstance(sealed, str) and _SHA256.fullmatch(sealed)) or binding.get('step_sha256') != sealed:
        return out('binding_mismatch', 'The receipt STEP digest differs from the sealed candidate bytes.')
    if attempt.get('audit') != 'passed':
        return out('operational_failure', 'The receipt and raw artifacts did not pass the audit. '
                                          'The requirement is unevaluated.')
    try:
        m = receipt['measurement']
        d = _number(m['displacement_mm'], 'displacement_mm')
        r = _number(m['reference_displacement_mm'], 'reference_displacement_mm')
        u = allowance(d, r, m['last_primary_change_mm'], m['last_reference_change_mm'])
        reported_u = _number(m['numerical_uncertainty_mm'], 'numerical_uncertainty_mm')
        low, high = (_number(value, 'displacement_interval_mm') for value in m['displacement_interval_mm'])
        consistent = (m['limit_mm'] == LIMIT_MM and m.get('status') == status
                      and abs(u - reported_u) <= _RECHECK_ABS_MM
                      and abs(low - (d - u)) <= _RECHECK_ABS_MM and abs(high - (d + u)) <= _RECHECK_ABS_MM
                      and decide(d, u) == status)
        measured = receipt['geometry']['dimensions_mm'][2]
    except (KeyError, IndexError, TypeError, ValueError):
        consistent = False
    if not consistent:
        return out('inconsistent', 'The receipt verdict is not reproduced by its own recorded numbers.')
    numbers = {'displacement_mm': d, 'reference_mm': r, 'allowance_mm': u, 'interval_mm': (d - u, d + u),
               'signed_margin_mm': LIMIT_MM - d}
    try:
        dimension = compare_thickness(selection, measured)
    except WideBeamStateError as error:
        return out('binding_mismatch', f'The reviewed selection cannot be compared: {error}', **numbers)
    if not dimension.agrees:
        return out('delivery_mismatch', f'Selected {dimension.selected_value} {dimension.selected_unit} '
                                        f'({_mm_text(dimension.selected_mm)} mm) but the delivered solid measures '
                                        f'{_mm_text(Decimal(repr(dimension.measured_mm)))} mm.',
                   dimension=dimension, **numbers)
    reasons = {'pass': 'The interval lies wholly below the limit.',
               'fail': 'The interval lies wholly above the limit.',
               'inconclusive': 'The interval crosses the requirement.'}
    return out(status, reasons[status], dimension=dimension, **numbers)


# --- accepted head and the combined view -----------------------------------------------------------------------

@dataclass(frozen=True)
class AcceptedHead:
    """The exact published revision that is the program head, with the STEP digest its download must match."""
    revision_id: str
    step_sha256: object  # None when the package has no STEP or has expired
    artifacts: object


def accepted_head(history):
    head = history.get('head_revision_id')
    if head is None:
        return None
    row = next((row for row in history.get('revisions', ()) if row.get('revision_id') == head), None)
    if row is None or row.get('state') != 'published' or row.get('is_current') is not True:
        raise WideBeamStateError(f'Head revision {head} is not recorded as the current published revision.')
    payloads = (row.get('bundle') or {}).get('payloads', ())
    step = next((p.get('sha256') for p in payloads if p.get('path') == 'model.step'), None)
    return AcceptedHead(head, step, row.get('artifacts'))


@dataclass(frozen=True)
class WideBeamView:
    candidate: CandidateDiagnostics
    accepted: object  # AcceptedHead or None
    head_problem: object
    revision_state: object
    candidate_is_head: bool
    publication_consistent: bool


def build_view(history, attempt, *, revision_id, reviewed_case_sha256):
    candidate = candidate_diagnostics(attempt, revision_id=revision_id, reviewed_case_sha256=reviewed_case_sha256)
    try:
        accepted, problem = accepted_head(history), None
    except WideBeamStateError as error:
        accepted, problem = None, str(error)
    row = next((row for row in history.get('revisions', ()) if row.get('revision_id') == revision_id), {})
    is_head = accepted is not None and accepted.revision_id == revision_id
    consistent = not is_head or (candidate.kind == 'pass' and accepted.step_sha256 == candidate.step_sha256)
    return WideBeamView(candidate, accepted, problem, row.get('state'), is_head, consistent)


def _f(value):
    return f'{value:.6f}'


def summary_lines(view):
    """Plain-language lines. All decisions were taken above at full precision; this only formats."""
    c = view.candidate
    lines = [f'Candidate revision {c.revision_id}' + (f', attempt {c.attempt_id}.' if c.attempt_id else '.')]
    if c.kind == 'pending':
        lines.append('Analysis running.')
        if c.estimate_mm is not None:
            lines.append(f'Slender-beam estimate {_f(c.estimate_mm)} mm (preview estimate, not a grade).')
    elif c.kind in _SOLVED:
        low, high = c.interval_mm
        lines.append(f'Wide cantilever, {FORCE_N:g} N. Mean tip deflection {_f(c.displacement_mm)} mm. '
                     f'Calculated interval {_f(low)}–{_f(high)} mm. Limit {LIMIT_MM:.3f} mm. '
                     f'{c.kind.capitalize()}. {c.reason}')
        lines.append(f'Signed margin {c.signed_margin_mm:+.6f} mm.')
        if c.kind == 'pass' and not view.candidate_is_head:
            lines.append('Audited pass. Not yet published: it becomes the download only after settlement '
                         'against the expected parent.')
    else:
        lines.append(f"{c.kind.replace('_', ' ').capitalize()}. {c.reason}")
    if c.dimension is not None:
        d = c.dimension
        lines.append(f'Thickness selected {d.selected_value} {d.selected_unit} ({_mm_text(d.selected_mm)} mm), '
                     f'measured {_mm_text(Decimal(repr(d.measured_mm)))} mm, difference {_mm_text(d.difference_mm)}'
                     f' mm, tolerance {_mm_text(d.tolerance_mm)} mm.')
    if view.head_problem:
        lines.append(f'Accepted head unavailable: {view.head_problem}')
    elif view.accepted is None:
        lines.append('No accepted revision exists yet.')
    elif view.candidate_is_head:
        lines.append(f'Accepted revision {view.accepted.revision_id} is this candidate.')
        if not view.publication_consistent:
            lines.append('Warning: the accepted head lacks a matching audited pass for this case.')
    else:
        lines.append(f'Accepted revision {view.accepted.revision_id} is unchanged. '
                     'The previously accepted revision remains available.')
    return lines


# --- stock review ----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class StockOption:
    thickness_mm: Decimal
    selection: dict  # original authorized entry: {'value': text, 'unit': unit}
    volume_mm3: float
    estimate_mm: float  # preview estimate, not a grade
    admissible: bool
    tested: object  # latest recorded candidate kind for this thickness, or None


@dataclass(frozen=True)
class StockProposal:
    proposal_id: str
    option: StockOption
    basis: str  # 'estimate' (untested) or 'confirmed_pass' (smallest confirmed pass among evaluated options)
    volume_saving_mm3: object


@dataclass(frozen=True)
class StockRanking:
    requirements_sha256: str
    options: tuple
    tested: tuple  # (canonical mm text, kind)
    proposal: object
    unresolved_reason: object


@dataclass(frozen=True)
class StockApproval:
    proposal_id: str
    requirements_sha256: str
    thickness_mm: str
    selection: dict
    reviewed_by: str


def rank_stock(catalogue, *, requirements_sha256, tested=(), accepted_thickness_mm=None):
    """Rank the authorized stock by nominal volume and propose one option for explicit review.

    ``tested`` is an iterable of (selection dict, candidate kind) from earlier attempts; the last entry for a
    thickness wins. Untested options are proposed by the labelled preview estimate; any non-pass result removes an
    option from proposal (a timeout or inconclusive result leaves its feasibility open, and is reported)."""
    if not _SHA256.fullmatch(str(requirements_sha256)):
        raise WideBeamStateError('requirements_sha256 must be a SHA-256 hex digest.')
    outcomes = {}
    for selection, kind in tested:
        outcomes[_mm_text(to_mm(selection['value'], selection['unit']))] = kind
    options = {}
    for entry in catalogue:
        mm = to_mm(entry['value'], entry['unit'])
        key = _mm_text(mm)
        if key not in options:
            options[key] = StockOption(mm, {'value': _value_text(entry['value']), 'unit': entry['unit']},
                                       LENGTH_MM * WIDTH_MM * float(mm), estimate_mm(mm),
                                       DEPTH_RANGE_MM[0] <= mm <= DEPTH_RANGE_MM[1], outcomes.get(key))
    # Largest acceptable estimate first: for this fixed planform that is also the smallest volume.
    ranked = tuple(sorted(options.values(), key=lambda option: (-option.estimate_mm, option.thickness_mm)))
    tested_rows = tuple(sorted(outcomes.items(), key=lambda item: Decimal(item[0])))
    chosen, basis = None, None
    for option in ranked:
        if not option.admissible:
            continue
        if option.tested == 'pass':
            chosen, basis = option, 'confirmed_pass'
            break
        if option.tested is None and option.estimate_mm < LIMIT_MM:
            chosen, basis = option, 'estimate'
            break
    if chosen is None:
        evaluated = [f'{key} mm {kind}' for key, kind in tested_rows if key in options]
        reason = ('No authorized option is proposed. Tested: ' + (', '.join(evaluated) or 'none')
                  + f'. The {LIMIT_MM:.3f} mm deflection requirement remains unresolved.')
        return StockRanking(requirements_sha256, ranked, tested_rows, None, reason)
    identity = json.dumps({'case_id': CASE_ID, 'requirements_sha256': requirements_sha256,
                           'catalogue': [_mm_text(o.thickness_mm) for o in ranked], 'tested': tested_rows,
                           'thickness_mm': _mm_text(chosen.thickness_mm), 'basis': basis},
                          sort_keys=True, separators=(',', ':'))
    saving = None
    if accepted_thickness_mm is not None:
        saving = LENGTH_MM * WIDTH_MM * float(to_mm(accepted_thickness_mm, 'mm')) - chosen.volume_mm3
    proposal = StockProposal(sha256(identity.encode()).hexdigest(), chosen, basis, saving)
    return StockRanking(requirements_sha256, ranked, tested_rows, proposal, None)


def approve_proposal(ranking, proposal_id, *, reviewer, acknowledged):
    """The only constructor of a StockApproval. The caller stages it as a new candidate needing its own grade."""
    if ranking.proposal is None or ranking.proposal.proposal_id != proposal_id:
        raise WideBeamStateError('The proposal changed or no longer exists. Review the current proposal.')
    if acknowledged is not True:
        raise WideBeamStateError('The reviewer must explicitly acknowledge the fixed case and selection.')
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise WideBeamStateError('A reviewer name is required.')
    option = ranking.proposal.option
    return StockApproval(proposal_id, ranking.requirements_sha256, _mm_text(option.thickness_mm),
                         dict(option.selection), reviewer.strip())


# --- isolated renderer -----------------------------------------------------------------------------------------

_CASE_ROWS = [
    {'item': 'Load', 'value': f'{FORCE_N:g} N +Z resultant, uniform traction over the full +X face at X = 100 mm'},
    {'item': 'Clamp', 'value': 'UX, UY, UZ fixed over the full -X face at X = 0'},
    {'item': 'Material', 'value': f'Synthetic linear elastic, E = {YOUNGS_MODULUS_MPA:g} MPa, '
                                  f'nu = {POISSON_RATIO:g} (no alloy or strength data)'},
    {'item': 'Readout', 'value': 'Area-weighted mean +Z displacement over the loaded face (mm)'},
    {'item': 'Limit', 'value': f'{LIMIT_MM:.3f} mm; touching or crossing the interval is inconclusive'},
    {'item': 'Geometry', 'value': f'{LENGTH_MM:g} x {WIDTH_MM:g} mm, thickness '
                                  f'{DEPTH_RANGE_MM[0]}–{DEPTH_RANGE_MM[1]} mm'},
    {'item': 'Case', 'value': f'{CONTRACT} / {CASE_ID}'},
]
_TONE = {'pass': 'success', 'pending': 'info', 'fail': 'error', 'delivery_mismatch': 'error',
         'binding_mismatch': 'error', 'inconsistent': 'error', 'invalid': 'error'}


def render_wide_beam(ui, view):
    """Render one candidate's diagnostics next to, and visibly separate from, the accepted head."""
    ui.subheader('Wide cantilever stiffness check')
    ui.caption('Digital linear-static research fixture. Stiffness only; no strength, fatigue or physical '
               'validation claim.')
    ui.table(_CASE_ROWS)
    lines = summary_lines(view)
    getattr(ui, _TONE.get(view.candidate.kind, 'warning'))(lines[1] if len(lines) > 1 else lines[0])
    for line in lines[:1] + lines[2:]:
        ui.text(line)
    c = view.candidate
    if c.kind in _SOLVED or c.kind == 'delivery_mismatch':
        ui.table([{'quantity': 'Primary displacement (mm)', 'value': repr(c.displacement_mm)},
                  {'quantity': 'Reference displacement (mm)', 'value': repr(c.reference_mm)},
                  {'quantity': 'Numerical allowance U (mm)', 'value': repr(c.allowance_mm)},
                  {'quantity': 'Interval low (mm)', 'value': repr(c.interval_mm[0])},
                  {'quantity': 'Interval high (mm)', 'value': repr(c.interval_mm[1])},
                  {'quantity': 'Signed margin (mm)', 'value': repr(c.signed_margin_mm)}])
    if c.step_sha256:
        ui.caption(f'Candidate STEP sha256 {c.step_sha256} (candidate evidence, not the accepted download)')
    if view.accepted is not None:
        ui.text(f'Accepted revision {view.accepted.revision_id}')
        if view.accepted.step_sha256:
            ui.caption(f'Accepted STEP sha256 {view.accepted.step_sha256}')
        elif view.accepted.artifacts == 'expired':
            ui.caption('The accepted package expired; its evidence history remains.')


def render_stock_review(ui, ranking):
    """Show ranked stock and return a StockApproval only for an explicit, current, acknowledged click."""
    ui.subheader('Reviewed stock repair')
    ui.caption('Fixed 100 x 20 mm planform, 50 N load, clamp, material and 0.500 mm limit. Ranking uses the '
               'slender-beam estimate (preview, not a grade). Every selection is graded as a new candidate.')
    ui.table([{'thickness (mm)': _mm_text(o.thickness_mm), 'authorized as': f"{o.selection['value']} "
               f"{o.selection['unit']}", 'volume (mm³)': o.volume_mm3, 'estimate (mm, preview)': _f(o.estimate_mm),
               'admissible': o.admissible, 'tested': o.tested or ''} for o in ranking.options])
    proposal = ranking.proposal
    if proposal is None:
        ui.warning(ranking.unresolved_reason)
        return None
    option = proposal.option
    basis = ('smallest confirmed pass among the evaluated options' if proposal.basis == 'confirmed_pass'
             else 'smallest untested option whose preview estimate is below the limit')
    saving = '' if proposal.volume_saving_mm3 is None else f' Volume change {-proposal.volume_saving_mm3:+g} mm³.'
    ui.write(f'Proposed {_mm_text(option.thickness_mm)} mm: {basis}.{saving}')
    pid = proposal.proposal_id
    ack = ui.checkbox('I reviewed the fixed operating case and this stock selection.', key=f'wb_stock_ack_{pid}')
    reviewer = ui.text_input('Reviewer name', max_chars=120, key=f'wb_stock_reviewer_{pid}')
    ready = ack is True and isinstance(reviewer, str) and bool(reviewer.strip())
    clicked = ui.button('Approve as a new candidate', disabled=not ready, key=f'wb_stock_approve_{pid}')
    if clicked is not True or not ready:
        return None
    return approve_proposal(ranking, pid, reviewer=reviewer, acknowledged=ack)
