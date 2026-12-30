"""Non-authorizing stock preview. No workspace writes or solver dispatch."""
from decimal import Decimal
import re

from beam_status import codes, timed_out
from wide_beam_workspace import LIMIT_MM, rank_stock


_NOT_RUN = ('capacity_busy', 'admission_refused', 'unavailable', 'settings_mismatch')


def outcome(attempt):
    """What one attempt says about its size: a verdict, 'timeout', 'unresolved', or None when it says nothing."""
    state, verdict, audited = attempt['state'], attempt['verdict'], attempt['audited']
    if audited is True and (state, verdict) in (('published', 'pass'), ('withheld', 'fail'),
                                                ('withheld', 'inconclusive')):
        return verdict
    if type(audited) is not bool or state not in ('withheld', 'failed', 'interrupted', 'stale'):
        return None
    if any(word in codes(attempt) for word in _NOT_RUN):
        return None
    return 'timeout' if timed_out(attempt) else 'unresolved'


def repairable(attempt):
    return outcome(attempt) in ('fail', 'inconclusive', 'timeout')


def related(history, selection):
    """Revisions of the same fixed requirements, oldest first. A restore repeats another revision's evidence."""
    return [row['revision_id'] for row in sorted(history['revisions'], key=lambda row: row['created_at'])
            if row['kind'] != 'restore'
            and row['fixed_requirements_sha256'] == selection['fixed_requirements_sha256']]


def outcomes(history, evidence, selection):
    """(selection, kind) for every size already tried under the same requirements and case.

    A later attempt without a verdict never hides an audited verdict for the same size."""
    found = {}
    for rid in related(history, selection):
        beam = evidence[rid]['wide_beam']
        chosen = beam['selection']
        if chosen is None or not beam['attempts'] or chosen['case_sha256'] != selection['case_sha256']:
            continue  # nothing tried, or tried under another case
        for attempt in beam['attempts']:
            if (chosen['revision_id'] != rid or attempt['revision_id'] != rid
                    or chosen['selected_mm'] != attempt['selected_mm']
                    or chosen['fixed_requirements_sha256'] != selection['fixed_requirements_sha256']):
                raise ValueError('Recorded result does not match its revision')
            kind, size = outcome(attempt), attempt['selected_mm']
            if kind is None or (kind in ('timeout', 'unresolved')
                                and found.get(size) in ('pass', 'fail', 'inconclusive')):
                continue
            found[size] = kind
    return [(dict(value=size, unit='mm'), kind) for size, kind in found.items()]


def with_current(attempt, tested):
    """Recorded results plus this attempt, unless they already cover its size. A verdict is never replaced."""
    size, kind = attempt['selected_mm'], outcome(attempt)
    known = {k for chosen, k in tested if chosen['value'] == size}
    if kind is None or known & {'pass', 'fail', 'inconclusive'} or (known and kind in ('timeout', 'unresolved')):
        return list(tested)
    return [*((chosen, k) for chosen, k in tested if chosen['value'] != size), (dict(value=size, unit='mm'), kind)]


def draft(text, selection, attempt, baseline, tested=()):
    permitted = selection['permitted']
    if (permitted['kind'] != 'range' or not repairable(attempt)
            or attempt['revision_id'] != selection['revision_id']
            or attempt['selected_mm'] != selection['selected_mm']):
        raise ValueError('Not an eligible unsuccessful range revision')
    values = [token.strip() for token in text.split(',')]
    if not 1 <= len(values) <= 16 or any(not re.fullmatch(r'[678](?:\.[0-9]{1,6})?', v) for v in values):
        raise ValueError('Expected decimal millimetres')
    low, high = (Decimal(str(permitted[k])) for k in ('low_mm', 'high_mm'))
    if any(not 6 <= low <= Decimal(v) <= high <= 8 for v in values):
        raise ValueError('Outside permitted range')
    return rank_stock([dict(value=v, unit='mm') for v in values],
                      requirements_sha256=selection['fixed_requirements_sha256'],
                      tested=with_current(attempt, tested),
                      accepted_thickness_mm=baseline)


