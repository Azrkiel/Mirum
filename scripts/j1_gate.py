"""J1 gate: measure the free-form path against the frozen seeded corpus.

    PYTHONPATH=backend python scripts/j1_gate.py --corpus backend/tests/fixtures/intent_corpus \
        --out docs/evidence/j1-gate.json

The frozen hash is checked first; on any mismatch nothing runs. Per case: the delivered source
goes through the same acceptance as the pipeline (``accept_script``: AST-gated sandbox, STEP
capture, native certificate), then both readers re-read the accepted STEP bytes, then
``check_intent`` and the ladder. ``--scratch`` runs an unfrozen scratch corpus (generator
debugging only; never evidence).

Gate rows:
  seeded_errors_caught   every seeded-error case stays below L1 with at least one failed check
  no_l1_with_failure     no case reaches L1 while any measurement failed
  controls_reach_l1      every control case reaches L1 (plan D12)
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
FROZEN = 'backend/tests/fixtures/intent_corpus'


def verify_frozen(corpus: Path) -> str:
    manifest = (corpus / 'MANIFEST.sha256').read_bytes()
    digest = hashlib.sha256(manifest).hexdigest()
    if (corpus / 'CORPUS.sha256').read_text(encoding='utf-8').strip() != digest:
        raise SystemExit('CORPUS.sha256 does not match MANIFEST.sha256: refusing to run')
    listed = set()
    for line in manifest.decode().splitlines():
        expected, name = line.split('  ', 1)
        listed.add(name)
        if hashlib.sha256((corpus / name).read_bytes()).hexdigest() != expected:
            raise SystemExit(f'{name} changed after the freeze: refusing to run')
    present = {p.relative_to(corpus).as_posix() for p in (corpus / 'cases').rglob('*') if p.is_file()}
    if present != listed:
        raise SystemExit('Case files differ from the manifest: refusing to run')
    return digest


async def run_case(directory: Path, semaphore: asyncio.Semaphore) -> dict:
    from engineering.assurance import freeform_event_fields
    from verification.acceptance import AcceptanceError, accept_script
    from verification.intent_check import check_intent
    from verification.requirements_record import RequirementsRecord
    from verification.step_readers import read_both
    case = json.loads((directory / 'case.json').read_text(encoding='utf-8'))
    record = RequirementsRecord.model_validate_json((directory / 'record.json').read_text(encoding='utf-8'))
    source = (directory / 'model.py').read_text(encoding='utf-8')
    started = time.time()
    states, intent, stage_error = {}, None, None
    async with semaphore:
        try:
            delivery = await accept_script(source, output_variable='result')
            states.update(sandbox_execution='passed', geometry_certificate='passed')
        except AcceptanceError as exc:
            stage_error = str(exc)
            if stage_error == 'Structural geometry validation failed':
                states.update(sandbox_execution='passed', geometry_certificate='failed')
            else:
                states.update(sandbox_execution='failed')
            delivery = None
        if delivery is not None:
            occt, freecad = await read_both(delivery['step'])
            intent = check_intent(record, occt, freecad)
            states['intent_check'] = intent['state']
        raw_readers = None
        if case['cls'] == 'open_shell':
            raw_readers = await raw_reread(source)
    fields = freeform_event_fields(delivery is not None, **states)
    failed_checks = sorted([k for k, v in states.items() if v == 'failed'] +
                           [f'intent_check.{k}' for k in (intent or {}).get('failures', [])])
    return dict(id=case['id'], cls=case['cls'], part=case['part'], error=case['error'], states=states,
                level=fields['assurance_level'], failed_checks=failed_checks, stage_error=stage_error,
                hints=(intent or {}).get('hints', []),
                intent_checks={k: v['state'] for k, v in (intent or {}).get('checks', {}).items()},
                readers={k: (intent or {}).get('checks', {}).get(k, {}).get('version')
                         for k in ('reader_occt_xde', 'reader_freecad')},
                raw_reread=raw_readers, seconds=round(time.time() - started, 2))


async def raw_reread(source: str) -> dict:
    """Reader independence: export the model's raw STEP in the sandbox (no acceptance) and read it."""
    import tempfile
    from compiler import _WORK_DIR, execute_cad_script
    from verification.step_readers import read_occt, read_freecad
    _WORK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='j1-raw-', dir=_WORK_DIR) as stage:
        path = Path(stage) / 'raw.step'
        script = source + f"\nimport cadquery as _cq\n_cq.exporters.export(result, {str(path)!r}, exportType='STEP')\n"
        outcome = await execute_cad_script(script)
        if not isinstance(outcome, dict) or outcome.get('status') != 'success' or not path.is_file():
            return dict(exported=False)
        occt, freecad = await read_occt(str(path)), await read_freecad(str(path))
        return dict(exported=True, occt=occt.get('failure'), freecad=freecad.get('failure'),
                    refused=all(r.get('ok') is False and r.get('failure') in ('open_shell', 'not_one_solid')
                                for r in (occt, freecad)))


