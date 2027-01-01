"""J3 repair-rate harness (scripts/mel_j3_repair.py): the frozen slice, scoring, the ledger, and how Codex is run.

No test makes a live call: Codex is replaced by a small fake CLI that records how it was started."""
from __future__ import annotations

import json
import os
import random
import stat
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import mel_j3_repair as J  # noqa: E402

SLICE_SHA256 = '0be971f1eca0f3244a183575856a703146e44ae3b907fbf85e0622052d4eff47'


@pytest.fixture(scope='module')
def rows():
    data, digest = J.load_slice()
    assert digest == SLICE_SHA256
    return {r['id']: r for r in data['rows']}


def _blank(**kw):
    op = {k: '' for k in ('op', 'path', 'value', 'after', 'text', 'name', 'from', 'to')}
    op.update(kw)
    return op


def test_slice_is_frozen_and_stratified(rows):
    data, _ = J.load_slice()
    assert len(rows) == 90 and data['seed'] == J.SEED
    codes = {}
    for r in rows.values():
        codes[r['diagnostic']['code']] = codes.get(r['diagnostic']['code'], 0) + 1
        assert J.sha(r['source'].encode()) == r['source_sha256']
    assert max(codes.values()) <= J.PER_CODE and len(codes) == 18
    assert not set(codes) & J.NEEDS_A_PERSON
    assert data['skipped_needs_a_person'] == {'MEL-C025': 36}


def test_freeze_never_rebuilds_the_slice(capsys):
    assert J.main(['freeze']) == 1


def test_ops_from_answer_drops_unused_keys_and_refuses_malformed():
    assert J.ops_from_answer({'ops': [_blank(op='set', path='a.b', value='1 mm')]}) == [
        {'op': 'set', 'path': 'a.b', 'value': '1 mm'}]
    for bad in ({}, {'ops': []}, {'ops': [{'op': 'delete'}]}, [], {'ops': 'x'}):
        with pytest.raises(ValueError):
            J.ops_from_answer(bad)


def test_score_levels(rows):
    r = rows['r1/r1-291']  # distance = (19.2 cm * (0.1 / 7)) * -1: must be greater than zero
    good = J.score(r, [{'op': 'set', 'path': 'body.distance', 'value': '19.2 cm * (0.1 / 7)'}])
    assert good['applied'] and good['compiles'] and good['kept_steps'] and good['failure'] is None
    bad = J.score(r, [{'op': 'set', 'path': 'body.distance', 'value': '0 mm'}])
    assert bad['applied'] and not bad['compiles'] and bad['failure']['code'] == 'MEL-C012'
    gone = J.score(r, [{'op': 'set', 'path': 'nope.distance', 'value': '1 mm'}])
    assert not gone['applied'] and gone['failure']['code'].startswith('MEL-E')
    # removing the step compiles nothing here (the design needs a solid) or drops a step: never "kept"
    removed = J.score(r, [{'op': 'remove', 'name': 'body'}])
    assert not removed['kept_steps']


def test_recorded_rehearsal_retries_with_its_own_diagnostic(rows, tmp_path):
    answers = {'r1/r1-291': [{'ops': [_blank(op='set', path='body.distance', value='0 mm')]},
                             {'ops': [_blank(op='set', path='body.distance', value='19.2 cm * (0.1 / 7)')]}],
               'm3/m3-147': [{'ops': [_blank(op='set', path='k.base', value='plate')]}]}
    f = tmp_path / 'answers.json'
    f.write_text(json.dumps(answers))
    seen = []

    class Spy(J.RecordedSender):
        def __call__(self, row, text):
            seen.append((row['id'], text))
            return super().__call__(row, text)

    out = J.run([rows['r1/r1-291'], rows['m3/m3-147']], Spy(f), tmp_path / 'out', None)
    recs = {json.loads(x)['id']: json.loads(x) for x in (tmp_path / 'out' / 'rows.jsonl').read_text().splitlines()}
    r1 = recs['r1/r1-291']['attempts']
    assert [t['compiles'] for t in r1] == [False, True]
    assert 'Your previous patch was' in seen[1][1] and 'MEL-C012' in seen[1][1]
    assert recs['m3/m3-147']['attempts'][0]['compiles'] is True
    assert out['first_attempt']['compiles'] == 1 and out['within_attempts']['compiles'] == 2
    assert out['within_attempts']['kept_steps'] == 2 and out['status'] == 'complete'


