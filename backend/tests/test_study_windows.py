"""Offline study lease controls; no provider or human acceptance."""
import hashlib
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from cad_evaluations import study_binding as b
from generation_provider import ChatGPTSelection


def test_cli_freezes_explicit_windows_without_mutating_previous_study(tmp_path):
    root = tmp_path / 'cli'
    args = [sys.executable, '-B', '-m', 'cad_evaluations.study_binding', 'freeze',
            str(root), 'offline', '1'*40, 'sha256:'+'2'*64, '120',
            '--claim-window-s', '600', '--delivery-window-s', '90']
    half = subprocess.run(args[:-2], cwd=b.Path(b.__file__).resolve().parents[1], capture_output=True, timeout=60)
    assert half.returncode != 0 and b'both study windows' in half.stderr and not root.exists()
    result = subprocess.run(args, cwd=b.Path(b.__file__).resolve().parents[1], capture_output=True, timeout=60)
    assert result.returncode == 0, result.stderr
    raw = (root/'manifest.json').read_bytes()
    m = json.loads(raw)
    assert result.stdout.decode().strip() == hashlib.sha256(raw).hexdigest()
    assert (m['schema'], m['claim_window_s'], m['delivery_window_s']) == ('signed-ui/3', 600, 90)
    assert subprocess.run(args, cwd=b.Path(b.__file__).resolve().parents[1], capture_output=True, timeout=60).returncode != 0
    assert (root/'manifest.json').read_bytes() == raw


def test_claim_lease_expires_once_without_redispatch(tmp_path, monkeypatch):
    root = tmp_path / 'trial'
    now = [1000.0]
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: now[0]))
    session = 'S' * 43
    selection = ChatGPTSelection(model='offline', session=session)
    monkeypatch.setattr(b, 'resolve_selection', lambda *_: selection)
    pin = b.freeze(root, 'offline', '1'*40, 'sha256:'+'2'*64, 120, claim_window_s=600, delivery_window_s=90)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(root))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    slots = b.snapshot()['slots']
    def claim(i):
        return b.claim(slots[i]['id'], 'chatgpt', 'offline', session)
    first, second, third = map(claim, range(3))
    def run(c, plan):
        return b.dispatch(c['attempt'], selection, c['prompt'], plan, require_preview=False)
    now[0] += 600
    assert b.expire_stale() == []
    assert run(first, 'plan') == 120
    now[0] += .01
    other = ChatGPTSelection(model='offline', session='T'*43)
    with pytest.raises(ValueError, match='dispatch mismatch'):
        b.dispatch(second['attempt'], other, second['prompt'], 'wrong', require_preview=False)
    assert b.snapshot()['slots'][1]['status'] == 'claimed'
    with pytest.raises(ValueError, match='claim expired'):
        run(second, 'other')
    assert b.snapshot()['slots'][1]['status'] == 'interrupted'
    assert b.expire_stale() == [slots[2]['id']]
    assert b.expire_stale() == []
    with pytest.raises(ValueError, match='slot state mismatch'):
        claim(2)
    assert b.snapshot()['slots'][0]['status'] == 'dispatched'
    assert [r['timeline']['closed'] for r in b.snapshot()['slots'][:3]] == [None, now[0], now[0]]


