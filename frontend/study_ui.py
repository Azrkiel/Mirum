"""Opt-in study controls. The backend is authoritative across browser sessions."""
import re
import requests


def current(review, provider, account):
    return (provider == 'chatgpt' and account is not None and account.binding == review['binding']
            and account.model == review['model'])


def consume(state, provider, account):
    review = state.pop('study_review', None)
    if review is None: return None, 'absent'
    return review, 'ok' if current(review,provider,account) else 'session_changed'


def render(st, origin, client_factory, headers, provider, account, selection_factory, fetch_plan, review_plan, generate):
    def call(method,path,**kwargs):
        with client_factory() as client:
            r=client.request(method, origin+path, headers=headers(), allow_redirects=False, timeout=(5,60), **kwargs)
            if r.status_code != 200: raise ValueError('study request rejected')
            return r

    def fail(a,reason):
        try: call('POST','/study/fail/'+a,json={'reason':reason})
        except (ValueError,requests.RequestException): st.warning('Could not confirm the failure receipt. Inspect the ledger; do not retry.')

    state=st.session_state
    try:
        review=state.get('study_review')
        if review and not current(review,provider,account):
            state.pop('study_review'); fail(review['attempt'],'session_changed'); st.warning('The frozen selection changed. This slot will not run.'); return
        if not review:
            schedule=call('GET','/study/slots').json()
            available=[s['id'] for s in schedule['slots'] if s['status']=='planned']
            if not available: st.caption('No unclaimed study slots.'); return
            slot=st.selectbox('Frozen study slot',available)
            if not st.button('Run study case',disabled=provider!='chatgpt' or account is None or account.model!=schedule['model']): return
            receipt=call('POST','/study/claim',json={'slot':slot,'provider':provider,'model':account.model}).json()
            a=receipt['attempt']; prompt=receipt['prompt']; selection=selection_factory(provider,account)
            plan=fetch_plan(prompt,selection)
            if not plan: fail(a,'preview_failed'); return
            state['study_review']=dict(attempt=a,model=account.model,binding=account.binding,slot=slot,prompt=prompt,plan=plan)
            st.rerun()
        st.caption(f"Frozen slot: {review['slot']} · ChatGPT · {review['model']}")
        if not review_plan(review['plan'],study=True):
            if state.pop('study_cancelled',False):
                state.pop('study_review'); fail(review['attempt'],'interrupted'); st.rerun()
            return
        review,reason=consume(state,provider,account)
        if reason!='ok': return
        a=review['attempt']; run=generate(review['prompt'],st.empty(),selection_factory(provider,account),review['plan']['plan_id'],study_attempt=a)
        if not run or not re.fullmatch('[0-9a-f]{32}',run): fail(a,'generation_failed'); return
        try:
            data=call('GET',f'/download/{run}/step').content
            grade=call('POST',f'/study/finish/{a}/{run}',data=data).json()
        except (ValueError,requests.RequestException): fail(a,'download_failed'); raise
        st.write({'slot':review['slot'],'run_id':run,'grade':grade})
    except (ValueError,requests.RequestException):
        st.warning('Study operation unavailable. No automatic retry; inspect the frozen ledger.')
