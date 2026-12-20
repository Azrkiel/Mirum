"""Capability id to workflow-tab mapping and assurance labels (pure, no streamlit)."""

WORKFLOW_BY_CAPABILITY = {
    'co2_dragster': 'CO2 dragster',
    'regen_chamber': 'Deterministic rocket nozzle',
    'glider_cem': 'Physics-based glider CEM',
    'rectangular_cantilever': 'Checked design',
    'rectangular_plate': 'Checked design',
}
V1_WORKFLOW = 'Checked design'
_V1_NAMES = {**WORKFLOW_BY_CAPABILITY, 'rectangular_cantilever': 'Checked beam', 'rectangular_plate': 'Checked plate'}

_ASSURANCE = {'checked_design': 'Checked design', 'unverified_geometry': 'Unverified geometry',
              'geometry_checks_only': 'Geometry checks only', 'screening_only': 'Screening only'}


def workflow_for(event: dict):
    """Workflow radio label for a ``route`` event, or None when it names no known capability."""
    key = event.get('capability_id') or event.get('workflow')
    return WORKFLOW_BY_CAPABILITY.get(key) if isinstance(key, str) else None


def assurance_label(value):
    return _ASSURANCE.get(value) if isinstance(value, str) else None


def route_target(event: dict, prompt=None):
    """Where a route event goes: the v1 view for a named capability, else the legacy tab.

    prompt is returned only when the backend attached a rules draft, so the v1 view asks
    for a rules draft from the same prompt; otherwise the form starts empty.
    """
    cid = event.get("capability_id") if isinstance(event, dict) else None
    if isinstance(cid, str) and cid in _V1_NAMES:
        hinted = cid != "rectangular_cantilever" and isinstance(event.get("draft"), dict)
        wanted = prompt if hinted and isinstance(prompt, str) and prompt.strip() else None
        return dict(workflow=V1_WORKFLOW, capability_id=cid, prompt=wanted,
                    notice=f"Checked design: {_V1_NAMES[cid]}")
    legacy = workflow_for(event) if isinstance(event, dict) and not cid else None
    if legacy:
        return dict(workflow=legacy, capability_id=None, prompt=None, notice=f"Checked design: {legacy}")
    return None


# Unification J0: the graded assurance level and the checks that earned it. Pure, so tested
# without streamlit. The text mirrors backend/engineering/assurance.py LEVEL_TEXT; the level
# itself is always the server's, computed from checks, never derived here.
LEVELS = ('L0', 'L1', 'L2', 'L3', 'L4')
LEVEL_TEXT = {
    'none': 'No assurance level: no delivered geometry passed its checks',
    'L0': 'Geometry exists: the model ran in the sandbox',
    'L1': 'Valid solid matching the stated dimensions',
    'L2': 'Meets every reviewed requirement',
    'L3': 'Reviewed requirements plus converged physics on the delivered geometry',
    'L4': 'Converged physics plus a family qualified on reference cases',
}


def level_label(level):
    """'Assurance L1: Valid solid matching ...', or None for a missing or unknown value."""
    if level == 'none':
        return 'Assurance: none (no delivered geometry passed its checks)'
    if level in LEVELS:
        return f'Assurance {level}: {LEVEL_TEXT[level]}'
    return None


def level_rows(detail):
    """Table rows (check, evidences, state) from an ``assurance_detail``; [] when malformed."""
    if not isinstance(detail, dict) or not isinstance(detail.get('checks'), list):
        return []
    rows = []
    for item in detail['checks']:
        if not isinstance(item, dict) or not isinstance(item.get('id'), str):
            return []
        rungs = item.get('rungs') if isinstance(item.get('rungs'), list) else []
        rows.append(dict(check=item['id'].replace('_', ' '),
                         evidences=', '.join(r for r in rungs if r in LEVELS) or '-',
                         state=str(item.get('state', '')).replace('_', ' ')))
    return rows


def blocked_text(detail):
    """One line on what keeps the result below its ceiling, or None at the ceiling."""
    if not isinstance(detail, dict) or not isinstance(detail.get('blocked_by'), dict):
        return None
    blocked = detail['blocked_by']
    rung, checks = blocked.get('rung'), blocked.get('checks')
    if rung not in LEVELS or not isinstance(checks, list):
        return None
    if not checks:
        return f'{rung} has no check for this result.'
    names = ', '.join(str(c).replace('_', ' ') for c in checks)
    return f'{rung} not earned: {names} did not pass.'