def test_delivery_expiry_begins_at_completion_and_retains_attribution(tmp_path, monkeypatch):
    root = tmp_path / 'trial'
    now = [1000.0]
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: now[0]))
    session = 'S' * 43
    selection = ChatGPTSelection(model='offline', session=session)
    monkeypatch.setattr(b, 'resolve_selection', lambda *_: selection)
    pin = b.freeze(root, 'offline', '1'*40, 'sha256:'+'2'*64, 120, claim_window_s=600, delivery_window_s=90)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(root))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    slots = b.snapshot()['slots']
    attempts = []
    data = b'transport only'
    digest = hashlib.sha256(data).hexdigest()
    for i in range(3):
        claim = b.claim(slots[i]['id'], 'chatgpt', 'offline', session)
        a = claim['attempt']
        attempts.append(a)
        b.dispatch(a, selection, claim['prompt'], f'plan{i}', require_preview=False)
    now[0] += 100
    for i, a in enumerate(attempts):
        b.observe(a, str(i)*32, digest)
    now[0] += 90
    assert b.expire_stale() == []
    b.deliver(attempts[0], '0'*32, data, session)
    with pytest.raises(ValueError, match='slot state mismatch'):
        b.deliver(attempts[0], '0'*32, data, session)
    with b.transaction() as (db, _):
        assert db.execute('select data from slots where attempt=?', (attempts[0],)).fetchone()[0] == data
    now[0] += .01
    with pytest.raises(ValueError, match='slot state mismatch'):
        b.deliver(attempts[1], '1'*32, data, 'T'*43)
    assert b.snapshot()['slots'][1]['status'] == 'awaiting_download'
    with pytest.raises(ValueError, match='delivery expired'):
        b.deliver(attempts[1], '1'*32, data, session)
    assert b.expire_stale() == [slots[2]['id']]
    assert b.expire_stale() == []
    report = b.snapshot()
    assert report['bound_undelivered'] == 2 and report['submitted'] == 1
    for i in (1, 2):
        row = report['slots'][i]
        assert row['timeline']['closed'] == now[0]
        assert (row['status'], row['run_id'], row['step_sha256']) == ('download_failed', str(i)*32, digest)

@pytest.mark.parametrize('invalid', [0, 86401, True, '600', 1.5, None])
@pytest.mark.parametrize('key', ['claim_window_s', 'delivery_window_s'])
def test_incomplete_or_invalid_policy(tmp_path, invalid, key):
    policy = dict(claim_window_s=600, delivery_window_s=90)
    policy[key] = invalid
    with pytest.raises(ValueError, match='window'):
        b.freeze(tmp_path/'study', 'offline', '1'*40, 'sha256:'+'2'*64, 120, **policy)
    assert not (tmp_path/'study').exists()


@pytest.mark.parametrize('bounded', [True, False])
def test_study_timeline(tmp_path, monkeypatch, bounded):
    now = [1000.0]
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: now[0]))
    session = 'S'*43
    selection = ChatGPTSelection(model='offline', session=session)
    monkeypatch.setattr(b, 'resolve_selection', lambda *_: selection)
    root = tmp_path/'study'
    policy = dict(claim_window_s=600, delivery_window_s=90) if bounded else {}
    pin = b.freeze(root, 'offline', '1'*40, 'sha256:'+'2'*64, 120, **policy)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(root))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    slots = b.snapshot()['slots']
    c, unused = [b.claim(s['id'], 'chatgpt', 'offline', session) for s in slots[:2]]
    now[0] = 1050
    b.dispatch(c['attempt'], selection, c['prompt'], 'plan', require_preview=False)
    now[0] = 1100
    data = b'fixture'
    b.observe(c['attempt'], '1'*32, hashlib.sha256(data).hexdigest())
    if not bounded:
        now[0] = 100000
        assert b.expire_stale() == []
        assert [r['status'] for r in b.snapshot()['slots'][:2]] == ['awaiting_download', 'claimed']
        return
    now[0] = 1150
    assert b.expire_stale() == []
    now[0] = 1149
    with pytest.raises(ValueError, match='clock regression'):
        b.deliver(c['attempt'], '1'*32, data, session)
    now[0] = 1151
    b.deliver(c['attempt'], '1'*32, data, session)
    assert b.snapshot()['slots'][0]['timeline'] == dict(claimed=1000, started=1050, observed=1100, delivered=1151, closed=None)

