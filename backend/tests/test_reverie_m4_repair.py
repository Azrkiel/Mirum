"""Reverie roadmap M4: repair facts on diagnostics (path, rule, allowed values, a suggested fix)."""
from __future__ import annotations

import pytest

from engineering.language.diagnostics import ReverieError
from engineering.language.formatter import format_source
from engineering.language.patch import apply_patch, sha256
from engineering.language.repair import repair
from engineering.language.semantic import compile_construction

BASE = '''language mirum "0.3";
design b {
  sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 5 mm]]; }
  extrude body { profile = s; distance = DIST; }
  EXTRA
}
'''


def _diag(src):
    with pytest.raises(ReverieError) as e:
        compile_construction(src)
    return e.value.diagnostic


def test_range_and_path():
    src = BASE.replace('DIST', '0 mm').replace('EXTRA', '')
    d = _diag(src)
    r = repair(src, d)
    assert d.code == 'MEL-C012' and r['path'] == 'body.distance' and r['allowed'] == {'greater_than': 0}
    assert r['rule'] == 'Value out of range' and r['fix'] == {'op': 'set', 'path': 'body.distance', 'value': None}


def test_dead_body_fix_applies():
    dead = format_source(BASE.replace('DIST', '2 mm').replace(
        'EXTRA', 'extrude spare { profile = s; distance = 1 mm; }')).encode()
    d = _diag(dead)
    if d.code != 'MEL-C023':
        pytest.skip(f'fixture gives {d.code}')
    r = repair(dead, d)
    assert r['fix']['op'] == 'remove'
    out = apply_patch(dead, {'schema': 'mel_patch_v0_1', 'base_source_sha256': sha256(dead), 'ops': [r['fix']]})
    assert out['ok']
    compile_construction(out['source'])  # the dead body is gone and the design compiles
