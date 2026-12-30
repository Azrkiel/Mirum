import hashlib
import pytest

SESSION = 'S' * 43
OTHER = 'T' * 43
LIVE = {SESSION: ('selected', 'other'), OTHER: ('selected',)}


def chatgpt(model='selected', session=SESSION):
    from generation_provider import ChatGPTSelection
    return ChatGPTSelection(model=model, session=session)


def _connector(b, monkeypatch, live=None):
    """Offline stand-in for the connection service's /status and /models resolution."""
    live = LIVE if live is None else live
    seen = []

    def resolve(session, model):
        seen.append((session, model))
        b.session_digest(session)
        if session not in live: raise ValueError('session not signed in')
        if model not in live[session]: raise ValueError('model unavailable')
        return chatgpt(model, session)
    monkeypatch.setattr(b, 'resolve_selection', resolve)
    return seen


def test_previous_study_database_is_rejected(tmp_path, monkeypatch):
    import shutil
    from cad_evaluations import study_binding as b
    old, new = tmp_path/'old', tmp_path/'new'
    for root in (old,new):
        pin = b.freeze(root,'m','1'*40,'sha256:'+'a'*64,300)
    shutil.copyfile(old/'ledger.db',new/'ledger.db')
    monkeypatch.setenv('MIRUM_STUDY_ROOT',str(new));monkeypatch.setenv('MIRUM_STUDY_PIN',pin)
    with pytest.raises(ValueError,match='ledger identity'): b.snapshot()


def test_two_attempts_bind_to_distinct_runs_even_with_identical_files(tmp_path, monkeypatch):
    from cad_evaluations import study_binding as b
    root = tmp_path/'study'
    pin = b.freeze(root, 'selected', '1'*40, 'sha256:'+'2'*64, 300)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(root))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    _connector(b, monkeypatch)
    slots = b.snapshot()['slots']
    assert len(slots) == 6
    data = b'fixture'
    digest = hashlib.sha256(data).hexdigest()
    for n, slot in enumerate(slots[:2],1):
        run = str(n)*32
        args = b.claim(slot['id'], 'chatgpt', 'selected', SESSION)
        a = args['attempt']
        with pytest.raises(ValueError): b.claim(slot['id'], 'chatgpt', 'selected', SESSION)
        with pytest.raises(ValueError): b.dispatch(a,'gemini',args['prompt'],'plan', require_preview=False)
        b.dispatch(a,chatgpt(),args['prompt'],'plan'+str(n), require_preview=False)
        with pytest.raises(ValueError): b.dispatch(a,chatgpt(),args['prompt'],'plan'+str(n), require_preview=False)
        if n == 2:
            with pytest.raises(ValueError): b.observe(a,'1'*32,digest)
        b.observe(a,run,digest)
        with pytest.raises(ValueError): b.deliver(a,'3'*32,data,SESSION)
        with pytest.raises(ValueError): b.deliver(a,run,data+b'x',SESSION)
        b.deliver(a,run,data,SESSION)
    report = b.snapshot()
    assert [row['run_id'] for row in report['slots'][:2]] == ['1'*32,'2'*32]
    assert [row['status'] for row in report['slots'][:2]] == ['delivered']*2
    third = b.claim(slots[2]['id'],'chatgpt','selected',SESSION)['attempt']
    assert b.fail(third,'interrupted') == 'interrupted'
    assert b.snapshot()['slots'][2]['status']=='interrupted'
    # A repeated receipt for the same terminal failure is confirmed, never re-labelled.
    assert b.fail(third,'generation_failed') == 'interrupted'
    # Unknown attempts and delivered slots have no failure transition to confirm.
    for attempt in ('f'*32, a):
        with pytest.raises(ValueError, match='slot state'): b.fail(attempt,'interrupted')


def _study(tmp_path, monkeypatch):
    from cad_evaluations import study_binding as b
    root = tmp_path/'study'
    pin = b.freeze(root, 'selected', '1'*40, 'sha256:'+'2'*64, 300)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(root)); monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    _connector(b, monkeypatch)
    return b