def test_all_deadline_clocks_and_terminal_instants(tmp_path, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: now[0]))
    session = 'S'*43
    selection = ChatGPTSelection(model='offline', session=session)
    monkeypatch.setattr(b, 'resolve_selection', lambda *_: selection)
    root = tmp_path/'study'
    pin = b.freeze(root, 'offline', '1'*40, 'sha256:'+'2'*64, 120,
                   claim_window_s=600, delivery_window_s=90)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(root))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    slots = b.snapshot()['slots']
    def claim(i):
        return b.claim(slots[i]['id'], 'chatgpt', 'offline', session)
    def check_clock(fn):
        before = b.snapshot()
        def last_event():
            with b.transaction() as (db, _):
                return db.execute('select last_seen from study_clock where id=1').fetchone()[0]
        marker = last_event()
        for bad in (999, float('nan')):
            now[0] = bad
            with pytest.raises(ValueError, match='clock regression'):
                fn()
            assert last_event() == marker and b.snapshot() == before
        now[0] = 1000
        assert b.snapshot() == before
    check_clock(lambda: claim(0))
    claims = [claim(i) for i in range(5)]
    def dispatch(i):
        c = claims[i]
        return b.dispatch(c['attempt'], selection, c['prompt'], 'plan'+str(i), require_preview=False)
    check_clock(lambda: b.reserve_preview(claims[0]['attempt'], selection, claims[0]['prompt']))
    check_clock(lambda: dispatch(0))
    for i in range(4):
        dispatch(i)
    def observe(i):
        b.observe(claims[i]['attempt'], str(i)*32, hashlib.sha256(b'fixture').hexdigest())
    check_clock(lambda: observe(0))
    observe(0)
    check_clock(lambda: b.deliver(claims[0]['attempt'], '0'*32, b'fixture', session))
    check_clock(b.expire_stale)
    def stale():
        return b.client_fail(claims[1]['attempt'], 'interrupted', session)
    check_clock(stale)
    check_clock(lambda: b.fail(claims[3]['attempt'], 'generation_failed'))
    check_clock(lambda: b.client_fail(claims[4]['attempt'], 'preview_failed', session))
    now[0] = 1121
    with pytest.raises(TimeoutError, match='budget exceeded'):
        observe(2)
    now[0] = 1181
    assert stale() == 'budget_limit'
    now[0] = 1182
    assert b.expire_stale() == [slots[0]['id'], slots[3]['id']]
    now[0] = 1700
    assert b.client_fail(claims[4]['attempt'], 'preview_failed', session) == 'preview_failed'
    rows = b.snapshot()['slots']
    assert [r['timeline']['closed'] for r in rows] == [1182, 1181, 1121, 1182, 1700, None]
    assert b.client_fail(claims[4]['attempt'], 'interrupted', session) == 'preview_failed'
    assert b.snapshot()['slots'] == rows

@pytest.mark.parametrize('change', ['missing', 'old', 'unknown', 'bool'])
def test_resealed_inconsistent_window_policy(tmp_path, monkeypatch, change):
    root = tmp_path/'bad'
    b.freeze(root, 'offline', '1'*40, 'sha256:'+'2'*64, 120,
             claim_window_s=600, delivery_window_s=90)
    path = root/'manifest.json'
    manifest = json.loads(path.read_bytes())
    if change == 'missing':
        del manifest['delivery_window_s']
    elif change == 'bool':
        manifest['claim_window_s'] = True
    else:
        manifest['schema'] = 'signed-ui/2' if change == 'old' else 'other'
    path.write_bytes(b.encoded(manifest))
    pin = hashlib.sha256(path.read_bytes()).hexdigest()
    with b.sqlite3.connect(root/'ledger.db') as db:
        db.execute('update identity set pin=?', (pin,))
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(root))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    with pytest.raises(ValueError, match='window policy'):
        b.snapshot()

def test_server_failure_replay_keeps_original_instant(tmp_path, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: now[0]))
    session = 'S'*43
    selection = ChatGPTSelection(model='offline', session=session)
    monkeypatch.setattr(b, 'resolve_selection', lambda *_: selection)
    root = tmp_path/'study'
    pin = b.freeze(root, 'offline', '1'*40, 'sha256:'+'2'*64, 120,
                   claim_window_s=600, delivery_window_s=90)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(root))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    c = b.claim('plate-01-design-r1', 'chatgpt', 'offline', session)
    b.dispatch(c['attempt'], selection, c['prompt'], 'p', require_preview=False)
    now[0] = 1001
    assert b.fail(c['attempt'], 'generation_failed') == 'generation_failed'
    now[0] = 1002
    assert b.fail(c['attempt'], 'budget_limit') == 'generation_failed'
    report = b.snapshot()
    assert report['slots'][0]['timeline']['closed'] == 1001
    assert report['planned'] == 6 and report['pass_rate_planned'] == 0
    assert report['graded_denominator'] == 0 and report['pass_rate_graded'] is None

