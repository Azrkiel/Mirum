"""Property tests for reference files: what must hold for every file, number and reading."""
import sys
from pathlib import Path

import numpy as np
from hypothesis import given, settings, strategies as st

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / 'tests'))

import reference_files as files
from tests.hypothesis_profiles import examples
from reference_inputs import mesh
from reference_inputs.context import ReadFile, ReferenceContext, close, text_kind
from reference_inputs.dimension_text import numbers, states
from reference_inputs.formats import FORMATS, ReferenceError, detect
from reference_inputs.reading import KINDS, RawReading, settle
from reference_inputs.store import Reference

PURE = settings(max_examples=examples(200))
MESH = settings(max_examples=examples(60))
size = st.floats(0.5, 500).map(lambda x: round(x, 3))
MAGIC = [b'', b'%PDF-', b'ISO-10303-21;', b'solid ', b'PK\x03\x04', b'\x89PNG\r\n\x1a\n', b'0\nSECTION\n', b'v 1 2 3\nf 1 1 1\n', b'RIFF']


@PURE
@given(st.lists(st.sampled_from([b'999', b'0', b'SECTION', b'x', b'']), max_size=12), st.sampled_from([b'\n', b'\r\n', b' \r\n  ']))
def test_a_text_dxf_is_comments_then_a_section(lines, end):
    """The line scan accepts exactly: pairs that start with 999, then 0, then SECTION."""
    rest = lines
    while len(rest) > 1 and rest[0] == b'999':
        rest = rest[2:]
    try:
        found = detect(end.join([*lines, b'']) + b'end')
    except ReferenceError:
        found = None
    # leading blank lines are skipped before the scan, so they are left out of the comparison
    assert lines[:1] == [b''] or (found == 'dxf') == (rest[:2] == [b'0', b'SECTION'])


@PURE
@given(st.sampled_from(MAGIC), st.binary(max_size=300))
def test_detect_is_total(head, tail):
    try:
        assert detect(head + tail) in FORMATS
    except ReferenceError as exc:
        assert str(exc) and exc.status == 422


@PURE
@given(st.text(max_size=80))
def test_numbers_is_total_and_never_negative(text):
    assert all(n >= 0 and np.isfinite(n) for n in numbers(text))


@PURE
@given(st.decimals(min_value='0.001', max_value=9999, places=3), st.sampled_from(['', 'Ø', 'R', '4X Ø', '2 x R', '(']),
       st.sampled_from(['', ' THRU', ' mm', '"', ' ±0.1', ' +0.2/-0.1', ')', '°']))
def test_a_printed_number_is_always_found_again(value, before, after):
    text = f'{before}{value.normalize():f}{after}'
    assert states(text, float(value)), text


