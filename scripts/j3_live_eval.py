"""J3: run the frozen eval slice through the real free-form path and record each assurance level.

    python scripts/j3_live_eval.py --mode rehearsal --out DIR [--require-freecad]
    python scripts/j3_live_eval.py --mode live --provider chatgpt --model SLUG --cap N --out DIR \
        --run-id ID --authorization ID --source-sha SHA --image-id ID
    python scripts/j3_live_eval.py --mode compare --evidence DIR/j3-live.json --replay GATE.json --out FILE

Each prompt goes through the application's own endpoints in process: /route, /plan, the requirements
record is saved, then /generate with ``record_reviewed: true``. Rehearsal and live differ only in the
function behind the call ledger (fixture replies, or the real client). The ledger reserves a call on
disk before it is sent and refuses call cap + 1; a resume with the same --out keeps counting.

The harness approves every record itself (plan J3-D3), so L1 means "the solid matches the record the
model extracted from the prompt", not "a person confirmed that the record matches the prompt".

Evidence JSON holds ids, hashes, records, states, counts and typed codes. It never holds a key, a
session handle or a model reply. Scripts exist only in the case directories.
"""
from __future__ import annotations

import argparse
import asyncio
import contextvars
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Awaitable, Callable

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / 'backend'):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

SLICE = ROOT / 'backend' / 'eval_harness' / 'j3_slice.json'
PARALLEL = 3
MAX_CONSECUTIVE_PROVIDER_FAILURES = 3
# Account or service faults say nothing about the prompt: pause, and run that prompt again on resume.
PAUSE_CODES = frozenset({
    'access_denied', 'connection_unavailable', 'model_unavailable', 'plan_disabled', 'plan_restricted',
    'session_expired', 'sign_in_required', 'usage_limit', 'usage_unavailable',
})
FAILURE_ORDER = ('reader_occt_xde', 'reader_freecad', 'reader_agreement', 'envelope', 'hole_diameters',
                 'hole_count', 'volume', 'mass')
KEY_VARIABLES = ('GEMINI_API_KEY_HEAVY', 'GEMINI_API_KEY', 'GEMINI_API_KEY_PRO', 'GEMINI_API_KEY_LITE',
                 'GEMINI_API_KEYS', 'GOOGLE_API_KEY')
OFFLINE_KEY = 'offline-fixture-never-sent'

_current_prompt: contextvars.ContextVar[str] = contextvars.ContextVar('j3_prompt', default='')


class Refused(SystemExit):
    """The run may not start: nothing was sent."""

    def __init__(self, reason: str):
        super().__init__(f'refused: {reason}')


