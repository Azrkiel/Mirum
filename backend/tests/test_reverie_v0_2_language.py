"""Reverie 0.2 frontend and lowering: units, determinism, caps, requirements, formatter, fixtures (G5, G6, G9).

No geometry kernel is needed here; the OCCT tests are in test_reverie_v0_2_occt.py.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from engineering.language.diagnostics import ReverieError
from engineering.language.formatter import format_source
from engineering.language.lexer import tokenize_v0_2
from engineering.language.lower_construct import (DIMENSION_VECTORS, MAX_WORK_UNITS, UNITS_V0_2, convert_quantity,
                                                  convert_quantity_exact)
from engineering.language.parser import parse_v0_2, sniff_version
from engineering.language.semantic import compile_construction, compile_source
from engineering.program.ir_v0_2 import canonical_ir_bytes, load_program_v0_2_json
from tests.hypothesis_profiles import examples

ROOT = Path(__file__).resolve().parents[2]
FIX = Path(__file__).resolve().parent / 'fixtures' / 'mel_v0_2'

BOX = '''language mirum "0.2";
design part {
  let w = 40 mm;
  require {
    mass_max = 1 kg;
    density = 2700 kg_per_m3;
    envelope = [100 mm, 100 mm, 100 mm];
    min_wall = 2 mm;
  }
  sketch s {
    plane = "XY";
    offset = 0 mm;
    profile = [["start", 0 mm, 0 mm], ["line", "du", WIDTH, "horizontal"], ["line", "vertical", "dv", 20 mm], ["line", "horizontal", "u", 0 mm], ["close"]];
  }
  extrude block {
    profile = s;
    distance = HEIGHT;
  }
}
'''


def box(width='w', height='10 mm', **swap):
    text = BOX.replace('WIDTH', width).replace('HEIGHT', height)
    for a, b in swap.items():
        text = text.replace(a.replace('__', ' '), b)
    return text


def err(source) -> tuple[str, int, int]:
    with pytest.raises(ReverieError) as info:
        compile_construction(source)
    d = info.value.diagnostic
    return d.code, d.span.start.line, d.span.start.column


# ---------------------------------------------------------------- versions and design kinds

def test_header_selects_the_frontend():
    assert sniff_version(box()) == '0.2'
    assert sniff_version('// c\n  language mirum "0.1"; design x {}') == '0.1'
    assert sniff_version(b'\xff') is None


def test_capability_design_in_0_2_compiles_like_0_1():
    src01 = (ROOT / 'backend/engineering/fixtures/structural/cantilever.mir').read_text(encoding='utf-8')
    src02 = src01.replace('"0.1"', '"0.2"')
    a, b = compile_source(src01), compile_source(src02)
    assert a.ir.model_dump(exclude={'provenance'}) == b.ir.model_dump(exclude={'provenance'})
    assert a.semantic_sha256 == b.semantic_sha256 and b.language_version == '0.2'


def test_construction_design_refused_by_the_capability_interface():
    with pytest.raises(ReverieError) as info:
        compile_source(box())
    assert info.value.diagnostic.code == 'MEL-X001' and info.value.diagnostic.span.start.line == 3


def test_mixed_design_is_c001():
    assert err(box().replace('  let w = 40 mm;', '  capability = "x";\n  let w = 40 mm;'))[0] == 'MEL-C001'


# ---------------------------------------------------------------- units (dimension vectors)

def test_dimension_vectors_are_consistent_with_the_canonical_units():
    L, M = DIMENSION_VECTORS['length'], DIMENSION_VECTORS['mass']
    # density = M L^-3: the vector of kg / mm^3 is the vector sum M - 3 L (a homomorphism of exponents).
    assert DIMENSION_VECTORS['density'] == tuple(m - 3 * l for m, l in zip(M, L))
    assert DIMENSION_VECTORS['dimensionless'] == (0, 0, 0, 0, 0)
    # kg_per_m3 to kg_per_mm3: 1 m^3 = 10^9 mm^3, exactly the table factor.
    assert Decimal(UNITS_V0_2['kg_per_m3'][1]) == Decimal(1) / Decimal(1000) ** 3
    assert Decimal(UNITS_V0_2['g_per_cm3'][1]) == Decimal('0.001') / Decimal(10) ** 3


@settings(max_examples=examples(200))
@given(digits=st.integers(min_value=-10 ** 12, max_value=10 ** 12), scale=st.integers(min_value=0, max_value=6),
       unit=st.sampled_from(sorted(UNITS_V0_2)))
def test_each_literal_converts_once(digits, scale, unit):
    """The binary64 value is the exact decimal product rounded once (never a product of rounded values)."""
    text = str(Decimal(digits).scaleb(-scale))
    if 'E' in text or len(text) > 32:
        return
    dim, factor, offset = UNITS_V0_2[unit]
    exact = Fraction(Decimal(text)) * Fraction(Decimal(factor)) + Fraction(Decimal(offset))
    assert convert_quantity_exact(text, unit) == (dim, exact)
    assert convert_quantity(text, unit) == (dim, float(exact))


def test_a_bare_number_is_dimensionless_and_slips_fail():
    assert err(box(height='25.4'))[0] == 'MEL-C010'
    assert err(box(width='1000'))[0] == 'MEL-C010'
    assert err(box(height='1 kg'))[0] == 'MEL-C010'
    assert err(box(height='1 rad'))[0] == 'MEL-C011'  # trigonometry units are left out of 0.2
    assert convert_quantity('2.5', None) == ('dimensionless', 2.5)


def test_units_scale_the_same_geometry():
    mm = compile_construction(box(width='40 mm', height='10 mm'))
    cm = compile_construction(box(width='4 cm', height='1 cm'))
    inch = compile_construction(box(width='1.5748031496062992126 in', height='10 mm'))
    assert mm.ir.construction == cm.ir.construction
    assert abs(inch.ir.construction.steps[0].args['segments'].items[0].items[3].value - 40.0) < 1e-12


# ---------------------------------------------------------------- determinism and hashes

def test_ir_bytes_are_a_function_of_the_source():
    a, b = compile_construction(box()), compile_construction(box().encode())
    assert a.ir_bytes == b.ir_bytes and a.ir_sha256 == b.ir_sha256
    assert load_program_v0_2_json(a.ir_bytes) == a.ir and canonical_ir_bytes(load_program_v0_2_json(a.ir_bytes)) \
        == a.ir_bytes


def test_ir_bytes_identical_in_a_fresh_interpreter_with_another_hash_seed():
    code = ('import sys,hashlib;from engineering.language.semantic import compile_construction as c;'
            'print(c(sys.stdin.read()).ir_sha256)')
    env = {**os.environ, 'PYTHONHASHSEED': '12345', 'PYTHONPATH': f'{ROOT}{os.pathsep}{ROOT / "backend"}'}
    out = subprocess.run([sys.executable, '-c', code], input=box(), capture_output=True, text=True, env=env,
                         check=True)
    assert out.stdout.strip() == compile_construction(box()).ir_sha256


def test_ir_numbers_are_shortest_round_trip():
    data = json.loads(compile_construction(box(width='0.1 mm')).ir_bytes)
    seg = data['construction']['steps'][0]['args']['segments']['items'][0]['items']
    assert seg[3]['value'] == 0.1 and '0.1' in compile_construction(box(width='0.1 mm')).ir_bytes.decode()


def test_fixed_requirements_hash_one_way():
    base = compile_construction(box())
    # Construction-only edits never change the fixed-requirements hash.
    for edit in (box(height='12 mm'), box(width='30 mm').replace('let w = 40 mm;', 'let w = 40 mm;'),
                 box().replace('design part', 'design other')):
        other = compile_construction(edit)
        assert other.fixed_requirements_sha256 == base.fixed_requirements_sha256
        assert other.ir_sha256 != base.ir_sha256 or edit == box()
    # Any requirement edit changes it.
    for edit in (box().replace('mass_max = 1 kg', 'mass_max = 2 kg'),
                 box().replace('min_wall = 2 mm', 'min_wall = 3 mm'),
                 box().replace('density = 2700 kg_per_m3', 'density = 7850 kg_per_m3')):
        assert compile_construction(edit).fixed_requirements_sha256 != base.fixed_requirements_sha256


def test_requirement_reads_a_let_and_construction_reads_the_requirement():
    src = box(height='require.min_wall').replace('min_wall = 2 mm', 'min_wall = wall').replace(
        '  let w = 40 mm;', '  let w = 40 mm;\n  let wall = 2 mm;')
    a = compile_construction(src)
    assert a.ir.construction.steps[1].args['distance'].value == 2.0
    b = compile_construction(src.replace('let wall = 2 mm', 'let wall = 3 mm'))
    assert b.fixed_requirements_sha256 != a.fixed_requirements_sha256  # the read let is covered
    assert [r.name for r in a.ir.check_plan.reads] == ['wall']


def test_requirements_never_read_construction():
    src = BOX.replace('WIDTH', 'w').replace('HEIGHT', '10 mm')
    moved = src.replace('  require {\n    mass_max = 1 kg;\n    density = 2700 kg_per_m3;\n    envelope = '
                        '[100 mm, 100 mm, 100 mm];\n    min_wall = 2 mm;\n  }\n', '')
    moved = moved.rstrip()[:-1] + '  require {\n    min_wall = block;\n  }\n}\n'
    assert err(moved)[0] == 'MEL-C019'
    assert err(src.replace('min_wall = 2 mm', 'min_wall = require.mass_max'))[0] == 'MEL-C006'


@pytest.mark.parametrize('edit,code', [
    (('mass_max = 1 kg;\n', ''), 'MEL-C018'),  # density without mass_max
    (('min_wall = 2 mm', 'min_wall = 2 kg'), 'MEL-C018'),
    (('min_wall = 2 mm', 'colour = "red"'), 'MEL-C018'),
    (('envelope = [100 mm, 100 mm, 100 mm]', 'envelope = [100 mm, 100 mm]'), 'MEL-C018'),
    (('min_wall = 2 mm', 'temperature = [300 K, 200 K]'), 'MEL-C018'),
])
def test_requirement_errors(edit, code):
    assert err(box().replace(*edit))[0] == code


def test_check_plan_predicates():
    src = box().replace('min_wall = 2 mm;', 'min_wall = 2 mm;\n    safety_factor = 2;\n    temperature = '
                        '[-20 degC, 80 degC];')
    plan = compile_construction(src).ir.check_plan
    kinds = {p.id: (p.kind, p.evaluation) for p in plan.predicates}
    assert kinds == {'require.mass_max': ('mass_le', 'measured'), 'require.envelope': ('envelope_le', 'measured'),
                     'require.min_wall': ('min_wall_ge', 'registered_analysis'),
                     'require.safety_factor': ('safety_factor_ge', 'registered_analysis'),
                     'require.temperature': ('temperature_range', 'registered_analysis')}
    temp = next(p for p in plan.predicates if p.kind == 'temperature_range')
    assert [q.value for q in temp.limit.items] == [253.15, 353.15]


# ---------------------------------------------------------------- caps (section 8)

def _steps(n: int) -> str:
    body = ['  sketch s {', '    plane = "XY";', '    offset = 0 mm;', '    profile = [["circle", 0 mm, 0 mm, 1 mm]];',
            '  }']
    body += [f'  extrude e{i} {{\n    profile = s;\n    distance = 1 mm;\n  }}' for i in range(n - 1)]
    return 'language mirum "0.2";\ndesign caps {\n' + '\n'.join(body) + '\n}\n'


def test_step_cap():
    code, _, _ = err(_steps(2001))
    assert code in ('MEL-R001', 'MEL-L022', 'MEL-L023', 'MEL-R005')
    # 2,000 steps fit the step cap but not the work units (110 each): the work-unit cap answers first.
    assert compile_construction(_steps(50)).ir.output == 'e48'


def test_work_unit_cap_is_additive():
    # sketch circle = 10 + 2^3 = 18; extrude = 100 + 10 = 110 each.
    for n in (2, 10, 40):
        assert compile_construction(_steps(n)).work_units == 18 + 110 * (n - 1)
    assert MAX_WORK_UNITS == 1_000_000


def test_sketch_work_units_are_charged_before_solving():
    pts = ', '.join(f'["line", "du", 1 mm, "dv", {1 if k % 2 else -1} mm]' for k in range(60))
    src = ('language mirum "0.2";\ndesign big {\n  sketch s {\n    plane = "XY";\n    offset = 0 mm;\n'
           f'    profile = [["start", 0 mm, 0 mm], {pts}, ["line", "u", 0 mm, "v", 50 mm], ["close"]];\n'
           '  }\n  extrude e {\n    profile = s;\n    distance = 1 mm;\n  }\n}\n')
    assert err(src)[0] == 'MEL-R005'  # (2 * 62)^3 = 1,906,624 > 1,000,000


def test_alias_and_nesting_caps():
    aliases = '\n'.join(f'  name a{i} = {"block" if i == 0 else f"a{i - 1}"};' for i in range(9))
    src = box().rstrip()[:-1] + aliases + '\n}\n'
    assert err(src)[0] == 'MEL-R003'
    nested = '[' * 33 + '1' + ']' * 33
    assert err(box().replace('  let w = 40 mm;', f'  let w = 40 mm;\n  let deep = {nested};'))[0] == 'MEL-R004'


def test_pattern_instance_cap():
    src = (FIX / 'steps' / 'pattern' / 'neg_11.mir').read_text(encoding='utf-8')
    assert err(src)[0] == 'MEL-R002'


def test_deadline_is_a_resource_diagnostic_and_never_partial():
    ticks = iter(range(10 ** 6))
    with pytest.raises(ReverieError) as info:
        compile_construction(box(), clock=lambda: next(ticks) * 1.0)
    assert info.value.diagnostic.code == 'MEL-R006' and info.value.diagnostic.category == 'resource'


# ---------------------------------------------------------------- fixtures (G5)

def _expected():
    return json.loads((FIX / 'steps' / 'expected.json').read_text(encoding='utf-8'))


def test_fixture_counts():
    counts = {}
    for name, exp in _expected().items():
        kind = name.split('/')[0]
        counts.setdefault(kind, [0, 0])[0 if exp['ok'] else 1] += 1
    assert set(counts) == {'sketch', 'extrude', 'revolve', 'boolean', 'fillet', 'chamfer', 'shell', 'pattern',
                           'sweep', 'loft'}
    assert all(p >= 10 and n >= 10 for p, n in counts.values())


@pytest.mark.parametrize('name', sorted(_expected()))
def test_fixture(name):
    exp = _expected()[name]
    source = (FIX / 'steps' / name).read_bytes()
    if exp['ok']:
        compile_construction(source)
    else:
        assert err(source) == (exp['code'], exp['line'], exp['column'])


# ---------------------------------------------------------------- formatter (G6)

def _comments(text):
    return [c.text for c in tokenize_v0_2(text)[1]]


def test_formatter_keeps_comments_with_their_statements():
    src = ('// top\nlanguage mirum "0.2"; // header\ndesign d { // open\n  // about the let\n  let a = 1 mm; // a\n'
           '  sketch s { plane = "XY"; offset = 0 mm; // inline\n    profile = [\n  // first\n'
           '  ["circle", 0 mm, 0 mm, a] // only\n  ]; }\n  extrude e { profile = s; distance = a; }\n'
           '  // before close\n}\n// end\n')
    out = format_source(src)
    assert out == format_source(out)
    assert _comments(out) == _comments(src)
    lines = out.splitlines()
    assert lines[0] == '// top' and lines[-1] == '// end'
    assert lines.index('  // about the let') + 1 == lines.index('  let a = 1 mm; // a')
    assert parse_v0_2(out) == parse_v0_2(src)


def test_formatter_0_1_unchanged():
    src = (ROOT / 'backend/engineering/fixtures/structural/cantilever.mir').read_text(encoding='utf-8')
    assert '//' not in format_source(src + '// dropped in 0.1\n')


names = st.from_regex(r'[a-z][a-z0-9_]{0,6}', fullmatch=True).filter(lambda n: n not in ('let', 'name', 'require'))


@settings(max_examples=examples(200))
@given(word=names, comments=st.lists(st.text(alphabet='abc XYZ 019-', max_size=12), min_size=1, max_size=6),
       value=st.integers(min_value=1, max_value=10 ** 6))
def test_formatter_idempotent_and_comment_preserving(word, comments, value):
    lines = ['language mirum "0.2";', 'design d {']
    for i, c in enumerate(comments):
        lines.append(f'  //{c}')
        lines.append(f'  let {word}{i} = {value} mm; //{c}')
    lines.append('  sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 1 mm]]; }')
    lines.append('  extrude e { profile = s; distance = 1 mm; }')
    lines.append('}')
    src = '\n'.join(lines) + '\n'
    out = format_source(src)
    assert format_source(out) == out
    assert _comments(out) == _comments(src)
    assert parse_v0_2(out) == parse_v0_2(src)
