"""Reverie 0.7: solids, the shapes of STEP files, in the language and in the rechecker's own look at them. Pure Python."""
import copy
import hashlib
from fractions import Fraction

import pytest
from hypothesis import given, settings, strategies as st
from tests.hypothesis_profiles import examples

import mirum_recheck
from engineering.language.diagnostics import ReverieError
from engineering.language.formatter import format_source
from engineering.language.parser import parse_construction
from engineering.language.units import compile_units
from engineering.program import assembly_tree as T
from engineering.program import solid_build
from engineering.program.source_map import source_map
from tests.reverie_joint_cases import BLOCK, HASH as BLOCK_HASH
from tests.reverie_solid_cases import FILE, cases, solid

CASES = cases()
MOTOR = solid(f'file = {FILE}; maker = "Some maker";', 'export shaft = [0 mm, 0 mm, 48 mm]; export foot = [1 mm, 2 mm, 0 mm];').encode()
MOTOR_HASH = hashlib.sha256(MOTOR).hexdigest()
STORE = {MOTOR_HASH: MOTOR, BLOCK_HASH: BLOCK}


def compiled(text: bytes):
    graph = compile_units(text, STORE.get)
    return graph, graph.units[graph.root].compiled


def rechecked(text: bytes, ir: bytes | None = None, **said):
    h = hashlib.sha256(text).hexdigest()
    irs = {k: compile_units(v, STORE.get).units[k].compiled.ir_bytes for k, v in STORE.items()}
    maps = {k: source_map(v) for k, v in {**STORE, h: text}.items()}
    return mirum_recheck.recheck_units(maps, h, ir_bytes=irs | ({h: ir} if ir else {}), **said)[h]


def test_there_are_ten_right_and_ten_wrong_examples():
    assert sum(c[2] == 'ok' for c in CASES) >= 10 and sum(c[2] != 'ok' for c in CASES) >= 10


@pytest.mark.parametrize('case', [c for c in CASES if c[2] == 'ok'], ids=lambda c: c[0])
def test_a_right_example_compiles_and_the_rechecker_gets_the_same_record(case):
    text = case[1].encode()
    _, c = compiled(text)
    said = rechecked(text, c.ir_bytes)
    assert said['agree'], said['differences']
    assert c.record['schema_version'] == 'mirum_solid_ir_v0_1' and c.record['file_sha256'] == c.file_sha256 == FILE[7:]
    assert c.unit_kind == 'solid' and [e['kind'] for e in c.interface['exports']] == ['point'] * len(c.exports)
    again = format_source(text)
    assert format_source(again.encode()) == again
    assert dict(compiled(again.encode())[1].record, provenance=None) == dict(c.record, provenance=None)


@pytest.mark.parametrize('case', [c for c in CASES if c[2] != 'ok'], ids=lambda c: c[0])
def test_a_wrong_example_is_refused_where_it_is_wrong(case):
    text = case[1].encode()
    with pytest.raises(ReverieError) as err:
        compiled(text)
    d = err.value.diagnostic
    assert d.code == case[2] and text[d.span.start.offset:].decode().startswith(case[3]), d
    try:
        parse_construction(text)
    except ReverieError:
        return
    said = rechecked(text)
    assert said['decision']['rechecker'] == 'refused' and said['decision']['rechecker_code'] == d.code


NUMBERS = st.integers(-10**6, 10**6).map(lambda n: Fraction(n, 1000))


@settings(max_examples=examples(150), deadline=None)
@given(points=st.lists(st.tuples(NUMBERS, NUMBERS, NUMBERS), max_size=6),
       maker=st.none() | st.text(st.characters(codec='utf-8', exclude_categories=('C', 'Zl', 'Zp')), min_size=1, max_size=200))
def test_every_solid_says_what_was_written(points, maker):
    from engineering.language.formatter import _value
    from engineering.language.syntax import String
    written = '' if maker is None else f' maker = {_value(String(maker, None))};'
    text = solid(f'file = {FILE};{written}', ' '.join(f'export p{k} = [' + ', '.join(f'{float(x):.3f} mm' for x in p) + '];' for k, p in enumerate(points))).encode()
    _, c = compiled(text)
    assert [[Fraction(x) for x in p['point']] for p in c.record['points']] == [list(p) for p in points]
    assert c.maker == maker and c.number is None
    assert rechecked(text, c.ir_bytes)['agree']
    assert dict(compiled(format_source(text).encode())[1].record, provenance=None) == dict(c.record, provenance=None)


def rig(items: str, version: str = '0.7') -> bytes:
    return f'language mirum "{version}";\nassembly rig {{\n  use part motor = sha256:{MOTOR_HASH};\n  use part block = sha256:{BLOCK_HASH};\n  {items}\n}}\n'.encode()


