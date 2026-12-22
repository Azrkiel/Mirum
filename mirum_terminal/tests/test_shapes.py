"""Shapes and MEL sizes: no CAD kernel."""
import json
from decimal import Decimal

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import mel, shapes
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
    source = (mel.DESIGNS / f'{name}.mir').read_bytes().replace(b'\r\n', b'\n')
    assert format_source(source).encode() == source
    assert mel.with_values(source, {}) == source


@given(st.floats(min_value=1e-6, max_value=1e6), st.integers(2, 200))
@settings(max_examples=examples(200))
def test_changing_a_size_changes_that_number_and_nothing_else(length, count):
    source = (mel.DESIGNS / 'motor-housing.mir').read_bytes()
    changed = mel.with_values(source, {'body_length': length, 'fin_count': count})
    before, after = source.decode().splitlines(), changed.decode().splitlines()
    different = [b for a, b in zip(before, after) if a != b]
    assert len(before) == len(after) and len(different) <= 2
    found = {s.key: s.default for s in mel.sizes(changed)}
    assert found['body_length'] == length and found['fin_count'] == count
    expect = {s.key: s.default for s in mel.sizes(source)} | {'body_length': length, 'fin_count': count}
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
            mel.shape(source, id='x', title='x')
