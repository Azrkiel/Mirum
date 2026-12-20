"""Mutation check for the J1 intent check: each planted bug must make its test suite fail.

    PYTHONPATH=backend python scripts/verify_intent_mutations.py [--out FILE]

Each mutant is a one-line source change; the original bytes are restored after every run.
A mutant that survives is reported. 'no_finite_check' is an equivalent mutant (NaN and
infinity already fail ``abs(m - s) <= tol``), listed so the report says so explicitly.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INTENT = ROOT / 'backend' / 'verification' / 'intent_check.py'
READERS = ROOT / 'backend' / 'verification' / 'step_readers.py'
TESTS = ['backend/tests/test_intent_check.py']
MUTANTS = {
    'tolerance_doubled': (INTENT, 'REL_TOL = 1e-3', 'REL_TOL = 2e-3', False),
    'exact_count_as_at_least': (INTENT, 'ok_count = (len(hits) == need) if exact', 'ok_count = (len(hits) >= need) if exact',
                                False),
    'slip_hint_one_direction': (INTENT, "'unit_slip_25_4': (25.4, 1 / 25.4)", "'unit_slip_25_4': (25.4,)", False),
    'unavailable_ignored': (INTENT, "    elif 'unavailable' in states:", '    elif False:', False),
    'agreement_tolerance_loosened': (INTENT, 'AGREE_VOLUME_REL = 1e-6', 'AGREE_VOLUME_REL = 1e-5', False),
    'outer_cylinders_as_holes': (READERS, "if not cyl.get('inward')", 'if False', False),
    'half_cylinder_as_hole': (READERS, 'if angular_union([c[\'u_range\'] for c in group]) >= TWO_PI - ANGLE_TOL:',
                              'if angular_union([c[\'u_range\'] for c in group]) >= 3.0:', False),
    'no_finite_check': (INTENT, 'return math.isfinite(measured) and abs(measured - stated) <= tolerance(stated)',
                        'return abs(measured - stated) <= tolerance(stated)', True),
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    results = {}
    for name, (path, old, new, equivalent) in MUTANTS.items():
        original = path.read_bytes()
        text = original.decode()
        if text.count(old) != 1:
            results[name] = dict(applied=False)
            continue
        try:
            path.write_text(text.replace(old, new), encoding='utf-8')
            rc = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-x', '-p', 'no:cacheprovider', *TESTS],
                                cwd=ROOT, capture_output=True, text=True).returncode
        finally:
            path.write_bytes(original)
        results[name] = dict(applied=True, killed=rc != 0, equivalent=equivalent)
    ok = all(r.get('applied') and (r['killed'] or r['equivalent']) for r in results.values())
    report = dict(check='intent_mutations', all_pass=ok, mutants=results)
    if args.out:
        args.out.write_text(json.dumps(report, sort_keys=True, indent=2) + '\n', encoding='utf-8')
    for name, r in results.items():
        print(name, r)
    print('all_pass', ok)
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
