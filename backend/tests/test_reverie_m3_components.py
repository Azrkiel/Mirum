"""Reverie 0.4, phase M3 (components): typed pure templates expanded at compile time (pure: no OCP).

Rules pinned here:

* ``component name(p: type, ...) { items }`` comes before the design; ``use name inst { p = v; }`` expands it;
* a component sees only its parameters and its own items, may use only components declared above it, and has no
  ``require`` block (MEL-C006 / MEL-C027); a call chain deeper than 8 is MEL-R007 with no partial IR;
* every argument is a keyword: unknown MEL-C003, missing MEL-C004, duplicate MEL-C005; value arguments are checked
  against their declared type in the caller's scope (MEL-C010 / MEL-C012); solid arguments are lent by name;
* an instance's items are named ``inst__item``; the caller reads ``inst.item`` (a bare instance is MEL-C007, an
  unknown export MEL-C008); ``__`` is reserved in 0.4 names (MEL-C027), an expanded name over 64 is MEL-R008;
* a program with components compiles to the same IR (spans and versions aside) as its longhand 0.3 form;
* compiling twice, or in another process, gives the same IR and work units; the rechecker agrees;
* 0.3 programs move to 0.4 with an empty semantic diff; 0.2 and 0.3 are unchanged;
* the M3 corpus is frozen (its hash is pinned in scripts/mel_m3.py).

The full gate is ``scripts/mel_m3.py all`` (CI job ``mel-m3``).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

import mirum_recheck
from engineering.language.diagnostics import ReverieError
from engineering.language.formatter import format_source
from engineering.language.migrate import migrate_v0_3_to_v0_4
from engineering.language.semantic import compile_construction, compile_source
from engineering.program.certificate import certificate
from engineering.program.source_map import source_map

ROOT = Path(__file__).resolve().parents[2]
SK = ('  sketch s { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", 40 mm, '
      '"horizontal"], ["line", "vertical", "dv", 20 mm], ["line", "horizontal", "u", 0 mm], ["close"]]; }\n'
      '  extrude plate { profile = s; distance = 10 mm; }\n')
BOSS = ('component boss(r: length, h: length) {\n'
        '  sketch c { plane = "XY"; offset = 10 mm; profile = [["circle", 0 mm, 0 mm, r]]; }\n'
        '  extrude body { profile = c; distance = h; }\n'
        '}\n')
USE = '  use boss b { r = 3 mm; h = 4 mm; }\n'
JOIN = '  boolean out { operation = "union"; target = plate; tool = b.body; }\n'


def _m3():
    spec = importlib.util.spec_from_file_location('mel_m3', ROOT / 'scripts/mel_m3.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _src(comps: str, body: str, version: str = '0.4') -> bytes:
    return f'language mirum "{version}";\n{comps}design t {{\n{SK}{body}}}\n'.encode()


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


def test_use_expands_to_scoped_steps_and_matches_the_longhand():
    src = _src(BOSS, USE + JOIN)
    c = compile_construction(src)
    ir = json.loads(c.ir_bytes)
    assert [s['id'] for s in ir['construction']['steps']] == ['s', 'plate', 'b__c', 'b__body', 'out']
    assert ir['language_version'] == '0.4'
    long = ('  let b__r = 3 mm;\n  let b__h = 4 mm;\n'
            '  sketch b__c { plane = "XY"; offset = 10 mm; profile = [["circle", 0 mm, 0 mm, b__r]]; }\n'
            '  extrude b__body { profile = b__c; distance = b__h; }\n'
            '  boolean out { operation = "union"; target = plate; tool = b__body; }\n')
    lc = compile_construction(_src('', long, '0.3'))
    m3 = _m3()
    assert m3.semantic(c.ir_bytes) == m3.semantic(lc.ir_bytes)
    _agrees(src)


def test_repeat_compiles_give_the_same_ir_and_work_units():
    src = _src(BOSS, USE + JOIN)
    a, b = compile_construction(src), compile_construction(src)
    assert a.ir_bytes == b.ir_bytes and a.work_units == b.work_units


@pytest.mark.parametrize('comps, body, code, at', [
    (BOSS, '  use bos b { r = 3 mm; h = 4 mm; }\n', 'MEL-C006', (9, 7)),
    (BOSS, '  use boss b { r = 3 mm; }\n', 'MEL-C004', (9, 12)),
    (BOSS, '  use boss b { r = 3 mm; h = 4 mm; q = 1 mm; }\n', 'MEL-C003', (9, 36)),
    (BOSS, '  use boss b { r = 3 kg; h = 4 mm; }\n', 'MEL-C010', (9, 20)),
    (BOSS, USE + '  boolean out { operation = "union"; target = plate; tool = b.cap; }\n', 'MEL-C008', (10, 61)),
    (BOSS, USE + '  boolean out { operation = "union"; target = plate; tool = b; }\n', 'MEL-C007', (10, 61)),
    ('component k(r: length) {\n  use k x { r = r; }\n}\n', '  use k a { r = 1 mm; }\n', 'MEL-C006', (3, 7)),
    ('component k(r: length) {\n  extrude e { profile = s; distance = r; }\n}\n', '  use k a { r = 1 mm; }\n',
     'MEL-C006', (3, 25)),
    ('component k(r: length) {\n  let q = r;\n  require { mass_max = 1 kg; }\n}\n', '', 'MEL-C027', (4, 3)),
    ('component k(n: count) {\n  let q = n;\n}\n', '  use k a { n = 5 / 2; }\n', 'MEL-C012', (8, 17)),
    ('', '  extrude a__b { profile = s; distance = 1 mm; }\n', 'MEL-C027', (5, 11)),
])
def test_seeded_component_faults_are_refused_where_they_are(comps, body, code, at):
    src = _src(comps, body)
    assert _refused(src) == (code, at)
    _agrees(src)


def test_call_depth_nine_is_refused_with_no_ir():
    comps = 'component c0(r: length) {\n  let q = r;\n}\n'
    for i in range(1, 9):
        comps += f'component c{i}(r: length) {{\n  use c{i - 1} x {{ r = r; }}\n}}\n'
    code, _ = _refused(_src(comps, '  use c8 top { r = 1 mm; }\n'))
    assert code == 'MEL-R007'
    assert compile_construction(_src(comps, '  use c7 top { r = 1 mm; }\n')).ir_bytes  # depth 8 is allowed


def test_instance_names_do_not_move_when_another_call_changes():
    two = (USE + '  use boss d { r = 2 mm; h = 5 mm; }\n' + JOIN
           + '  boolean out2 { operation = "union"; target = out; tool = d.body; }\n')
    a = json.loads(compile_construction(_src(BOSS, two)).ir_bytes)['construction']['steps']
    b = json.loads(compile_construction(_src(BOSS, two.replace('r = 2 mm', 'r = 7 mm'))).ir_bytes)
    b = b['construction']['steps']
    assert [s['id'] for s in a] == [s['id'] for s in b]
    assert [s for s in a if not s['id'].startswith('d__')] == [s for s in b if not s['id'].startswith('d__')]
    assert [s for s in a if s['id'].startswith('d__')] != [s for s in b if s['id'].startswith('d__')]


def test_formatter_round_trips_components():
    src = _src(BOSS, USE + JOIN).decode()
    once = format_source(src.encode())
    assert format_source(once.encode()) == once


def test_capability_designs_have_no_components():
    with pytest.raises(ReverieError) as err:
        compile_source(b'language mirum "0.4";\n' + BOSS.encode() + b'design t {\n  plane = "XY";\n}\n')
    assert err.value.diagnostic.code == 'MEL-C027'


def test_migration_from_0_3_is_clean():
    src = _src('', '', '0.3')
    assert migrate_v0_3_to_v0_4(src)['status'] == 'clean'


def test_the_m3_corpus_is_frozen():
    m3 = _m3()
    data = (ROOT / 'backend/tests/fixtures/m3/corpus.json').read_bytes()
    assert hashlib.sha256(data).hexdigest() == m3.FROZEN_CORPUS_SHA256
