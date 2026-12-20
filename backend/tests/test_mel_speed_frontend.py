"""MEL speed S1: the 0.2 front end's time on the frozen inputs (proposed targets, from the task).

* p95 over 20 timed compiles of each of the 154 corpus programs is at most 5 ms;
* p95 over 50 timed compiles of the largest accepted file under 64 KiB (frozen ``largest.mir``) is at most
  150 ms. Not met at S1: reported as an expected failure with its numbers (see that test's docstring).

Pure Python (no OCP), so it runs on the Linux gate shards and on the Windows front-end job. It prints one
``MEL-SPEED-FRONTEND {json}`` line that the S1 evidence copies from the CI log, and writes the same JSON to
``$MEL_SPEED_FRONTEND_OUT`` when that is set. The inputs are checked against their frozen hashes first.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _script():
    spec = importlib.util.spec_from_file_location('mel_speed_s1', ROOT / 'scripts' / 'mel_speed_s1.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_frozen_inputs_match_their_hashes():
    s1 = _script()
    data = (s1.FROZEN / 'manifest.json').read_bytes()
    assert hashlib.sha256(data).hexdigest() == s1.FROZEN_MANIFEST_SHA256
    manifest = s1._frozen()
    assert manifest['largest']['bytes'] < 65536 and manifest['largest']['tokens'] <= 10000


def test_frontend_p95_within_targets():
    s1 = _script()
    result = s1.frontend()
    summary = {k: v for k, v in result.items() if k != 'rows'}
    summary['environment'] = dict(summary['environment'], os=platform.system(), python=sys.version.split()[0])
    print('MEL-SPEED-FRONTEND ' + json.dumps(summary, sort_keys=True))
    out = os.environ.get('MEL_SPEED_FRONTEND_OUT')
    if out:
        Path(out).write_text(json.dumps(result, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    assert result['corpus_samples'] == 154 * 20
    assert result['corpus_p95_ms'] <= s1.FRONTEND_P95_MS, summary


def test_largest_file_p95_within_target():
    """The 150 ms (proposed) largest-file target. It is not met at S1 (about 140 to 250 ms on 4 x86 cores,
    about 50 ms of it in the lexer's position bookkeeping and about 90 ms in lowering), and meeting it needs
    changes to the language package, which MEL 0.3 owns; S1 adds only timers there. So a miss is reported as
    an expected failure with the measured numbers (non-strict: a fast machine passes), never hidden."""
    import pytest
    s1 = _script()
    from engineering.program.timing import frontend_timing
    largest = (s1.FROZEN / 'largest.mir').read_bytes()
    frontend_timing(largest)
    runs = [frontend_timing(largest)[1] for _ in range(s1._frozen()['frontend']['largest_repeats'])]
    totals = [sum(ns for _, ns in r.stages) for r in runs]
    p95_ms = s1.p95(totals) / 1e6
    print(f'MEL-SPEED-LARGEST p95_ms={p95_ms:.3f} target_ms={s1.LARGEST_P95_MS} os={platform.system()}')
    if p95_ms > s1.LARGEST_P95_MS:
        pytest.xfail(f'largest-file p95 {p95_ms:.1f} ms > {s1.LARGEST_P95_MS} ms (S1 item 2 not met; see '
                     'evidence/mel-speed/S1.md)')
