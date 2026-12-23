"""J3 repair rates for MEL: how often a live model repairs a failing MEL program from its diagnostic.

The MEL roadmap's M4 gives every diagnostic machine-readable repair facts (path, rule, allowed values, one
suggested fix) and a structured patch format (``mel_patch_v0_1``). Measuring how often a live model turns those into
a working repair is J3's job and needs Kevin's yes; this script is the harness for it.

Modes:

- ``freeze``: build the frozen slice of failing programs (``backend/tests/fixtures/j3r/slice.json``) from the M4
  negatives, stratified by diagnostic code, and print its SHA-256. Run once, before any scored run; never edited.
- ``rehearse``: run the whole loop offline with a sender that answers from the diagnostic's own suggested fix (or
  with recorded answers), so every part except the model is exercised. Costs nothing.
- ``--control`` (with ``rehearse`` or ``live``): the comparison run. Same instructions, source, patch format, two
  attempts and scoring, but the prompt says only that the compiler refuses the program: no code, place, message or
  repair facts, and a retry learns only that its patch still does not give a program that compiles. Use its own
  ``--out``; a directory that holds the other kind of run is refused.
- ``compare --full-run DIR --control-run DIR``: pair the two runs' rows by case and print each level for both, the
  cases only one of them repaired, an exact sign test on those, the codes, and what the comparison cannot settle.
- ``live``: send each case to ``codex exec`` (the Codex CLI, signed in with the user's ChatGPT plan) and score the
  answers. Refused in CI and without an explicit ``--cap``. Every call is reserved in a ledger on disk before it is
  sent; call ``cap + 1`` is refused, and a resumed run keeps counting. A usage-limit answer from Codex pauses the
  run (nothing is scored for that case) and ``--resume`` carries on later.

A case is scored at three levels, per attempt (at most ``--attempts``, default 2; the second attempt sees the
diagnostic of its own first answer): ``applied`` (the patch is well formed and applies, so it touched nothing the
patch rules protect: requirements, header, backend, version), ``compiles`` (the patched source compiles with no
diagnostic) and ``kept_steps`` (it compiles and keeps every step the failing program named). Nothing here changes the
compiler, the frozen corpora or any STEP output; the patched sources are never built or certified.

Codex runs with a read-only sandbox in a new, empty directory, without the user's Codex config or rules (so no MCP
server of theirs starts), with the prompt on stdin and its answer constrained by a JSON schema. OpenAI's Codex docs
say not to use ChatGPT sign-in in CI for public repositories, and this repository is public, so the live run is a
command for the owner's own machine.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
FIX = ROOT / 'backend' / 'tests' / 'fixtures' / 'j3r'
SLICE = FIX / 'slice.json'
SEED = 20261222
PER_CODE = 6        # proposed: at most this many cases per diagnostic code
SLICE_MAX = 120     # proposed: at most this many cases in all
ATTEMPTS = 2        # proposed: a first answer and one retry that sees its own diagnostic
CALL_TIMEOUT = 300  # seconds per Codex call
# Codes whose repair needs a person (a contract change, a store entry, an import, a requirement): M4's repair facts
# give no fix for them, so a model is not asked to repair them.
NEEDS_A_PERSON = frozenset({'MEL-C018', 'MEL-C019', 'MEL-C025', 'MEL-C028', 'MEL-C029', 'MEL-C030', 'MEL-C031',
                            'MEL-C032', 'MEL-C035', 'MEL-R009', 'MEL-R010', 'MEL-R011', 'MEL-R012', 'MEL-P002',
                            'MEL-P003'})
USAGE_LIMIT_MARKERS = ('usage limit', 'rate limit', 'rate_limit', "you've hit your", 'too many requests', '429')

ANSWER_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['ops'],
    'properties': {'ops': {'type': 'array', 'minItems': 1, 'maxItems': 8, 'items': {
        'type': 'object', 'additionalProperties': False, 'required': ['op', 'path', 'value', 'after', 'text',
                                                                      'name', 'from', 'to'],
        # Structured outputs need every key present; unused keys are empty strings and are dropped before the
        # patch is checked, so the patch rules see exactly the op's own fields.
        'properties': {'op': {'type': 'string', 'enum': ['set', 'insert', 'remove', 'rename']},
                       'path': {'type': 'string'}, 'value': {'type': 'string'}, 'after': {'type': 'string'},
                       'text': {'type': 'string'}, 'name': {'type': 'string'}, 'from': {'type': 'string'},
                       'to': {'type': 'string'}}}}}}
OP_FIELDS = {'set': ('path', 'value'), 'insert': ('after', 'text'), 'remove': ('name',), 'rename': ('from', 'to')}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canon(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()


# ---------------------------------------------------------------- the slice

def _diag(d) -> dict:
    return {'code': d.code, 'message': d.message, 'line': d.span.start.line, 'column': d.span.start.column,
            'offset': d.span.start.offset}


def _facts(src: bytes, d) -> dict:
    from engineering.language.repair import repair
    r = repair(src, d)
    return {k: r.get(k) for k in ('path', 'rule', 'allowed', 'fix')}


def build_slice() -> dict:
    sys.path[:0] = [str(ROOT / 'scripts')]
    from mel_m4 import _negatives
    by_code: dict[str, list] = {}
    skipped: dict[str, int] = {}
    for pid, src, d in _negatives():
        if d.code in NEEDS_A_PERSON:
            skipped[d.code] = skipped.get(d.code, 0) + 1
            continue
        by_code.setdefault(d.code, []).append((pid, src, d))
    rng = random.Random(SEED)
    rows = []
    for code in sorted(by_code):
        group = sorted(by_code[code], key=lambda t: t[0])
        rng.shuffle(group)
        for pid, src, d in sorted(group[:PER_CODE], key=lambda t: t[0]):
            rows.append({'id': pid, 'source': src.decode('utf-8'), 'source_sha256': sha(src),
                         'diagnostic': _diag(d), 'facts': _facts(src, d)})
    if len(rows) > SLICE_MAX:
        rng.shuffle(rows)
        rows = sorted(rows[:SLICE_MAX], key=lambda r: r['id'])
    return {'schema': 'mirum_j3r_slice_v0_1', 'seed': SEED, 'per_code': PER_CODE, 'max': SLICE_MAX,
            'skipped_needs_a_person': dict(sorted(skipped.items())), 'rows': rows}


def load_slice() -> tuple[dict, str]:
    raw = SLICE.read_bytes()
    return json.loads(raw), sha(raw)


# ---------------------------------------------------------------- prompt and answer

PROMPT_HEAD = """You repair programs written in MEL, a small CAD language. Answer from this message alone: do not run
commands, read files or browse. Reply with JSON only, matching the given schema: {"ops": [...]}.

