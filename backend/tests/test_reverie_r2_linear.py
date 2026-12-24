"""Reverie R2 (Reverie 0.3 linear solids): every built solid is moved exactly once or is the output (pure: no OCP).

Rules pinned here:

* a consuming field (boolean target and tool; fillet, chamfer, shell and pattern target) moves its solid, and a
  second move is MEL-C022 at the second use; a solid neither moved nor last is MEL-C023 at its name;
* selector reads, name aliases and copy sources borrow; a name alias of a whole solid names the same body;
* ``copy b { source = a; }`` adds no IR step and no geometry, and must come before ``a`` is moved;
* 0.2 files are unchanged (double use and dead bodies still compile in 0.2);
* the certificate lists one ``linear`` obligation per solid, and the independent rechecker agrees;
* ``reverie migrate`` reports clean files with an empty semantic diff and names every body it refuses;
* the R2 corpus is frozen (its hash is pinned in scripts/mel_r2.py).

The full gate is ``scripts/mel_r2.py all`` (CI job ``mel-r2``).
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

import mirum_recheck
from engineering.language.diagnostics import ReverieError
from engineering.language.formatter import format_source
from engineering.language.migrate import migrate_v0_2_to_v0_3
from engineering.language.semantic import compile_construction
from engineering.program.certificate import certificate, step_content_hashes
from engineering.program.source_map import source_map

ROOT = Path(__file__).resolve().parents[2]
SK = ('  sketch s { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", 40 mm, '
      '"horizontal"], ["line", "vertical", "dv", 20 mm], ["line", "horizontal", "u", 0 mm], ["close"]]; }\n')


def _src(body: str, version: str = '0.3') -> bytes:
    return f'language mirum "{version}";\ndesign t {{\n{SK}{body}}}\n'.encode()


def _ext(name: str, d: int = 10) -> str:
    return f'  extrude {name} {{ profile = s; distance = {d} mm; }}\n'


def _refused(src: bytes):
    with pytest.raises(ReverieError) as err:
        compile_construction(src)
    d = err.value.diagnostic
    return d.code, (d.span.start.line, d.span.start.column)


def _agrees(src: bytes) -> None:
    smap = source_map(src)
    try:
        c = compile_construction(src)
    except ReverieError as exc:
        r = mirum_recheck.recheck(smap, ir_bytes=None, compiler_code=exc.diagnostic.code, source=src)
    else:
        r = mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=certificate(c, smap), source=src)
    assert r['agree'], r.get('differences')


DOUBLE = _ext('a') + _ext('b', 20) + _ext('c', 30) + \
    '  boolean u { operation = "subtract"; target = a; tool = b; }\n' + \
    '  boolean v { operation = "subtract"; target = c; tool = b; }\n' + \
    '  boolean w { operation = "union"; target = u; tool = v; }\n'
DEAD = _ext('a') + _ext('b', 20) + '  fillet f { target = a; edges = [a.side_edges]; radius = 1 mm; }\n'


def _script():
    spec = importlib.util.spec_from_file_location('mel_r2', ROOT / 'scripts' / 'mel_r2.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_corpus_is_frozen():
    s = _script()
    payload = s._frozen()
    assert payload['count'] == len(payload['rows']) >= 6 * 20
    for field in s.FIELDS:
        rows = [r for r in payload['rows'] if r['field'] == field]
        assert sum(r['category'] == 'positive' for r in rows) >= 10
        assert sum(r['category'] == 'double_use' for r in rows) >= 10


def test_double_use_is_c022_at_the_second_use_and_0_2_is_unchanged():
    assert _refused(_src(DOUBLE)) == ('MEL-C022', (8, 58))
    compile_construction(_src(DOUBLE, '0.2'))  # 0.2 keeps compiling it
    _agrees(_src(DOUBLE))


def test_dead_body_is_c023_at_its_name_and_0_2_is_unchanged():
    assert _refused(_src(DEAD)) == ('MEL-C023', (5, 11))
    compile_construction(_src(DEAD, '0.2'))
    _agrees(_src(DEAD))


def test_selectors_borrow_and_aliases_move_the_same_body():
    ok = _ext('a') + _ext('b', 20) + '  name n = b;\n' + \
        '  boolean u { operation = "union"; target = a; tool = n; }\n' + \
        '  fillet f { target = u; edges = [a.side_edges, b.side_edges]; radius = 1 mm; }\n'
    compile_construction(_src(ok))
    _agrees(_src(ok))
    bad = ok + '  boolean z { operation = "union"; target = f; tool = b; }\n'
    assert _refused(_src(bad))[0] == 'MEL-C022'
    _agrees(_src(bad))


def test_copy_adds_no_ir_step_and_no_geometry():
    with_copy = _ext('a') + _ext('b', 20) + _ext('c', 30) + '  copy b2 { source = b; }\n' + \
        '  boolean u { operation = "subtract"; target = a; tool = b; }\n' + \
        '  boolean v { operation = "subtract"; target = c; tool = b2; }\n' + \
        '  boolean w { operation = "union"; target = u; tool = v; }\n'
    c = compile_construction(_src(with_copy))
    plain = compile_construction(_src(DOUBLE, '0.2'))
    assert [s.id for s in c.ir.construction.steps] == [s.id for s in plain.ir.construction.steps]
    assert step_content_hashes(c.ir)['w'] == step_content_hashes(plain.ir)['w']
    cert = certificate(c, source_map(_src(with_copy)))
    linear = {o['id']: o['value'] for o in cert['obligations'] if o['rule'] == 'linear'}
    assert linear == {'design.linear.a': 'u', 'design.linear.b': 'u', 'design.linear.c': 'v',
                      'design.linear.b2': 'v', 'design.linear.u': 'w', 'design.linear.v': 'w',
                      'design.linear.w': 'output'}
    assert all(o['holds'] and o['source'] == 'fresh' for o in cert['obligations'] if o['rule'] == 'linear')
    _agrees(_src(with_copy))
    once = format_source(_src(with_copy))
    assert 'copy b2 {\n    source = b;\n  }' in once and format_source(once) == once


def test_copy_after_move_is_c022_at_the_source_and_copy_is_0_3_only():
    late = _ext('a') + _ext('b', 20) + '  boolean u { operation = "union"; target = a; tool = b; }\n' + \
        '  copy b2 { source = b; }\n'
    assert _refused(_src(late)) == ('MEL-C022', (7, 22))
    _agrees(_src(late))
    assert _refused(_src(_ext('a') + '  copy a2 { source = a; }\n', '0.2'))[0] == 'MEL-C002'


def test_migrate_clean_and_refused_reports():
    clean = migrate_v0_2_to_v0_3(_src(_ext('a') + _ext('b', 20) +
                                      '  boolean u { operation = "union"; target = a; tool = b; }\n', '0.2'))
    assert clean['status'] == 'clean' and clean['semantic_diff'] == [] and clean['source'].startswith(
        b'language mirum "0.3";')
    both = migrate_v0_2_to_v0_3(_src(DOUBLE + _ext('d', 40) + '  boolean x { operation = "union"; target = w; '
                                     'tool = a; }\n', '0.2'))
    assert both['status'] == 'refused'
    assert [(b['code'], b['body']) for b in both['refused_bodies']] == [('MEL-C022', 'b'), ('MEL-C022', 'a'),
                                                                         ('MEL-C023', 'd')]
    with pytest.raises(ValueError):
        migrate_v0_2_to_v0_3(_src(_ext('a')))  # already 0.3


def test_r1_and_r2_obligations_are_both_listed():
    src = _src(_ext('a') + '  extrude b { profile = s; distance = 30 mm / 2; }\n'
               '  boolean u { operation = "union"; target = a; tool = b; }\n')
    cert = certificate(compile_construction(src), source_map(src))
    rules = [o['rule'] for o in cert['obligations']]
    assert rules.count('linear') == 3 and 'nonzero' in rules
    assert rules.index('nonzero') < rules.index('linear') < rules.index('le:2000')
    assert json.dumps(cert)  # serialisable
