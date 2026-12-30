"""Local study entry point. The revision API owns every decision and artifact."""
import os
import streamlit as st
from program_workspace import WorkspaceClient, render_program, WorkspaceError, _show_error

st.set_page_config(page_title='Mirum | Beam study',layout='wide')
backend=os.environ['MIRUM_STUDY_API']
pid=os.environ['MIRUM_STUDY_PROGRAM']
client=WorkspaceClient(backend,dict)
st.title('Wide beam · engineering review')
st.caption('100 × 20 mm planform · 50 N tip load · 0.500 mm displacement limit · numerical study only')
try:
    history=client.request('GET',f'/programs/{pid}/history')
    head=history['head_revision_id']
    rows=sorted(history['revisions'],key=lambda r:r['created_at'],reverse=True)
    if not rows:
        st.info('No revisions staged.')
        st.stop()
    labels={'wide_beam_missing':'No STEP delivered','wide_beam_delivery_mismatch':'Wrong thickness delivered','wide_beam_deadline':'Time limit reached','wide_beam_settings_unchecked':'Incomplete evidence','wide_beam_archive_missing':'Incomplete evidence','wide_beam_invalid':'Invalid geometry · withheld','wide_beam_audit_failed':'Incomplete evidence','wide_beam_inconclusive':'Inconclusive · withheld','wide_beam_fail':'Failed displacement check','review_expired':'Expired review'}
    options={r['revision_id']:labels.get(r['reason'],r['state'].title())+' · '+r['revision_id'][:12] for r in rows}
    selected=st.selectbox('Inspect revision',list(options),format_func=options.get)
    inspected=client.request('GET',f'/revisions/{selected}/evidence')
    from beam_download import bound_origin
    from beam_preview import preview
    from beam_status import accepted_line, attempt_status, shows_verdict
    from beam_stock_draft import outcomes, related, repairable, show_draft
    origin = bound_origin(history, next(r for r in rows if r['revision_id'] == selected))
    preview_ready = False
    try:
        selection = inspected['wide_beam']['selection']
        parent = None
        parent_id = next(r['parent'] for r in rows if r['revision_id'] == selected)
        if (parent_id and selection['permitted']['kind'] == 'catalogue'
                and any(r['revision_id'] == parent_id and r['state'] == 'published' for r in rows)):
            try:
                parent = client.request('GET', f'/revisions/{parent_id}/evidence')
            except (WorkspaceError, ValueError, TypeError, OSError):
                st.caption('Parent evidence unavailable. Volume comparison omitted.')
        case = 'cf3a0dcf5f15e32f9b1e155c68ba41f8e1f76b2f8680e90582e7b1e399ea1806'
        lines = preview(history, selected, inspected, case)
        if parent is not None:
            try:
                lines = preview(history, selected, inspected, case, parent)
            except (KeyError, IndexError, ValueError, TypeError, OverflowError, AttributeError):
                st.caption('Parent evidence incomplete. Volume comparison omitted.')
    except (KeyError, IndexError, ValueError, TypeError, OverflowError, AttributeError, WorkspaceError):
        st.warning('Reviewed preview unavailable. No stock choice inferred.')
    else:
        preview_ready = True
        for line in lines:
            st.text(line)
    attempts=inspected['wide_beam']['attempts']
    left,right=st.columns(2)
    with left:
        st.subheader('Candidate')
        st.button('Refresh analysis')
        if not attempts:
            st.info('No analysis attempt recorded.')
        for a in reversed(attempts):
            if a['revision_id']!=origin:
                st.error('Revision mismatch. Evidence withheld.')
                st.stop()
            st.write(f"Selected {a['selected_mm']:g} mm · {a['state']}")
            if shows_verdict(a):
                st.metric('Mean tip displacement',f"{a['displacement_mm']:.8f} mm")
                reference = a.get('reference_displacement_mm')
                if reference is None:
                    st.caption('Reference displacement unavailable in this record.')
                else:
                    st.write(f'Reference displacement {reference:.8f} mm')
                lo,hi=a['displacement_interval_mm']
                st.write(f"{a['verdict'].upper()} · interval {lo:.8f}–{hi:.8f} mm · margin {a['signed_margin_mm']:+.8f} mm")
                st.write(f"Measured thickness {a['measured_mm']:g} mm")
            else:
                st.info(attempt_status(a))
            st.caption('Attempt '+a['attempt_id'])
    verified = None
    with right:
        st.subheader('Accepted download')
        if head is None:
            st.info('No published revision. Candidate files are private.')
        else:
            row=next(r for r in rows if r['revision_id']==head and r['is_current'])
            if row['artifacts']=='available':
                from beam_download import verified_download
                evidence = inspected if selected == head else client.request('GET', f'/revisions/{head}/evidence')
                verified = verified_download(history, evidence, pid)
                if verified is None:
                    st.error('Accepted evidence mismatch. Download withheld. Refresh to check the current revision.')
                    st.stop()
                digest, measured = verified
                data=client.artifact(head,'step',expected_sha=digest)
                st.download_button('Download verified STEP',data,file_name=f'{head}.step',mime='application/step',key='head_'+head)
                st.write(accepted_line(evidence['wide_beam']['attempts'][-1], measured))
                st.caption('Revision '+head)
                st.code(digest)
            else:
                st.warning('Accepted artifact unavailable. No candidate substituted.')
    if (verified and preview_ready and attempts and selected != head
            and selection['expected_parent'] == head == inspected['revision']['parent']
            and selection['permitted']['kind'] == 'range'
            and repairable(attempts[-1])
            and selection['fixed_requirements_sha256'] == evidence['revision']['fixed_requirements_sha256']
            and selection['case_sha256'] == evidence['wide_beam']['selection']['case_sha256']):
        try:
            known = {selected: inspected, head: evidence}
            for rid in related(history, selection):
                if rid not in known:
                    known[rid] = client.request('GET', f'/revisions/{rid}/evidence')
            tested = outcomes(history, known, selection)
        except (WorkspaceError, KeyError, IndexError, ValueError, TypeError, OSError):
            st.warning('Earlier results could not be read. No stock option is proposed.')
            source = None
        else:
            source = show_draft(st, selection, attempts[-1], evidence['wide_beam']['selection']['selected_mm'], head,
                                tested)
        if source:
            from hashlib import sha256
            from stock_stage import stage_only
            fixed = selection['fixed_requirements_sha256']
            token = (pid, head, selected, fixed, sha256(source).hexdigest())
            staged = st.session_state.setdefault('beam_stage_results', {})
            st.caption('Staging saves a new revision only. It does not record a review, run the solver or replace the accepted STEP.')
            slot = st.empty()
            if slot.button('Stage draft for review', key='stage_' + '_'.join(token), disabled=token in staged):
                outcome = {'id': None, 'verified': False, 'reason': 'Interrupted'}
                staged[token] = outcome
                try:
                    stage_only(client, pid, head, fixed, source, on_created=lambda rid: outcome.update(id=rid))
                except (WorkspaceError, KeyError, ValueError, OSError) as exc:
                    outcome['reason'] = type(exc).__name__
                else:
                    outcome['verified'] = True
                slot.button('Stage draft for review', key='recorded_' + '_'.join(token), disabled=True)
            if token in staged:
                outcome = staged[token]
                if not outcome['verified']:
                    hint = ' Reported revision: ' + outcome['id'] + '.' if outcome['id'] else ''
                    st.warning('Staging not verified (' + outcome['reason'] + ').' + hint
                               + ' Check revision history before another attempt.')
                else:
                    st.info('Staged for review: ' + outcome['id'] + '. Refresh and inspect that revision before review.')
    with st.expander('Evidence and journal'):
        st.json(inspected,expanded=False)
    if st.toggle('Edit and review in Mirum'):
        st.session_state.setdefault('mel_program_id',pid)
        st.session_state.setdefault('mel_selected_revision',selected)
        st.session_state.setdefault('mel_base_parent',head)
        if 'mel_source' not in st.session_state:
            st.session_state['mel_source']=client.artifact(selected,'program-source').decode()
        render_program(backend,dict,None)
except WorkspaceError as error:
    _show_error(error)