A repair is a structured patch: a list of ops applied in order to the source below.
- {"op": "set", "path": "<step>.<field>" or "<step>" or "<step>.<field>[i]", "value": "<MEL expression>"}
- {"op": "insert", "after": "<step name or ^ for the top>", "text": "<one or more whole MEL statements>"}
- {"op": "remove", "name": "<step name>"}
- {"op": "rename", "from": "<old name>", "to": "<new name>"}
Every op object must carry all eight keys; set the keys the op does not use to "".
Rules: never change the language header, backend, exports, version or anything in or read by a require block (such
patches are refused). Keep the design's intent: change as little as possible, and prefer fixing a value to removing
a step.
"""


CONTROL_REFUSAL = '\nThe compiler refuses this program. It does not say why.\n'
CONTROL_RETRY = '\nIt still does not give a program that compiles. Give a new patch for the original source above.\n'


def prompt(row: dict, attempt: dict | None = None, control: bool = False) -> str:
    """The message sent for one attempt. ``control``: the comparison run, which keeps the same instructions, source,
    patch format and retry but leaves out every diagnostic (code, place, message), the repair facts, and what made
    the first patch fail."""
    parts = [PROMPT_HEAD, '\nSource:\n```mel\n' + row['source'] + '\n```\n']
    if control:
        parts.append(CONTROL_REFUSAL)
        if attempt:
            parts.append('\nYour previous patch was: ' + json.dumps(attempt['patch_ops']) + CONTROL_RETRY)
        return ''.join(parts)
    d = row['diagnostic']
    parts += [f"\nThe compiler refuses it with {d['code']} at line {d['line']}, column {d['column']}: {d['message']}\n",
              '\nRepair facts (machine-readable): ' + json.dumps(row['facts'], sort_keys=True) + '\n']
    if attempt:
        parts.append('\nYour previous patch was: ' + json.dumps(attempt['patch_ops']) + '\nIt failed: '
                     + json.dumps(attempt['failure'], sort_keys=True) + '\nGive a new patch for the original '
                     'source above.\n')
    return ''.join(parts)


def ops_from_answer(answer) -> list:
    """The patch ops in an answer, with each op's unused keys dropped; raises ValueError for a malformed answer."""
    if not isinstance(answer, dict) or not isinstance(answer.get('ops'), list) or not answer['ops']:
        raise ValueError('the answer has no list of ops')
    ops = []
    for op in answer['ops']:
        if not isinstance(op, dict) or op.get('op') not in OP_FIELDS:
            raise ValueError('an op has no known kind')
        ops.append({'op': op['op'], **{k: op.get(k) for k in OP_FIELDS[op['op']]}})
    return ops