def sha256(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + '.partial')
    with open(partial, 'w', encoding='utf-8', newline='\n') as stream:
        stream.write(json.dumps(value, sort_keys=True, indent=2) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(partial, path)


# --- Frozen slice --------------------------------------------------------------------------------

def load_slice(path: Path = SLICE) -> tuple[list[dict], str]:
    """The frozen prompts in file order, or a refusal when anything changed after the freeze."""
    raw = path.read_bytes()
    frozen = json.loads(raw)
    prompts_raw = (ROOT / frozen['prompts_file']).read_bytes()
    if sha256(prompts_raw) != frozen['prompts_sha256']:
        raise Refused('the prompt file changed after the slice was frozen')
    prompts = {p['id']: p for p in json.loads(prompts_raw)}
    rows = []
    for entry in frozen['prompts']:
        prompt = prompts.get(entry['id'])
        if not re.fullmatch(r'[A-Za-z0-9_]{1,80}', entry['id']):  # ids become file names
            raise Refused('a prompt id is not a plain name')
        if prompt is None or sha256(prompt['description']) != entry['description_sha256']:
            raise Refused(f"prompt {entry['id']} differs from the frozen slice")
        rows.append(dict(id=entry['id'], domain=entry['domain'], prompt=prompt['description']))
    if len(rows) != frozen['count'] or len({r['id'] for r in rows}) != len(rows):
        raise Refused('the frozen slice is inconsistent')
    return rows, sha256(raw)


# --- Call ledger ---------------------------------------------------------------------------------

class CallLedger:
    """Append-only count of provider calls. A call is on disk before it is sent.

    A crash between the write and the send overcounts by one; it can never undercount.
    """

    def __init__(self, path: Path, cap: int, binding: dict):
        if type(cap) is not int or cap < 1:
            raise Refused('the cap must be a positive integer')
        path.parent.mkdir(parents=True, exist_ok=True)
        self.cap = cap
        self.capped = False
        self.by_prompt: Counter[str] = Counter()
        self._stream = open(path, 'a+', encoding='utf-8', newline='\n')
        self._lock()
        header = dict(binding, cap=cap, kind='j3_call_ledger_v1')
        self._stream.seek(0)
        lines = self._stream.read().splitlines()
        if not lines:
            self._append(header)
        else:
            try:
                rows = [json.loads(line) for line in lines]
            except ValueError:
                raise Refused('the call ledger is damaged') from None
            if rows[0] != header:
                raise Refused('the ledger belongs to a run with another identity, model, slice or cap')
            if [r.get('n') for r in rows[1:]] != list(range(1, len(rows))):
                raise Refused('the call ledger is damaged')
            self.by_prompt.update(r['prompt_id'] for r in rows[1:])
        if self.spent > cap:
            raise Refused('the ledger already exceeds the cap')

    def _lock(self) -> None:
        try:
            import fcntl
        except ImportError:  # Windows: unit tests only, ``live`` refuses to start there
            return
        try:
            fcntl.flock(self._stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused('another process holds this ledger') from None

    def _append(self, row: dict) -> None:
        self._stream.seek(0, os.SEEK_END)
        self._stream.write(json.dumps(row, sort_keys=True) + '\n')
        self._stream.flush()
        os.fsync(self._stream.fileno())

    @property
    def spent(self) -> int:
        return sum(self.by_prompt.values())

    def reserve(self, prompt_id: str) -> bool:
        """True when this call may be sent. Synchronous, so parallel tasks cannot interleave in it."""
        if self.spent >= self.cap:
            self.capped = True
            return False
        self._append(dict(n=self.spent + 1, prompt_id=prompt_id))
        self.by_prompt[prompt_id] += 1
        return True

    def file_agrees(self) -> bool:
        """The file still holds exactly the calls counted in memory (model-written code can write files)."""
        self._stream.seek(0)
        try:
            rows = [json.loads(line) for line in self._stream.read().splitlines()]
            return Counter(r['prompt_id'] for r in rows[1:]) == self.by_prompt
        except (ValueError, KeyError, TypeError):
            return False

    def close(self) -> None:
        self._stream.close()


# --- Provider seam -------------------------------------------------------------------------------

Send = Callable[..., Awaitable[Any]]


def install_seam(provider: str, ledger: CallLedger, replacement: Send | None) -> Callable[[], None]:
    """Route every model call through the ledger. ``replacement`` is the rehearsal's fixture sender."""
    import agents
    import google.generativeai as genai

    import generation_provider

    class CapReached(generation_provider.ChatGPTGenerationError):
        """The agents re-raise this type, so a capped run ends the prompt instead of degrading it."""

        def __init__(self):
            super().__init__('provider_error')

    def counted(send: Send) -> Send:
        async def call(model, prompt, **kwargs):
            if not ledger.reserve(_current_prompt.get()):
                raise CapReached()
            return await send(model, prompt, **kwargs)
        return call

    def forbidden(*_args, **_kwargs):
        raise RuntimeError('This run may not construct a Gemini model')

    async def no_score(*_args, **_kwargs):
        return None

    saved = [(generation_provider._ChatGPTModel, 'generate_content_async'), (agents, 'add_to_index'),
             (agents, '_score_and_log'), (genai, 'GenerativeModel')]
    saved = [(owner, name, getattr(owner, name)) for owner, name in saved]
    # Side effects of production use: indexing eval output and the uncounted LVM scorer (plan J3-D8).
    agents.add_to_index = lambda **_kwargs: None
    agents._score_and_log = no_score
    if provider == 'chatgpt':
        target = generation_provider._ChatGPTModel
        target.generate_content_async = counted(replacement or target.generate_content_async)
        genai.GenerativeModel = forbidden
    else:
        real = genai.GenerativeModel
        send = replacement or real.generate_content_async

        async def send_once(model, prompt, **kwargs):
            # The SDK retries a 503 for up to 600 s by default, and the ledger would not see those calls.
            return await send(model, prompt, **dict(kwargs, request_options={'retry': None}))

        class CountedModel(real):
            generate_content_async = counted(send_once)

            def generate_content(self, *_args, **_kwargs):
                raise RuntimeError('This run counts asynchronous calls only')
        genai.GenerativeModel = CountedModel

    def restore():
        for owner, name, value in saved:
            setattr(owner, name, value)
    return restore


# --- Verdicts ------------------------------------------------------------------------------------

def intent_reasons(intent: dict) -> list[str]:
    """Every typed reason an intent check did not pass, the decisive one first."""
    checks = intent.get('checks') or {}
    reasons = [name for name in FAILURE_ORDER if name in (intent.get('failures') or ())]
    reasons += [name for name in intent.get('failures') or () if name not in reasons]
    for name in ('reader_occt_xde', 'reader_freecad'):
        if (checks.get(name) or {}).get('state') == 'unavailable':
            reasons.append(f'{name}_unavailable')
    if not checks and intent.get('state') != 'passed':
        reasons.append(intent.get('reason') or 'intent_check_missing')
    for name, reason in (('envelope', 'no_stated_dimensions'), ('stated_items_measurable', 'unmeasurable_item'),
                         ('mass', 'unknown_material'), ('record_reviewed', 'record_not_reviewed')):
        if (checks.get(name) or {}).get('state') == 'not_evaluated':
            reasons.append(reason)
    return reasons


def blocking_reasons(row: dict) -> list[str]:
    """Why a final row is below L1, the decisive reason first. Empty exactly when the level is L1."""
    if row.get('level') == 'L1':
        return []
    if row.get('stopped'):
        return [row['stopped']]
    if row.get('provider_error'):
        return [f"provider:{row['provider_error']}"]
    if row.get('routed'):
        return ['routed_family']
    if row.get('stage') == 'plan':
        return ['plan_failed']
    states = row.get('states') or {}
    if row.get('delivered') is not True:
        return ['geometry_certificate' if states.get('geometry_certificate') == 'failed' else 'script_failed']
    return intent_reasons(row.get('intent') or {}) or ['unclassified']


def complete_event_row(event: dict) -> dict:
    """Safe fields of the pipeline's final ``complete`` event."""
    states = {c['id']: c['state'] for c in (event.get('assurance_detail') or {}).get('checks', ())}
    intent = event.get('intent_check') or {}
    return dict(
        stage='generate', delivered=event.get('status') == 'done', level=event.get('assurance_level') or 'none',
        states=states, provider_error=event.get('provider_error'),
        intent=dict(state=intent.get('state'), failures=list(intent.get('failures') or ()),
                    hints=list(intent.get('hints') or ()), reason=intent.get('reason'),
                    checks={k: {f: v[f] for f in ('state', 'reason', 'version', 'stated', 'extents', 'items', 'rows')
                                if f in v} for k, v in (intent.get('checks') or {}).items()}))


# --- Driver --------------------------------------------------------------------------------------

class Run:
    def __init__(self, *, out: Path, rows: list[dict], ledger: CallLedger, provider: str, model: str | None,
                 headers: dict[str, str], parallel: int = PARALLEL):
        self.out, self.rows, self.ledger = out, rows, ledger
        self.provider, self.model, self.headers, self.parallel = provider, model, headers, parallel
        self.pause: str | None = None
        self.consecutive = 0
        # Read once, before any model-written code runs in this process. From here memory is the truth:
        # the CAD sandbox shares this user and can export files, so a file is never read back as a result.
        self.finals: dict[str, dict] = {
            r['id']: json.loads(self._path(r['id']).read_text(encoding='utf-8'))
            for r in rows if self._path(r['id']).is_file()}

    def _path(self, prompt_id: str) -> Path:
        return self.out / 'rows' / f'{prompt_id}.json'

    def _finish(self, row: dict) -> None:
        self.finals[row['id']] = row
        write_json(self._path(row['id']), row)

    def rewrite_rows(self) -> None:
        """After the last CAD process ended, make the directory equal to memory for a later resume."""
        directory = self.out / 'rows'
        for path in directory.glob('*') if directory.is_dir() else ():
            if path.name not in {f'{prompt_id}.json' for prompt_id in self.finals}:
                path.unlink()
        for prompt_id, row in self.finals.items():
            write_json(self._path(prompt_id), row)

    def _save_case(self, row: dict, record: dict, script: str, message: str) -> None:
        directory = self.out / 'cases' / row['id']
        directory.mkdir(parents=True, exist_ok=True)
        (directory / 'model.py').write_text(script, encoding='utf-8', newline='\n')
        write_json(directory / 'record.json', record)
        write_json(directory / 'case.json', dict(id=row['id'], cls='j3_live', part=row['domain'], error=message[:500]))

    async def _drive(self, client, entry: dict) -> dict:
        row = dict(id=entry['id'], domain=entry['domain'], prompt_sha256=sha256(entry['prompt']), level='none',
                   stage='route', delivered=False, record=None, part_count=None, script_sha256=None)
        body = dict(prompt=entry['prompt'], provider=self.provider)
        if self.provider == 'chatgpt':
            body['model'] = self.model
        routed = await client.post('/route', json=dict(prompt=entry['prompt']))
        routed.raise_for_status()
        if routed.json()['route'] is not None:
            return dict(row, routed=routed.json()['route']['capability_id'])

        row['stage'] = 'plan'
        answer = await client.post('/plan', json=body)
        plan = answer.json()
        if answer.status_code != 200 or plan.get('status') != 'ok':
            return dict(row, provider_error=plan.get('provider_error'))
        record = dict(plan['requirements_record'])
        row.update(part_count=plan['part_count'], record=record)
        write_json(self.out / 'records' / f"{row['id']}.json", record)  # the record on show, before approval

        answer = await client.post('/generate', json=dict(body, plan_id=plan['plan_id'], record_reviewed=True))
        if answer.status_code != 200:
            return dict(row, stage='generate', provider_error=answer.json().get('provider_error') or 'http_error')
        events = [json.loads(line[6:]) for line in answer.text.splitlines() if line.startswith('data: ')]
        complete = [e for e in events if e.get('step') == 'complete']
        if len(complete) != 1:
            return dict(row, stage='generate', states={}, incomplete_stream=True)
        event = complete[0]
        row.update(complete_event_row(event))
        if event.get('requirements_record'):
            row['record'] = record = event['requirements_record']
        script = event.get('script') or ''
        if script and not row['provider_error'] and plan['part_count'] == 1:
            # The pipeline embeds its transient GLB path on failed exports; the delivered script already has none.
            script = re.sub(r'[^\'"\s]*/[0-9a-f]{32}\.glb', 'output.glb', script)
            row['script_sha256'] = sha256(script)
            self._save_case(row, dict(record, reviewed=True), script, str(event.get('message') or ''))
        return row

    async def _one(self, client, entry: dict) -> None:
        token = _current_prompt.set(entry['id'])
        started = time.monotonic()
        before = self.ledger.by_prompt[entry['id']]
        try:
            row = await self._drive(client, entry)
        except Exception as exc:  # a harness or server fault is a row, never a silent gap
            row = dict(id=entry['id'], domain=entry['domain'], prompt_sha256=sha256(entry['prompt']), level='none',
                       stage='harness', delivered=False, provider_error=f'harness_{type(exc).__name__}')
        finally:
            _current_prompt.reset(token)
        if self.ledger.capped and row['level'] != 'L1' and (row.get('provider_error') or not row.get('delivered')):
            row.update(stopped='cap_reached', provider_error=None)
        code = row.get('provider_error')
        if code in PAUSE_CODES:
            self.pause = self.pause or f'account:{code}'
            return
        self.consecutive = self.consecutive + 1 if code else 0
        if self.consecutive >= MAX_CONSECUTIVE_PROVIDER_FAILURES:
            self.pause = self.pause or f'consecutive_provider_failures:{code}'
        reasons = blocking_reasons(row)
        row.update(reasons=reasons, blocking_reason=reasons[0] if reasons else None,
                   calls=self.ledger.by_prompt[entry['id']], calls_this_attempt=self.ledger.by_prompt[entry['id']] - before,
                   seconds=round(time.monotonic() - started, 1))
        self._finish(row)
        print(f"{row['id']}: {row['level']} {row['blocking_reason'] or ''} calls={row['calls']} "
              f"total={self.ledger.spent}/{self.ledger.cap}", flush=True)

    async def execute(self) -> None:
        import httpx

        import main
        main.limiter.enabled = False  # per-client abuse limit; the ledger is the limit here
        pending = [r for r in self.rows if r['id'] not in self.finals]
        queue = iter(pending)

        async def worker():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://mirum.local',
                                         headers=self.headers, timeout=None) as client:
                for entry in queue:
                    if self.pause or self.ledger.capped:
                        return
                    await self._one(client, entry)
        await asyncio.gather(*(worker() for _ in range(self.parallel)))
        if self.ledger.capped:
            for entry in pending:
                if entry['id'] not in self.finals:
                    self._finish(dict(
                        id=entry['id'], domain=entry['domain'], prompt_sha256=sha256(entry['prompt']), level='none',
                        stage='not_run', delivered=False, stopped='cap_reached', blocking_reason='cap_reached',
                        reasons=['cap_reached'], calls=self.ledger.by_prompt[entry['id']]))

    def evidence(self, identity: dict) -> dict:
        finals = [self.finals[e['id']] for e in self.rows if e['id'] in self.finals]
        reached = [r for r in finals if r['level'] == 'L1']
        complete = len(finals) == len(self.rows)
        domains = {}
        for r in finals:
            entry = domains.setdefault(r['domain'], dict(prompts=0, l1=0))
            entry['prompts'] += 1
            entry['l1'] += r['level'] == 'L1'
        return dict(
            identity, verdict='ledger_changed' if not self.ledger.file_agrees() else
            'complete' if complete else 'paused', pause=self.pause, prompts=len(self.rows),
            final_rows=len(finals), l1=len(reached), l1_share=round(len(reached) / len(self.rows), 4),
            levels=dict(Counter(r['level'] for r in finals)),
            blocking_reasons=dict(Counter(r['blocking_reason'] for r in finals if r['blocking_reason'])),
            domains=domains, calls=dict(spent=self.ledger.spent, cap=self.ledger.cap, cap_reached=self.ledger.capped),
            record_review='approved by the harness without a human reader; L1 means the solid matches the record the '
                          'model extracted, not that a person confirmed the record against the prompt',
            rows=finals)


# --- Live ----------------------------------------------------------------------------------------

def freecad_version() -> str | None:
    """Read one frozen control with both readers; the FreeCAD version, or None if it cannot be used."""
    from verification.acceptance import accept_script
    from verification.step_readers import read_both

    async def probe():
        delivery = await accept_script("import cadquery as cq\nresult = cq.Workplane('XY').box(10, 20, 3)\n",
                                       output_variable='result')
        return await read_both(delivery['step'])
    occt, freecad = asyncio.run(probe())
    return freecad.get('version') if occt.get('ok') is True and freecad.get('ok') is True else None


def chatgpt_preflight(model: str) -> dict[str, str]:
    """Session headers for the app, after checking sign-in and the model list. Makes no model call."""
    import httpx
    url, token, session = (os.environ.get(n) for n in
                           ('MIRUM_CHATGPT_URL', 'MIRUM_ACCESS_TOKEN', 'MIRUM_J3_CHATGPT_SESSION'))
    if not (url and token and session):
        raise Refused('the ChatGPT connection variables are not set')
    headers = {'X-Mirum-Access-Token': token, 'X-Mirum-ChatGPT-Session': session}
    with httpx.Client(base_url=url, headers=headers, timeout=40, trust_env=False) as client:
        status = client.get('/status')
        if not status.is_success or status.json().get('status') != 'connected':
            raise Refused('the ChatGPT account is not connected')
        models = client.get('/models')
        if not models.is_success or model not in {m['slug'] for m in models.json()['models']}:
            raise Refused('the requested model is not available to this account')
    return headers


def gemini_headers(credential_file: Path | None) -> dict[str, str]:
    if credential_file is None:
        raise Refused('a Gemini run needs --credential-file')
    match = re.fullmatch(r'GEMINI_API_KEY_HEAVY=(\S+)\s*', credential_file.read_text(encoding='utf-8'))
    if match is None:
        raise Refused('the credential file is malformed')
    os.environ['GEMINI_API_KEY_HEAVY'] = match.group(1)
    token = os.environ.get('MIRUM_ACCESS_TOKEN')
    # /plan binds a plan to this session and /generate must present the same one.
    headers = {'X-Mirum-Generation-Session': hashlib.sha256(os.urandom(32)).hexdigest()[:43]}
    return dict(headers, **({'X-Mirum-Access-Token': token} if token else {}))


def live(args) -> int:
    for name in ('run_id', 'authorization', 'source_sha', 'image_id', 'model', 'cap'):
        if not getattr(args, name):
            raise Refused(f"--{name.replace('_', '-')} is required")
    if sys.platform != 'linux':
        raise Refused('a live run needs Linux: the sandbox limits and the ledger lock exist only there')
    if not re.fullmatch(r'[0-9a-f]{40}', args.source_sha):
        raise Refused('--source-sha must be a full commit SHA')
    if any(os.environ.get(name, OFFLINE_KEY) not in ('', OFFLINE_KEY) for name in KEY_VARIABLES):
        raise Refused('a Gemini key is present in the environment')
    rows, slice_sha = load_slice()
    if args.provider == 'chatgpt':
        os.environ['GEMINI_API_KEY_HEAVY'] = OFFLINE_KEY
        headers = chatgpt_preflight(args.model)
    else:
        headers = gemini_headers(args.credential_file)
    version = freecad_version()
    if version is None:
        raise Refused('FreeCAD 1.0 is not usable in this image, so no prompt could reach L1')
    identity = dict(schema_version='j3_live_v1', mode='live', run_id=args.run_id, authorization=args.authorization,
                    source_sha=args.source_sha, image_id=args.image_id, provider=args.provider, model=args.model,
                    slice_sha256=slice_sha, freecad=version)
    return perform(args.out, rows, identity, args.cap, headers, None, 'j3-live.json')


def perform(out: Path, rows: list[dict], identity: dict, cap: int, headers: dict, replacement: Send | None,
            name: str, parallel: int = PARALLEL) -> int:
    binding = {k: identity.get(k) for k in ('mode', 'run_id', 'authorization', 'source_sha', 'image_id', 'provider',
                                            'model', 'slice_sha256')}
    ledger = CallLedger(out / 'ledger.jsonl', cap, dict(binding, prompts=len(rows)))
    restore = install_seam(identity['provider'], ledger, replacement)
    try:
        run = Run(out=out, rows=rows, ledger=ledger, provider=identity['provider'], model=identity['model'],
                  headers=headers, parallel=parallel)
        asyncio.run(run.execute())
        run.rewrite_rows()
        evidence = run.evidence(identity)
    finally:
        restore()
        ledger.close()
    write_json(out / name, evidence)
    print(json.dumps({k: evidence[k] for k in ('verdict', 'pause', 'final_rows', 'l1', 'calls', 'blocking_reasons')},
                     sort_keys=True), flush=True)
    return {'complete': 0, 'paused': 3}.get(evidence['verdict'], 1)


# --- Rehearsal -----------------------------------------------------------------------------------

BOX = "import cadquery as cq\nresult = cq.Workplane('XY').box({0}, {1}, {2})\n"
BROKEN = "import cadquery as cq\nresult = cq.Workplane('XY').fixture_missing_operation()\n"
ALUMINUM_BOX = {'length_mm': 40.0, 'width_mm': 20.0, 'thickness_mm': 5.0}
# id -> prompt, REA dimensions, part ids, Machinist replies in order, calls used, expected reason (None: L1).
REHEARSAL = {
    'r1_match': ('Rehearsal one: a 40 x 20 x 5 mm aluminum plate.', ALUMINUM_BOX, ['plate'],
                 [BOX.format(40, 20, 5)], 4, None),
    'r2_repair': ('Rehearsal two: a 40 x 20 x 5 mm aluminum plate, first try broken.', ALUMINUM_BOX, ['plate'],
                  [BROKEN, BOX.format(40, 20, 5)], 5, None),
    'r3_wrong_hole_count': ('Rehearsal three: a 40 x 20 x 5 mm aluminum plate with two 4 mm holes.', ALUMINUM_BOX,
                            ['plate'], [BOX.format(40, 20, 5)], 4, 'hole_diameters'),
    'r4_unmeasurable': ('Rehearsal four: a 40 x 20 x 5 mm aluminum plate with a corner radius.',
                        dict(ALUMINUM_BOX, corner_radius_mm=1.0), ['plate'], [BOX.format(40, 20, 5)], 4,
                        'unmeasurable_item'),
    'r5_multi_part': ('Rehearsal five: two separate aluminum blocks.', {}, ['left', 'right'],
                      [BOX.format(10, 10, 10)], 6, 'multi_part_assembly'),
    'r6_never_builds': ('Rehearsal six: an aluminum plate whose script never runs.', ALUMINUM_BOX, ['plate'],
                        [BROKEN], 6, 'script_failed'),
    'r7_provider_failure': ('Rehearsal seven: an aluminum plate and a refused reply.', ALUMINUM_BOX, ['plate'],
                            [], 1, 'provider:response_refused'),
}


class FixtureSender:
    """Deterministic replies at the seam where the live run sends. Counts what it was really asked to send."""

    def __init__(self, fail_once: str | None = None):
        self.sent = 0
        self.fail_once = fail_once
        self.machinist: Counter[str] = Counter()

    async def __call__(self, _model, prompt: str, *, generation_config=None):
        from types import SimpleNamespace

        from generation_provider import ChatGPTGenerationError
        self.sent += 1
        prompt_id = _current_prompt.get()
        _text, dimensions, parts, scripts, _calls, _reason = REHEARSAL[prompt_id]
        if self.fail_once == prompt_id:
            self.fail_once = None
            raise ChatGPTGenerationError('usage_limit')
        if prompt_id == 'r7_provider_failure':
            raise ChatGPTGenerationError('response_refused')
        if prompt.startswith('Extract design requirements'):
            reply = json.dumps(dict(primary_function='rehearsal', material_class='aluminum', key_dimensions=dimensions))
        elif prompt.startswith('Classify this part'):
            reply = json.dumps(dict(domain='A', reasoning='fixture', key_params=''))
        elif 'Generate CadQuery code for this part' in prompt:
            reply = scripts[min(self.machinist[prompt_id], len(scripts) - 1)]
            self.machinist[prompt_id] += 1
        else:
            mates = [] if len(parts) == 1 else [dict(
                source_part_id=parts[0], source_anchor='>Z', target_part_id=parts[1], target_anchor='<Z',
                mate_type='FASTENED', clearance=0.0)]
            reply = json.dumps(dict(assembly_name='rehearsal', mating_rules=mates, parts=[dict(
                part_id=p, description=f'Rehearsal block {p}', anchor_tags=['>Z', '<Z']) for p in parts]))
        return SimpleNamespace(text=reply)


def rehearse(out: Path, require_freecad: bool) -> tuple[int, dict]:
    """Provider-free proof of the harness: full path, pause and resume, and a stop at exactly the cap."""
    if any(os.environ.get(name, OFFLINE_KEY) not in ('', OFFLINE_KEY) for name in KEY_VARIABLES):
        raise Refused('a rehearsal may not see a provider key')
    os.environ['GEMINI_API_KEY_HEAVY'] = OFFLINE_KEY
    # The app's own gate and plan binding are exercised; neither value is a credential.
    os.environ['MIRUM_ACCESS_TOKEN'] = 'rehearsal-gate'
    headers = {'X-Mirum-Access-Token': 'rehearsal-gate', 'X-Mirum-ChatGPT-Session': 'r' * 43}
    version = freecad_version()
    if require_freecad and version is None:
        raise Refused('FreeCAD 1.0 is not usable in this image')
    rows = [dict(id=k, domain='R', prompt=v[0]) for k, v in REHEARSAL.items()]
    expected = {k: v[5] for k, v in REHEARSAL.items()}
    if version is None:  # no second reader: the pipeline must refuse L1, never skip the check
        expected.update(r1_match='reader_freecad_unavailable', r2_repair='reader_freecad_unavailable',
                        r4_unmeasurable='reader_freecad_unavailable')
    total = sum(v[4] for v in REHEARSAL.values())
    checks: dict[str, Any] = {}

    def go(name: str, cap: int, sender: FixtureSender, parallel: int = PARALLEL) -> tuple[int, dict]:
        identity = dict(schema_version='j3_live_v1', mode='rehearsal', run_id=name, provider='chatgpt',
                        model='fixture', slice_sha256='0' * 64, freecad=version)
        code = perform(out / name, rows, identity, cap, headers, sender, 'run.json', parallel)
        return code, json.loads((out / name / 'run.json').read_text(encoding='utf-8'))

    sender = FixtureSender()
    code, full = go('full', total, sender)
    reasons = {r['id']: r['blocking_reason'] for r in full['rows']}
    checks['full_path'] = dict(passed=code == 0 and reasons == expected, reasons=reasons, expected=expected)
    # Checked on its own: without FreeCAD an unreviewed record would hide behind the missing reader.
    reviewed = {r['id']: (r['intent']['checks'].get('record_reviewed') or {}).get('state') for r in full['rows']
                if r['delivered'] and r['part_count'] == 1}
    checks['approved_records_count_as_reviewed'] = dict(
        passed=len(reviewed) == 4 and set(reviewed.values()) == {'passed'}, states=reviewed)
    calls = {r['id']: r['calls'] for r in full['rows']}
    checks['every_call_counted'] = dict(
        passed=full['calls']['spent'] == sender.sent == total and calls == {k: v[4] for k, v in REHEARSAL.items()},
        ledger=full['calls']['spent'], sent=sender.sent, expected=total)

    cap = 9
    sender = FixtureSender()
    code, capped = go('capped', cap, sender)
    ledger_lines = len((out / 'capped' / 'ledger.jsonl').read_text(encoding='utf-8').splitlines()) - 1
    again = FixtureSender()
    go('capped', cap, again)
    checks['stops_at_exactly_the_cap'] = dict(
        passed=code == 0 and sender.sent == ledger_lines == capped['calls']['spent'] == cap and again.sent == 0
        and capped['final_rows'] == len(rows) and capped['blocking_reasons'].get('cap_reached', 0) > 0,
        cap=cap, sent=sender.sent, ledger=ledger_lines, sent_after_a_rerun=again.sent)

    sender = FixtureSender(fail_once='r2_repair')
    first, paused = go('resumed', total + 1, sender, parallel=1)
    second, resumed = go('resumed', total + 1, sender, parallel=1)
    checks['pause_and_resume'] = dict(
        passed=first == 3 and paused['pause'] == 'account:usage_limit' and second == 0
        and {r['id']: r['blocking_reason'] for r in resumed['rows']} == expected
        and resumed['calls']['spent'] == sender.sent == total + 1,
        pause=paused['pause'], spent=resumed['calls']['spent'])

    verdict = all(c['passed'] for c in checks.values())
    evidence = dict(schema_version='j3_rehearsal_v1', verdict='passed' if verdict else 'failed', freecad=version,
                    provider_calls=0, checks=checks)
    write_json(out / 'j3-rehearsal.json', evidence)
    print(json.dumps(evidence, sort_keys=True, indent=1))
    return 0 if verdict else 1, evidence


# --- Offline replay comparison -------------------------------------------------------------------

def case_problems(evidence: dict, cases: Path) -> list[str]:
    """Case files that are not the script and record the live run measured."""
    problems = []
    for row in evidence['rows']:
        if row.get('script_sha256'):
            directory = cases / row['id']
            try:
                script = (directory / 'model.py').read_bytes()
                record = json.loads((directory / 'record.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                problems.append(row['id'])
                continue
            if sha256(script) != row['script_sha256'] or record != dict(row['record'], reviewed=True):
                problems.append(row['id'])
    return problems


def compare(evidence: dict, replay: dict, changed_cases: list[str] = ()) -> dict:
    """Every saved case must get the same level, and a delivered case the same check states, offline."""
    replayed = {c['id']: c for c in replay['cases_detail']}
    saved = {r['id']: r for r in evidence['rows'] if r.get('script_sha256')}
    rows = []
    for prompt_id in sorted(saved.keys() | replayed.keys()):
        live_row, offline = saved.get(prompt_id), replayed.get(prompt_id)
        if live_row is None or offline is None:
            rows.append(dict(id=prompt_id, same=False, problem='case missing on one side'))
            continue
        same = live_row['level'] == offline['level'] and prompt_id not in changed_cases
        if live_row['delivered']:
            same = same and live_row['intent']['state'] == offline['states'].get('intent_check') and {
                k: v['state'] for k, v in live_row['intent']['checks'].items()} == offline['intent_checks']
        rows.append(dict(id=prompt_id, same=same, live=live_row['level'], replay=offline['level']))
    return dict(schema_version='j3_replay_v1', run_id=evidence.get('run_id'), cases=len(rows),
                same=sum(r['same'] for r in rows), all_same=bool(rows) and all(r['same'] for r in rows),
                without_case=sorted(r['id'] for r in evidence['rows'] if not r.get('script_sha256')), rows=rows)


def main_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--mode', choices=('rehearsal', 'live', 'compare'), required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--require-freecad', action='store_true')
    parser.add_argument('--provider', choices=('chatgpt', 'gemini'), default='chatgpt')
    parser.add_argument('--model')
    parser.add_argument('--cap', type=int)
    for name in ('--run-id', '--authorization', '--source-sha', '--image-id'):
        parser.add_argument(name)
    for name in ('--credential-file', '--evidence', '--replay'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args(argv)
    if args.mode == 'rehearsal':
        return rehearse(args.out, args.require_freecad)[0]
    if args.mode == 'live':
        return live(args)
    evidence, replay = (json.loads(p.read_text(encoding='utf-8')) for p in (args.evidence, args.replay))
    result = compare(evidence, replay, case_problems(evidence, args.evidence.parent / 'cases'))
    write_json(args.out, result)
    print({k: result[k] for k in ('cases', 'same', 'all_same')})
    return 0 if result['all_same'] else 1


if __name__ == '__main__':
    raise SystemExit(main_cli())
