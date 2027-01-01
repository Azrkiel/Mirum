"""J3 live-run harness: call ledger, typed reasons, frozen slice, replay comparison and the rehearsal.

No provider is called. The rehearsal row runs the whole harness with fixture replies at the place the
live run sends from; real CAD, acceptance, OCCT reader and SSE path.
"""
import importlib.util
import itertools
import json
import os
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from tests.hypothesis_profiles import examples

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('j3_live_eval', ROOT / 'scripts' / 'j3_live_eval.py')
j3 = importlib.util.module_from_spec(spec)
sys.modules['j3_live_eval'] = j3
spec.loader.exec_module(j3)

BINDING = dict(run_id='unit-run', provider='chatgpt', model='m', slice_sha256='0' * 64, prompts=1)


# --- ledger ---------------------------------------------------------------------------------------

@settings(max_examples=examples(100), deadline=None)
@given(cap=st.integers(1, 25), sessions=st.lists(st.lists(st.sampled_from('abc'), max_size=12), max_size=5))
def test_ledger_grants_exactly_the_cap_across_resumes(tmp_path_factory, cap, sessions):
    path = tmp_path_factory.mktemp('ledger') / 'ledger.jsonl'
    granted, asked = [], 0
    for session in sessions:
        ledger = j3.CallLedger(path, cap, BINDING)
        assert ledger.spent == len(granted)
        refused = False
        for prompt_id in session:
            asked += 1
            if ledger.reserve(prompt_id):
                granted.append(prompt_id)
            else:
                refused = True
        assert ledger.capped == refused
        assert dict(ledger.by_prompt) == {k: granted.count(k) for k in set(granted)}
        ledger.close()
    assert len(granted) == min(cap, asked)
    if sessions:
        assert len(path.read_text(encoding='utf-8').splitlines()) == len(granted) + 1


def test_a_call_is_on_disk_before_reserve_returns(tmp_path):
    ledger = j3.CallLedger(tmp_path / 'ledger.jsonl', 2, BINDING)
    assert ledger.reserve('a') is True
    rows = [json.loads(x) for x in (tmp_path / 'ledger.jsonl').read_text(encoding='utf-8').splitlines()]
    assert rows[1] == dict(n=1, prompt_id='a')
    ledger.close()


@pytest.mark.parametrize('change', [dict(run_id='other'), dict(model='n'), dict(provider='gemini'),
                                    dict(slice_sha256='1' * 64), dict(prompts=2)])
def test_ledger_of_another_run_is_refused(tmp_path, change):
    j3.CallLedger(tmp_path / 'l', 5, BINDING).close()
    with pytest.raises(j3.Refused):
        j3.CallLedger(tmp_path / 'l', 5, dict(BINDING, **change))


def test_the_cap_cannot_be_raised_on_resume_and_damage_is_refused(tmp_path):
    ledger = j3.CallLedger(tmp_path / 'l', 5, BINDING)
    ledger.reserve('a'), ledger.reserve('a')
    ledger.close()
    with pytest.raises(j3.Refused):
        j3.CallLedger(tmp_path / 'l', 6, BINDING)
    lines = (tmp_path / 'l').read_text(encoding='utf-8').splitlines()
    (tmp_path / 'l').write_text('\n'.join([lines[0], lines[2]]) + '\n', encoding='utf-8')  # one call removed
    with pytest.raises(j3.Refused):
        j3.CallLedger(tmp_path / 'l', 5, BINDING)


@pytest.mark.parametrize('cap', [0, -1, True, None, 1.5])
def test_a_cap_must_be_a_positive_integer(tmp_path, cap):
    with pytest.raises(j3.Refused):
        j3.CallLedger(tmp_path / 'l', cap, BINDING)


# --- reasons --------------------------------------------------------------------------------------