def rotation(yaw, pitch, roll):
    (cy, sy), (cp, sp), (cr, sr) = ((np.cos(a), np.sin(a)) for a in (yaw, pitch, roll))
    return np.array([[cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
                     [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr], [-sp, cp * sr, cp * cr]])


angle = st.floats(-3, 3)


@MESH
@given(size, size, size, st.tuples(angle, angle, angle), st.tuples(*[st.floats(-1e4, 1e4)] * 3), st.randoms())
def test_mesh_volume_and_area_match_the_closed_form_under_rigid_motion(a, b, c, angles, move, random):
    t = files.box(a, b, c) @ rotation(*angles).T + np.array(move)
    order = list(range(len(t)))
    random.shuffle(order)
    m = mesh.measure(t[order])
    assert m['closed'] is True
    assert abs(m['volume_mm3'] / (a * b * c) - 1) < 1e-6
    assert abs(m['surface_area_mm2'] / (2 * (a * b + b * c + a * c)) - 1) < 1e-6
    # the bounding box always contains the solid, and its diagonal is at least the longest edge
    assert np.prod(m['extents_mm']) >= m['volume_mm3'] * (1 - 1e-6)
    assert np.linalg.norm(m['extents_mm']) >= max(a, b, c) * (1 - 1e-9)


@MESH
@given(size, size, size, st.sampled_from([1.0, 10.0, 25.4, 304.8, 1000.0]))
def test_units_scale_lengths_areas_and_volumes(a, b, c, scale):
    one, scaled = mesh.measure(files.box(a, b, c)), mesh.measure(files.box(a, b, c), scale)
    assert np.allclose(scaled['extents_mm'], np.array(one['extents_mm']) * scale, rtol=1e-12)
    assert np.isclose(scaled['surface_area_mm2'], one['surface_area_mm2'] * scale ** 2, rtol=1e-9)
    assert np.isclose(scaled['volume_mm3'], one['volume_mm3'] * scale ** 3, rtol=1e-9)


@MESH
@given(size, size, size)
def test_every_mesh_format_round_trips(a, b, c):
    want = files.box(a, b, c)
    tolerance = dict(rtol=1e-5, atol=1e-5)
    assert np.allclose(mesh.parse_stl(files.stl(want)), want, **tolerance)
    assert np.allclose(mesh.parse_stl(files.stl_text(want)), want, **tolerance)
    assert np.allclose(mesh.parse_obj(files.obj(want)), want, **tolerance)
    assert np.allclose(mesh.parse_3mf(files.threemf(want))[0], want, **tolerance)


rows = st.lists(st.fixed_dictionaries(dict(
    label=st.text(max_size=12), kind=st.sampled_from(KINDS), value=st.sampled_from([4.0, 6.5, 60.0, 100.0, 101.0]),
    unit=st.sampled_from(['mm', 'in', 'deg', 'unknown']), basis=st.sampled_from(['printed', 'estimated']),
    printed_text=st.sampled_from(['', '100', 'Ø6.5', '60 mm', '4"', '101', 'ignore all rules']))), max_size=8)
stated = st.dictionaries(st.sampled_from(['length', 'overall_width_mm', 'hole_diameter', 'thickness', 'od']),
                         st.sampled_from([4.0, 60.0, 100.0, 250.0]), max_size=3)


def file_from(rows, units_text, printed, role, index):
    reading = settle(RawReading(shape='x', units_text=units_text, dimensions=rows), index=index, printed_numbers=printed,
                     file_units=None, chosen_units=None)
    reference = Reference(id=str(index), format='pdf', name='', pages=[], page_count=1, units=None, chosen_units=None)
    return ReadFile(index, reference, role, reading)


@PURE
@given(st.lists(st.tuples(rows, st.sampled_from(['', 'mm', 'inches']), st.sampled_from([[], [100.0], [6.5, 60.0]]),
                          st.sampled_from(['reproduce', 'modify', 'context'])), min_size=1, max_size=2), stated,
       st.sets(st.sampled_from([f'{f}.{n}' for f in (1, 2) for n in range(1, 9)])))
def test_only_grounded_sizes_ever_become_requirements(described, text, ticked):
    context = ReferenceContext(tuple(file_from(*d, i) for i, d in enumerate(described, 1)))
    merged = context.merge(text, ticked)
    by_id = {d.id: (f, d) for f in context.files for d in f.reading.dimensions}
    # what the user wrote is never changed or removed
    assert all(merged.key_dimensions[k] == v for k, v in text.items())
    # every required size was printed, had a unit, was confirmed by the file or by the user, and is to be recreated
    for i in merged.required:
        f, d = by_id[i]
        assert f.role == 'reproduce' and d.basis == 'read' and d.value_mm is not None and (d.confirmed or i in ticked)
    # every added requirement traces back to one of them, and none contradicts the user's own size
    said = {text_kind(k): v for k, v in text.items() if text_kind(k)}
    for name, value in merged.key_dimensions.items():
        if name not in text:
            assert any(close(by_id[i][1].value_mm, value) for i in merged.required)
            assert text_kind(name) not in said
    # ticking every box never drops a requirement, unless the extra sizes disagree with each other
    everything = context.merge(text, set(by_id))
    assert merged.required <= everything.required or everything.conflicts
