"""Review and run the dragster, regen and glider generators through /engineering/v1.

Form and rules drafts; an AI draft is requested only when the server reports ai_enabled and the
user picks the AI entry method. AI values are unverified until the reviewer acknowledges them. Every server
string is rendered through ``engineering_ui._plain`` or as JSON/plain text.
"""
from datetime import datetime, timezone

import json

import streamlit as st

from engineering_state import CheckedState
from engineering_ui import APIError, _plain, _refs
from engineering_v1 import (PLATE_ID, PLATE_EDGES, PLATE_LABELS, PLATE_MODES, PLATE_NUMBERS, PLATE_SOURCES, initial_draft_body,
                            plate_brief, plate_form_values, plate_result_view, attempt_outcome, ai_enabled, ai_available, ai_origins, field_label, is_ai_draft, propose_ai_draft,
                            review_ack_required, unverified_fields, create_generator_draft, draft_specification, edited_specification, finalize,
                            leaf_fields, parse_specification_json, outcome_message, patch_body, result_heading, result_view, state_line, submit, text_for,
                            verified_download)


def _states():
    return st.session_state.setdefault('v1gen_states', {})


def _ref(cid, name):
    return f'gen:{cid}:{name}'


def _remember(cid, state):
    refs = _refs()
    if state.prepared: refs[_ref(cid, 'draft')] = state.prepared['draft']['draft_id']
    if state.brief: refs[_ref(cid, 'brief')] = state.brief['brief_id']
    else: refs.pop(_ref(cid, 'brief'), None)
    if state.job_id: refs[_ref(cid, 'job')] = state.job_id


def _forget_draft(cid, state):
    state.prepared = None; state.brief = None; state.stale = False
    for name in ('draft', 'brief'): _refs().pop(_ref(cid, name), None)


def adopt_routed_draft(client, entry, state, prompt):
    """One-shot: a rules draft from the routed prompt. Any refusal leaves the form empty."""
    try:
        prepared, note = create_generator_draft(client, entry, prompt=prompt)
    except APIError as error:
        st.error(str(error)); return
    state.adopt_draft(prepared); _remember(entry['id'], state)
    if note == 'rules': st.info('The routed request was drafted by the rules proposer. Review and edit every value.')
    else: st.info('No rules draft was available for that request. Enter the specification yourself.')


def _ai_entry(client, entry, state, metadata):
    """AI-assisted entry: propose a draft from a request. Returns True when the typed form should be shown."""
    cid = entry['id']
    mode = st.radio('Entry method', ['Typed form', 'AI-assisted draft'], horizontal=True, key='v1gen_entry_' + cid)
    if not ai_available(metadata): st.caption('AI is unavailable. The typed form works without provider credentials.')
    if mode != 'AI-assisted draft': return True
    text = st.text_area('Engineering request', max_chars=2000, key='v1gen_ai_prompt_' + cid)
    st.caption('AI only proposes data. It cannot finalize a brief or execute geometry.')
    if st.button('Propose draft', key='v1gen_ai_' + cid, disabled=not text.strip()):
        try:
            out = propose_ai_draft(client, entry, text)
        except (APIError, ValueError) as error:
            st.error(str(error)); return False
        if out['status'] == 'unavailable': st.error(_plain(out['message']))
        else:
            state.adopt_draft(out['prepared']); _remember(cid, state); st.rerun()
    return False


def _ai_banner(prepared):
    draft = prepared['draft']
    st.warning('AI-proposed values are unverified. Review and edit every marked field before finalizing.')
    from engineering_v1 import ai_status
    st.caption({'proposed': 'AI proposed a draft.',
                'clarification_required': 'AI needs clarification; no values were proposed. Answer in the typed fields below or start a new request.',
                'unsupported': 'This request is not supported; no values were proposed.'}[ai_status(prepared)])
    for item in draft.get('clarifications') or []: st.caption(_plain(str(item)))
    fields = unverified_fields(prepared)
    if fields:
        st.caption('Unverified AI-proposed fields:')
        for name in fields: st.text(_plain(name))