def volume_label(proposal, baseline):
    saved = proposal.volume_saving_mm3
    reference = proposal.option.volume_mm3 + saved
    if not saved:
        return f'Nominal volume unchanged vs {baseline:g} mm.'
    change = 'saving' if saved > 0 else 'increase'
    amount = f'{abs(saved):,.4f}'.rstrip('0').rstrip('.')
    return f'Nominal volume {change} vs {baseline:g} mm: {amount} mm³ ({100 * abs(saved) / reference:.3f}%).'


def show_draft(ui, selection, attempt, baseline, head, tested=()):
    ui.subheader('Stock repair · draft only')
    ui.caption('Proposed catalogue, not approved. Ordered by inverse-cube estimate. Recorded results rule sizes out. '
               'A new brief, review, STEP and numerical check are required. No revision is changed here.')
    ui.text('Tested so far: ' + (', '.join(
        f"{Decimal(str(chosen['value'])).normalize():f} mm {kind}" for chosen, kind in sorted(
            with_current(attempt, tested), key=lambda item: Decimal(str(item[0]['value'])))) or 'none') + '.')
    text = ui.text_input('Proposed stock (mm, comma-separated)', max_chars=176,
                         key=f"stock_{head}_{attempt['attempt_id']}_{selection['sha256']}")
    if not text.strip():
        return
    try:
        ranking = draft(text, selection, attempt, baseline, tested)
    except ValueError:
        ui.warning('Invalid stock. Enter up to 16 values in the permitted range, at most six decimal places.')
        return
    for item in ranking.options:
        ui.text(f'{item.thickness_mm.normalize():f} mm · inverse-cube estimate {item.estimate_mm:.5f} mm · '
                f'{item.tested or "not tested"}')
    if ranking.proposal is None:
        done = ', '.join(f'{size} mm {kind}' for size, kind in ranking.tested) or 'none'
        ui.warning(f'No option is proposed. Tested so far: {done}. The {LIMIT_MM:.3f} mm limit remains unresolved.')
        return
    proposal = ranking.proposal
    basis = ('smallest confirmed pass among the evaluated options.' if proposal.basis == 'confirmed_pass' else
             'smallest option not ruled out here and below the limit by estimate only. '
             'Not a grade or a confirmed optimum.')
    ui.text(f'Draft: {proposal.option.thickness_mm.normalize():f} mm · {basis}')
    ui.text(volume_label(proposal, baseline))

    source = review_source(ranking)
    from hashlib import sha256
    digest = sha256(source.encode()).hexdigest()
    ui.caption('Proposed source only. Check the catalogue, objective and thickness before staging. '
               'The source file does not carry approval or parent identity. Verify the current parent: ' + head)
    ui.code(source, language='text')
    ui.download_button('Download draft source for review', source.encode(),
                       file_name=f'draft-{digest}.mir', mime='text/plain', key=f'draft_{head}_{digest}')
    return source.encode()


def review_source(ranking):
    """Render only the registered synthetic study; no arbitrary source interpolation."""
    if ranking.proposal is None:
        raise ValueError('No stock proposal')
    chosen = format(ranking.proposal.option.thickness_mm.normalize(), 'f')
    catalogue = ','.join(format(option.thickness_mm.normalize(), 'f') for option in ranking.options)
    return f'''language mirum "0.1";
design wide_beam_reference {{
  capability = "wide_beam";
  capability_version = "1.0.0";
  backend = "occt";
  numerical_policy = "mirum-cad-wide-beam-v1";
  resource_policy = "wide_beam_study_resources_v1";
  case = "wide-cantilever-50n";
  length = 100 mm;
  width = 20 mm;
  material_model = "synthetic_homogeneous_linear_elastic";
  youngs_modulus = 70 GPa;
  poisson_ratio = 0.3;
  support_region = "clamp";
  load_region = "tip";
  tip_force = 50 N;
  readout = "area_weighted_mean_tip_uz";
  max_tip_deflection = 0.5 mm;
  thickness_min = 6 mm;
  thickness_max = 8 mm;
  thickness = {chosen} mm;
  stock_mm = "{catalogue}";
  objective = "minimum_nominal_volume_among_audited_passes";
  exports = ["step"];
}}
'''