def test_late_completion_is_durably_counted_as_budget_limit(tmp_path, monkeypatch):
    from types import SimpleNamespace
    b = _study(tmp_path, monkeypatch)
    claim = b.claim(b.snapshot()['slots'][0]['id'], 'chatgpt', 'selected', SESSION)
    attempt = claim['attempt']
    clock = iter([1000.0, 1300.01])
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: next(clock)))
    b.dispatch(attempt, chatgpt(), claim['prompt'], 'plan', require_preview=False)
    with pytest.raises(TimeoutError):
        b.observe(attempt, '1'*32, '2'*64)
    assert b.fail(attempt, 'generation_failed') == 'budget_limit'
    assert b.snapshot()['slots'][0]['status'] == 'budget_limit'


def _scored(case, digest):
    from cad_evaluations.cases import MAX_MATERIAL_ERROR, SIZE_TOLERANCE_MM
    from cad_evaluations.geometry import result_record
    target = [-case.width/2, -case.depth/2, 0, case.width/2, case.depth/2, case.thickness]
    ids = [f'bore_{i}_{k}' for i in range(1, len(case.mounts)+1) for k in ('clearance','seat')]
    ids += ['access'] * (case.access is not None)
    if case.board_insertion is not None:
        ids += ['board_insertion'] + [f'wall_{i}' for i in range(1, len(case.walls)+1)]
    checks = [dict(id='envelope', label='Outer bounds', passed=True, measured=0.0,
                   limit=SIZE_TOLERANCE_MM, unit='mm', bounds_mm=target)]
    checks += [dict(id=i, label=i, passed=True, measured=0.0, limit=MAX_MATERIAL_ERROR,
                    unit='volume fraction') for i in ids]
    return result_record(case, digest, 'scored', checks=checks, versions={'fixture': '1'})


@pytest.mark.parametrize('case_id', ['plate-01-design', 'tray-01-design', 'enclosure-01-design'])
def test_grade_probe_ids_follow_actual_case_definition(case_id):
    from cad_evaluations import study_binding as b
    from cad_evaluations.cases import case_by_id
    case = case_by_id(case_id)
    if case_id == 'tray-01-design':
        assert case.access is not None and case.board_insertion is None
    if case_id == 'enclosure-01-design':
        assert case.board_insertion is not None and len(case.walls) == 5
    b._grade(case, 'a'*64, _scored(case, 'a'*64))
    missing = _scored(case, 'a'*64); missing['checks'].pop()
    with pytest.raises(ValueError): b._grade(case, 'a'*64, missing)


def test_frozen_schedule_has_three_identical_brief_repeats_per_family(tmp_path):
    import json
    from cad_evaluations import study_binding as b
    b.freeze(tmp_path/'s', 'm', '1'*40, 'sha256:'+'2'*64, 300)
    m = json.loads((tmp_path/'s'/'manifest.json').read_bytes())
    for case in b.CASES:
        rows = [s for s in m['slots'] if s['case'] == case]
        assert [s['id'] for s in rows] == [f'{case}-r{i}' for i in (1,2,3)]
        assert len({s['prompt'] for s in rows}) == 1
    assert len({s['prompt'] for s in m['slots']}) == 2


def test_runtime_product_binding_is_checked_not_only_declared(tmp_path, monkeypatch):
    import json
    b = _study(tmp_path, monkeypatch)
    m = json.loads((tmp_path/'study'/'manifest.json').read_bytes())
    assert m['product_sha256'] == b.product_digest()
    assert 'product_revision' not in m and m['declared_revision'] == '1'*40
    b.snapshot()
    monkeypatch.setattr(b, 'product_digest', lambda: '0'*64)
    with pytest.raises(ValueError, match='product drift'): b.snapshot()


@pytest.mark.parametrize('name', ['engineering/api.py', 'cem/routes.py', 'prompts/shape.md', 'model.json'])
def test_product_pin_tracks_nested_source_and_inputs_without_restart(tmp_path, monkeypatch, name):
    from cad_evaluations import study_binding as b
    root = tmp_path / 'backend'
    monkeypatch.setattr(b, '__file__', str(root / 'cad_evaluations/study_binding.py'))
    source = root / name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b'original\r\n')
    _study(tmp_path, monkeypatch)
    source.write_bytes(b'original\n')
    b.snapshot()
    source.write_bytes(b'modified\n')
    with pytest.raises(ValueError, match='product drift'):
        b.snapshot()


