"""Reverie R1 (Reverie 0.3 arithmetic): operator obligations decided exactly (pure: no OCP).

Rules pinned here:

* Reverie 0.3 adds + - * / ( ) and sqrt; 0.2 sources still tokenize, parse and compile exactly as before;
* a divisor that is exactly zero and a sqrt argument that is exactly negative are refused with MEL-C024 at the
  divisor or the argument; a non-finite binary64 result is refused with MEL-C024 at the operation;
* a sign the compiler cannot decide is refused with MEL-C026, never passed;
* a folded field value outside its limits is refused with MEL-C012, a dimension mismatch with MEL-C010;
* every operator obligation is listed in the certificate, and the independent rechecker agrees with the compiler;
* the formatter round-trips 0.3 sources;
* the R1 corpus is frozen (its hash is pinned in scripts/mel_r1.py).

The full gate is ``scripts/mel_r1.py all`` (CI job ``mel-r1``; the Windows job runs ``verdicts``).
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

import mirum_recheck
from engineering.language.diagnostics import ReverieError
from engineering.language.formatter import format_source
from engineering.language.lexer import tokenize_v0_2, tokenize_v0_3
from engineering.language.parser import parse_v0_2, parse_v0_3
from engineering.language.semantic import compile_construction
from engineering.program.certificate import certificate
from engineering.program.source_map import source_map

ROOT = Path(__file__).resolve().parents[2]

BASE = '''language mirum "0.3";
design t {
  let w = 100 mm / 4 + 2 * 5 mm;
  let a = sqrt(w * w + 9 mm * 9 mm);
  sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, a / 2]]; }
  extrude body { profile = s; distance = DIST; }
  require { mass_max = 2 kg * 0.5; density = 2700 kg_per_m3 + 100 kg_per_m3; envelope = [w * 3, w * 3, 100 mm]; }
}
'''


def _script():
    spec = importlib.util.spec_from_file_location('mel_r1', ROOT / 'scripts' / 'mel_r1.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _src(distance: str) -> bytes:
    return BASE.replace('DIST', distance).encode()


def _refusal(distance: str):
    with pytest.raises(ReverieError) as err:
        compile_construction(_src(distance))
    d = err.value.diagnostic
    return d.code, (d.span.start.line, d.span.start.column)


def test_corpus_is_frozen():
    s = _script()
    payload = s._frozen()
    rows = next(v for v in payload.values() if isinstance(v, list))
    assert len(rows) >= 300


def test_v0_3_tokens_and_v0_2_unchanged():
    toks = [t.text for t in tokenize_v0_3(b'language mirum "0.3"; let x = sqrt(2) * (1 mm + 2 mm) / 3;')[0]]
    for t in ('sqrt', '*', '(', '+', '/', ')'):
        assert t in toks
    with pytest.raises(ReverieError):
        tokenize_v0_2(b'language mirum "0.2"; design d { let x = 1 mm + 2 mm; }')


def test_v0_2_source_rejects_arithmetic_and_parses_as_before():
    for one in sorted((ROOT / 'backend/tests/fixtures/r5/requirements').glob('*.mir')):
        data = one.read_bytes()
        assert data.startswith(b'language mirum "0.2"')
        assert parse_v0_2(data) is not None
        with pytest.raises(ReverieError):
            parse_v0_3(data)  # a 0.2 header is not a 0.3 program


@pytest.mark.parametrize('distance, rule', [
    ('w - 5 mm', None),
    ('w * w / w', None),
    ('-(2 mm) + w', None),
    ('10 mm / (sqrt(2) - 1)', None),
])
def test_valid_expressions_compile_and_recheck(distance, rule):
    src = _src(distance)
    compiled = compile_construction(src)
    smap = source_map(src)
    cert = certificate(compiled, smap)
    ops = [o for o in cert['obligations'] if o['id'].startswith('op.')]
    assert ops, 'every operator adds an obligation'
    assert {o['rule'] for o in ops} <= {'nonzero', 'nonnegative', 'finite'}
    assert all(o['discharged'] == 'evaluated' for o in ops)
    report = mirum_recheck.recheck(smap, ir_bytes=compiled.ir_bytes, certificate=cert, source=src)
    assert report['agree'], report['differences']
    ir = json.loads(compiled.ir_bytes)
    assert ir['language_version'] == '0.3'


@pytest.mark.parametrize('distance, code, at', [
    ('10 mm / (0.1 + 0.2 - 0.3)', 'MEL-C024', (6, 50)),            # exactly zero divisor, at the divisor
    ('sqrt(4 mm * 1 mm - 5 mm * 1 mm)', 'MEL-C024', (6, 47)),      # exactly negative argument, at the argument
    ('1e300 mm * 1e300 / 1 mm', 'MEL-C024', (6, 42)),              # overflow, at the operation
    ('10 mm / (sqrt(2) * sqrt(2) - 2)', 'MEL-C026', (6, 50)),      # undecided sign, at the undecided divisor
    ('5 mm - 5 mm', 'MEL-C012', None),                             # folded value out of range
    ('(1 mm + 2 kg)', 'MEL-C010', None),                           # dimensions differ
])
def test_refusals_have_code_and_span_and_rechecker_agrees(distance, code, at):
    got_code, got_at = _refusal(distance)
    assert got_code == code
    if at is not None:
        assert got_at == at
    src = _src(distance)
    report = mirum_recheck.recheck(source_map(src), ir_bytes=None, compiler_code=got_code, source=src)
    assert report['agree'], report.get('differences')
    assert report['decision'].get('rechecker_code') == code


def test_formatter_round_trips_v0_3():
    src = _src('-(2 mm) + w * (3 - 1) / sqrt(4)')
    once = format_source(src)
    assert format_source(once) == once
    assert parse_v0_3(once.encode()) == parse_v0_3(src)


def test_depth_cap_refuses_with_r004():
    deep = '(' * 40 + '1 mm' + ')' * 40
    with pytest.raises(ReverieError) as err:
        compile_construction(_src(deep))
    assert err.value.diagnostic.code == 'MEL-R004'