def _plate_form(client, entry, state):
    """Typed plate form. Creates the draft on first save, patches it afterwards; server refusals are shown as is."""
    prepared = state.prepared
    draft = prepared['draft'] if prepared else None
    epoch = 'new' if draft is None else f"{draft['draft_id']}_{draft['revision']}"
    spec = draft_specification(prepared) if prepared else None
    values = plate_form_values(spec)
    cid = entry['id']
    key = lambda name: 'v1plate_' + epoch + '_' + name
    with st.form('v1plate_form_' + epoch):
        st.caption('Typed plate form. Values are sent exactly as typed; the server validates them and refusals are shown below.')
        raw = {}
        for field, label in PLATE_NUMBERS[:2]:
            raw[field] = st.text_input(label, value=values[field], key=key(field))
        raw['edge_condition'] = st.selectbox('Edge condition', list(PLATE_EDGES), format_func=PLATE_EDGES.get,
                                             index=list(PLATE_EDGES).index(values['edge_condition']), key=key('edge_condition'))
        for field, label in PLATE_NUMBERS[2:]:
            raw[field] = st.text_input(label, value=values[field], key=key(field))
        raw['material_reference'] = st.text_input('Material reference', value=values['material_reference'], key=key('material_reference'))
        raw['source_kind'] = st.selectbox('Material source kind', list(PLATE_SOURCES), format_func=PLATE_SOURCES.get,
                                          index=list(PLATE_SOURCES).index(values['source_kind']), key=key('source_kind'))
        raw['mode'] = st.selectbox('Mode', list(PLATE_MODES), format_func=PLATE_MODES.get,
                                   index=list(PLATE_MODES).index(values['mode']), key=key('mode'))
        raw['candidate_thicknesses_mm'] = st.text_input('Candidate thicknesses (mm, comma separated)',
                                                        value=values['candidate_thicknesses_mm'], key=key('candidate_thicknesses_mm'))
        save = st.form_submit_button('Prepare brief' if draft is None else 'Save draft', disabled=state.stale)
    if not save: return
    try:
        brief = plate_brief(raw)
        if draft is None: new = client.request('POST', '/drafts', initial_draft_body(entry, specification=brief))
        else: new = client.request('PATCH', '/drafts/' + draft['draft_id'], patch_body(prepared, brief))
        state.adopt_draft(new); _remember(cid, state); st.rerun()
    except (APIError, ValueError) as error:
        if isinstance(error, APIError) and error.status == 409: state.stale = True; state.brief = None
        st.error(str(error))


def _plate_result(files):
    raw = files.get('generator-report')
    try: report = json.loads(raw) if raw else None
    except ValueError: report = None
    view = plate_result_view(report)
    st.subheader('Plate result')
    if view['selected_thickness_mm'] is not None: st.text(f"Selected thickness: {view['selected_thickness_mm']} mm")
    st.text('Attempts: ' + (', '.join(f"{a['thickness_mm']} mm {'passed' if a['passed'] else 'rejected'}" for a in view['attempts']) or 'none'))
    d, s = view['deflection'], view['stress']
    st.text(f"Max deflection (checked): {d['checked_mm']} mm (limit {d['limit_mm']} mm); Kirchhoff plate deflection w_K: {d['kirchhoff_mm']} mm")
    st.text(f"Max surface von Mises stress: {s['von_mises_mpa']} MPa (allowable {s['allowable_mpa']} MPa); location: {json.dumps(s['location'])}")
    if view['mesh_history']:
        st.caption('Mesh history'); st.dataframe(view['mesh_history'], hide_index=True, use_container_width=True)
    if view['references']:
        st.text(f"Reference method: {view['references'].get('method')}; w_max {view['references'].get('w_max')} mm; von Mises {view['references'].get('vm_max')} MPa")
    if view['guards']:
        st.caption('Guards')
        # Text cells: a two-sided guard's limit is a [min, max] pair, which Arrow cannot mix with scalars.
        st.dataframe([dict(guard=g, state=_plain(str(v.get('state'))), value=json.dumps(v.get('quantity')), limit=json.dumps(v.get('limit')))
                      for g, v in view['guards'].items() if isinstance(v, dict)], hide_index=True, use_container_width=True)
    if view['corner_forces']:
        st.text('Corner hold-down forces (N): ' + json.dumps(view['corner_forces']))
    for note in view['notes']: st.caption(note)
    for line in view['lines']: st.caption(line)


def _assurance_block(job):
    """J0: the server's assurance level for this job and the checks behind it."""
    from route_labels import blocked_text, level_label, level_rows
    block = job.get('assurance') if isinstance(job, dict) else None
    if not isinstance(block, dict): return
    label = level_label(block.get('level'))
    if not label: return
    st.markdown('**' + _plain(label) + '**')
    blocked = blocked_text(block.get('detail'))
    if blocked: st.caption(_plain(blocked))
    rows = level_rows(block.get('detail'))
    if rows:
        with st.expander('Assurance checks'): st.dataframe(rows, hide_index=True, use_container_width=True)