def _step_names(src: bytes) -> set | None:
    from engineering.language.patch import _Source, _attr
    try:
        return {n for n in (_attr(it, 'name', None) for it in _Source(src).items) if n}
    except Exception:  # noqa: BLE001 - a source that does not parse names no steps
        return None


def score(row: dict, ops: list) -> dict:
    """{'applied', 'compiles', 'kept_steps', 'failure'} for one answer to one case."""
    from engineering.language.diagnostics import MelError
    from engineering.language.patch import apply_patch
    from engineering.language.semantic import compile_construction
    src = row['source'].encode('utf-8')
    got = apply_patch(src, {'schema': 'mel_patch_v0_1', 'base_source_sha256': sha(src), 'ops': ops})
    if not got['ok']:
        return {'applied': False, 'compiles': False, 'kept_steps': False,
                'failure': {k: got['error'].get(k) for k in ('code', 'message', 'op')}}
    try:
        compile_construction(got['source'])
    except MelError as exc:
        return {'applied': True, 'compiles': False, 'kept_steps': False, 'failure': _diag(exc.diagnostic)}
    except Exception as exc:  # noqa: BLE001 - recorded, never raised
        return {'applied': True, 'compiles': False, 'kept_steps': False,
                'failure': {'code': 'internal', 'message': type(exc).__name__}}
    before, after = _step_names(src), _step_names(got['source'])
    kept = before is None or (after is not None and before <= after)
    return {'applied': True, 'compiles': True, 'kept_steps': bool(kept), 'failure': None,
            'patched_sha256': got['source_sha256']}


# ---------------------------------------------------------------- the ledger

class CapReached(Exception):
    pass


class Ledger:
    """Calls reserved on disk before they are sent. ``reserve`` raises CapReached at call cap + 1; a resumed run
    reads the same file and keeps counting."""

    def __init__(self, path: Path, cap: int):
        self.path, self.cap = Path(path), int(cap)
        self.used = 0
        if self.path.exists():
            self.used = sum(1 for line in self.path.read_text(encoding='utf-8').splitlines() if line.strip())

    def reserve(self, case_id: str, attempt: int) -> int:
        if self.used >= self.cap:
            raise CapReached(f'call cap {self.cap} reached')
        self.used += 1
        with self.path.open('a', encoding='utf-8') as fh:
            fh.write(json.dumps({'n': self.used, 'case': case_id, 'attempt': attempt, 'at': time.time()}) + '\n')
            fh.flush()
            os.fsync(fh.fileno())
        return self.used