@pytest.mark.parametrize('status', ['awaiting_download', 'download_failed'])
def test_bound_completion_cannot_be_withheld_to_raise_graded_rate(status):
    from cad_evaluations import study_binding as b
    rows = [dict(status='delivered', grade=dict(status='scored', passed=True)),
            dict(status=status, grade=None), dict(status='planned', grade=None)]
    counts = b._counts(rows)
    assert counts['pass_rate_graded'] == 1/2
    assert counts['pass_rate_planned'] == 1/3
    assert counts['pass_rate_scored'] == 1
    assert counts['bound_undelivered'] == 1
    assert counts['submitted'] == counts['scored'] == 1
    assert b._counts(rows[1:])['pass_rate_graded'] == 0


def test_invalid_submissions_count_as_graded_failures():
    from cad_evaluations import study_binding as b
    rows = [dict(status='delivered', grade=dict(status='scored', passed=True)),
            dict(status='delivered', grade=dict(status='invalid', passed=None)),
            dict(status='delivered', grade=dict(status='unavailable', passed=None)),
            dict(status='delivered', grade=None),
            dict(status='generation_failed', grade=None),
            dict(status='planned', grade=None)]
    c = b._counts(rows)
    assert (c['planned'], c['submitted'], c['scored'], c['invalid'], c['unavailable'], c['ungraded'], c['passed']) == (6, 4, 1, 1, 1, 1, 1)
    assert c['pass_rate_planned'] == 1/6 and c['pass_rate_scored'] == 1 and c['pass_rate_graded'] == 1/2


@pytest.mark.parametrize('strict_json', [False, True])
def test_operator_regrade_only_for_missing_or_unavailable_grade(tmp_path, monkeypatch, strict_json):
    import json
    import sqlite3

    connect = sqlite3.connect
    extracted = []

    def strict_connect(*args, **kwargs):
        db = connect(*args, **kwargs)

        def strict_extract(value, path):
            if isinstance(value, bytes):
                raise ValueError('SQLite JSON text required')
            assert path == '$.status'
            if value:
                extracted.append(json.loads(value)['status'])
            return json.loads(value)['status'] if value else None

        db.create_function('json_extract', 2, strict_extract)
        return db

    if strict_json:
        monkeypatch.setattr(sqlite3, 'connect', strict_connect)
    import asyncio
    from cad_evaluations.cases import case_by_id
    from cad_evaluations.geometry import result_record
    b = _study(tmp_path, monkeypatch)
    data = b'ISO-10303-21; fixture'; digest = hashlib.sha256(data).hexdigest()
    slot = b.snapshot()['slots'][0]['id']; case = case_by_id(slot.rsplit('-r',1)[0])
    claim = b.claim(slot, 'chatgpt', 'selected', SESSION); a = claim['attempt']
    b.dispatch(a, chatgpt(), claim['prompt'], 'plan', require_preview=False); b.observe(a, '1'*32, digest)
    assert b.deliver(a, '1'*32, data, SESSION) == case.id
    seen = []
    def scorer(status, reason):
        async def score(c, d):
            seen.append((c.id, hashlib.sha256(d).hexdigest()))
            return result_record(c, hashlib.sha256(d).hexdigest(), status, reason=reason)
        return score
    assert asyncio.run(b.regrade(a, scorer('unavailable', 'grader_timeout')))['status'] == 'unavailable'
    assert asyncio.run(b.regrade(a, scorer('invalid', 'step_header')))['status'] == 'invalid'
    if strict_json:
        assert extracted.count('unavailable') >= 2
    with pytest.raises(ValueError): asyncio.run(b.regrade(a, scorer('invalid', 'step_header')))
    assert seen == [(case.id, digest)]*2
    row = b.snapshot()['slots'][0]
    assert row['grade']['status'] == 'invalid' and row['reason'] == 'step_header'
    # A slot that is not delivered cannot be regraded.
    other = b.claim(b.snapshot()['slots'][1]['id'], 'chatgpt', 'selected', SESSION)['attempt']
    with pytest.raises(ValueError): asyncio.run(b.regrade(other, scorer('invalid', 'x')))


