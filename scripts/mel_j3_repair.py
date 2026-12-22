"""J3 repair rates for MEL: how often a live model repairs a failing MEL program from its diagnostic.

The MEL roadmap's M4 gives every diagnostic machine-readable repair facts (path, rule, allowed values, one
suggested fix) and a structured patch format (``mel_patch_v0_1``). Measuring how often a live model turns those into
a working repair is J3's job and needs Kevin's yes; this script is the harness for it.

Modes:

- ``freeze``: build the frozen slice of failing programs (``backend/tests/fixtures/j3r/slice.json``) from the M4
  negatives, stratified by diagnostic code, and print its SHA-256. Run once, before any scored run; never edited.
- ``rehearse``: run the whole loop offline with a sender that answers from the diagnostic's own suggested fix (or
  with recorded answers), so every part except the model is exercised. Costs nothing.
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


def prompt(row: dict, attempt: dict | None = None) -> str:
    d = row['diagnostic']
    parts = [PROMPT_HEAD, '\nSource:\n```mel\n' + row['source'] + '\n```\n',
             f"\nThe compiler refuses it with {d['code']} at line {d['line']}, column {d['column']}: {d['message']}\n",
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

def run(rows: list, sender, out_dir: Path, ledger: Ledger | None, attempts: int = ATTEMPTS) -> dict:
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
                answer = sender(row, prompt(row, prev))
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
        rec = {'id': row['id'], 'code': row['diagnostic']['code'], 'attempts': tries, 'model': sender.model}
        with rows_path.open('a', encoding='utf-8') as fh:
            fh.write(json.dumps(rec, sort_keys=True) + '\n')
        done[row['id']] = rec
    summary = summarize(rows, done)
    summary.update(status=status, calls_used=ledger.used if ledger else 0, cap=ledger.cap if ledger else None,
                   model=sender.model)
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


def refuse_live(env=os.environ) -> str | None:
    if env.get('CI') or env.get('GITHUB_ACTIONS'):
        return 'live runs are refused in CI: this repository is public and the run uses a personal ChatGPT sign-in'
    if env.get('MIRUM_J3R_LIVE') != '1':
        return 'set MIRUM_J3R_LIVE=1 to confirm a live run on your own machine'
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('mode', choices=('freeze', 'rehearse', 'live'))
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
    data, digest = load_slice()
    rows = data['rows'][:args.limit] if args.limit else data['rows']
    out = Path(args.out or tempfile.mkdtemp(prefix=f'j3r-{args.mode}-'))
    if args.mode == 'rehearse':
        sender = RecordedSender(Path(args.recorded)) if args.recorded else SuggestedFixSender()
        summary = run(rows, sender, out, None, args.attempts)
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
        meta = {'slice_sha256': digest, 'attempts': args.attempts, 'cap': args.cap, 'model': args.model,
                'codex_version': subprocess.run([args.codex, '--version'], capture_output=True, text=True,
                                                check=False).stdout.strip()}
        out.mkdir(parents=True, exist_ok=True)
        (out / 'run.json').write_text(json.dumps(meta, indent=1, sort_keys=True) + '\n', encoding='utf-8')
        summary = run(rows, CodexSender(args.codex, args.model), out, Ledger(out / 'ledger.jsonl', args.cap),
                      args.attempts)
    summary['slice_sha256'] = digest
    summary['out'] = str(out)
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
