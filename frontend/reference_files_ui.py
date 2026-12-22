"""Attach drawings, pictures and 3D files to a generation request, and review what was read from them."""
from __future__ import annotations

import hashlib
from urllib.parse import quote

import requests
import streamlit as st

TYPES = ['png', 'jpg', 'jpeg', 'webp', 'tif', 'tiff', 'bmp', 'pdf', 'dxf', 'step', 'stp', 'iges', 'igs', 'stl', 'obj',
         '3mf']
MAX_FILES = 2
ROLES = {'Recreate this part': 'reproduce', 'Start from it and change it': 'modify', 'Design around it': 'context'}
UNITS = {'As stated in the file': None, 'Millimetres': 'mm', 'Centimetres': 'cm', 'Metres': 'm', 'Inches': 'in',
         'Feet': 'ft'}


def _md(text) -> str:
    """File names and labels come from outside: show them as plain text, not as Markdown or HTML."""
    out = ''.join(c if c.isprintable() else ' ' for c in str(text))
    for c in '\\`*_{}[]<>()#+!|$~:':
        out = out.replace(c, '\\' + c)
    return out


def _mm(value) -> str:
    return f'{value:.6g} mm' if isinstance(value, (int, float)) else 'unknown'


def upload(backend_url: str, headers: dict, data: bytes, name: str, units: str | None) -> dict | str:
    """The backend's summary of the file, or the sentence to show when it was refused."""
    try:
        with requests.Session() as client:
            client.trust_env = False
            response = client.post(
                f'{backend_url}/references', params={'units': units} if units else None, data=data,
                headers={**headers, 'Content-Type': 'application/octet-stream', 'X-Mirum-Filename': quote(name[:120])},
                allow_redirects=False, timeout=120)
        body = response.json()
    except (requests.RequestException, ValueError):
        return 'The file could not be sent to the backend. Try again.'
    if response.status_code == 429:
        return 'Too many files in a short time. Wait a minute and try again.'
    if response.status_code != 200 or not isinstance(body, dict) or not isinstance(body.get('reference_id'), str):
        detail = body.get('detail') if isinstance(body, dict) else None
        return detail if isinstance(detail, str) else 'The file could not be read.'
    return body


def render_uploader(backend_url: str, headers) -> tuple[tuple[dict, ...], bool]:
    """(references for the request, ready). Not ready while an attached file was refused."""
    files = st.file_uploader(
        'Drawings, pictures or 3D files (optional)', type=TYPES, accept_multiple_files=True, key='reference_files',
        help='Up to 2 files. 3D files are measured. Sizes printed on a drawing are read by the model, and you check '
             'them before they count. DWG, SLDPRT and HEIC files need an export first.')
    if len(files or []) > MAX_FILES:
        st.error(f'Attach up to {MAX_FILES} files.')
        return (), False
    cache = st.session_state.setdefault('_reference_uploads', {})
    out, ready, live = [], True, set()
    for position, file in enumerate(files or []):
        left, right = st.columns(2)
        with left:
            role = ROLES[st.selectbox(f'File {position + 1} is for', list(ROLES), key=f'reference_role_{file.file_id}')]
        with right:
            units = UNITS[st.selectbox('Its units', list(UNITS), key=f'reference_units_{file.file_id}')]
        data = file.getvalue()
        key = (hashlib.sha256(data).hexdigest(), units)
        live.add(key)
        if key not in cache:
            with st.spinner('Reading the file...'):
                cache[key] = upload(backend_url, headers(), data, file.name, units)
        result = cache[key]
        if isinstance(result, str):
            cache.pop(key)  # a refusal is asked again on the next run, not remembered
            st.error(f'{_md(file.name)}: {result}')
            ready = False
            continue
        for line in summary_lines(result):
            st.caption(line)
        out.append({'reference_id': result['reference_id'], 'role': role})
    for key in [k for k in cache if k not in live]:
        del cache[key]
    return tuple(out), ready