def code_commit() -> str:
    """The commit this gate ran on. The gate image has no git, so a container run passes MIRUM_SOURCE_SHA."""
    if shutil.which('git') is None:
        return os.environ.get('MIRUM_SOURCE_SHA', '')
    return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()


async def run_all(corpus: Path, parallel: int) -> list[dict]:
    semaphore = asyncio.Semaphore(parallel)
    directories = sorted(p for p in (corpus / 'cases').iterdir() if p.is_dir())
    return await asyncio.gather(*(run_case(d, semaphore) for d in directories))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--corpus', type=Path, default=ROOT / FROZEN)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--scratch', action='store_true')
    parser.add_argument('--parallel', type=int, default=3)
    args = parser.parse_args()
    digest = None if args.scratch else verify_frozen(args.corpus)
    from verification.step_readers import freecad_binary
    rows = asyncio.run(run_all(args.corpus, args.parallel))
    seeded = [r for r in rows if r['cls'] != 'control']
    controls = [r for r in rows if r['cls'] == 'control']
    caught = [r for r in seeded if r['level'] != 'L1' and r['failed_checks']]
    l1_with_failure = [r for r in rows if r['level'] == 'L1' and r['failed_checks']]
    controls_l1 = [r for r in controls if r['level'] == 'L1']
    by_class = {}
    for r in seeded:
        entry = by_class.setdefault(r['cls'], dict(cases=0, caught=0, caught_by={}))
        entry['cases'] += 1
        if r in caught:
            entry['caught'] += 1
            first = r['failed_checks'][0] if r['failed_checks'] else 'none'
            entry['caught_by'][first] = entry['caught_by'].get(first, 0) + 1
    head = code_commit()
    gate = dict(
        gate='J1', corpus=str(args.corpus.relative_to(ROOT)) if args.corpus.is_relative_to(ROOT) else str(args.corpus),
        corpus_sha256=digest, scratch=args.scratch, code_commit=head, python=sys.version.split()[0],
        freecad_binary=freecad_binary() is not None, cases=len(rows),
        rows=[
            dict(row='seeded_errors_caught', passed=len(caught) == len(seeded) and len(seeded) >= 60,
                 caught=len(caught), seeded=len(seeded), by_class=by_class,
                 missed=[r['id'] for r in seeded if r not in caught]),
            dict(row='no_l1_with_failure', passed=not l1_with_failure, count=len(l1_with_failure),
                 cases=[r['id'] for r in l1_with_failure]),
            dict(row='readers_refuse_raw_open_shells',
                 passed=all((r['raw_reread'] or {}).get('refused') for r in rows if r['cls'] == 'open_shell'),
                 cases=[dict(id=r['id'], **(r['raw_reread'] or {})) for r in rows if r['cls'] == 'open_shell']),
            dict(row='controls_reach_l1', passed=len(controls_l1) == len(controls) and controls,
                 reached=len(controls_l1), controls=len(controls),
                 missed=[dict(id=r['id'], level=r['level'], intent=r['intent_checks'], stage=r['stage_error'])
                         for r in controls if r['level'] != 'L1']),
        ],
        cases_detail=rows)
    gate['all_pass'] = all(bool(r['passed']) for r in gate['rows'])
    data = json.dumps(gate, sort_keys=True, indent=2, default=str) + '\n'
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(data, encoding='utf-8')
    for r in gate['rows']:
        print(r['row'], 'PASS' if r['passed'] else 'FAIL', {k: v for k, v in r.items() if k in ('caught', 'seeded',
                                                                                                  'count', 'reached',
                                                                                                  'controls', 'missed')})
    print('all_pass', gate['all_pass'])
    return 0 if gate['all_pass'] else 1


if __name__ == '__main__':
    os.environ.setdefault('GEMINI_API_KEY_HEAVY', 'offline-fixture-never-sent')
    raise SystemExit(main())