def test_suggested_fix_rehearsal_runs_the_whole_slice(rows, tmp_path):
    out = J.run(list(rows.values()), J.SuggestedFixSender(), tmp_path, None)
    assert out['cases_scored'] == 90 and out['first_attempt']['applied'] == 6
    assert out['first_attempt']['compiles'] == 4 and out['provider_errors'] == 0


def test_ledger_never_grants_more_than_its_cap(tmp_path):
    rng = random.Random(7)
    for trial in range(40):
        path = tmp_path / f'l{trial}.jsonl'
        cap = rng.randint(0, 12)
        granted = 0
        for _resume in range(rng.randint(1, 5)):
            led = J.Ledger(path, cap)
            for _ in range(rng.randint(0, 8)):
                try:
                    led.reserve('c', 1)
                    granted += 1
                except J.CapReached:
                    pass
        assert granted == min(cap, granted) and J.Ledger(path, cap).used == granted <= cap


FAKE = textwrap.dedent('''\
    #!{python}
    import json, os, sys
    log = os.environ["FAKE_CODEX_LOG"]
    mode = open(os.environ["FAKE_CODEX_MODE"]).read().strip()
    if sys.argv[1:] == ["--version"]:
        print("codex-cli 0.0-fake"); sys.exit(0)
    prompt = sys.stdin.read()
    rec = {{"argv": sys.argv[1:], "cwd": os.getcwd(), "cwd_listing": sorted(os.listdir(".")),
           "has_openai_key": "OPENAI_API_KEY" in os.environ, "prompt": prompt}}
    with open(log, "a") as fh: fh.write(json.dumps(rec) + "\\n")
    if mode == "limit":
        sys.stderr.write("ERROR: You've hit your usage limit. Try again later.\\n"); sys.exit(1)
    if mode == "crash":
        sys.stderr.write("boom\\n"); sys.exit(3)
    out = sys.argv[sys.argv.index("--output-last-message") + 1]
    schema = json.load(open(sys.argv[sys.argv.index("--output-schema") + 1]))
    assert schema["required"] == ["ops"]
    op = {{k: "" for k in ("path", "value", "after", "text", "name", "from", "to")}}
    op.update(op="set", path="body.distance", value="19.2 cm * (0.1 / 7)")
    open(out, "w").write(json.dumps({{"ops": [op]}}))
''')


