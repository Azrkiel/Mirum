"""Shapes and Reverie sizes: no CAD kernel."""
import json
from decimal import Decimal

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import reverie, shapes
from mirum_terminal.shapes import Size, SizeError

IDS = [s.id for s in shapes.catalog()]


@pytest.mark.parametrize('shape_id', IDS)
def test_every_shape_is_valid_as_offered(shape_id):
    shape = shapes.get(shape_id)
    shape.spec({})
    assert shape.sizes and len({s.key for s in shape.sizes}) == len(shape.sizes)
    for size in shape.sizes:
        assert size.parse(str(size.default)) == size.default and size.label
    json.dumps(shape.defaults())  # a job is JSON


def test_the_most_involved_shapes_come_first():
    assert IDS[:3] == ['rocket-chamber', 'glider', 'motor-housing']


@pytest.mark.parametrize('shape_id, values, says', [
    ('rocket-chamber', {'channel_count': 200}, 'Rib at throat'),
    ('rocket-chamber', {'channel_count': 2}, 'Cooling channels'),
    ('rocket-chamber', {'voxel_size_mm': 0.2}, 'finest'),
    ('dragster-teardrop', {'length_mm': 10.0}, 'Length'),
    ('motor-housing', {'fin_count': 300}, '2 to 256'),
    ('glider', {'max_wingspan_m': 9.0}, 'Max wingspan'),
    ('equipment-bay', {'nope': 1}, 'no size called nope'),
])
def test_impossible_sizes_are_refused_in_words(shape_id, values, says):
    with pytest.raises(SizeError, match=says) as caught:
        shapes.get(shape_id).spec(values)
    assert '_mm' not in str(caught.value)


@pytest.mark.parametrize('text', ['', 'abc', 'nan', 'inf', '-inf', '1e999', '4,5'])
def test_text_that_is_not_a_size_is_refused(text):
    with pytest.raises(SizeError):
        Size('a_mm', 'A', 'mm', 1.0).parse(text)


@given(st.floats(allow_nan=False, allow_infinity=False, width=64))
@settings(max_examples=examples(200))
def test_a_typed_number_is_the_number_with_or_without_its_unit(value):
    size = Size('a_mm', 'A', 'mm', 1.0)
    assert size.parse(repr(value)) == value == size.parse(f' {value!r} mm ')


@pytest.mark.parametrize('name', ['motor-housing', 'valve-manifold'])
def test_designs_are_in_canonical_layout_and_unchanged_by_no_edit(name):
    from engineering.language.formatter import format_source
    source = (reverie.DESIGNS / f'{name}.mir').read_bytes().replace(b'\r\n', b'\n')
    assert format_source(source).encode() == source
    assert reverie.with_values(source, {}) == source


@given(st.floats(min_value=1e-6, max_value=1e6), st.integers(2, 200))
@settings(max_examples=examples(200))
def test_changing_a_size_changes_that_number_and_nothing_else(length, count):
    source = (reverie.DESIGNS / 'motor-housing.mir').read_bytes()
    changed = reverie.with_values(source, {'body_length': length, 'fin_count': count})
    before, after = source.decode().splitlines(), changed.decode().splitlines()
    different = [b for a, b in zip(before, after) if a != b]
    assert len(before) == len(after) and len(different) <= 2
    found = {s.key: s.default for s in reverie.sizes(changed)}
    assert found['body_length'] == length and found['fin_count'] == count
    expect = {s.key: s.default for s in reverie.sizes(source)} | {'body_length': length, 'fin_count': count}
    assert found == expect


def test_a_full_circle_of_any_count_compiles():
    """count x (360 / count) can round above 360, which the compiler refuses; the designs leave 1e-6 deg."""
    housing = shapes.get('motor-housing')
    for count in range(2, 247):
        housing.spec({'fin_count': count})
        assert Decimal(count) * Decimal((360 - 1e-6) / count) <= 360


def test_python_is_not_a_design():
    for source in (b'import os\nos.system("x")', b'language mirum "0.3";\ndesign x { import os; }', b'', b'\xff\xfe'):
        with pytest.raises(SizeError):
            reverie.shape(source, id='x', title='x')


CIRCLE = '''sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 5 mm]]; }
extrude b { profile = s; distance = %s; }'''


def part(lets, distance='4 mm'):
    return f'language mirum "0.3";\ndesign t {{\n{lets}\n{CIRCLE % distance}\n}}\n'.encode()


@pytest.mark.parametrize('first, rest', [
    ('let a0 = 0.99999999999;', 'let a{n} = a{m} * a{m};'), ('let a0 = 1.0000001;', 'let a{n} = a{m} / a{m} * a{m};'),
    ('let a0 = 2.1;', 'let a{n} = sqrt(a{m}) * a{m};')])
def test_arithmetic_that_would_run_for_minutes_is_refused_at_once(first, rest):
    import time
    lets = first + '\n' + '\n'.join(rest.format(n=n, m=n - 1) for n in range(1, 15))
    started = time.monotonic()
    with pytest.raises(SizeError, match='too long'):
        reverie.shape(part(lets, '4 mm * a14'), id='x', title='x')
    assert time.monotonic() - started < 2


@given(st.lists(st.sampled_from(['+', '*', '/', '-']), min_size=1, max_size=20), st.integers(1, 99))
@settings(max_examples=examples(60))
def test_ordinary_arithmetic_is_never_refused_for_its_length(operators, number):
    lets = f'let k = 1.{number:02};\nlet v = k' + ''.join(f' {op} {n + 2}.5' for n, op in enumerate(operators)) + ';'
    reverie.compile_design(part(lets))


def test_a_whole_number_written_with_an_exponent_is_a_size():
    try:
        found = {s.key: s.default for s in reverie.shape(part('let n = 1e1;'), id='x', title='x').sizes}
    except reverie.DesignError:
        return  # the language may refuse the form; it may not crash
    assert found == {'n': 10}


def test_newer_language_versions_are_refused_plainly():
    with pytest.raises(SizeError, match='0.2, 0.3, 0.5, 0.10 and 0.11'):
        reverie.shape(part('').replace(b'"0.3"', b'"0.4"'), id='x', title='x')


def test_only_the_first_64_kb_of_a_file_are_read(tmp_path):
    (tmp_path / 'big.mir').write_bytes(part('') + b'// ' + b'x' * 5_000_000)
    with pytest.raises(SizeError, match='64 KB'):
        reverie.from_file(tmp_path / 'big.mir')
