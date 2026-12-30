"""Plain wording for beam attempts. Display only: the revision API owns every decision."""

_EVIDENCE = ('audit', 'archive', 'evidence', 'receipt', 'measurement', 'settings', 'delivered_unverified', 'step_')
_UNAVAILABLE = ('unavailable', 'capacity_busy', 'admission_refused')


def codes(attempt):
    """The recorded reason of the attempt and of its grade, as one text."""
    return f"{attempt.get('reason') or ''} {attempt.get('grade_reason') or ''}"


def timed_out(attempt):
    return any(word in codes(attempt) for word in ('deadline', 'timeout', 'cpu_limit', 'scoring_runtime_budget'))


def shows_verdict(attempt):
    """A measured verdict is shown only while its audited evidence stands."""
    return (attempt['audited'] is True and attempt['verdict'] in ('pass', 'fail', 'inconclusive')
            and attempt['state'] in ('complete', 'published', 'withheld'))


def attempt_status(attempt):
    """Name the kind of problem in words, then give the recorded code."""
    state, verdict = attempt['state'], attempt['verdict']
    reason = attempt['reason'] or ''
    if state in ('admitted', 'dispatched', 'graded', 'complete'):
        text = 'Check in progress. No audited verdict yet.'
    elif state == 'cancelled':
        text = 'Cancelled. The requirement is unevaluated.'
    elif verdict == 'invalid':
        text = 'Invalid geometry. The delivered STEP is outside the admitted case.'
    elif verdict == 'missing':
        text = 'No STEP delivered. The requirement is unevaluated.'
    elif 'delivery_mismatch' in reason:
        text = 'Wrong thickness delivered. The measured size differs from the reviewed selection.'
    elif any(word in codes(attempt) for word in ('settings_mismatch', 'case_mismatch')):
        text = 'Checker settings differ from the reviewed case. The requirement is unevaluated.'
    elif state == 'stale':
        text = 'Out of date. The accepted revision changed while this check ran.'
    elif 'cpu_unmeasured' in codes(attempt):
        text = 'CPU use could not be measured, so the check was not accepted. The requirement is unevaluated.'
    elif 'work_storage_limit' in codes(attempt):
        text = 'Storage limit reached. The check was stopped, so the requirement is unevaluated.'
    elif timed_out(attempt):
        text = 'Time limit reached. The requirement is unevaluated.'
    elif state == 'interrupted':
        text = 'Interrupted. The check stopped before it finished, so the requirement is unevaluated.'
    elif any(word in codes(attempt) for word in _UNAVAILABLE):
        text = 'Checker unavailable. No check ran to completion. The requirement is unevaluated.'
    elif any(word in reason for word in _EVIDENCE):
        text = 'Incomplete evidence. The result could not be confirmed, so the requirement is unevaluated.'
    else:
        text = 'Checker failure. The requirement is unevaluated.'
    code = attempt['grade_reason'] or attempt['reason']
    return text if code is None else f'{text} Code: {code}'


def accepted_line(attempt, measured):
    low, high = attempt['displacement_interval_mm']
    return (f'Current: {measured:g} mm · audited pass · interval {low:.8f}–{high:.8f} mm · '
            f"margin {attempt['signed_margin_mm']:+.8f} mm")
