"""Check the current published head against its server evidence before requesting bytes."""
from math import isfinite
import re


def _digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def evidence_origin(row):
    """The revision whose evidence a history row carries: its own, or the one a restore names."""
    return row['evidence_revision_id'] if row.get('kind') == 'restore' else row['revision_id']


def bound_origin(history, row):
    """The id of the revision whose evidence this row carries, or None when a restore does not match it."""
    origin = evidence_origin(row)
    if origin == row['revision_id']:
        return origin
    sources = [r for r in history['revisions'] if r['revision_id'] == origin]
    if len(sources) != 1:
        return None
    source = sources[0]
    if (evidence_origin(source) != origin or source['program_id'] != history['program_id']
            or source['state'] != 'published'
            or any(source[k] != row[k] for k in ('bundle', 'brief_sha256', 'fixed_requirements_sha256'))):
        return None
    return origin


def verified_download(history, evidence, program_id):
    try:
        return _verify(history, evidence, program_id)
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError, IndexError):
        return None


def verified_publication(history, evidence, program_id, revision_id):
    """Validate a historical comparison only. Never use to offer a download."""
    try:
        return _verify(history, evidence, program_id, revision_id) is not None
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError, IndexError):
        return False


def _verify(history, evidence, program_id, historical=None):
    head = history['head_revision_id'] if historical is None else historical
    if history['program_id'] != program_id or not re.fullmatch('[0-9a-f]{32}', head):
        return None
    row, = [r for r in history['revisions'] if r['revision_id'] == head or (historical is None and r['is_current'])]
    revision = evidence['revision']
    beam = evidence['wide_beam']
    selection = beam['selection']
    attempt = beam['attempts'][-1]
    origin = bound_origin(history, row)
    if origin is None or evidence_origin(revision) != origin:
        return None
    if (any(r['revision_id'] != head or r['program_id'] != program_id for r in (row, revision))
            or selection['program_id'] != program_id
            or any(r['revision_id'] != origin for r in (selection, attempt))):
        return None
    if any(r['state'] != 'published' or (historical is None and r['is_current'] is not True) or r['artifacts'] != 'available'
           for r in (row, revision)) or row['bundle'] != revision['bundle']:
        return None
    if any(not _digest(row[k]) or row[k] != revision[k] or row[k] != selection[k]
           for k in ('brief_sha256', 'fixed_requirements_sha256')):
        return None
    digest, = [p['sha256'] for p in row['bundle']['payloads'] if p['path'] == 'model.step']
    if not _digest(digest) or attempt['step_sha256'] != digest:
        return None
    if attempt['state'] != 'published' or attempt['audited'] is not True or attempt['verdict'] != 'pass':
        return None
    proof = evidence['evidence']
    if (proof['status'] != 'present' or proof['verdict'] != 'verified' or proof['step_sha256'] != digest
            or not _digest(proof['manifest_sha256']) or proof['manifest_sha256'] != row['bundle']['manifest_sha256']):
        return None
    attempts = beam['attempts']
    ids = {a['attempt_id'] for a in attempts}
    if len(ids) != len(attempts) or any(not re.fullmatch('[a-f0-9]{32}', i) for i in ids):
        return None
    if not re.fullmatch('[a-f0-9]{32}', attempt['job_id']):
        return None
    if any(a['state'] == 'published' or a['revision_id'] != origin for a in attempts[:-1]):
        return None
    journal = beam['journal']
    seq = [event['seq'] for event in journal]
    if any(type(n) is not int or n <= 0 for n in seq) or seq != sorted(set(seq)):
        return None
    for event in journal:
        if event['attempt_id'] is None and event['event'] == 'selected':
            continue
        if event['attempt_id'] not in ids or event.get('revision_id', origin) != origin:
            return None
    published, = [j for j in journal if j['event'] == 'published']
    if published is not journal[-1] or published['detail']['reason'] is not None:
        return None
    events = [j for j in journal if j['attempt_id'] == attempt['attempt_id']]
    if [j['event'] for j in events[-2:]] != ['eligible', 'published']:
        return None
    check = events[-2]['detail']
    if check['verdict'] != 'pass' or check['settings']['passed'] is not True or not attempt['job_id']:
        return None
    if any(not _digest(attempt[k]) or check[k] != attempt[k]
           for k in ('receipt_sha256', 'step_sha256', 'archive_manifest_sha256')):
        return None
    if check['audit_receipt_sha256'] != attempt['receipt_sha256'] or check['job_id'] != attempt['job_id']:
        return None
    if not _digest(selection['sha256']) or check['selection_sha256'] != selection['sha256']:
        return None
    if not _digest(selection['case_sha256']) or check['case_sha256'] != selection['case_sha256']:
        return None
    measured, selected = attempt['measured_mm'], attempt['selected_mm']
    lo, hi = attempt['displacement_interval_mm']
    mean, u = attempt['displacement_mm'], attempt['numerical_uncertainty_mm']
    if any(type(v) not in (int, float) or not isfinite(v) for v in (measured, selected, lo, hi, mean, u)):
        return None
    dim = check['dimension']
    if not (6 <= selected <= 8 and selected == selection['selected_mm'] == dim['selected_mm']
            and measured == dim['measured_mm'] and dim['agrees'] is True and abs(measured-selected) <= 1e-6):
        return None
    if not (0 < lo <= mean <= hi < .5 == attempt['limit_mm'] and u > 0
            and abs(mean-u-lo) <= 1e-12 and abs(mean+u-hi) <= 1e-12):
        return None
    return digest, measured