@pytest.fixture
def fake_codex(tmp_path, monkeypatch):
    exe = tmp_path / 'codex'
    exe.write_text(FAKE.format(python=sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    log, mode = tmp_path / 'log.jsonl', tmp_path / 'mode'
    mode.write_text('ok')
    monkeypatch.setenv('FAKE_CODEX_LOG', str(log))
    monkeypatch.setenv('FAKE_CODEX_MODE', str(mode))
    monkeypatch.setenv('OPENAI_API_KEY', 'never-passed-on')
    return exe, log, mode


def _calls(log):
    return [json.loads(x) for x in log.read_text().splitlines()]


def test_codex_runs_read_only_in_an_empty_directory_without_user_config(rows, fake_codex, tmp_path):
    exe, log, _ = fake_codex
    out = J.run([rows['r1/r1-291']], J.CodexSender(str(exe)), tmp_path / 'o', J.Ledger(tmp_path / 'led', 5))
    assert out['within_attempts']['compiles'] == 1 and out['calls_used'] == 1
    (call,) = _calls(log)
    argv = call['argv']
    assert argv[0] == 'exec' and argv[-1] == '-'
    assert argv[argv.index('--sandbox') + 1] == 'read-only'
    for flag in ('--skip-git-repo-check', '--ephemeral', '--ignore-user-config', '--ignore-rules'):
        assert flag in argv
    assert '--model' not in argv
    assert call['cwd_listing'] == [] and not call['has_openai_key']
    assert 'MEL-C012' in call['prompt'] and 'do not run' in call['prompt']
    assert not Path(call['cwd']).exists()  # the work directory is removed after the call
    J.run([rows['m3/m3-147']], J.CodexSender(str(exe), model='some-model'), tmp_path / 'o2', None)
    argv2 = _calls(log)[-1]['argv']
    assert argv2[argv2.index('--model') + 1] == 'some-model'


def test_usage_limit_pauses_and_a_resume_carries_on(rows, fake_codex, tmp_path):
    exe, log, mode = fake_codex
    picked = [rows['r1/r1-291'], rows['m3/m3-147']]
    mode.write_text('limit')
    led = tmp_path / 'ledger.jsonl'
    out = J.run(picked, J.CodexSender(str(exe)), tmp_path / 'o', J.Ledger(led, 10))
    assert out['status'] == 'paused' and out['cases_scored'] == 0 and out['calls_used'] == 1
    mode.write_text('ok')
    out = J.run(picked, J.CodexSender(str(exe)), tmp_path / 'o', J.Ledger(led, 10))
    assert out['status'] == 'complete' and out['cases_scored'] == 2
    assert out['calls_used'] >= 3  # the paused call stays counted


def test_cap_stops_the_run_and_provider_errors_are_not_retried(rows, fake_codex, tmp_path):
    exe, log, mode = fake_codex
    mode.write_text('crash')
    out = J.run([rows['r1/r1-291']], J.CodexSender(str(exe)), tmp_path / 'o', J.Ledger(tmp_path / 'l', 9))
    assert out['calls_used'] == 1 and out['provider_errors'] == 1
    mode.write_text('ok')
    out = J.run(list(rows.values())[:5], J.CodexSender(str(exe)), tmp_path / 'p', J.Ledger(tmp_path / 'm', 2))
    assert out['status'] == 'cap' and out['calls_used'] == 2


def test_live_is_refused_in_ci_and_without_confirmation_or_cap(monkeypatch, capsys):
    assert J.refuse_live({'CI': 'true', 'MIRUM_J3R_LIVE': '1'})
    assert J.refuse_live({'GITHUB_ACTIONS': 'true', 'MIRUM_J3R_LIVE': '1'})
    assert J.refuse_live({})
    assert J.refuse_live({'MIRUM_J3R_LIVE': '1'}) is None
    for k in ('CI', 'GITHUB_ACTIONS'):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv('MIRUM_J3R_LIVE', '1')
    assert J.main(['live']) == 2
    assert 'needs --cap' in capsys.readouterr().err
    monkeypatch.setenv('CI', 'true')
    assert J.main(['live', '--cap', '5']) == 2
    assert 'refused in CI' in capsys.readouterr().err


# ---------------------------------------------------------------- the control run and the comparison

def test_the_control_prompt_carries_no_diagnostic_and_the_full_prompt_is_unchanged(rows):
    r = rows['r1/r1-291']
    full = J.prompt(r)
    assert 'MEL-C012' in full and 'Repair facts' in full and 'greater than zero' in full
    ctrl = J.prompt(r, control=True)
    assert r['source'] in ctrl and J.PROMPT_HEAD in ctrl and 'The compiler refuses this program' in ctrl
    for leak in ('MEL-', 'Repair facts', 'greater than zero', 'line 10', 'column', 'body.distance', 'allowed'):
        assert leak not in ctrl.replace(r['source'], ''), leak
    prev = {'patch_ops': [{'op': 'set', 'path': 'body.distance', 'value': '0 mm'}],
            'failure': {'code': 'MEL-C012', 'message': 'distance must be greater than zero', 'line': 10}}
    retry = J.prompt(r, prev, control=True).replace(r['source'], '')
    assert 'body.distance' in retry and 'still does not give a program that compiles' in retry
    for leak in ('MEL-C012', 'greater than zero', 'It failed'):
        assert leak not in retry
    for row in rows.values():  # no case's control prompt names a code or quotes its message
        text = J.prompt(row, control=True).replace(row['source'], '')
        assert row['diagnostic']['code'] not in text and row['diagnostic']['message'] not in text


def test_control_runs_score_the_same_way_and_are_labelled(rows, tmp_path):
    answers = {'r1/r1-291': [{'ops': [_blank(op='set', path='body.distance', value='0 mm')]},
                             {'ops': [_blank(op='set', path='body.distance', value='19.2 cm * (0.1 / 7)')]}]}
    f = tmp_path / 'a.json'
    f.write_text(json.dumps(answers))
    out = J.run([rows['r1/r1-291']], J.RecordedSender(f), tmp_path / 'c', None, control=True)
    rec = json.loads((tmp_path / 'c' / 'rows.jsonl').read_text())
    assert rec['mode'] == 'control' and [t['compiles'] for t in rec['attempts']] == [False, True]
    assert out['mode'] == 'control' and out['within_attempts']['compiles'] == 1


def test_a_run_directory_holds_one_kind_of_run(rows, tmp_path, capsys):
    first = tmp_path / 'j3r-run'
    first.mkdir()
    (first / 'run.json').write_text(json.dumps({'codex_version': 'codex-cli 1.0'}))  # the first run's format
    assert J.main(['rehearse', '--control', '--out', str(first), '--limit', '2']) == 2
    assert 'holds a full run' in capsys.readouterr().err
    ctrl = tmp_path / 'j3r-control'
    ctrl.mkdir()
    (ctrl / 'run.json').write_text(json.dumps({'mode': 'control'}))
    assert J.main(['rehearse', '--out', str(ctrl), '--limit', '2']) == 2
    assert J.main(['rehearse', '--control', '--out', str(ctrl), '--limit', '2']) == 0


def test_control_pauses_and_resumes_through_codex(rows, fake_codex, tmp_path):
    exe, log, mode = fake_codex
    picked = [rows['r1/r1-291'], rows['m3/m3-147']]
    mode.write_text('limit')
    led = tmp_path / 'ledger.jsonl'
    out = J.run(picked, J.CodexSender(str(exe)), tmp_path / 'c', J.Ledger(led, 10), control=True)
    assert out['status'] == 'paused' and out['cases_scored'] == 0
    mode.write_text('ok')
    out = J.run(picked, J.CodexSender(str(exe)), tmp_path / 'c', J.Ledger(led, 10), control=True)
    assert out['status'] == 'complete' and out['cases_scored'] == 2 and out['mode'] == 'control'
    for call in _calls(log):
        assert 'MEL-' not in call['prompt'].split('```')[0] + call['prompt'].split('```')[-1]


def test_compare_pairs_cases_and_counts_the_discordant_ones(rows, tmp_path, capsys):
    def write(d, results, mode, version):
        d.mkdir()
        meta = {'codex_version': version} if mode == 'full' else {'codex_version': version, 'mode': mode}
        (d / 'run.json').write_text(json.dumps(meta))
        lines = []
        for rid, outcome in results.items():
            tries = [{'attempt': k + 1, 'applied': o, 'compiles': o, 'kept_steps': o} for k, o in enumerate(outcome)]
            rec = {'id': rid, 'code': rows[rid]['diagnostic']['code'], 'attempts': tries}
            if mode == 'control':
                rec['mode'] = 'control'
            lines.append(json.dumps(rec))
        (d / 'rows.jsonl').write_text('\n'.join(lines) + '\n')

    ids = sorted(rows)
    full = {i: [True] for i in ids[:70]} | {i: [False, False] for i in ids[70:]}
    ctrl = {i: [False, True] for i in ids[:30]} | {i: [False, False] for i in ids[30:88]} | \
        {i: [True] for i in ids[88:]}
    write(tmp_path / 'full', full, 'full', 'codex-cli 1.0')
    write(tmp_path / 'ctrl', ctrl, 'control', 'codex-cli 1.1')
    res = J.compare(tmp_path / 'full', tmp_path / 'ctrl')
    lv = res['levels']['compiles_within_attempts']
    assert res['paired_cases'] == 90 and lv['full'] == 70 and lv['control'] == 32
    assert lv['only_full'] == 40 and lv['only_control'] == 2 and lv['sign_test_p'] < 0.001
    assert res['levels']['compiles_first']['control'] == 2
    assert res['codex_version'] == {'full': 'codex-cli 1.0', 'control': 'codex-cli 1.1'}
    assert sum(v['cases'] for v in res['by_code'].values()) == 90
    assert J.main(['compare', '--full-run', str(tmp_path / 'full'), '--control-run', str(tmp_path / 'ctrl')]) == 0
    text = capsys.readouterr().out
    assert 'What this cannot settle' in text and 'codex-cli 1.1' in text and 'WARNING' not in text


def test_the_sign_test():
    assert J._binom_two_sided(0, 0) == 1.0
    assert J._binom_two_sided(5, 10) == 1.0
    assert abs(J._binom_two_sided(0, 10) - 2 / 1024) < 1e-12
