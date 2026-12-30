from copy import deepcopy
from hashlib import sha256
import json
import pytest
from beam_download import verified_download


def records():
    rid, pid = '1'*32, '2'*32
    d = 'a'*64
    row = dict(revision_id=rid, program_id=pid, state='published', is_current=True,
               artifacts='available', brief_sha256=d, fixed_requirements_sha256=d,
               bundle=dict(payloads=[dict(path='model.step', sha256=d)]))
    history = dict(program_id=pid, head_revision_id=rid, revisions=[row])
    selection = dict(revision_id=rid, program_id=pid, brief_sha256=d, fixed_requirements_sha256=d,
                     selected_mm=8., sha256=d, case_sha256=d)
    attempt = dict(revision_id=rid, attempt_id='3'*32, job_id='4'*32, selected_mm=8., measured_mm=8.,
                   state='published', audited=True, verdict='pass', receipt_sha256=d, step_sha256=d,
                   archive_manifest_sha256=d, displacement_mm=.3, numerical_uncertainty_mm=.01,
                   displacement_interval_mm=[.29,.31], limit_mm=.5)
    detail = dict(verdict='pass', settings=dict(passed=True), receipt_sha256=d, audit_receipt_sha256=d,
                  archive_manifest_sha256=d, step_sha256=d, job_id=attempt['job_id'], selection_sha256=d,
                  case_sha256=d, dimension=dict(agrees=True, measured_mm=8., selected_mm=8.))
    journal = [dict(event='eligible', attempt_id=attempt['attempt_id'], detail=detail),
               dict(event='published', attempt_id=attempt['attempt_id'])]
    def digest(name):
        return sha256(name.encode()).hexdigest()
    row['bundle']['manifest_sha256'] = digest('manifest')
    for key in ('brief_sha256', 'fixed_requirements_sha256'):
        row[key] = selection[key] = digest(key)
    selection['case_sha256'] = detail['case_sha256'] = digest('case')
    del selection['sha256']
    selection['sha256'] = detail['selection_sha256'] = digest(json.dumps(selection, sort_keys=True, separators=(',', ':')))
    for key in ('receipt_sha256', 'archive_manifest_sha256'):
        attempt[key] = detail[key] = digest(key)
    detail['audit_receipt_sha256'] = attempt['receipt_sha256']
    journal[-1]['detail'] = dict(reason=None)
    for i, event in enumerate(journal):
        event['seq'] = i+1
    proof = dict(status='present', verdict='verified', manifest_sha256=digest('manifest'), step_sha256=d)
    return history, dict(revision=deepcopy(row), evidence=proof,
                         wide_beam=dict(selection=selection, attempts=[attempt], journal=journal)), pid


@pytest.mark.parametrize('field,bad', [
    ('revision_id','9'*32), ('attempt_id','8'*32), ('job_id','7'*32), ('state','withheld'),
    ('verdict','fail'), ('audited',1), ('step_sha256','0'*64), ('receipt_sha256','1'*64),
    ('archive_manifest_sha256','4'*64), ('measured_mm',6), ('selected_mm',6),
    ('displacement_interval_mm',[.29,.5]), ('numerical_uncertainty_mm',float('nan')),
    ('limit_mm',.55), ('displacement_mm',.4)])
def test_refuse_mixed_or_unaudited_attempt(field, bad):
    history, evidence, pid = records()
    assert verified_download(history, evidence, pid) == ('a'*64, 8.)
    evidence['wide_beam']['attempts'][0][field] = bad
    assert verified_download(history, evidence, pid) is None


def test_incomplete_or_ambiguous_publication():
    history, evidence, pid = records()
    assert verified_download(history, evidence, '0'*32) is None
    history['revisions'] *= 2
    assert verified_download(history, evidence, pid) is None
    history['revisions'].pop()
    evidence['wide_beam']['journal'].pop()
    assert verified_download(history, evidence, pid) is None
    for bad in (None, {}, [], dict(wide_beam=None)):
        assert verified_download(history, bad, pid) is None


@pytest.mark.parametrize('target,field', [
    (target, key) for target in ('history', 'revision')
    for key in ('revision_id', 'program_id', 'state', 'is_current', 'artifacts', 'brief_sha256',
                'fixed_requirements_sha256', 'bundle')
] + [('selection', key) for key in ('sha256', 'case_sha256', 'selected_mm')]
  + [('proof', key) for key in ('status', 'verdict', 'manifest_sha256', 'step_sha256')]
  + [('detail', key) for key in ('receipt_sha256', 'audit_receipt_sha256', 'selection_sha256',
                               'archive_manifest_sha256', 'step_sha256', 'case_sha256', 'job_id')]
  + [('dimension', 'agrees'), ('settings', 'passed')])
def test_evidence_mismatch(target, field):
    h, e, pid = records()
    b = e['wide_beam']
    check = b['journal'][0]['detail']
    source = dict(history=h['revisions'][0], revision=e['revision'], selection=b['selection'],
                  proof=e['evidence'], detail=check, dimension=check['dimension'], settings=check['settings'])
    source[target][field] = 'f'*64
    assert verified_download(h, e, pid) is None


@pytest.mark.parametrize('condition', ['extra_publication', 'unlisted', 'duplicate_id', 'stale_tail',
                                      'invalid_head', 'missing_step', 'two_steps', 'sequence'])
def test_ambiguous_attempt(condition):
    h, e, pid = records()
    b = e['wide_beam']
    journal = b['journal']
    if condition == 'extra_publication':
        b['attempts'].insert(0, dict(b['attempts'][0], attempt_id='5'*32))
    elif condition == 'unlisted':
        journal.extend([dict(event, attempt_id='5'*32, seq=event['seq']+2) for event in journal])
    elif condition == 'duplicate_id':
        b['attempts'].insert(0, dict(b['attempts'][0], state='failed'))
    elif condition == 'stale_tail':
        journal.append(dict(event='selected', seq=3, attempt_id=None))
    elif condition == 'invalid_head':
        h['head_revision_id'] = 'bad'
    elif condition == 'sequence':
        journal[1]['seq'] = 1
    else:
        for row in (h['revisions'][0], e['revision']):
            row['bundle']['payloads'] *= 2 if condition == 'two_steps' else 0
    assert verified_download(h, e, pid) is None