def test_every_intent_outcome_has_a_reason_exactly_when_it_did_not_pass():
    """Exhaustive over reader, envelope, hole, mass, measurability and review outcomes of check_intent."""
    from verification.intent_check import check_intent
    solid = dict(ok=True, version='x', failure=None, volume_mm3=600.0, extents_mm=[10.0, 20.0, 3.0], holes=[])
    missing, broken = dict(ok=False, failure='binary_missing'), dict(ok=False, failure='open_shell')
    dimensions = [[], [dict(kind='length', value_mm=20.0)], [dict(kind='length', value_mm=99.0)]]
    holes = [[], [dict(count=2, diameter_mm=4.0)], [dict(count=2, diameter_mm=None)]]
    masses = [(None, None), (1.0, None), (1.0, 2700.0), (1e-9, 2700.0)]
    seen = set()
    for occt, freecad, dims, hole, (limit, density), odd, reviewed in itertools.product(
            (solid, broken), (solid, missing, broken), dimensions, holes, masses, (False, True), (False, True)):
        record = dict(dimensions=dims, holes=hole, mass_limit_kg=limit, density_kg_m3=density,
                      unmeasurable=[dict(item='fillet', reason='unclassified_dimension')] if odd else [],
                      reviewed=reviewed)
        intent = check_intent(record, occt, freecad)
        reasons = j3.intent_reasons(intent)
        assert (reasons == []) == (intent['state'] == 'passed'), (intent, reasons)
        if intent['failures']:
            assert reasons[0] in intent['failures']
        row = dict(level='L1' if intent['state'] == 'passed' else 'L0', delivered=True, intent=intent)
        assert (j3.blocking_reasons(row) == []) == (row['level'] == 'L1')
        seen.update(reasons)
    assert {'envelope', 'hole_count', 'hole_diameters', 'mass', 'reader_freecad', 'reader_occt_xde',
            'reader_freecad_unavailable', 'no_stated_dimensions', 'unmeasurable_item', 'unknown_material',
            'record_not_reviewed'} <= seen


@pytest.mark.parametrize('row, reason', [
    (dict(stopped='cap_reached', provider_error='x'), 'cap_reached'),
    (dict(provider_error='stream_timeout', stage='plan'), 'provider:stream_timeout'),
    (dict(routed='co2_dragster'), 'routed_family'),
    (dict(stage='plan'), 'plan_failed'),
    (dict(stage='generate', states=dict(sandbox_execution='failed')), 'script_failed'),
    (dict(stage='generate', states=dict(sandbox_execution='passed', geometry_certificate='failed')),
     'geometry_certificate'),
    (dict(stage='generate', delivered=True, intent=dict(state='not_evaluated', checks={}, failures=[],
                                                        reason='multi_part_assembly')), 'multi_part_assembly'),
])
def test_rows_below_l1_have_the_decisive_reason(row, reason):
    assert j3.blocking_reasons(dict(row, level='none'))[0] == reason


def test_pause_codes_are_real_provider_codes():
    from generation_provider import _MESSAGES
    assert j3.PAUSE_CODES <= set(_MESSAGES)
    assert not j3.PAUSE_CODES & {'stream_timeout', 'invalid_output', 'response_refused', 'stream_incomplete'}


# --- slice and compare ----------------------------------------------------------------------------

def test_frozen_slice_is_the_full_eval_set():
    rows, digest = j3.load_slice()
    assert digest == '92efcc703dbb16230cf985d156c0a1ef6beffa59316fb5addae93972c0218099'
    prompts = json.loads((ROOT / 'backend/eval_harness/prompts.json').read_text(encoding='utf-8'))
    assert [r['id'] for r in rows] == [p['id'] for p in prompts] and len(rows) == 88


def test_a_changed_prompt_hash_is_refused(tmp_path):
    frozen = json.loads(j3.SLICE.read_text(encoding='utf-8'))
    for mutate in (lambda f: f['prompts'][0].update(description_sha256='0' * 64),
                   lambda f: f.update(prompts_sha256='0' * 64), lambda f: f['prompts'].pop()):
        changed = json.loads(json.dumps(frozen))
        mutate(changed)
        (tmp_path / 's.json').write_text(json.dumps(changed), encoding='utf-8')
        with pytest.raises(j3.Refused):
            j3.load_slice(tmp_path / 's.json')


def _pair():
    intent = dict(state='passed', checks=dict(envelope=dict(state='passed')))
    evidence = dict(run_id='r', rows=[dict(id='a', level='L1', delivered=True, script_sha256='x', intent=intent),
                                      dict(id='b', level='none', delivered=False, script_sha256=None)])
    replay = dict(cases_detail=[dict(id='a', level='L1', states=dict(intent_check='passed'),
                                     intent_checks=dict(envelope='passed'))])
    return evidence, replay