ITEMS = ('place base = block; place one = motor { attach = [foot, base.top]; } place two = motor { turn = [["X", 180 deg]]; attach = [shaft, one.shaft]; } '
         'array row = motor { move = [100 mm, 0 mm, 0 mm]; grid = [[50 mm, 0 mm, 0 mm, 3]]; } export tip = one.shaft;')


@pytest.mark.parametrize('version', ['0.5', '0.7'])
def test_a_solid_is_placed_like_a_part(version):
    text = rig(ITEMS, version)
    graph, c = compiled(text)
    assert c.leaves == 6 and c.interface['exports'][0]['point'] == ['-1', '-2', '58']
    where = [[float(x) for x in t[1]] for _, _, t in T.leaves(T.load(graph)[0])]
    assert where[1] == [-1, -2, 10] and where[2] == [-1, -2, 106]
    assert {x['name']: x['unit'] for x in c.record['children']} == {'motor': 'solid', 'block': 'part'}
    said = rechecked(text, c.ir_bytes)
    assert said['agree'], said['differences']


@pytest.mark.parametrize('text, code', [
    (rig(ITEMS).replace(b'use part motor', b'use assembly motor'), 'MEL-C035'),
    (f'language mirum "0.5";\npart p {{\n  use part motor = sha256:{MOTOR_HASH};\n  fillet f {{ edges = motor.top; radius = 1 mm; }}\n}}\n'.encode(), 'MEL-C032'),
    (rig('place one = motor { seat = [shaft, block.top]; }'), None),
])
def test_what_a_solid_is_not_for(text, code):
    with pytest.raises(ReverieError) as err:
        compiled(text)
    said = rechecked(text)['decision']
    assert said['rechecker'] == 'refused' and said['rechecker_code'] == err.value.diagnostic.code and code in (None, err.value.diagnostic.code)


# ------------------------------------------------------------------ what was measured in the file

MEASURED = {'ok': True, 'file_sha256': FILE[7:], 'bytes': 9, 'faces': 6, 'bodies': 2, 'bbox': [0.0, 0.0, 0.0, 1.0, 2.0, 3.0], 'volume': 6.0, 'closed': True, 'valid': True}


def judged(cert: dict, measurement: dict):
    _, c = compiled(MOTOR)
    return rechecked(MOTOR, c.ir_bytes, certificates={MOTOR_HASH: cert}, measurements={MOTOR_HASH: measurement})


@pytest.mark.parametrize('change, level', [({}, 'L1'), ({'valid': False}, 'L0'), ({'closed': False}, 'L0'), ({'ok': False}, None)])
def test_a_certificate_goes_no_higher_than_a_closed_shape(change, level):
    measurement = MEASURED | change
    cert = solid_build.certificate(compiled(MOTOR)[1], measurement)
    assert cert['level']['reported'] == level
    said = judged(cert, measurement)
    assert said['agree'] and said['level']['reported'] == level, said['differences']


@pytest.mark.parametrize('change', [
    lambda c, m: c['measured'].update(volume=6.5), lambda c, m: c['measured'].update(bodies=1), lambda c, m: c['measured']['bbox'].__setitem__(3, 1.5),
    lambda c, m: c['level'].update(reported='L2'), lambda c, m: c.update(file_sha256='0' * 64), lambda c, m: c['program'].update(interface_sha256='0' * 64),
    lambda c, m: c['program'].update(ir_sha256='0' * 64), lambda c, m: c.update(schema_version='mirum_solid_certificate_v0_2'),
    lambda c, m: m.update(file_sha256='0' * 64), lambda c, m: c.update(predicates=[{'id': 'x', 'state': 'passed'}])])
def test_the_rechecker_finds_a_changed_certificate(change):
    measurement = copy.deepcopy(MEASURED)
    cert = copy.deepcopy(solid_build.certificate(compiled(MOTOR)[1], measurement))
    change(cert, measurement)
    said = judged(cert, measurement)
    assert not said['agree'] and said['level']['reported'] is None


def test_a_file_is_looked_at_before_the_kernel_sees_it(tmp_path):
    path, good = tmp_path / 'a.step', b'ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n'
    path.write_bytes(good)
    assert solid_build.data_of(path, hashlib.sha256(good).hexdigest()) == good
    for data, digest, why in [(good, '0' * 64, 'not the file'), (b'', None, 'not a STEP'), (b'solid x\nendsolid', None, 'not a STEP'), (good[:40], None, 'end of the file')]:
        path.write_bytes(data)
        with pytest.raises(solid_build.Refused, match=why):
            solid_build.data_of(path, digest)
    with open(path, 'wb') as f:
        f.truncate(solid_build.MOST_BYTES + 1)
    with pytest.raises(solid_build.Refused, match='larger than 50 MB'):
        solid_build.data_of(path)