def _result(client, state, entry):
    cid = entry['id']
    try: job = client.request('GET', '/jobs/' + state.job_id)
    except APIError as error:
        st.error(str(error)); return
    st.subheader(result_heading(entry, job))
    st.caption(_plain('Job ' + str(job.get('job_id')) + ' | brief SHA-256 ' + str(job.get('brief_sha256'))))
    if job.get('expired') or job.get('delivery') == 'expired':
        st.warning('Expired. The download window ended. Review a new request to generate again.'); return
    view = result_view(job, entry)
    active = job.get('lifecycle') not in ('completed', 'unavailable', 'cancelled')
    if view['label']: st.markdown('**' + view['label'] + '**')
    st.text(state_line(entry, job))
    if active:
        st.info('Native checks are running for this immutable reviewed brief.')
        if st.button('Cancel current job', key='v1gen_cancel_' + cid):
            try: client.request('POST', '/jobs/' + state.job_id + '/cancel'); st.rerun()
            except APIError as error: st.error(str(error))
        return
    kind, text = outcome_message(entry, job)
    getattr(st, kind)(text)
    _assurance_block(job)
    for reason in job.get('failures', []) or []: st.text(str(reason))
    attempts = job.get('attempts') or []
    if attempts:
        st.dataframe([dict(outcome=attempt_outcome(entry, job, a), reasons='; '.join(map(str, a.get('failures') or [])) or 'All mandatory digital checks passed')
                      for a in attempts], hide_index=True, use_container_width=True)
    if job.get('delivery') != 'available':
        if job.get('outcome') == 'accepted': st.error('Required package integrity or storage is unavailable. Downloads are withheld.')
        return
    cache = st.session_state.setdefault('checked_files', {})
    seal = (job.get('bundle') or {}).get('manifest_sha256', 'diagnostic')
    files = {}
    try:
        for item in view['downloads']:
            key = (state.job_id, seal, item['format'])
            if key not in cache:
                value = client.request('GET', f"/jobs/{state.job_id}/artifacts/{item['format']}", binary=True)
                if job.get('outcome') == 'accepted': verified_download(job, item['format'], value)
                cache[key] = value
            files[item['format']] = cache[key]
    except (APIError, ValueError) as error:
        for key in [k for k in cache if k[0] == state.job_id]: del cache[key]
        st.error(str(error)); return
    if job.get('artifact_expires_at'):
        st.caption('Available until ' + datetime.fromtimestamp(job['artifact_expires_at'], timezone.utc).isoformat() + ' (UTC).')
    if cid == PLATE_ID: _plate_result(files)
    if 'markdown' in files:
        with st.expander('Read report', expanded=False): st.text(files['markdown'].decode('utf-8', 'replace'))
    st.subheader('Revision-bound downloads')
    columns = st.columns(3)
    for n, item in enumerate(view['downloads']):
        columns[n % 3].download_button('Download ' + item['name'], files[item['format']], file_name=item['name'],
                                       mime=item['mime'], key=f"v1gen_dl_{state.job_id}_{item['format']}")


