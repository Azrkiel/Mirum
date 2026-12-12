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
    labels={'wide_beam_inconclusive':'Inconclusive · withheld','wide_beam_fail':'Failed displacement check','review_expired':'Expired review'}
    options={r['revision_id']:labels.get(r['reason'],r['state'].title())+' · '+r['revision_id'][:12] for r in rows}
    selected=st.selectbox('Inspect revision',list(options),format_func=options.get)
    inspected=client.request('GET',f'/revisions/{selected}/evidence')
    attempts=inspected['wide_beam']['attempts']
    left,right=st.columns(2)
    with left:
        st.subheader('Candidate')
        st.button('Refresh analysis')
        if not attempts:
            st.info('No analysis attempt recorded.')
        for a in reversed(attempts):
            if a['revision_id']!=selected:
                st.error('Revision mismatch. Evidence withheld.')
                st.stop()
            st.write(f"Selected {a['selected_mm']:g} mm · {a['state']}")
            if a['audited'] and a['verdict'] in ('pass','fail','inconclusive'):
                st.metric('Mean tip displacement',f"{a['displacement_mm']:.8f} mm")
                lo,hi=a['displacement_interval_mm']
                st.write(f"{a['verdict'].upper()} · interval {lo:.8f}–{hi:.8f} mm · margin {a['signed_margin_mm']:+.8f} mm")
                st.write(f"Measured thickness {a['measured_mm']:g} mm")
            else:
                st.info(a['grade_reason'] or a['reason'] or 'No audited verdict yet.')
            st.caption('Attempt '+a['attempt_id'])
    with right:
        st.subheader('Accepted download')
        if head is None:
            st.info('No published revision. Candidate files are private.')
        else:
            row=next(r for r in rows if r['revision_id']==head and r['is_current'])
            if row['artifacts']=='available':
                digest=next(f['sha256'] for f in row['bundle']['payloads'] if f['path']=='model.step')
                data=client.artifact(head,'step',expected_sha=digest)
                st.download_button('Download verified STEP',data,file_name=f'{head}.step',mime='application/step',key='head_'+head)
                accepted=client.request('GET',f'/revisions/{head}/evidence')['wide_beam']['attempts'][-1]
                st.write(f"Current: {accepted['measured_mm']:g} mm · audited pass")
                st.caption('Revision '+head)
                st.code(digest)
            else:
                st.warning('Accepted artifact unavailable. No candidate substituted.')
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
