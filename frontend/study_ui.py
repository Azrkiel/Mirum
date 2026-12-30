"""Opt-in study controls. The backend is authoritative across browser sessions."""
import re
import requests

SESSION_HEADER = 'X-Mirum-ChatGPT-Session'
TERMINAL = {'session_changed', 'preview_failed', 'generation_failed', 'download_failed', 'interrupted', 'budget_limit'}


def current(review, provider, account):
    return (provider == 'chatgpt' and account is not None and account.binding == review['binding']
            and account.model == review['model'])


def consume(state, provider, account):
    review = state.pop('study_review', None)
    if review is None: return None, 'absent'
    return review, 'ok' if current(review,provider,account) else 'session_changed'


def render(st, origin, client_factory, headers, provider, account, selection_factory, fetch_plan, review_plan, generate):
    def call(method,path,send_headers=None,**kwargs):
        with client_factory() as client:
            r=client.request(method, origin+path, headers=send_headers or headers(), allow_redirects=False, timeout=(5,60), **kwargs)
            if r.status_code != 200: raise ValueError('study request rejected')
            return r

    def bound(session):
        """Receipts and finish are authorized by the attempt token and the claiming session."""
        return {**headers(), SESSION_HEADER: session}

    def fail(a,reason,session):
        """Request a failure receipt; return the status the server actually recorded, or None."""
        try: return call('POST','/study/fail/'+a,send_headers=bound(session),json={'reason':reason}).json().get('status')
        except (ValueError,requests.RequestException,AttributeError):
            st.warning('Could not confirm the failure receipt. Inspect the ledger; do not retry.')

    def slot_status(slot):
        return next((s['status'] for s in call('GET','/study/slots').json()['slots'] if s['id']==slot), None)

    state=st.session_state
    try:
        review=state.get('study_review')
        if review and not current(review,provider,account):
            state.pop('study_review'); fail(review['attempt'],'session_changed',review.get('session')); st.warning('The frozen selection changed. This slot will not run.'); return
        if not review:
            schedule=call('GET','/study/slots').json()
            available=[s['id'] for s in schedule['slots'] if s['status']=='planned']
            if not available: st.caption('No unclaimed study slots.'); return
            slot=st.selectbox('Frozen study slot',available)
            if not st.button('Run study case',disabled=provider!='chatgpt' or account is None or account.model!=schedule['model']): return
            # The claim is bound to the signed-in session; only that session can dispatch it,
            # post its receipts or finish it. Keep the gate headers if the selection omits them.
            claim_headers={**headers(),**selection_factory(provider,account).headers()}
            session=claim_headers.get(SESSION_HEADER)
            receipt=call('POST','/study/claim',send_headers=claim_headers,
                         json={'slot':slot,'provider':provider,'model':account.model}).json()
            a=receipt['attempt']; prompt=receipt['prompt']
            try:
                # Study mode never follows a route: anything but an approvable plan fails the slot.
                plan=fetch_plan(prompt,selection_factory(provider,account),study=True,study_attempt=a)
            except BaseException:
                fail(a,'preview_failed',session); raise
            if not plan: fail(a,'preview_failed',session); return
            state['study_review']=dict(attempt=a,model=account.model,binding=account.binding,slot=slot,prompt=prompt,plan=plan,session=session)
            st.rerun()
        st.caption(f"Frozen slot: {review['slot']} · ChatGPT · {review['model']}")
        if not review_plan(review['plan'],study=True):
            if state.pop('study_cancelled',False):
                state.pop('study_review'); fail(review['attempt'],'interrupted',review.get('session')); st.rerun()
            return
        attempt,session=review['attempt'],review.get('session')
        review,reason=consume(state,provider,account)
        if reason!='ok':
            fail(attempt,'session_changed',session); st.warning('The frozen selection changed. This slot will not run.'); return
        a=review['attempt']; run=generate(review['prompt'],st.empty(),selection_factory(provider,account),review['plan']['plan_id'],study_attempt=a)
        if not run or not re.fullmatch('[0-9a-f]{32}',run):
            # Never relabel what the server decided. Only a slot that was never dispatched can be
            # reported interrupted; a bound completion that could not be read is a download failure;
            # a dispatched slot is settled by its stream (or expires server-side as budget_limit).
            status=slot_status(review['slot'])
            if status=='claimed': status=fail(a,'interrupted',session)
            elif status=='awaiting_download': status=fail(a,'download_failed',session)
            if status=='dispatched':
                st.warning('Study slot is still owned by its generation stream; the server records its outcome. No automatic retry.')
            elif status in TERMINAL:
                st.warning(f'Study slot ended: {status}. No automatic retry.')
            elif status is not None:
                st.warning(f'Study slot is {status}. Inspect the frozen ledger; no automatic retry.')
            return
        try:
            data=call('GET',f'/download/{run}/step').content
            grade=call('POST',f'/study/finish/{a}/{run}',send_headers=bound(session),data=data).json()
        except (ValueError,requests.RequestException):
            if slot_status(review['slot'])=='delivered':
                st.warning('The STEP was delivered but not graded. Run the operator regrade; do not retry.'); return
            fail(a,'download_failed',session); raise
        st.write({'slot':review['slot'],'run_id':run,'grade':grade})
    except (ValueError,requests.RequestException):
        st.warning('Study operation unavailable. No automatic retry; inspect the frozen ledger.')