def render_generator(client, entry, metadata):
    cid = entry['id']
    state = _states().setdefault(cid, CheckedState())
    st.caption(_plain(entry.get('label', cid)) + ' | ' + _plain(entry.get('selection_rule', '')))
    st.info('Digital model only. No physical testing, manufacturing release or standards certification.')
    for text in entry.get('limitations', []) or []: st.caption(_plain(text))
    if not entry.get('available'):
        st.warning('This capability is not installed on the server. Typed preparation stays available but a run cannot start.')
    refs = _refs()
    try:
        if state.prepared is None and refs.get(_ref(cid, 'draft')):
            state.adopt_draft(client.request('GET', '/drafts/' + refs[_ref(cid, 'draft')]))
        if state.prepared: state.observe(client.request('GET', '/drafts/' + state.prepared['draft']['draft_id']))
        if state.brief is None and not state.stale and refs.get(_ref(cid, 'brief')):
            try: state.reviewed(client.request('GET', '/briefs/' + refs[_ref(cid, 'brief')]))
            except ValueError: refs.pop(_ref(cid, 'brief'), None)
        if state.job_id is None: state.job_id = refs.get(_ref(cid, 'job'))
    except APIError as error:
        st.error(str(error))
        if error.status == 410: _forget_draft(cid, state)
        else: return
    if state.stale:
        st.warning('This draft changed in another tab. Load the latest revision before editing, confirming or running it.')
        if st.button('Load latest revision', key='v1gen_reload_' + cid):
            state.adopt_draft(client.request('GET', '/drafts/' + state.prepared['draft']['draft_id'])); _remember(cid, state); st.rerun()
    prepared = state.prepared
    st.subheader('1. Prepare the specification')
    typed = cid != PLATE_ID and prepared is None and (_ai_entry(client, entry, state, metadata) if ai_enabled(metadata) else True)
    if typed:
        prompt = st.text_input('Describe the request (rules proposer, no AI)', max_chars=2000, key='gen_prompt_' + cid)
        left, right = st.columns(2)
        if left.button('Draft from description', key='v1gen_rules_' + cid, disabled=not prompt.strip()):
            adopt_routed_draft(client, entry, state, prompt); st.rerun()
        if right.button('Start an empty draft', key='v1gen_empty_' + cid):
            try:
                prepared, _ = create_generator_draft(client, entry)
                state.adopt_draft(prepared); _remember(cid, state); st.rerun()
            except APIError as error: st.error(str(error))
    elif prepared is not None:
        if st.button('Start a new request', key='v1gen_new_' + cid,
                     help='Creates a separate draft. The earlier draft stays in its own revision.'):
            _forget_draft(cid, state); st.rerun()
    if cid == PLATE_ID and state.prepared is None: _plate_form(client, entry, state)
    prepared = state.prepared
    if prepared is None: return
    ai_draft = is_ai_draft(prepared)
    if ai_draft: _ai_banner(prepared)
    origins = ai_origins(prepared) if ai_draft else {}
    issues = prepared.get('issues', [])
    for issue in issues:
        (st.error if issue['state'] == 'unsupported' else st.warning)(_plain(str(issue['field']) + ': ' + str(issue['reason'])))
    draft = prepared['draft']
    epoch = f"{cid}_{draft['draft_id']}_{draft['revision']}"
    specification = draft_specification(prepared)
    if cid == PLATE_ID: _plate_form(client, entry, state)
    elif specification:
        with st.form('v1gen_form_' + epoch):
            st.caption('Every field below is a review field. Edit values, then save a new revision.')
            raw = {}
            for field in leaf_fields(specification):
                key, label = 'v1gen_' + epoch + '_' + field['path'], _plain(field_label(field['path'], origins))
                if field['kind'] == 'bool': raw[field['path']] = st.checkbox(label, value=field['value'], key=key)
                else: raw[field['path']] = st.text_input(label, value=text_for(field), key=key)
            save = st.form_submit_button('Save draft', disabled=state.stale)
        if save:
            try:
                new = edited_specification(specification, raw)
                state.adopt_draft(client.request('PATCH', '/drafts/' + draft['draft_id'], patch_body(prepared, new)))
                _remember(cid, state); st.rerun()
            except (APIError, ValueError) as error:
                if isinstance(error, APIError) and error.status == 409: state.stale = True; state.brief = None
                st.error(str(error))
    if cid != PLATE_ID:
        with st.expander('Replace the whole specification (JSON object)', expanded=not specification):
            text = st.text_area('Specification JSON', max_chars=16384, key='gen_json_' + epoch)
            if st.button('Save specification', key='v1gen_json_save_' + epoch, disabled=state.stale or not text.strip()):
                try:
                    state.adopt_draft(client.request('PATCH', '/drafts/' + draft['draft_id'],
                                                     patch_body(prepared, parse_specification_json(text))))
                    _remember(cid, state); st.rerun()
                except (APIError, ValueError) as error:
                    if isinstance(error, APIError) and error.status == 409: state.stale = True; state.brief = None
                    st.error(str(error))
    prepared = state.prepared
    draft = prepared['draft']
    st.subheader('2. Review the exact draft')
    st.caption(_plain(f"Draft {draft['draft_id']} | revision {draft['revision']} | brief SHA-256 {prepared.get('brief_sha256')}"))
    if draft.get('content'):
        with st.expander('Complete normalized specification and required checks'): st.json(draft['content'])
    with st.expander('Input provenance and unresolved requirements'):
        st.json(dict(provenance=draft['provenance'], issues=prepared['issues']))
    complete = bool(draft.get('content') and not prepared['issues'] and not state.stale)
    ack = st.checkbox('I reviewed every value of the normalized specification and the required checks.',
                      key='gen_ack_' + epoch, disabled=not complete)
    ai_ack = True
    if review_ack_required(prepared):
        ai_ack = st.checkbox('I reviewed every AI-proposed (unverified) field listed above.',
                             key='gen_aiack_' + epoch, disabled=not complete)
    if st.button('Finalize reviewed brief', key='v1gen_final_' + cid,
                 disabled=not complete or not ack or not ai_ack or state.can_start):
        try:
            brief = finalize(client, prepared, reviewed_at=datetime.now(timezone.utc).isoformat())
            state.reviewed(brief); _remember(cid, state); st.rerun()
        except (APIError, ValueError) as error: st.error(str(error))
    st.subheader('3. Run the reviewed design')
    if state.brief: st.caption(_plain('Finalized brief ' + state.brief['brief_id'] + ' | ' + state.brief['brief_sha256']))
    if st.button('Run reviewed checks', key='v1gen_run_' + cid, disabled=not state.can_start or not entry.get('available')):
        try:
            job = submit(client, state.brief)
            state.job_id = job['job_id']; _remember(cid, state); st.rerun()
        except APIError as error: st.error(str(error))
    if state.job_id:
        @st.fragment(run_every='1s')
        def result_fragment(): _result(client, state, entry)
        result_fragment()
