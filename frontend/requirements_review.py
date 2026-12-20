"""J1: the typed requirements record shown in the plan preview (pure, no streamlit)."""

KIND = {'length': 'Length', 'width': 'Width', 'height': 'Height', 'depth': 'Depth', 'thickness': 'Thickness',
        'diameter': 'Outer diameter'}
REASON = {
    'unclassified_dimension': 'cannot be measured on the delivered model yet',
    'non_positive_value': 'is not a positive length',
    'conflicting_hole_counts': 'states different hole counts',
    'conflicting_mass_limits': 'states different mass limits',
    'unknown_material': 'needs a known material to compute mass',
    'thread_size_without_diameter': 'names a thread size but no hole diameter',
    'invalid_hole_count': 'is not a usable hole count',
}


def _mm(value):
    return f'{value:g} mm'


def record_lines(record):
    """Plain lines for the review panel; [] for a missing or malformed record."""
    if not isinstance(record, dict):
        return []
    lines = []
    try:
        for d in record.get('dimensions') or []:
            lines.append(f"{KIND.get(d['kind'], d['kind'])}: {_mm(d['value_mm'])}")
        for h in record.get('holes') or []:
            count, dia = h.get('count'), h.get('diameter_mm')
            if count and dia:
                lines.append(f'{count} hole(s), {_mm(dia)} diameter')
            elif dia:
                lines.append(f'At least one hole, {_mm(dia)} diameter')
            elif count:
                lines.append(f'{count} hole(s), diameter not stated')
        if record.get('mass_limit_kg') is not None:
            material = record.get('material_class') or 'unknown material'
            lines.append(f"Mass at most {record['mass_limit_kg'] * 1000:g} g ({material})")
    except (KeyError, TypeError, ValueError):
        return []
    return lines


def unmeasurable_lines(record):
    if not isinstance(record, dict):
        return []
    out = []
    for item in record.get('unmeasurable') or []:
        if isinstance(item, dict) and isinstance(item.get('item'), str):
            out.append(f"{item['item'].replace('_', ' ')} {REASON.get(item.get('reason'), 'cannot be measured')}")
    return out


def needs_review(plan):
    """A single-part plan pauses for review when its record states something measurable."""
    record = plan.get('requirements_record') if isinstance(plan, dict) else None
    return bool(record_lines(record) or unmeasurable_lines(record))


CHECK_TEXT = {
    'reader_occt_xde': 'OCCT XDE re-read', 'reader_freecad': 'FreeCAD 1.0 re-read',
    'reader_agreement': 'the two readers agree', 'envelope': 'overall dimensions', 'hole_count': 'hole count',
    'hole_diameters': 'hole diameters', 'volume': 'volume', 'mass': 'mass limit',
    'stated_items_measurable': 'every stated item measurable', 'record_reviewed': 'requirements reviewed',
}
HINT_TEXT = {'unit_slip_25_4': 'looks like an inch and millimetre mix-up (factor 25.4)',
             'unit_slip_1000': 'looks like a metre and millimetre mix-up (factor 1000)'}


def intent_lines(intent):
    """One line per measurement that did not pass, plus any unit-slip hint; [] when it passed or is missing."""
    if not isinstance(intent, dict) or not isinstance(intent.get('checks'), dict):
        return []
    lines = []
    for name, check in intent['checks'].items():
        state = check.get('state') if isinstance(check, dict) else None
        if state in ('failed', 'unavailable', 'not_evaluated'):
            lines.append(f"{CHECK_TEXT.get(name, name.replace('_', ' '))}: {state.replace('_', ' ')}")
    for hint in intent.get('hints') or []:
        if hint in HINT_TEXT:
            lines.append('Overall dimensions ' + HINT_TEXT[hint])
    return lines
