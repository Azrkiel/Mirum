"""GET-free historical audit. Supply the private product-session directory, read-only.

Pins are SHA-256 of the Git blobs' contents from evidence commit 5b4f735.
Only the four historical attempts are admissible, never new candidates.
"""
from hashlib import sha256
from pathlib import Path
import argparse
import json
from types import ModuleType

BASE = Path(__file__).resolve().parent
REGISTER = '70db549a165cb0c6921dd64bebda995601474a39d647fa16f1c1237265dfa573'
EXTRACTOR = 'fecb736ab063824866e3fb6fa4735581a6e73576430dfb91bb9dcd6a4f76f1a6'
PROGRAM = 'cb9e2ce76a904f02b2b6dd875e732a9a'


def check_attempt_pin(attempt, pin):
    for key, value in pin.items():
        # Elapsed time is SQLite-derived release telemetry, not a terminal API field.
        if key not in ('raw_reconstruction', 'attempt_elapsed_s') and (key not in attempt or attempt[key] != value):
            raise ValueError(f'historical attempt mismatch: {key}')


def pinned_bytes(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f'pinned input mismatch: {path.name}')
    return data


def audit(root):
    pins = json.loads(pinned_bytes(BASE / 'raw-reconstruction.json', REGISTER))
    source = BASE / 'extract_session.py'
    verified = pinned_bytes(source, EXTRACTOR)
    extract_session = ModuleType('verified_historical_extractor')
    extract_session.__file__ = str(source)
    exec(compile(verified, str(source), 'exec'), extract_session.__dict__)
    if json.loads((root / 'program.json').read_bytes())['program_id'] != PROGRAM:
        raise ValueError('program mismatch')
    results = []
    # The original extractor uses a module-local path. Restore it for other callers.
    original = extract_session.root
    try:
        extract_session.root = root
        for pin in pins:
            raw = pin['raw_reconstruction']
            case = raw['control']
            state = json.loads((root / (case + '-terminal.json')).read_bytes())
            rev = state['revision']
            if (rev['program_id'], rev['revision_id']) != (PROGRAM, pin['revision_id']):
                raise ValueError('terminal revision mismatch')
            row, = state['wide_beam']['attempts']
            check_attempt_pin(row, pin)
            archive = root / 'engineering/wide-beam-study/archive' / pin['attempt_id']
            receipt = json.loads(pinned_bytes(archive / 'receipt.json', raw['hashes']['receipt.json']))
            digest = receipt.pop('receipt_sha256')
            canonical = json.dumps(receipt, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
            if not (sha256(canonical).hexdigest() == digest == pin['receipt_sha256'] and
                    receipt['binding']['step_sha256'] == pin['step_sha256'] and receipt['status'] == pin['verdict']):
                raise ValueError('receipt binding mismatch')
            for name, expected in raw['hashes'].items():
                pinned_bytes(archive / name, expected)
            actual = extract_session.calc(case, pin['selected_mm'])
            if not actual['passed'] or actual['manifest_ref'] != pin['archive_manifest_sha256']:
                raise ValueError('reference reconstruction mismatch')
            results.append(dict(attempt_id=pin['attempt_id'], job_id=pin['job_id'], revision_id=rev['revision_id'],
                                verdict=receipt['status'], raw_reconstruction=actual))
    finally:
        extract_session.root = original
    return results


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('session', type=Path)
    print(json.dumps(audit(cli.parse_args().session), indent=2, allow_nan=False))