# ---------------------------------------------------------------- senders

class UsageLimit(Exception):
    pass


class SuggestedFixSender:
    """Rehearsal: answers with the diagnostic's own suggested fix when it is complete, else with an empty patch
    (which scores as not applied). Makes no call."""

    model = 'rehearsal-suggested-fix'

    def __call__(self, row: dict, text: str) -> dict:
        fix = row['facts'].get('fix') or {}
        if fix and all(v is not None for k, v in fix.items() if k != 'note'):
            op = {k: '' for k in ('path', 'value', 'after', 'text', 'name', 'from', 'to')}
            op.update({k: v for k, v in fix.items() if k != 'note'})
            return {'ops': [op]}
        return {'ops': []}


class RecordedSender:
    """Answers from a file of recorded answers ({case id: [answer per attempt]})."""

    def __init__(self, path: Path):
        self.answers = json.loads(Path(path).read_text(encoding='utf-8'))
        self.model = 'recorded'
        self.count: dict[str, int] = {}

    def __call__(self, row: dict, text: str) -> dict:
        i = self.count.get(row['id'], 0)
        self.count[row['id']] = i + 1
        seq = self.answers.get(row['id']) or [{'ops': []}]
        return seq[min(i, len(seq) - 1)]


class CodexSender:
    """``codex exec`` with a read-only sandbox in a new empty directory, no user config or rules, the prompt on
    stdin and the answer constrained by ``ANSWER_SCHEMA``."""

    def __init__(self, codex: str = 'codex', model: str | None = None, timeout: int = CALL_TIMEOUT):
        self.codex, self.model_flag, self.timeout = codex, model, timeout
        self.model = model or 'codex-default'

    def argv(self, workdir: Path) -> list[str]:
        cmd = [self.codex, 'exec', '--sandbox', 'read-only', '--skip-git-repo-check', '--ephemeral',
               '--ignore-user-config', '--ignore-rules', '--output-schema', str(workdir / 'schema.json'),
               '--output-last-message', str(workdir / 'answer.json')]
        if self.model_flag:
            cmd += ['--model', self.model_flag]
        return cmd + ['-']

    def __call__(self, row: dict, text: str) -> dict:
        workdir = Path(tempfile.mkdtemp(prefix='j3r-'))
        try:
            (workdir / 'schema.json').write_text(json.dumps(ANSWER_SCHEMA), encoding='utf-8')
            run_dir = workdir / 'empty'
            run_dir.mkdir()
            env = {k: v for k, v in os.environ.items() if k not in ('OPENAI_API_KEY', 'CODEX_API_KEY')}
            try:
                proc = subprocess.run(self.argv(workdir), input=text, capture_output=True, text=True,
                                      cwd=run_dir, env=env, timeout=self.timeout, check=False)
            except subprocess.TimeoutExpired:
                return {'_error': 'timeout'}
            tail = (proc.stderr or '')[-2000:] + (proc.stdout or '')[-2000:]
            if proc.returncode != 0:
                if any(m in tail.lower() for m in USAGE_LIMIT_MARKERS):
                    raise UsageLimit(tail[-300:])
                return {'_error': f'exit {proc.returncode}', '_tail': tail[-500:]}
            try:
                return json.loads((workdir / 'answer.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                return {'_error': 'no JSON answer', '_tail': tail[-500:]}
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------- the run

def run(rows: list, sender, out_dir: Path, ledger: Ledger | None, attempts: int = ATTEMPTS,
        control: bool = False) -> dict:
    """Score every case not already in ``out_dir/rows.jsonl``; returns the summary. Stops (status ``paused``) on a
    usage limit and (status ``cap``) at the call cap; a rerun with the same out dir resumes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rows_path = out_dir / 'rows.jsonl'
    done = {}
    if rows_path.exists():
        for line in rows_path.read_text(encoding='utf-8').splitlines():
            if line.strip():
                r = json.loads(line)
                done[r['id']] = r
    status = 'complete'
    for row in rows:
        if row['id'] in done:
            continue
        tries = []
        prev = None
        try:
            for k in range(attempts):
                if ledger is not None:
                    ledger.reserve(row['id'], k + 1)
                answer = sender(row, prompt(row, prev, control))
                if isinstance(answer, dict) and '_error' in answer:
                    tries.append({'attempt': k + 1, 'error': answer['_error'], 'applied': False, 'compiles': False,
                                  'kept_steps': False})
                    break  # a provider error is recorded, never retried
                try:
                    ops = ops_from_answer(answer)
                except ValueError as exc:
                    s = {'applied': False, 'compiles': False, 'kept_steps': False,
                         'failure': {'code': 'malformed', 'message': str(exc)}}
                    ops = answer.get('ops') if isinstance(answer, dict) else None
                else:
                    s = score(row, ops)
                tries.append({'attempt': k + 1, 'patch_ops': ops, **s})
                if s['compiles']:
                    break
                prev = {'patch_ops': ops, 'failure': s['failure']}
        except UsageLimit as exc:
            status = 'paused'
            print(f'paused at {row["id"]}: Codex reports a usage limit ({str(exc)[:120]}); resume later',
                  file=sys.stderr)
            break
        except CapReached:
            status = 'cap'
            break
        rec = {'id': row['id'], 'code': row['diagnostic']['code'], 'attempts': tries, 'model': sender.model,
               'mode': 'control' if control else 'full'}
        with rows_path.open('a', encoding='utf-8') as fh:
            fh.write(json.dumps(rec, sort_keys=True) + '\n')
        done[row['id']] = rec
    summary = summarize(rows, done)
    summary.update(status=status, calls_used=ledger.used if ledger else 0, cap=ledger.cap if ledger else None,
                   model=sender.model, mode='control' if control else 'full')
    (out_dir / 'summary.json').write_text(json.dumps(summary, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    return summary


def summarize(rows: list, done: dict) -> dict:
    n = len([r for r in rows if r['id'] in done])
    first = {lvl: 0 for lvl in ('applied', 'compiles', 'kept_steps')}
    any_ = dict(first)
    by_code: dict[str, dict] = {}
    errors = 0
    for r in rows:
        rec = done.get(r['id'])
        if not rec:
            continue
        a = rec['attempts']
        errors += sum(1 for t in a if 'error' in t)
        c = by_code.setdefault(rec['code'], {'cases': 0, 'compiles_first': 0, 'compiles_any': 0})
        c['cases'] += 1
        for lvl in first:
            if a and a[0].get(lvl):
                first[lvl] += 1
            if any(t.get(lvl) for t in a):
                any_[lvl] += 1
        c['compiles_first'] += bool(a and a[0].get('compiles'))
        c['compiles_any'] += any(t.get('compiles') for t in a)
    return {'cases_scored': n, 'cases_in_slice': len(rows), 'first_attempt': first, 'within_attempts': any_,
            'provider_errors': errors, 'by_code': dict(sorted(by_code.items()))}


def _rows(out_dir: Path) -> dict:
    path = Path(out_dir) / 'rows.jsonl'
    if not path.exists():
        raise SystemExit(f'{path} not found')
    out = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.strip():
            r = json.loads(line)
            out[r['id']] = r
    return out


def _meta(out_dir: Path) -> dict:
    try:
        return json.loads((Path(out_dir) / 'run.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def _hit(rec: dict | None, level: str, first: bool) -> bool:
    if not rec:
        return False
    tries = rec['attempts'][:1] if first else rec['attempts']
    return any(t.get(level) for t in tries)


def _binom_two_sided(k: int, n: int) -> float:
    """Exact two-sided sign test (McNemar's exact test on the discordant pairs)."""
    if n == 0:
        return 1.0
    from math import comb
    tail = sum(comb(n, i) for i in range(0, min(k, n - k) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


COMPARE_CAVEATS = (
    'One run of each: a rerun of either can differ, so a gap of a few cases is noise.',
    'Both runs use codex-default (user config ignored, so Codex picks its own default model); the model can change '
    'between CLI versions and over time. Compare the codex_version lines; if they differ, the runs are not a clean '
    'pair.',
    'A repair that compiles is not shown to be the right design: the patched sources are never built or checked '
    'against intent.',
    'This compares what Mirum tells the model, for these 90 programs and this model only.')


def compare(a_dir: Path, b_dir: Path) -> dict:
    """Pair the full run (``a_dir``) and the control run (``b_dir``) by case."""
    a, b = _rows(a_dir), _rows(b_dir)
    data, digest = load_slice()
    ids = [r['id'] for r in data['rows']]
    code = {r['id']: r['diagnostic']['code'] for r in data['rows']}
    both = [i for i in ids if i in a and i in b]
    res = {'slice_sha256': digest, 'paired_cases': len(both), 'missing_in_full': [i for i in ids if i not in a],
           'missing_in_control': [i for i in ids if i not in b],
           'codex_version': {'full': _meta(a_dir).get('codex_version'),
                             'control': _meta(b_dir).get('codex_version')},
           'modes': {'full': sorted({a[i].get('mode', 'full') for i in both}),
                     'control': sorted({b[i].get('mode', 'full') for i in both})},
           'levels': {}, 'by_code': {}, 'caveats': list(COMPARE_CAVEATS)}
    for level in ('applied', 'compiles', 'kept_steps'):
        for first in (True, False):
            key = f'{level}_{"first" if first else "within_attempts"}'
            fa = [i for i in both if _hit(a[i], level, first)]
            fb = [i for i in both if _hit(b[i], level, first)]
            only_a = [i for i in both if i in fa and i not in fb]
            only_b = [i for i in both if i in fb and i not in fa]
            res['levels'][key] = {'full': len(fa), 'control': len(fb), 'both': len(set(fa) & set(fb)),
                                  'only_full': len(only_a), 'only_control': len(only_b),
                                  'sign_test_p': round(_binom_two_sided(len(only_b), len(only_a) + len(only_b)), 4)}
    for i in both:
        c = res['by_code'].setdefault(code[i], {'cases': 0, 'full': 0, 'control': 0})
        c['cases'] += 1
        c['full'] += _hit(a[i], 'compiles', False)
        c['control'] += _hit(b[i], 'compiles', False)
    res['by_code'] = dict(sorted(res['by_code'].items()))
    return res


def print_compare(res: dict, out=None) -> None:
    w = (out or sys.stdout).write
    w(f"Paired cases: {res['paired_cases']} of 90 (slice {res['slice_sha256'][:12]})\n")
    w(f"Codex version: full {res['codex_version']['full']!r}, control {res['codex_version']['control']!r}\n")
    if res['modes'] != {'full': ['full'], 'control': ['control']}:
        w(f"WARNING: unexpected run modes {res['modes']}\n")
    w('\nLevel                          full  control  only-full  only-control  sign-test p\n')
    for key, v in res['levels'].items():
        w(f"{key:<30} {v['full']:>4}  {v['control']:>7}  {v['only_full']:>9}  {v['only_control']:>12}  "
          f"{v['sign_test_p']:>11}\n")
    w('\nCompiles within two attempts, by code:\ncode       cases  full  control\n')
    for c, v in res['by_code'].items():
        w(f"{c:<10} {v['cases']:>5}  {v['full']:>4}  {v['control']:>7}\n")
    w('\nWhat this cannot settle:\n' + ''.join(f'- {c}\n' for c in res['caveats']))


def refuse_live(env=os.environ) -> str | None:
    if env.get('CI') or env.get('GITHUB_ACTIONS'):
        return 'live runs are refused in CI: this repository is public and the run uses a personal ChatGPT sign-in'
    if env.get('MIRUM_J3R_LIVE') != '1':
        return 'set MIRUM_J3R_LIVE=1 to confirm a live run on your own machine'
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('mode', choices=('freeze', 'rehearse', 'live', 'compare'))
    ap.add_argument('--control', action='store_true',
                    help='rehearse and live: the comparison run, with no diagnostic or repair facts in the prompt')
    ap.add_argument('--full-run', help='compare: the out directory of the run with diagnostics')
    ap.add_argument('--control-run', help='compare: the out directory of the control run')
    ap.add_argument('--json', action='store_true', help='compare: print JSON instead of a table')
    ap.add_argument('--out', help='output directory (rows.jsonl, ledger.jsonl, summary.json)')
    ap.add_argument('--cap', type=int, help='live: the most Codex calls this run may make, across resumes')
    ap.add_argument('--attempts', type=int, default=ATTEMPTS)
    ap.add_argument('--model', help='live: passed to codex exec --model (default: Codex chooses)')
    ap.add_argument('--codex', default='codex', help='live: the Codex CLI to run')
    ap.add_argument('--recorded', help='rehearse: a JSON file of recorded answers instead of the suggested fixes')
    ap.add_argument('--limit', type=int, help='score only the first N cases (rehearsal and trial runs)')
    args = ap.parse_args(argv)
    if args.mode == 'freeze':
        if SLICE.exists():
            print(f'{SLICE} exists and is frozen; it is never rebuilt', file=sys.stderr)
            return 1
        data = build_slice()
        raw = (json.dumps(data, indent=1, sort_keys=True) + '\n').encode('utf-8')
        SLICE.write_bytes(raw)
        print(json.dumps({'rows': len(data['rows']), 'sha256': sha(raw)}))
        return 0
    if args.mode == 'compare':
        if not args.full_run or not args.control_run:
            print('compare needs --full-run DIR and --control-run DIR', file=sys.stderr)
            return 2
        res = compare(Path(args.full_run), Path(args.control_run))
        if args.json:
            print(json.dumps(res, indent=1, sort_keys=True))
        else:
            print_compare(res)
        return 0
    data, digest = load_slice()
    rows = data['rows'][:args.limit] if args.limit else data['rows']
    out = Path(args.out or tempfile.mkdtemp(prefix=f'j3r-{args.mode}-'))
    mode = 'control' if args.control else 'full'
    previous = _meta(out).get('mode', 'full') if (out / 'run.json').exists() else None
    if previous is not None and previous != mode:
        print(f'{out} holds a {previous} run; use another --out for the {mode} run', file=sys.stderr)
        return 2
    if args.mode == 'rehearse':
        sender = RecordedSender(Path(args.recorded)) if args.recorded else SuggestedFixSender()
        summary = run(rows, sender, out, None, args.attempts, args.control)
    else:
        why = refuse_live()
        if why:
            print(why, file=sys.stderr)
            return 2
        if not args.cap or args.cap < 1:
            print('a live run needs --cap N (the most calls it may make)', file=sys.stderr)
            return 2
        if shutil.which(args.codex) is None:
            print(f'{args.codex} not found: install the Codex CLI and sign in with your ChatGPT plan first',
                  file=sys.stderr)
            return 2
        version = subprocess.run([args.codex, '--version'], capture_output=True, text=True,
                                 check=False).stdout.strip()
        old = _meta(out)
        versions = list(old.get('codex_versions') or ([old['codex_version']] if old.get('codex_version') else []))
        if version not in versions:
            versions.append(version)
        meta = {'slice_sha256': digest, 'attempts': args.attempts, 'cap': args.cap, 'model': args.model,
                'codex_version': versions[0] if versions else version, 'codex_versions': versions, 'mode': mode}
        out.mkdir(parents=True, exist_ok=True)
        (out / 'run.json').write_text(json.dumps(meta, indent=1, sort_keys=True) + '\n', encoding='utf-8')
        summary = run(rows, CodexSender(args.codex, args.model), out, Ledger(out / 'ledger.jsonl', args.cap),
                      args.attempts, args.control)
    summary['slice_sha256'] = digest
    summary['out'] = str(out)
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