def test_dispatch_binds_the_claiming_session_and_the_selection_actually_used(tmp_path, monkeypatch):
    from types import SimpleNamespace
    b = _study(tmp_path, monkeypatch)
    slot = b.snapshot()['slots'][0]['id']
    for session in (None, '', 'short', 'S'*42 + '!'):
        with pytest.raises(ValueError, match='session'): b.claim(slot, 'chatgpt', 'selected', session)
    claim = b.claim(slot, 'chatgpt', 'selected', SESSION); a, prompt = claim['attempt'], claim['prompt']
    # A different signed-in session, a different model, or a look-alike object never dispatches.
    for selection in (chatgpt(session=OTHER), chatgpt(model='other'), 'gemini', None,
                      SimpleNamespace(model='selected', session=SESSION)):
        with pytest.raises(ValueError, match='dispatch mismatch'): b.dispatch(a, selection, prompt, 'plan', require_preview=False)
    assert b.snapshot()['slots'][0]['status'] == 'claimed'
    b.dispatch(a, chatgpt(), prompt, 'plan', require_preview=False)
    row = b.snapshot()['slots'][0]
    assert row['status'] == 'dispatched' and SESSION not in str(row)


def test_failure_reasons_must_match_the_slot_state(tmp_path, monkeypatch):
    """A never-dispatched slot cannot be a model failure; a dispatched one cannot be a preview failure."""
    b = _study(tmp_path, monkeypatch)
    slots = [s['id'] for s in b.snapshot()['slots']]
    claimed = b.claim(slots[0], 'chatgpt', 'selected', SESSION)
    for reason in ('generation_failed', 'budget_limit', 'download_failed'):
        with pytest.raises(ValueError, match='slot state'): b.fail(claimed['attempt'], reason)
    assert b.fail(claimed['attempt'], 'interrupted') == 'interrupted'
    dispatched = b.claim(slots[1], 'chatgpt', 'selected', SESSION)
    b.dispatch(dispatched['attempt'], chatgpt(), dispatched['prompt'], 'plan-d', require_preview=False)
    # Once dispatched, only a model-attributable outcome describes the slot: never 'interrupted'.
    for reason in ('session_changed', 'preview_failed', 'download_failed', 'interrupted'):
        with pytest.raises(ValueError, match='slot state'): b.fail(dispatched['attempt'], reason)
    assert b.fail(dispatched['attempt'], 'generation_failed') == 'generation_failed'
    waiting = b.claim(slots[2], 'chatgpt', 'selected', SESSION)
    b.dispatch(waiting['attempt'], chatgpt(), waiting['prompt'], 'plan-w', require_preview=False)
    b.observe(waiting['attempt'], '3'*32, '4'*64)
    for reason in ('generation_failed', 'preview_failed', 'interrupted'):
        with pytest.raises(ValueError, match='slot state'): b.fail(waiting['attempt'], reason)
    assert b.fail(waiting['attempt'], 'download_failed') == 'download_failed'


def test_every_failure_reason_has_a_source_state():
    from cad_evaluations import study_binding as b
    assert set(b.FAILABLE_FROM) == b.FAILURES
    assert b.CLIENT_FAILURES < b.FAILURES
    assert not b.CLIENT_FAILURES & {'generation_failed', 'budget_limit'}


def test_claim_requires_a_live_session_and_available_model(tmp_path, monkeypatch):
    """A well-formed handle is not enough: the connection service must resolve it as signed in."""
    b = _study(tmp_path, monkeypatch)
    seen = _connector(b, monkeypatch, live={SESSION: ('selected',), OTHER: ('other',)})
    slot = b.snapshot()['slots'][0]['id']
    for session, model in (('D'*43, 'selected'), (OTHER, 'selected')):
        with pytest.raises(ValueError, match='signed in|unavailable'):
            b.claim(slot, 'chatgpt', model, session)
    # A malformed handle never reaches the connection service.
    with pytest.raises(ValueError, match='session'): b.claim(slot, 'chatgpt', 'selected', 'x')
    assert seen == [('D'*43, 'selected'), (OTHER, 'selected')]
    with pytest.raises(ValueError, match='selection'): b.claim(slot, 'gemini', 'selected', SESSION)
    # A live session for a model other than the frozen one is refused too.
    _connector(b, monkeypatch, live={SESSION: ('other',)})
    with pytest.raises(ValueError): b.claim(slot, 'chatgpt', 'other', SESSION)
    assert b.snapshot()['slots'][0]['status'] == 'planned'
    _connector(b, monkeypatch)
    assert b.claim(slot, 'chatgpt', 'selected', SESSION)['attempt']
    assert b.snapshot()['slots'][0]['status'] == 'claimed'