def forget_uploads() -> None:
    """Send the attached files again on the next run (the backend keeps them for an hour)."""
    st.session_state.pop('_reference_uploads', None)


def summary_lines(result: dict) -> list[str]:
    lines = [f"{_md(result.get('label', 'File'))}, {result.get('pages_used', 0)} page(s) or view(s) read"]
    measured = result.get('measured')
    if isinstance(measured, dict) and isinstance(measured.get('extents_mm'), list):
        unit = 'mm' if result.get('units') else '(unit not stated)'
        lines[0] = f"{_md(result.get('label', 'File'))}, measured " \
                   + ' x '.join(f'{x:.6g}' for x in measured['extents_mm']) + f' {unit}'
        if measured.get('hole_count'):
            lines[0] += f", {measured['hole_count']} round hole(s)"
    return lines + [_md(w) for w in result.get('warnings', [])]


def needs_review(plan: dict) -> bool:
    """A plan made from files is always shown first: its sizes are the user's to check."""
    return isinstance(plan.get('references'), dict)


def dimension_rows(report: dict) -> list[dict]:
    basis = {'measured': 'Measured', 'read': 'Printed on the drawing', 'inferred': 'Estimated'}
    rows = []
    for d in report.get('dimensions', []):
        size = _mm(d.get('value_mm')) if d.get('value_mm') is not None else \
            f"{d.get('value'):g} deg" if d.get('unit') == 'deg' else f"{d.get('value'):g} (unit unknown)"
        rows.append({'File': d.get('file'), 'What': d.get('label'), 'Size': size, 'Count': d.get('count') or 1,
                     'Where it comes from': basis.get(d.get('basis'), 'Unknown'), 'Printed text': d.get('printed_text', ''),
                     'Required': 'Yes' if d.get('required') else 'No'})
    return rows


def confirmable(report: dict) -> dict[str, str]:
    """{id: label} of printed sizes that become requirements once the user has checked them."""
    kinds = {'overall_length', 'overall_width', 'overall_height', 'outer_diameter', 'hole_diameter'}
    roles = {f.get('index'): f.get('role') for f in report.get('files', [])}
    return {d['id']: f"{d.get('label')}: {_mm(d.get('value_mm'))} (printed: {d.get('printed_text')})"
            for d in report.get('dimensions', [])
            if d.get('basis') == 'read' and not d.get('confirmed') and d.get('kind') in kinds
            and d.get('value_mm') is not None and roles.get(d.get('file')) == 'reproduce'}


def render_review(report: dict) -> list[str]:
    """Show what was read from the files. Returns the ids the user says match the drawing."""
    st.markdown('**From your files:**')
    for line in report.get('conflicts', []):
        st.warning(_md(line))
    rows = dimension_rows(report)
    if rows:
        st.dataframe(rows, hide_index=True, use_container_width=True)
    options = confirmable(report)
    chosen = []
    if options:
        chosen = st.multiselect('Which of these match the drawing?', list(options), format_func=options.get,
                                key='reference_confirmed',
                                help='The model read these from the picture. The ones you pick become requirements that '
                                     'the result is checked against. The others only guide it.')
    for line in report.get('questions', []):
        st.caption(f'Open question: {_md(line)}')
    st.caption('Estimated sizes only guide the shape and are never treated as requirements.')
    return chosen


def comparison_lines(comparison) -> list[str]:
    """Plain lines for the comparison of the delivered model with the user's 3D file."""
    lines = []
    for item in comparison if isinstance(comparison, list) else []:
        if item.get('state') == 'unavailable':
            lines.append(f"File {item.get('file')}: the result could not be measured against it.")
            continue
        off = [r for r in item.get('rows', []) if r.get('state') == 'different']
        if not off:
            lines.append(f"File {item.get('file')}: sizes, volume and hole count match your 3D file.")
        for r in off:
            lines.append(f"File {item.get('file')}: {r['name']} is {r['result']:.6g}, and {r['reference']:.6g} in your file.")
        if item.get('note'):
            lines.append(_md(item['note']))
    return lines
