"""Reverie R5 for 0.2 designs: certificates completed with real builds. Needs OCP: runs in the CAD gate image.

Rules pinned here: for a passing, a failing and a not-evaluated requirement design, the certificate records the
worker's verdicts and the measurement record's hash, the rechecker recomputes the same verdicts and agrees, and
the reported level is L2, L1 (blocked by the failed requirement) and L1 (blocked by the requirement that is not
evaluated). The whole requirement corpus is built by ``scripts/mel_r5.py all`` (CI job ``mel-r5``).
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

pytest.importorskip('OCP')

import mirum_recheck  # noqa: E402
from engineering.language.semantic import compile_construction  # noqa: E402
from engineering.program.adapters.occt import OcctConstructAdapter  # noqa: E402
from engineering.program.certificate import certificate  # noqa: E402
from engineering.program.source_map import source_map  # noqa: E402

REQ = Path(__file__).parent / 'fixtures' / 'r5' / 'requirements'


@pytest.mark.parametrize('name,states,level,blocked', [
    ('pos_all_pass.mir', {'require.mass_max': 'passed', 'require.envelope': 'passed',
                          'require.clearance': 'passed'}, 'L2', None),
    ('pos_clearance_fail.mir', {'require.clearance': 'failed'}, 'L1', 'requirement:require.clearance'),
    ('pos_min_wall.mir', {'require.min_wall': 'not_evaluated'}, 'L1', 'requirement:require.min_wall'),
])
def test_built_certificate_is_rechecked(name, states, level, blocked):
    src = (REQ / name).read_bytes()
    c = compile_construction(src)
    smap = source_map(src)
    with tempfile.TemporaryDirectory() as out:
        b = OcctConstructAdapter(timeout_s=120).build_sync(c.ir, Path(out))
    assert b.ok
    m = {'ok': True, 'measured': dict(b.measured), 'reread': dict(b.reread),
         'predicates': [dict(p) for p in b.predicates], 'step_sha256': b.step_sha256}
    cert = certificate(c, smap, measurement=m)
    assert {p['id']: p['state'] for p in cert['predicates']} == states
    assert cert['level'] == {'reported': level, 'blocked_by': blocked, 'gates': False}
    assert cert['measurement']['ok'] is True and len(cert['measurement']['sha256']) == 64
    r = mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=cert, measurement=m, source=src)
    assert r['agree'], r['differences']
    assert {v['id']: v['state'] for v in r['verdicts']} == states
    assert r['level']['reported'] == level