def test_client_receipts_are_bound_to_the_claiming_session_and_never_preempt_the_stream(tmp_path, monkeypatch):
    b = _study(tmp_path, monkeypatch)
    slots = [s['id'] for s in b.snapshot()['slots']]
    claimed = b.claim(slots[0], 'chatgpt', 'selected', SESSION)['attempt']
    for session in (None, 'x', OTHER):
        with pytest.raises(ValueError): b.client_fail(claimed, 'interrupted', session)
    for reason in ('generation_failed', 'budget_limit'):
        with pytest.raises(ValueError, match='failure reason'): b.client_fail(claimed, reason, SESSION)
    assert b.snapshot()['slots'][0]['status'] == 'claimed'
    assert b.client_fail(claimed, 'interrupted', SESSION) == 'interrupted'
    # A terminal status is confirmed only to the claiming session.
    with pytest.raises(ValueError): b.client_fail(claimed, 'interrupted', OTHER)

    d = b.claim(slots[1], 'chatgpt', 'selected', SESSION)
    b.dispatch(d['attempt'], chatgpt(), d['prompt'], 'plan-d', require_preview=False)
    for reason in ('interrupted', 'session_changed', 'preview_failed', 'download_failed'):
        with pytest.raises(ValueError, match='slot state'): b.client_fail(d['attempt'], reason, SESSION)
    assert b.snapshot()['slots'][1]['status'] == 'dispatched'
    # The stream's own receipt still lands after the refused client receipt.
    assert b.fail(d['attempt'], 'generation_failed') == 'generation_failed'

    w = b.claim(slots[2], 'chatgpt', 'selected', SESSION)
    b.dispatch(w['attempt'], chatgpt(), w['prompt'], 'plan-w', require_preview=False)
    b.observe(w['attempt'], '3'*32, '4'*64)
    with pytest.raises(ValueError, match='slot state'): b.client_fail(w['attempt'], 'interrupted', SESSION)
    with pytest.raises(ValueError): b.client_fail(w['attempt'], 'download_failed', OTHER)
    assert b.client_fail(w['attempt'], 'download_failed', SESSION) == 'download_failed'


def test_stale_dispatch_without_a_stream_receipt_expires_as_budget_limit(tmp_path, monkeypatch):
    """A dispatch whose stream never ran is resolved by the server, not relabelled by the client."""
    from types import SimpleNamespace
    b = _study(tmp_path, monkeypatch)
    slots = [s['id'] for s in b.snapshot()['slots']]
    now = [1000.0]
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: now[0]))
    stale = b.claim(slots[0], 'chatgpt', 'selected', SESSION)
    b.dispatch(stale['attempt'], chatgpt(), stale['prompt'], 'plan-s', require_preview=False)
    fresh = b.claim(slots[1], 'chatgpt', 'selected', SESSION)
    now[0] += 300 + b.SETTLE_GRACE_S - 1
    b.dispatch(fresh['attempt'], chatgpt(), fresh['prompt'], 'plan-f', require_preview=False)
    with pytest.raises(ValueError, match='slot state'): b.client_fail(stale['attempt'], 'interrupted', SESSION)
    now[0] += 2
    with pytest.raises(ValueError): b.client_fail(stale['attempt'], 'interrupted', OTHER)
    assert b.client_fail(stale['attempt'], 'interrupted', SESSION) == 'budget_limit'
    assert b.expire_stale() == []
    now[0] += 300 + b.SETTLE_GRACE_S
    assert b.expire_stale() == [slots[1]]
    assert [s['status'] for s in b.snapshot()['slots'][:2]] == ['budget_limit']*2


def test_delivery_is_bound_to_the_claiming_session(tmp_path, monkeypatch):
    b = _study(tmp_path, monkeypatch)
    data = b'ISO-10303-21; fixture'; digest = hashlib.sha256(data).hexdigest()
    claim = b.claim(b.snapshot()['slots'][0]['id'], 'chatgpt', 'selected', SESSION); a = claim['attempt']
    b.dispatch(a, chatgpt(), claim['prompt'], 'plan', require_preview=False); b.observe(a, '1'*32, digest)
    for session in (None, 'x', OTHER):
        with pytest.raises(ValueError): b.deliver(a, '1'*32, data, session)
    assert b.snapshot()['slots'][0]['status'] == 'awaiting_download'
    b.deliver(a, '1'*32, data, SESSION)
    assert b.snapshot()['slots'][0]['status'] == 'delivered'