def test_single_preview_reservation_survives_reopen(tmp_path, monkeypatch):
    import concurrent.futures
    import threading
    root = tmp_path/'study'
    now = [1000.0]
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: now[0]))
    session = 'S'*43
    selection = ChatGPTSelection(model='offline', session=session)
    monkeypatch.setattr(b, 'resolve_selection', lambda *_: selection)
    pin = b.freeze(root, 'offline', '1'*40, 'sha256:'+'2'*64, 120,
                   claim_window_s=600, delivery_window_s=90)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(root))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    c = b.claim('plate-01-design-r1', 'chatgpt', 'offline', session)
    a = c['attempt']
    for who, prompt in [(ChatGPTSelection(model='offline', session='T'*43), c['prompt']),
                        (selection, 'other')]:
        with pytest.raises(ValueError, match='preview mismatch'):
            b.reserve_preview(a, who, prompt)
    barrier = threading.Barrier(3)
    def start(_):
        barrier.wait(timeout=10)
        try:
            b.reserve_preview(a, selection, c['prompt'])
        except ValueError as exc:
            assert str(exc) == 'preview mismatch'
            return False
        return True
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        assert sum(pool.map(start, range(3))) == 1
    with pytest.raises(ValueError, match='preview mismatch'):
        b.reserve_preview(a, selection, c['prompt'])
    assert b.snapshot()['slots'][0]['status'] == 'claimed'
    b.bind_preview(a, selection, 'preview-plan')
    assert b.dispatch(a, selection, c['prompt'], 'preview-plan') == 120
    late = b.claim('plate-01-design-r2', 'chatgpt', 'offline', session)
    now[0] = 1601
    with pytest.raises(ValueError, match='claim expired'):
        b.reserve_preview(late['attempt'], selection, late['prompt'])
    assert b.snapshot()['slots'][1]['status'] == 'interrupted'

def test_claim_never_promises_more_than_preview_ttl(tmp_path):
    with pytest.raises(ValueError, match='claim window'):
        b.freeze(tmp_path/'invalid', 'offline', '1'*40, 'sha256:'+'2'*64, 120,
                 claim_window_s=601, delivery_window_s=86400)
    assert not (tmp_path/'invalid').exists()


def test_preview_equality_late_and_closure(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: clock[0]))
    selection = ChatGPTSelection(model='offline', session='S'*43)
    monkeypatch.setattr(b, 'resolve_selection', lambda *_: selection)
    trial = tmp_path/'boundary'
    pin = b.freeze(trial, 'offline', '1'*40, 'sha256:'+'2'*64, 120,
                   claim_window_s=600, delivery_window_s=90)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(trial))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    claims = [b.claim(s['id'], 'chatgpt', 'offline', selection.session) for s in b.snapshot()['slots'][:3]]
    clock[0] = 1600.0
    b.reserve_preview(claims[0]['attempt'], selection, claims[0]['prompt'])
    with b.transaction() as (db, _):
        assert tuple(db.execute('select preview_reserved,closed from slots where attempt=?',
                                (claims[0]['attempt'],)).fetchone()) == (1600, None)
    for index, instant in [(2, 1600.01), (1, 1601.0)]:
        clock[0] = instant
        c = claims[index]
        with pytest.raises(ValueError, match='claim expired'):
            b.reserve_preview(c['attempt'], selection, c['prompt'])
        row = b.snapshot()['slots'][index]
        assert row['status'] == 'interrupted' and row['timeline']['closed'] == instant
        assert row['timeline']['started'] is None and row['run_id'] is None
        with pytest.raises(ValueError, match='preview mismatch'):
            b.reserve_preview(c['attempt'], selection, c['prompt'])
        assert b.snapshot()['slots'][index] == row


