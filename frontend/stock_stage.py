"""Stage a proposed catalogue revision. Never review or dispatch it."""
from hashlib import sha256
import re

FIELDS = tuple('specification.' + name for name in (
    'contract', 'case_id', 'case_sha256', 'length_mm', 'width_mm', 'material_model',
    'youngs_modulus_mpa', 'poisson_ratio', 'support_region', 'load_region', 'tip_force_n',
    'readout', 'max_tip_deflection_mm', 'thickness_min_mm', 'thickness_max_mm', 'thickness_mm',
    'stock_mm', 'objective'))


def stage_only(client, pid, head, fixed, source, *, on_created=None):
    if (not all(re.fullmatch('[a-f0-9]{32}', key) for key in (pid, head))
            or not re.fullmatch('[a-f0-9]{64}', fixed) or not source):
        raise ValueError('Invalid parent or requirements')
    digest = sha256(source).hexdigest()
    path = f'/programs/{pid}'
    result = client.request('POST', path + '/revisions', source=source,
                            source_id='stock-draft.mir', parent=head, guard=fixed)
    if not isinstance(result, dict) or not isinstance(result.get('revision'), dict):
        raise ValueError('Invalid response envelope')
    revision = result['revision']
    rid = revision.get('revision_id')
    if not isinstance(rid, str) or not re.fullmatch('[a-f0-9]{32}', rid) or rid == head:
        raise ValueError('Invalid revision ID')
    if on_created is not None:
        on_created(rid)
    brief = revision.get('brief_sha256')
    if (not isinstance(brief, str) or not re.fullmatch('[a-f0-9]{64}', brief)
            or result.get('review_fields') != list(FIELDS)):
        raise ValueError('Invalid staged revision')
    history = client.request('GET', path + '/history')
    if not isinstance(history, dict) or not isinstance(history.get('revisions'), list):
        raise ValueError('Invalid history')
    rows = history['revisions']
    if not all(isinstance(row, dict) for row in rows):
        raise ValueError('Invalid history row')
    matches = [row for row in rows if row.get('revision_id') == rid]
    if len(matches) != 1:
        raise ValueError('Revision count mismatch')
    recorded = matches[0]
    parents = [row for row in rows if row.get('revision_id') == head]
    if (history.get('head_revision_id') != head or len(parents) != 1
            or parents[0].get('program_id') != pid or parents[0].get('state') != 'published'
            or parents[0].get('is_current') is not True
            or any(row is not parents[0] and row is not recorded and row.get('is_current') is not False
                   for row in rows)):
        raise ValueError('Head changed')
    for row in (revision, recorded):
        if (row['program_id'] != pid or row['parent'] != head or row['state'] != 'staged'
                or row['is_current'] is not False or row['source_sha256'] != digest
                or row['fixed_requirements_sha256'] != fixed
                or row['brief_sha256'] != revision['brief_sha256']):
            raise ValueError('Inconsistent staging evidence')
    if client.artifact(rid, 'program-source', expected_sha=digest) != source:
        raise ValueError('Different staged source')
    return rid
