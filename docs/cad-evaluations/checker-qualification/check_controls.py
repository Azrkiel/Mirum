"""Run from a clean checkout root in the pinned Linux native image. No product writes."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import time


def check(step, expected, baseline, receipt, audit):
    original = json.loads(baseline.read_bytes())
    row = json.loads(receipt.read_bytes())
    digest = row.pop('receipt_sha256')
    actual = sha256(step.read_bytes()).hexdigest()
    canonical = sha256(json.dumps(row, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    if not (audit['receipt_sha256'] == digest == canonical and
            audit['step_sha256'] == actual == row['binding']['step_sha256'] == original['binding']['step_sha256'] and
            expected == row['status'] == original['status'] == audit['status'] and
            row['measurement'] == original['measurement'] and
            audit == dict(row['measurement'], step_sha256=actual, receipt_sha256=digest)):
        raise ValueError('control mismatch; retain the outputs for review')
    return dict(status=expected, step_sha256=actual, receipt_sha256=digest,
                file_sha256=sha256(receipt.read_bytes()).hexdigest(), measurement=row['measurement'])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    parser.add_argument('--audit-existing', type=Path)
    args = parser.parse_args()
    root = Path.cwd()
    sys.path.insert(0, str(root))
    from tools.wide_beam_fea.test_committed_controls import ARCHIVE, CONTROLS
    args.output.mkdir(exist_ok=False)
    command = [sys.executable, '-m', 'cad_evaluations.wide_beam']
    failures = []
    for name, step, _, expected in CONTROLS:
        folder = (args.audit_existing or args.output) / name
        receipt = folder / 'receipt.json'
        start = time.monotonic()
        try:
            if not args.audit_existing:
                with (args.output / (name + '.score')).open('xb') as stream:
                    subprocess.run(command + ['score', step, folder.resolve()], cwd=root/'backend', stdout=stream, check=True)
            raw = subprocess.check_output(command + ['verify', step, receipt.resolve(), '--artifacts', folder.resolve()], cwd=root/'backend')
            (args.output / (name + '.audit')).write_bytes(raw)
            row = check(step, expected, ARCHIVE/(name + '.json'), receipt, json.loads(raw))
        except Exception as exc:
            row = dict(error=str(exc))
            failures.append(name)
        row.update(control=name, elapsed_s=time.monotonic()-start, existing=bool(args.audit_existing))
        (args.output / (name + '.json')).write_text(json.dumps(row, indent=2) + '\n')
        print(name, row.get('status', row.get('error')), flush=True)
    return int(bool(failures))


if __name__ == '__main__':
    raise SystemExit(main())