def test_reserved_planning_cannot_extend_claim(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: clock[0]))
    selection = ChatGPTSelection(model='offline', session='S'*43)
    monkeypatch.setattr(b, 'resolve_selection', lambda *_: selection)
    trial = tmp_path/'boundary'
    pin = b.freeze(trial, 'offline', '1'*40, 'sha256:'+'2'*64, 120,
                   claim_window_s=600, delivery_window_s=90)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(trial))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    claims = [b.claim(s['id'], 'chatgpt', 'offline', selection.session) for s in b.snapshot()['slots'][:3]]
    clock[0] = 1599.0
    for c in claims:
        b.reserve_preview(c['attempt'], selection, c['prompt'])
    def remaining(i):
        return b.preview_remaining(claims[i]['attempt'], selection)
    def dispatch(i):
        return b.dispatch(claims[i]['attempt'], selection, claims[i]['prompt'], 'offline-plan')
    assert remaining(0) == 1
    b.bind_preview(claims[0]['attempt'], selection, 'offline-plan')
    clock[0] = 1600.0
    assert remaining(0) == 0 and dispatch(0) == 120
    clock[0] = 1600.01
    with pytest.raises(ValueError, match='preview mismatch'):
        b.preview_remaining(claims[1]['attempt'], ChatGPTSelection(model='offline', session='T'*43))
    with pytest.raises(ValueError, match='claim expired'):
        remaining(1)
    with pytest.raises(ValueError, match='claim expired'):
        dispatch(2)
    for row in b.snapshot()['slots'][1:3]:
        assert row['status'] == 'interrupted' and row['timeline']['closed'] == 1600.01
        assert row['timeline']['started'] is None and row['run_id'] is None
    clock[0] += 2
    with pytest.raises(ValueError, match='dispatch mismatch'):
        dispatch(1)
    assert b.snapshot()['slots'][1]['timeline']['closed'] == 1600.01


def test_clock_incident_survives_rejected_transition(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: clock[0]))
    selection = ChatGPTSelection(model='offline', session='S'*43)
    monkeypatch.setattr(b, 'resolve_selection', lambda *_: selection)
    trial = tmp_path/'boundary'
    pin = b.freeze(trial, 'offline', '1'*40, 'sha256:'+'2'*64, 120,
                   claim_window_s=600, delivery_window_s=90)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(trial))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    claims = [b.claim(s['id'], 'chatgpt', 'offline', selection.session) for s in b.snapshot()['slots'][:3]]
    clock[0] = 999
    with pytest.raises(ValueError, match='clock regression'):
        b.reserve_preview(claims[0]['attempt'], selection, claims[0]['prompt'])
    with b.transaction() as (db, _):
        assert tuple(db.execute('select previous,observed,reason from clock_incidents').fetchone()) == (1000,999,'regression')
        assert db.execute('select count(*) from slots where preview_reserved is not null').fetchone()[0] == 0


def test_reserved_plan_identity_and_late_store(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(b, 'time', SimpleNamespace(time=lambda: clock[0]))
    selection = ChatGPTSelection(model='offline', session='S'*43)
    monkeypatch.setattr(b, 'resolve_selection', lambda *_: selection)
    trial = tmp_path/'boundary'
    pin = b.freeze(trial, 'offline', '1'*40, 'sha256:'+'2'*64, 120,
                   claim_window_s=600, delivery_window_s=90)
    monkeypatch.setenv('MIRUM_STUDY_ROOT', str(trial))
    monkeypatch.setenv('MIRUM_STUDY_PIN', pin)
    claims = [b.claim(s['id'], 'chatgpt', 'offline', selection.session) for s in b.snapshot()['slots'][:3]]
    first, second, third = claims
    with pytest.raises(ValueError, match='dispatch mismatch'):
        b.dispatch(first['attempt'], selection, first['prompt'], 'unreserved')
    assert first['prompt'] == second['prompt']
    for c in claims:
        b.reserve_preview(c['attempt'], selection, c['prompt'])
    b.bind_preview(first['attempt'], selection, 'plan-a')
    with pytest.raises(ValueError, match='dispatch mismatch'):
        b.dispatch(second['attempt'], selection, second['prompt'], 'plan-a')
    with pytest.raises(ValueError, match='dispatch mismatch'):
        b.dispatch(first['attempt'], selection, first['prompt'], 'plan-b')
    assert b.dispatch(first['attempt'], selection, first['prompt'], 'plan-a') == 120
    clock[0] = 1600.01
    with pytest.raises(ValueError, match='claim expired'):
        b.bind_preview(third['attempt'], selection, 'plan-c')
    assert b.snapshot()['slots'][2]['timeline']['closed'] == 1600.01