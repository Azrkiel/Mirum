"""J0 gate: one assurance ladder, no behaviour change.

Usage (repository root, PYTHONPATH=backend):
    python scripts/j0_gate.py --capture-baseline backend/tests/fixtures/assurance/route-baseline-b2526e1.json
    python scripts/j0_gate.py --out docs/evidence/j0-gate.json

The baseline is captured once, on the untouched base commit, before any J0 code.
The gate never rewrites it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend'
PROMPTS = BACKEND / 'eval_harness' / 'prompts.json'
BASELINE = BACKEND / 'tests' / 'fixtures' / 'assurance' / 'route-baseline-b2526e1.json'
BASE_COMMIT = 'b2526e1ae5d3ea39e2427247caa723535b5bd350'
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def _dump(value) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + '\n').encode()


def route_table() -> dict:
    from engineering.router import ROUTER_VERSION, route
    raw = PROMPTS.read_bytes()
    rows = []
    for item in json.loads(raw):
        decision = route(item['description'])
        rows.append(dict(id=item['id'], capability_id=decision.capability_id,
                         reason=decision.reason, assurance=decision.assurance))
    return dict(router_version=ROUTER_VERSION, prompt_count=len(rows),
                prompt_set_sha256=hashlib.sha256(raw).hexdigest(), routes=rows)


def capture(path: Path) -> None:
    if path.exists():
        raise SystemExit(f'{path} exists; a frozen baseline is never rewritten')
    path.parent.mkdir(parents=True, exist_ok=True)
    data = _dump(route_table())
    path.write_bytes(data)
    print(f'{path} {hashlib.sha256(data).hexdigest()} {len(data)} bytes')


def row_routing() -> dict:
    frozen = json.loads(BASELINE.read_text(encoding='utf-8'))
    now = route_table()
    diffs = [dict(id=a['id'], baseline=a, now=b) for a, b in zip(frozen['routes'], now['routes']) if a != b]
    same_set = (frozen['prompt_set_sha256'] == now['prompt_set_sha256']
                and frozen['prompt_count'] == now['prompt_count']
                and [r['id'] for r in frozen['routes']] == [r['id'] for r in now['routes']])
    from engineering.router import route
    from engineering import assurance
    ceilings_ok = all(
        route(p['description']).assurance_ceiling == (
            assurance.ceiling_for_claim(r['assurance']) if r['capability_id'] else None)
        for p, r in zip(json.loads(PROMPTS.read_text(encoding='utf-8')), now['routes']))
    return dict(row='routing', passed=same_set and not diffs and now['router_version'] == frozen['router_version']
                and ceilings_ok,
                prompts=now['prompt_count'], baseline_sha256=hashlib.sha256(BASELINE.read_bytes()).hexdigest(),
                routed=sum(1 for r in now['routes'] if r['capability_id']), differences=diffs,
                ceilings_match_claims=ceilings_ok)


def row_fault_injection() -> dict:
    from engineering import assurance
    results, failures = [], []
    for family in assurance.FAMILIES:
        required = assurance.required_checks(family)
        ceiling = assurance.family_ceiling(family)
        full = assurance.assess(family, required, {c: 'passed' for c in required}, ceiling)
        if full.level != ceiling:
            failures.append(dict(family=family, reason='all-passed run does not reach its ceiling',
                                 level=full.level, ceiling=ceiling))
        injected = 0
        for check in required:
            variants = {
                'dropped': [(c, 'passed') for c in required if c != check],
                'failed': [(c, 'failed' if c == check else 'passed') for c in required],
                'not_evaluated': [(c, 'not_evaluated' if c == check else 'passed') for c in required],
                'unavailable': [(c, 'unavailable' if c == check else 'passed') for c in required],
                'duplicated': [(c, 'passed') for c in required] + [(check, 'passed')],
            }
            for kind, states in variants.items():
                injected += 1
                got = assurance.assess(family, required, states, ceiling)
                if not assurance.below(got.level, full.level):
                    failures.append(dict(family=family, check=check, injection=kind,
                                         level=got.level, all_passed_level=full.level))
        results.append(dict(family=family, ceiling=ceiling, all_passed_level=full.level,
                            required_checks=len(required), injections=injected))
    return dict(row='fault_injection', passed=not failures, families=results, failures=failures)


def _fixture_hashes(ref: str | None) -> dict:
    base = 'backend/tests/fixtures'
    if ref is None:
        return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted((ROOT / base).rglob('*')) if p.is_file() and '/assurance/' not in str(p)}
    names = subprocess.run(['git', 'ls-tree', '-r', '--name-only', ref, base], cwd=ROOT, check=True,
                           capture_output=True, text=True).stdout.split()
    return {n: hashlib.sha256(subprocess.run(['git', 'show', f'{ref}:{n}'], cwd=ROOT, check=True,
                                             capture_output=True).stdout).hexdigest() for n in names}


def row_golden() -> dict:
    sys.path.insert(0, str(BACKEND / 'tests'))
    import test_engineering_beam_golden as golden  # noqa: E402
    built = golden._bytes()
    pins = {name: dict(pinned=dict(bytes=size, sha256=digest),
                       recomputed=dict(bytes=len(built[name]), sha256=hashlib.sha256(built[name]).hexdigest()))
            for name, (size, digest) in golden.PINS.items()}
    pins_equal = all(p['pinned'] == p['recomputed'] for p in pins.values())
    pytest_rc = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                                str(BACKEND / 'tests' / 'test_engineering_beam_golden.py')],
                               cwd=ROOT, capture_output=True, text=True)
    before, after = _fixture_hashes(BASE_COMMIT), _fixture_hashes(None)
    changed = sorted(k for k in before if before[k] != after.get(k))
    missing = sorted(set(before) - set(after))
    tracked_changes = subprocess.run(
        ['git', 'diff', '--name-only', BASE_COMMIT, '--', 'backend/engineering/contracts.py',
         'backend/engineering/capabilities.py', 'backend/tests/fixtures'], cwd=ROOT, check=True,
        capture_output=True, text=True).stdout.split()
    tracked_changes = [n for n in tracked_changes if '/fixtures/assurance/' not in n]
    return dict(row='golden_bytes', passed=pins_equal and pytest_rc.returncode == 0 and not changed and not missing
                and not tracked_changes,
                beam_golden_pins=pins, beam_golden_pytest=pytest_rc.stdout.strip().splitlines()[-1:],
                fixture_files=len(before), fixture_changes=changed, fixture_missing=missing,
                record_source_changes=tracked_changes)


def row_complete_events() -> dict:
    rc = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                         str(BACKEND / 'tests' / 'test_assurance_events.py')],
                        cwd=ROOT, capture_output=True, text=True)
    return dict(row='complete_events_carry_level', passed=rc.returncode == 0,
                pytest=rc.stdout.strip().splitlines()[-1:])


def row_exhaustive() -> dict:
    """Discrete-math row: every pass/not-pass assignment of every family, plus mutation detection."""
    out = ROOT / 'docs' / 'evidence' / 'j0-exhaustive.json'
    rc = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'verify_assurance_exhaustive.py'), '--out', str(out)],
                        cwd=ROOT, capture_output=True, text=True, env=dict(__import__('os').environ,
                                                                           PYTHONPATH=str(BACKEND)))
    data = json.loads(out.read_text(encoding='utf-8'))
    return dict(row='exhaustive_ladder_proof', passed=rc.returncode == 0 and data['all_pass'],
                total_assignments=data['total_assignments'], mutations=data['mutations']['mutants'],
                evidence='docs/evidence/j0-exhaustive.json')


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--capture-baseline', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    if args.capture_baseline:
        capture(args.capture_baseline)
        return 0
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, check=True, capture_output=True,
                          text=True).stdout.strip()
    rows = [row_routing(), row_complete_events(), row_fault_injection(), row_golden(), row_exhaustive()]
    from engineering import assurance
    evidence = dict(gate='J0', ladder_version=assurance.LADDER_VERSION, base_commit=BASE_COMMIT,
                    code_commit=head, python=sys.version.split()[0],
                    all_pass=all(r['passed'] for r in rows), rows=rows)
    data = _dump(evidence)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(data)
    for r in rows:
        print(f"{r['row']}: {'PASS' if r['passed'] else 'FAIL'}")
    print('all_pass', evidence['all_pass'])
    return 0 if evidence['all_pass'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
