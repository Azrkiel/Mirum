"""Gate for the J3 repair-rate harness (offline: no live call). Items:

1. The slice is frozen before any scored run: its SHA-256 equals the pinned one; 90 cases, 18 codes, at most 6 per
   code, none of the codes whose repair needs a person.
2. The loop runs end to end offline: the suggested-fix rehearsal scores all 90 cases, and recorded answers give the
   expected verdicts, including a second attempt that sees its own diagnostic.
3. to 5. The harness tests pass: Codex is started read-only in an empty directory without the user's config, rules
   or API keys; the ledger never grants more than its cap across resumes; a usage limit pauses and a resume carries
   on; provider errors are not retried; live runs are refused in CI and without a cap and a confirmation.
   The control prompt carries no code, place, message or repair facts, a run directory holds one kind of run,
   and the comparison pairs cases.
6. Nothing frozen moves: M4's frozen-output check (617 files) still passes.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'backend'), str(ROOT)]
import mel_j3_repair as J  # noqa: E402

PINNED = '0be971f1eca0f3244a183575856a703146e44ae3b907fbf85e0622052d4eff47'
RECORDED = {'r1/r1-291': [{'op': 'set', 'path': 'body.distance', 'value': '0 mm'},
                          {'op': 'set', 'path': 'body.distance', 'value': '19.2 cm * (0.1 / 7)'}],
            'm3/m3-147': [{'op': 'set', 'path': 'k.base', 'value': 'plate'}]}
EXPECT_RECORDED = {'r1/r1-291': [False, True], 'm3/m3-147': [True]}


def _full(op):
    out = {k: '' for k in ('path', 'value', 'after', 'text', 'name', 'from', 'to')}
    out.update(op)
    return out


def item1() -> dict:
    data, digest = J.load_slice()
    codes: dict[str, int] = {}
    for r in data['rows']:
        codes[r['diagnostic']['code']] = codes.get(r['diagnostic']['code'], 0) + 1
    ok = (digest == PINNED and len(data['rows']) == 90 and len(codes) == 18 and max(codes.values()) <= J.PER_CODE
          and not set(codes) & J.NEEDS_A_PERSON)
    return {'pass': ok, 'sha256': digest, 'cases': len(data['rows']), 'codes': codes,
            'skipped_needs_a_person': data['skipped_needs_a_person']}


def item2() -> dict:
    data, _ = J.load_slice()
    rows = {r['id']: r for r in data['rows']}
    work = Path(tempfile.mkdtemp(prefix='j3r-gate-'))
    reh = J.run(list(rows.values()), J.SuggestedFixSender(), work / 'suggested', None)
    rec_file = work / 'recorded.json'
    rec_file.write_text(json.dumps({k: [{'ops': [_full(op)]} for op in v] for k, v in RECORDED.items()}))
    rec = J.run([rows[k] for k in RECORDED], J.RecordedSender(rec_file), work / 'recorded', None)
    got = {}
    for line in (work / 'recorded' / 'rows.jsonl').read_text().splitlines():
        r = json.loads(line)
        got[r['id']] = [t['compiles'] for t in r['attempts']]
    ok = reh['cases_scored'] == 90 and reh['status'] == 'complete' and got == EXPECT_RECORDED
    return {'pass': ok, 'suggested_fix_rehearsal': {k: reh[k] for k in ('cases_scored', 'first_attempt',
                                                                        'within_attempts', 'provider_errors')},
            'recorded_verdicts': got}


def items3to5() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ('CI', 'GITHUB_ACTIONS')}
    env['PYTHONPATH'] = f'{ROOT / "backend"}{os.pathsep}{ROOT}'
    proc = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                           str(ROOT / 'backend' / 'tests' / 'test_mel_j3_repair.py')], capture_output=True,
                          text=True, cwd=ROOT / 'backend', env=env, check=False)
    last = (proc.stdout.strip().splitlines() or [''])[-1]
    return {'pass': proc.returncode == 0, 'pytest': last}


def item6() -> dict:
    from mel_m4 import item6 as m4_item6
    return m4_item6()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--out')
    args = ap.parse_args(argv)
    res = {'item1': item1(), 'item2': item2(), 'items3to5': items3to5(), 'item6': item6(),
           'ci_job': os.environ.get('MEL_J3R_CI_JOB'), 'python': sys.version.split()[0]}
    res['pass'] = all(res[k]['pass'] for k in ('item1', 'item2', 'items3to5', 'item6'))
    text = json.dumps(res, indent=1, sort_keys=True, default=str) + '\n'
    if args.out:
        Path(args.out).write_text(text, encoding='utf-8')
    print(json.dumps({k: (v['pass'] if isinstance(v, dict) and 'pass' in v else v) for k, v in res.items()}))
    return 0 if res['pass'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