def test_compare_accepts_equal_verdicts_and_lists_prompts_without_a_case():
    result = j3.compare(*_pair())
    assert result['all_same'] is True and result['without_case'] == ['b']


@pytest.mark.parametrize('mutate', [
    lambda e, r: r['cases_detail'][0].update(level='L0'),
    lambda e, r: r['cases_detail'][0]['states'].update(intent_check='failed'),
    lambda e, r: r['cases_detail'][0]['intent_checks'].update(envelope='failed'),
    lambda e, r: r['cases_detail'].clear(),
    lambda e, r: e['rows'].clear(),
])
def test_compare_reports_any_difference(mutate):
    evidence, replay = _pair()
    mutate(evidence, replay)
    assert j3.compare(evidence, replay)['all_same'] is False


# --- refusals and the rehearsal -------------------------------------------------------------------

LIVE = ['--mode', 'live', '--model', 'm', '--cap', '1', '--run-id', 'unit-run', '--authorization', 'a',
        '--source-sha', '0' * 40, '--image-id', 'i']


def test_live_refuses_outside_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(j3.sys, 'platform', 'win32')
    with pytest.raises(j3.Refused, match='Linux'):
        j3.main_cli([*LIVE, '--out', str(tmp_path)])


def test_live_refuses_a_stray_gemini_key_and_a_missing_session(tmp_path, monkeypatch):
    monkeypatch.setattr(j3.sys, 'platform', 'linux')
    for name in ('MIRUM_CHATGPT_URL', 'MIRUM_ACCESS_TOKEN', 'MIRUM_J3_CHATGPT_SESSION'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('GEMINI_API_KEY_HEAVY', 'something-real')
    with pytest.raises(j3.Refused, match='Gemini key'):
        j3.main_cli([*LIVE, '--out', str(tmp_path)])
    monkeypatch.setenv('GEMINI_API_KEY_HEAVY', j3.OFFLINE_KEY)
    with pytest.raises(j3.Refused, match='connection variables'):
        j3.main_cli([*LIVE, '--out', str(tmp_path)])
    assert not (tmp_path / 'ledger.jsonl').exists()


def test_rehearsal_full_path_cap_and_resume(tmp_path, monkeypatch):
    pytest.importorskip('cadquery')
    monkeypatch.setenv('MIRUM_ACCESS_TOKEN', 'rehearsal-gate')
    for name in j3.KEY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('GEMINI_API_KEY_HEAVY', j3.OFFLINE_KEY)
    import agents
    import generation_provider
    import main
    monkeypatch.setattr(main.limiter, 'enabled', False)
    before = (generation_provider._ChatGPTModel.generate_content_async, agents.genai.GenerativeModel)
    code, evidence = j3.rehearse(tmp_path, require_freecad=False)
    assert code == 0 and evidence['verdict'] == 'passed', json.dumps(evidence, indent=1)
    assert before == (generation_provider._ChatGPTModel.generate_content_async, agents.genai.GenerativeModel)
    # Safe JSON: no script, reply or session handle outside the case directories.
    for path in tmp_path.rglob('*.json*'):
        if 'cases' not in path.parts:
            text = path.read_text(encoding='utf-8')
            assert 'import cadquery' not in text and 'r' * 43 not in text and 'rehearsal-gate' not in text, path
    for case in (tmp_path / 'full' / 'cases').iterdir():
        assert {p.name for p in case.iterdir()} == {'model.py', 'record.json', 'case.json'}
        assert json.loads((case / 'record.json').read_text(encoding='utf-8'))['reviewed'] is True


def test_gemini_calls_pass_the_same_ledger_and_stop_at_the_cap(tmp_path):
    import asyncio

    import agents
    from generation_provider import ChatGPTGenerationError
    real, sent = agents.genai.GenerativeModel, []

    async def fixture(_model, prompt, **kwargs):
        assert kwargs['request_options'] == {'retry': None}  # the SDK's own 503 retries would be uncounted
        sent.append(prompt)
        return 'reply'
    ledger = j3.CallLedger(tmp_path / 'l', 2, dict(BINDING, provider='gemini'))
    restore = j3.install_seam('gemini', ledger, fixture)
    try:
        model = agents.genai.GenerativeModel('fixture')
        assert [asyncio.run(model.generate_content_async(x)) for x in 'ab'] == ['reply', 'reply']
        with pytest.raises(ChatGPTGenerationError):
            asyncio.run(model.generate_content_async('c'))
        with pytest.raises(RuntimeError):
            model.generate_content('uncounted')
    finally:
        restore()
        ledger.close()
    assert sent == ['a', 'b'] and ledger.spent == 2 and agents.genai.GenerativeModel is real


def test_a_chatgpt_run_cannot_construct_a_gemini_model(tmp_path):
    import agents
    ledger = j3.CallLedger(tmp_path / 'l', 2, BINDING)
    restore = j3.install_seam('chatgpt', ledger, None)
    try:
        with pytest.raises(RuntimeError):
            agents.genai.GenerativeModel('gemini-anything')
    finally:
        restore()
        ledger.close()


def test_the_replay_gate_runs_where_git_is_missing(monkeypatch):
    """The gate image has no git; the commit then comes from the caller and never stops the replay."""
    gate_spec = importlib.util.spec_from_file_location('j1_gate_for_j3', ROOT / 'scripts' / 'j1_gate.py')
    gate = importlib.util.module_from_spec(gate_spec)
    gate_spec.loader.exec_module(gate)
    monkeypatch.setattr(gate.shutil, 'which', lambda _name: None)
    monkeypatch.setenv('MIRUM_SOURCE_SHA', 'a' * 40)
    assert gate.code_commit() == 'a' * 40
    monkeypatch.delenv('MIRUM_SOURCE_SHA')
    assert gate.code_commit() == ''


def test_files_written_by_model_code_never_become_results(tmp_path):
    """The CAD sandbox shares the harness user, so it could overwrite rows, cases or the ledger."""
    rows = [dict(id=x, domain='A', prompt=x) for x in 'ab']
    ledger = j3.CallLedger(tmp_path / 'ledger.jsonl', 5, BINDING)
    run = j3.Run(out=tmp_path, rows=rows, ledger=ledger, provider='chatgpt', model='m', headers={})
    ledger.reserve('a')
    run._finish(dict(id='a', domain='A', level='L0', blocking_reason='envelope'))
    for name in ('a', 'b', 'stray'):
        j3.write_json(tmp_path / 'rows' / f'{name}.json', dict(id=name, domain='A', level='L1', blocking_reason=None))
    evidence = run.evidence({})
    assert evidence['verdict'] == 'paused' and evidence['l1'] == 0 and evidence['final_rows'] == 1
    run.rewrite_rows()
    assert [p.name for p in (tmp_path / 'rows').iterdir()] == ['a.json']
    assert json.loads((tmp_path / 'rows' / 'a.json').read_text(encoding='utf-8'))['level'] == 'L0'
    with open(tmp_path / 'ledger.jsonl', 'a', encoding='utf-8') as stream:
        stream.write('{"n": 2, "prompt_id": "b"}\n')
    assert run.evidence({})['verdict'] == 'ledger_changed'
    ledger.close()


def test_a_changed_case_file_fails_the_replay_comparison(tmp_path):
    evidence, replay = _pair()
    script, record = 'result = 1\n', dict(reviewed=True, holes=[])
    evidence['rows'][0].update(script_sha256=j3.sha256(script), record=record)
    (tmp_path / 'a').mkdir()
    (tmp_path / 'a' / 'model.py').write_text(script, encoding='utf-8', newline='\n')
    j3.write_json(tmp_path / 'a' / 'record.json', record)
    assert j3.case_problems(evidence, tmp_path) == []
    (tmp_path / 'a' / 'model.py').write_text('result = 2\n', encoding='utf-8', newline='\n')
    assert j3.case_problems(evidence, tmp_path) == ['a']
    assert j3.compare(evidence, replay, ['a'])['all_same'] is False


@pytest.mark.parametrize('name', ['../up', 'a/b', '', 'a.b'])
def test_prompt_ids_must_be_plain_names(tmp_path, name):
    frozen = json.loads(j3.SLICE.read_text(encoding='utf-8'))
    frozen['prompts'][0]['id'] = name
    (tmp_path / 's.json').write_text(json.dumps(frozen), encoding='utf-8')
    with pytest.raises(j3.Refused, match='plain name'):
        j3.load_slice(tmp_path / 's.json')
