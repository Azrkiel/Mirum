"""Read-only display for the registered synthetic beam. Never submit or approve."""
from hashlib import sha256
import json
from beam_download import bound_origin, evidence_origin, verified_publication

from wide_beam_workspace import estimate_mm, rank_stock


def preview(history, selected, evidence, case_digest, parent=None):
    beam = evidence['wide_beam']
    selection = beam['selection']
    row, = [r for r in history['revisions'] if r['revision_id'] == selected]
    canonical = json.dumps({k: v for k, v in selection.items() if k != 'sha256'},
                           sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    if sha256(canonical).hexdigest() != selection['sha256'] or selection['case_sha256'] != case_digest:
        raise ValueError('unrecognized selection')
    origin = bound_origin(history, row)
    if origin is None:
        raise ValueError('unbound evidence')
    for item, owner in ((selection, origin), (evidence['revision'], selected)):
        if item['program_id'] != history['program_id'] or item['revision_id'] != owner:
            raise ValueError('foreign revision')
        if any(item[k] != row[k] for k in ('brief_sha256', 'fixed_requirements_sha256')):
            raise ValueError('foreign requirements')
    thickness = selection['selected_mm']
    if type(thickness) not in (int, float) or not 6 <= thickness <= 8:
        raise ValueError('invalid selection')
    if any(a['revision_id'] != origin or a['selected_mm'] != thickness for a in beam['attempts']):
        raise ValueError('attempt mismatch')
    permitted = selection['permitted']
    lines = ['Uniform +Z traction · 50 N over the full +X face. Full -X clamp · all translations fixed.',
             'Frame: right-handed XYZ, lower corner at the origin. Length along X, width along Y, thickness along Z.',
             'Synthetic homogeneous linear elasticity · E = 70,000 MPa · ν = 0.30.',
             'Area-weighted mean tip displacement in +Z · limit 0.500 mm. Only thickness can change.',
             'Contact rule: an interval that touches or crosses the limit is inconclusive.',
             'Stiffness under this one load only. Not assessed: yield, fatigue, buckling, fastener strength, '
             'manufacturing tolerances, personal or equipment safety.',
             'Interval half-width: the largest of 0.001 mm, twice each last mesh change, and the difference between '
             'the two finest solver results.',
             'The interval covers the registered numerical checks. It has no statistical coverage probability and '
             'excludes clamp flexibility, material scatter and instrument uncertainty.',
             f'Preview only · {thickness:g} mm → {estimate_mm(thickness):.5f} mm by inverse-cube bending. Not a grade.']
    if permitted['kind'] == 'range':
        low, high = permitted['low_mm'], permitted['high_mm']
        if not 6 <= low <= thickness <= high <= 8:
            raise ValueError('outside permission')
        lines.append(f'Permitted range: {low:g}–{high:g} mm. No stock catalogue supplied.')
        return lines
    values = permitted['values_mm']
    if (permitted['kind'] != 'catalogue' or thickness not in values or not isinstance(values, list)
            or any(type(h) not in (int, float) or not 6 <= h <= 8 for h in values)):
        raise ValueError('invalid catalogue')
    ranking = rank_stock([dict(value=v, unit='mm') for v in values],
                         requirements_sha256=row['fixed_requirements_sha256'])
    lines.append('Permitted stock · preview by volume: ' + ', '.join(
        f'{float(o.thickness_mm):g} mm → {o.estimate_mm:.5f} mm' for o in ranking.options))
    if parent is not None:
        base = parent['wide_beam']['attempts'][-1]
        parent_id = selection['expected_parent']
        if (parent_id and parent_id == row['parent'] == parent['revision']['revision_id']
                and base['revision_id'] == evidence_origin(parent['revision'])
                and verified_publication(history, parent, history['program_id'], parent_id)
                and parent['wide_beam']['selection']['case_sha256'] == case_digest
                and parent['revision']['program_id'] == history['program_id']
                and parent['revision']['fixed_requirements_sha256'] == row['fixed_requirements_sha256']
                and parent['revision']['state'] == base['state'] == 'published'
                and base['audited'] is True and base['verdict'] == 'pass'
                and type(base['measured_mm']) in (int, float) and 6 <= base['measured_mm'] <= 8):
            h = base['selected_mm']
            if h > thickness:
                lines.append(f'Nominal volume saved vs {h:g} mm parent: {2000*(h-thickness):,.0f} mm³ '
                             f'({100*(h-thickness)/h:.3f}%).')
    lines.append('Stock changes require a new review, STEP and numerical check.')
    return lines
