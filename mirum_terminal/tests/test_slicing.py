"""The slicing code (backend/slicing): what a material lets you set, weights, the 3MF file and the breaking force.

It is JavaScript, because it runs in the saved 3D view. ``slicer.js`` runs the same text in Node, which GitHub's
runners have. The numbers it is held against are closed formulas and published tests (docs/slicing.md).
"""
import base64
import io
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from hypothesis_profiles import examples

import slicing

NODE = shutil.which('node')
if NODE is None and not os.environ.get('CI'):  # never skipped by CI, where a missing Node fails below
    pytest.skip('Node is needed to run the slicing code', allow_module_level=True)

PURE = settings(max_examples=examples(200))
GEOMETRY = settings(max_examples=examples(40))
STRENGTH = settings(max_examples=examples(12))


class Refused(Exception):
    pass


class Slicer:
    def __init__(self):
        assert NODE, 'CI has no Node'
        self.process = subprocess.Popen([NODE, str(Path(__file__).with_name('slicer.js'))], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, text=True, encoding='utf-8')
        self.process.stdin.write(json.dumps(slicing.script()) + '\n')

    def run(self, *steps):
        """The last step's result. A step is (name, function, *arguments); {'$': name} is an earlier result."""
        self.process.stdin.write(json.dumps({'steps': steps}) + '\n')
        self.process.stdin.flush()
        reply = json.loads(self.process.stdout.readline())
        if 'error' in reply:
            assert reply['kind'] == 'SliceError', reply  # anything else is a mistake in the code, not an answer
            raise Refused(reply['error'])
        return reply['ok']


@pytest.fixture(scope='module')
def js():
    slicer = Slicer()
    yield slicer
    slicer.process.kill()
    slicer.process.communicate()


@pytest.fixture(scope='module')
def names(js):
    return js.run(('n', 'names'))


def of(name):
    return {'$': name}


MATERIALS = {m['id']: m for m in slicing.materials()}
PRINTED = [i for i, m in MATERIALS.items() if m['process'] != 'none']
SOLID = [i for i, m in MATERIALS.items() if m['process'] == 'none']
FACES = [0, 2, 1, 1, 2, 3, 4, 5, 6, 5, 7, 6, 0, 1, 4, 1, 5, 4, 2, 6, 3, 3, 6, 7, 0, 4, 2, 2, 4, 6, 1, 3, 5, 3, 7, 5]
ENDS = {'-X': [8, 9], '+X': [10, 11], '-Y': [4, 5], '+Y': [6, 7], '-Z': [0, 1], '+Z': [2, 3]}
DIRECTIONS = {s + a: [(1 if s == '+' else -1) * (a == b) for b in 'XYZ'] for s in '+-' for a in 'XYZ'}


def box(x, y, z):
    return [c for k in (0, z) for j in (0, y) for i in (0, x) for c in (i, j, k)]


def breaks(js, size, asked, *, held='-X', pushed='+X', way='-Z', bricks=8000):
    return js.run(('m', 'mesh', box(*size), FACES), ('s', 'settle', asked),
                  ('r', 'predict', of('m'), of('s'), {'held': ENDS[held], 'pushed': {'triangles': ENDS[pushed]},
                                                      'direction': DIRECTIONS[way]}, {'bricks': bricks}))


# ------------------------------------------------------------------ materials and settings

def test_every_material_has_a_source_and_makes_sense():
    assert len(MATERIALS) == len(slicing.materials())
    for m in MATERIALS.values():
        assert m['process'] in ('filament', 'powder-bed', 'none') and m['source'] and m['url'].startswith('https://')
        assert 0.01 < m['density'] < 9 and m['modulus'] > 0 and m['modulus_z'] > 0 and 0 < m['poisson'] < 0.5
        assert min(m['strength'], m['strength_z'], m['shear']) > 0
        assert m['bending'] >= m['strength'] and m['bending_z'] >= m['strength_z']
        assert m.get('yields', 0) <= m['strength']
        assert ('crush_z' in m) == bool(m.get('grain'))
    assert {m['group'] for m in MATERIALS.values()} == {'Printed plastic', 'Printed carbon fibre', 'Printed metal', 'Not printed'}
    assert all((m['group'] == 'Not printed') == (m['process'] == 'none') for m in MATERIALS.values())


INFILL = st.fixed_dictionaries({}, optional={
    'pattern': st.sampled_from(['grid', 'gyroid', 'cubic']), 'density': st.integers(0, 100), 'walls': st.integers(1, 8),
    'wall': st.floats(1, 5), 'skins': st.integers(1, 9), 'layer': st.just(0.2)})


@PURE
@given(material=st.sampled_from(SOLID), asked=INFILL)
@example(material='spruce', asked={'density': 100})
def test_a_material_that_is_not_printed_takes_no_infill_settings(js, material, asked):
    if not asked:
        s = js.run(('s', 'settle', {'material': material}))
        assert s['density'] == 100 and not {'pattern', 'walls', 'wall', 'skins', 'layer'} & set(s)
        return
    with pytest.raises(Refused, match='is not printed, so it has no infill'):
        js.run(('s', 'settle', {'material': material, **asked}))


@pytest.mark.parametrize('material', SOLID)
def test_a_material_that_is_not_printed_gives_no_print_file(js, material):
    with pytest.raises(Refused, match='is not printed, so there is no print file'):
        js.run(('m', 'mesh', box(9, 9, 9), FACES), ('s', 'settle', {'material': material}), ('f', 'file', of('m'), of('s'), 'x'))


@PURE
@given(material=st.sampled_from(PRINTED), asked=INFILL)
def test_settings_are_taken_as_asked_or_refused(js, material, asked):
    try:
        s = js.run(('s', 'settle', {'material': material, **asked}))
    except Refused as exc:
        assert re.search('has to be from|cannot be made with', str(exc))
        return
    assert all(s[k] == asked[k] for k in {'pattern', 'density'} & set(asked))
    if MATERIALS[material]['process'] == 'filament':
        assert all(s[k] == asked[k] for k in {'walls', 'skins', 'layer'} & set(asked)) and s['wall'] >= .45 * s['walls'] * .9


@pytest.mark.parametrize('asked, says', [
    ({'material': 'cheese'}, 'no material'), ({'material': 'pla', 'pattern': 'hearts'}, 'infill pattern'),
    ({'material': 'pla', 'density': 101}, 'from 5 to 100'), ({'material': 'pla', 'density': 'lots'}, 'from 5 to 100'),
    ({'material': 'ti64', 'wall': .2}, 'from 0.8'), ({'material': 'ti64', 'pattern': 'grid'}, 'cannot be made'),
    ({'material': 'pla', 'up': 'left'}, 'print direction'), ({'material': 'birch', 'grain': 'round'}, 'grain')])
def test_wrong_settings_are_refused_in_words(js, asked, says):
    with pytest.raises(Refused, match=says):
        js.run(('s', 'settle', asked))


def test_infill_keeps_more_the_denser_it_is(names):
    for pattern, kept in names['kept'].items():
        kept = np.array(kept)
        assert np.allclose(kept[0], 0) and np.allclose(kept[-1], 1) and (np.diff(kept, axis=0) > 0).all(), pattern
        assert (kept <= np.linspace(0, 1, 101)[:, None] + 1e-12).all()  # never more than its share of the material


# ------------------------------------------------------------------ slices and weights

@GEOMETRY
@given(size=st.tuples(*[st.floats(4, 80)] * 3), turn=st.sampled_from(sorted(DIRECTIONS)), across=st.integers(8, 30), layers=st.integers(8, 30))
@example(size=(100, 10, 10), turn='-Y', across=24, layers=24)  # rows through a corner of an outline came out empty
def test_every_slice_of_a_box_is_full(js, size, turn, across, layers):
    x, y, _ = js.run(('m', 'mesh', box(*size), FACES), ('b', 'stand', of('m'), turn), ('s', 'get', of('b'), 'size'))
    cells = [round(x / min(x, y) * across), round(y / min(x, y) * across), layers]
    out = js.run(('m', 'mesh', box(*size), FACES), ('s', 'settle', {'material': 'pla', 'up': turn}), ('b', 'stand', of('m'), turn),
                 ('v', 'bands', of('b'), of('s'), cells))
    assert np.allclose(out, x * y, rtol=.01)


def _turned(points, a, b, c):
    ca, sa, cb, sb, cc, sc = math.cos(a), math.sin(a), math.cos(b), math.sin(b), math.cos(c), math.sin(c)
    r = np.array([[cc, -sc, 0], [sc, cc, 0], [0, 0, 1]]) @ np.array([[cb, 0, sb], [0, 1, 0], [-sb, 0, cb]]) @ np.array([[1, 0, 0], [0, ca, -sa], [0, sa, ca]])
    return (np.array(points).reshape(-1, 3) @ r.T).ravel().tolist()


@GEOMETRY
@given(size=st.tuples(*[st.floats(10, 60)] * 3), angles=st.tuples(*[st.floats(-3, 3)] * 3))
def test_slices_add_up_to_the_volume_however_the_part_lies(js, size, angles):
    mesh = ('m', 'mesh', _turned(box(*size), *angles), FACES)
    shape = js.run(mesh, ('v', 'shape', of('m')))
    assert shape['closed'] and shape['volume'] == pytest.approx(math.prod(size), rel=1e-9)
    filled = js.run(mesh, ('s', 'settle', {'material': 'pla'}), ('b', 'stand', of('m'), '+Z'), ('v', 'filled', of('b'), of('s')))
    assert filled == pytest.approx(math.prod(size), rel=.02)


@GEOMETRY
@given(size=st.tuples(*[st.floats(10, 60)] * 3), turned=st.sets(st.integers(0, 11)), lost=st.sampled_from([None, *range(12)]))
def test_a_surface_with_holes_and_wrong_faces_is_put_right(js, size, turned, lost):
    faces = [f[::-1] if t in turned else f for t, f in enumerate(np.reshape(FACES, (-1, 3)).tolist()) if t != lost]
    shape = js.run(('m', 'mesh', box(*size), sum(faces, [])), ('v', 'shape', of('m')))
    assert shape['closed'] and shape['volume'] == pytest.approx(math.prod(size), rel=1e-9)


def test_two_halves_with_a_wall_between_them_become_one_part(js):
    """How a glider's wing is saved: a left and a right half, one inside out, each closed where they meet."""
    points = box(10, 20, 30) + [-v if i % 3 == 0 else v for i, v in enumerate(box(10, 20, 30))]
    shape = js.run(('m', 'mesh', points, FACES + [v + 8 for v in FACES]), ('v', 'shape', of('m')))
    assert shape['closed'] and shape['volume'] == pytest.approx(12000) and shape['size'] == [20, 20, 30]


def test_a_hollow_stays_a_hollow(js):
    inner = [5 + v / 2 for v in box(20, 20, 20)]
    for lost in (0, 3):  # with a whole surface, and with one that needs mending
        shape = js.run(('m', 'mesh', box(20, 20, 20) + inner, FACES[lost:] + [v + 8 for v in FACES[::-1]]), ('v', 'shape', of('m')))
        assert shape['closed'] and shape['volume'] == pytest.approx(7000)


def test_every_end_of_a_part_can_be_held_even_a_point(js):
    tent = [0, 0, 0, 90, 0, 0, 0, 30, 0, 90, 30, 0, 45, 15, 25]
    faces = [0, 2, 1, 1, 2, 3, 0, 1, 4, 1, 3, 4, 3, 2, 4, 2, 0, 4]
    for axis in range(3):
        for side in (-1, 1):
            assert js.run(('m', 'mesh', tent, faces), ('e', 'endOf', of('m'), axis, side))


@GEOMETRY
@given(size=st.tuples(*[st.floats(12, 80)] * 3), density=st.integers(5, 99), walls=st.integers(1, 5), skins=st.integers(1, 8),
       layer=st.sampled_from([.12, .2, .28]))
def test_weight_of_a_printed_box(js, size, density, walls, skins, layer):
    """The outside is solid, the room inside holds its share of plastic."""
    s = ('s', 'settle', {'material': 'pla', 'density': density, 'walls': walls, 'skins': skins, 'layer': layer})
    got = js.run(('m', 'mesh', box(*size), FACES), s, ('b', 'stand', of('m'), '+Z'), ('w', 'weigh', of('b'), of('s')))
    wall, skin = (js.run(s)[k] for k in ('wall', 'skin'))
    room = max(0, size[0] - 2 * wall) * max(0, size[1] - 2 * wall) * max(0, size[2] - 2 * skin)
    volume = math.prod(size)
    assert got['mass'] == pytest.approx((volume - room * (1 - density / 100)) / 1000 * 1.24, rel=.03)
    assert got['mass'] <= got['solidMass'] == pytest.approx(volume / 1000 * 1.24)


# Grams that PrusaSlicer 2.7.2 used for an 80 x 80 x 30 mm box in PLA: 2 walls, 4 top and bottom layers of 0.2 mm
SLICED = {'grid': (67.62, 131.27, 196.19), 'gyroid': (65.1, 124.99, 181.75), 'cubic': (67.03, 131.84, 196.1), 'triangles': (67.26, 132.13, 196.42),
          'tri-hexagon': (66.76, 131.43, 195.65), 'honeycomb': (78.76, 150.02, 207.9), 'rectilinear': (67.69, 132.15, 196.64)}


@pytest.mark.parametrize('pattern', sorted(SLICED))
def test_weights_are_near_what_a_slicer_uses(js, pattern):
    for density, grams in zip((20, 50, 80), SLICED[pattern]):
        got = js.run(('m', 'mesh', box(80, 80, 30), FACES), ('s', 'settle', {'material': 'pla', 'pattern': pattern, 'density': density, 'walls': 2, 'skins': 4}),
                     ('b', 'stand', of('m'), '+Z'), ('w', 'weigh', of('b'), of('s')))
        assert got['mass'] == pytest.approx(grams, rel=.045 if pattern != 'gyroid' else .075), density


@pytest.mark.parametrize('material', SOLID)
def test_a_material_that_is_not_printed_weighs_its_whole_volume(js, material):
    got = js.run(('m', 'mesh', box(20, 30, 40), FACES), ('s', 'settle', {'material': material}), ('b', 'stand', of('m'), '+Z'),
                 ('w', 'weigh', of('b'), of('s')))
    assert got['mass'] == pytest.approx(24 * MATERIALS[material]['density'], rel=1e-9)


@pytest.mark.parametrize('pattern', ['grid', 'gyroid', 'cubic', 'triangles', 'tri-hexagon', 'honeycomb', 'rectilinear'])
def test_the_drawn_infill_has_the_density_it_says(js, pattern):
    """Line length times line width over the area, for the picture of a layer.

    Slicers print two of a honeycomb's six walls twice: PrusaSlicer 2.7.2 put 26.1% in a box at 20%, 59.2% at 50%.
    """
    asked = {'material': 'pla', 'pattern': pattern, 'density': 20, 'walls': 2, 'skins': 1}
    shares = []
    for z in (4.1, 5.3, 6.5, 7.7):
        lines = js.run(('m', 'mesh', box(90, 90, 12), FACES), ('s', 'settle', asked), ('b', 'stand', of('m'), '+Z'),
                       ('l', 'layerLines', of('b'), of('s'), z), ('i', 'get', of('l'), 'infill'), ('t', 'long', of('i')))
        shares.append(lines * .45 / 88.2**2)
    assert np.mean(shares) == pytest.approx(.261 if pattern == 'honeycomb' else .2, rel=.1)


def test_a_layer_has_its_walls_and_solid_skins(js):
    def layer(z, part):
        return js.run(('m', 'mesh', box(40, 30, 10), FACES), ('s', 'settle', {'material': 'pla', 'walls': 3, 'skins': 5}), ('b', 'stand', of('m'), '+Z'),
                      ('l', 'layerLines', of('b'), of('s'), z), ('i', 'get', of('l'), part), ('t', 'long', of('i')))
    assert layer(5, 'walls') == pytest.approx(3 * 140, rel=.05)
    assert layer(5, 'infill') > 0 == layer(5, 'solid') and layer(.5, 'solid') > 0 == layer(.5, 'infill') and layer(9.5, 'solid') > 0


# ------------------------------------------------------------------ the 3MF file

CORE = '{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}'
KNOWN_TO_BAMBU = {'grid', 'gyroid', 'cubic', 'triangles', 'tri-hexagon', 'honeycomb', 'zig-zag'}  # PrintConfig.cpp


def _file(js, size, asked, title):
    data = base64.b64decode(js.run(('m', 'mesh', box(*size), FACES), ('s', 'settle', asked), ('f', 'file', of('m'), of('s'), title))['base64'])
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.testzip() is None
        return data, {n: z.read(n) for n in z.namelist()}


@GEOMETRY
@given(size=st.tuples(*[st.floats(1, 200)] * 3), up=st.sampled_from(sorted(DIRECTIONS)), density=st.integers(5, 100),
       title=st.text(max_size=30), pattern=st.sampled_from(['grid', 'gyroid', 'cubic', 'triangles', 'tri-hexagon', 'honeycomb', 'rectilinear']))
@example(size=(10, 20, 30), up='+X', density=100, title='</metadata>"&\x00\ufffe]]>', pattern='gyroid')
def test_the_3mf_holds_the_part_and_its_settings(js, size, up, density, title, pattern):
    from reference_inputs import mesh
    data, files = _file(js, size, {'material': 'pla', 'up': up, 'density': density, 'pattern': pattern, 'walls': 4}, title)
    triangles, unit = mesh.parse_3mf(data)  # the reader that Mirum uses for the files people add
    axis = 'XYZ'.index(up[1])
    want = np.array(size)[[(axis + 1) % 3, (axis + 2) % 3, axis]]
    extent = triangles.reshape(-1, 3).max(0) - triangles.reshape(-1, 3).min(0)
    assert unit == 1 and extent[2] == pytest.approx(size[axis], abs=1e-3) and sorted(extent) == pytest.approx(sorted(want), abs=1e-3)
    assert mesh.measure(triangles, 1.0)['volume_mm3'] == pytest.approx(math.prod(size), rel=1e-3)
    model = ET.fromstring(files['3D/3dmodel.model'])
    clean = re.sub('[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]', '', title)
    # XML reads a carriage return as a line end and evens out spaces in attributes, so only the words are compared
    assert model.find(f'{CORE}metadata[@name="Title"]').text is None or model.find(f'{CORE}metadata[@name="Title"]').text.split() == clean.split()
    assert model.find(f'{CORE}metadata[@name="Application"]').text == 'Mirum'
    part = ET.fromstring(files['Metadata/model_settings.config']).find('object')
    kept = {m.get('key'): m.get('value') for m in part.findall('metadata')}
    assert part.get('id') == model.find(f'{CORE}resources/{CORE}object').get('id') == part.find('part').get('id')
    assert kept['sparse_infill_density'] == f'{density}%' and kept['wall_loops'] == '4' and kept['layer_height'] == '0.2'
    assert kept['sparse_infill_pattern'] in KNOWN_TO_BAMBU and (density < 100 or kept['sparse_infill_pattern'] == 'zig-zag')


def test_a_metal_part_is_its_shape_and_a_note(js):
    _, files = _file(js, (30, 30, 30), {'material': 'ti64', 'density': 30}, 'Bracket')
    assert 'Metadata/model_settings.config' not in files
    assert '30% gyroid lattice inside a 1.5 mm wall. This file holds the outer shape only' in files['3D/3dmodel.model'].decode()


def test_the_same_part_gives_the_same_file(js):
    assert _file(js, (10, 20, 30), {'material': 'pla'}, 'a')[0] == _file(js, (10, 20, 30), {'material': 'pla'}, 'a')[0]


# ------------------------------------------------------------------ strength: closed formulas

@pytest.mark.parametrize('asked, stress', [
    ({'material': 'al6061'}, 310), ({'material': 'a36'}, 480), ({'material': 'xps'}, .379), ({'material': 'acrylic'}, 110),
    ({'material': '316l'}, 630), ({'material': 'spruce', 'grain': 'X'}, 70), ({'material': 'spruce', 'grain': 'Z'}, 2.6),
    ({'material': 'pla', 'density': 100}, 76), ({'material': 'pla', 'density': 100, 'up': '-Y'}, 76),
    ({'material': 'pla', 'density': 100, 'up': '+X'}, 68), ({'material': 'pet-cf', 'density': 100, 'up': '+X'}, 49)])
def test_a_solid_bar_bends_as_the_beam_formula_says(js, asked, stress):
    """100 x 10 x 10 mm, held at one end: F = stress x b h^2 / (6 L)."""
    r = breaks(js, (100, 10, 10), asked)
    assert r['force'] == pytest.approx(stress * 1000 / 6 / 100, rel=.09)
    assert r['at'][0] < 12 and min(r['at'][2], 10 - r['at'][2]) < 1  # at the held end, on the top or bottom


@pytest.mark.parametrize('asked, stress, way', [
    ({'material': 'al6061'}, 310, '+X'), ({'material': 'al6061'}, 310, '-X'), ({'material': 'pla', 'density': 100}, 39, '+X'),
    ({'material': 'pla', 'density': 100, 'up': '+X'}, 35, '+X'), ({'material': 'spruce', 'grain': 'X'}, 70, '+X'),
    ({'material': 'spruce', 'grain': 'X'}, 38.7, '-X'), ({'material': 'spruce', 'grain': 'Z'}, 2.6, '+X')])
def test_a_solid_bar_pulls_apart_at_strength_times_area(js, asked, stress, way):
    assert breaks(js, (60, 10, 6), asked, way=way)['force'] == pytest.approx(stress * 60, rel=.06)


def test_layers_come_apart_where_a_part_is_printed_standing_up(js):
    flat, standing = (breaks(js, (80, 12, 8), {'material': 'paht-cf', 'density': 100, 'up': up}) for up in ('+Z', '+X'))
    assert standing['mode'] == 'layers' and flat['mode'] == 'material' and standing['force'] < .6 * flat['force']


def test_metal_bends_for_good_before_it_breaks(js):
    r = breaks(js, (100, 10, 10), {'material': 'a36'})
    assert r['bends'] / r['force'] == pytest.approx(290 / 480, rel=.03) and breaks(js, (100, 10, 10), {'material': 'pla'})['bends'] is None


@pytest.mark.parametrize('cells', [[30, 30, 5], [40, 12, 5], [12, 40, 5], [60, 10, 5]])
def test_a_box_that_fits_its_cells_fills_them(js, cells):
    """Also where the cells are longer one way than the other: no cell at the side counts as partly empty."""
    assert js.run(('m', 'mesh', box(20, 20, 8), FACES), ('s', 'settle', {'material': 'al6061'}), ('b', 'stand', of('m'), '+Z'),
                  ('v', 'filled', of('b'), of('s'), cells)) == pytest.approx(20 * 20 * 8, rel=1e-6)


def test_what_cannot_be_worked_out_is_refused(js):
    for load, says in [(dict(held='-X', pushed='-X'), 'are the same'), (dict(size=(0, 5, 5)), 'no surface')]:
        with pytest.raises(Refused, match=says):
            breaks(js, load.pop('size', (50, 5, 5)), {'material': 'pla'}, **load)


@STRENGTH
@given(size=st.tuples(st.floats(40, 90), st.floats(8, 20), st.floats(6, 20)), scale=st.floats(.3, 6),
       material=st.sampled_from(['al6061', 'xps', 'acrylic', 'birch']), way=st.sampled_from(['+X', '-Y', '-Z']))
def test_a_part_twice_as_large_takes_four_times_the_force(js, size, scale, material, way):
    one, other = (breaks(js, [v * k for v in size], {'material': material}, way=way, bricks=2500)['force'] for k in (1, scale))
    assert other == pytest.approx(one * scale**2, rel=1e-3)


@STRENGTH
@given(size=st.tuples(st.floats(40, 90), st.floats(8, 20), st.floats(6, 20)), order=st.sampled_from(list(itertools.permutations(range(3)))))
@example(size=(86, 17.25, 10), order=(0, 2, 1))  # its bricks are longer one way than the other
def test_the_force_does_not_depend_on_how_the_part_is_drawn(js, size, order):
    """Bending about the same side of a metal bar, with the bar lying along any axis."""
    name = ['XYZ'[order.index(k)] for k in range(3)]  # where the bar's length, width and height went
    turned = [size[k] for k in order]
    one = breaks(js, size, {'material': 'al6061'}, bricks=2500)['force']
    other = breaks(js, turned, {'material': 'al6061'}, held='-' + name[0], pushed='+' + name[0], way='-' + name[2], bricks=2500)['force']
    assert other == pytest.approx(one, rel=1e-6)


@STRENGTH
@given(density=st.integers(5, 80), more=st.integers(10, 20), walls=st.integers(1, 5), up=st.sampled_from(['+Z', '+X']),
       pattern=st.sampled_from(['grid', 'gyroid', 'honeycomb', 'rectilinear']))
def test_more_infill_and_more_walls_never_weaken_a_part(js, density, more, walls, up, pattern):
    asked = {'material': 'pla', 'density': density, 'walls': walls, 'pattern': pattern, 'up': up}
    base = breaks(js, (80, 16, 12), asked, bricks=2500)['force']
    assert breaks(js, (80, 16, 12), {**asked, 'density': density + more}, bricks=2500)['force'] > .99 * base
    assert breaks(js, (80, 16, 12), {**asked, 'walls': walls + 1}, bricks=2500)['force'] > .99 * base


def test_a_starting_load_holds_one_end_and_pushes_the_other(js):
    start = js.run(('m', 'mesh', box(20, 90, 5), FACES), ('l', 'startingLoad', of('m')))
    faces = [sorted(start['held'].values() if isinstance(start['held'], dict) else start['held']),
             sorted(start['pushed']['triangles'].values() if isinstance(start['pushed']['triangles'], dict) else start['pushed']['triangles'])]
    assert faces == [ENDS['-Y'], ENDS['+Y']] and start['direction'] == [0, 0, -1]


@pytest.mark.parametrize('side', sorted(ENDS))
def test_a_click_picks_the_whole_flat_face(js, side):
    for triangle in ENDS[side]:
        assert js.run(('m', 'mesh', box(20, 30, 40), FACES), ('f', 'face', of('m'), triangle)) == ENDS[side]


# ------------------------------------------------------------------ the test bar, and bars that a person broke

def bar(js, test, asked, **options):
    return js.run(('s', 'settle', asked), ('b', 'testBar', of('s'), test, options))


# what a data sheet says, MPa: bent and pulled
@pytest.mark.parametrize('asked, bent, pulled', [
    ({'material': 'pla', 'density': 100}, 76, 39), ({'material': 'pla', 'density': 100, 'up': '+X'}, 68, 35), ({'material': 'pa6-cf', 'density': 100}, 151, 102),
    ({'material': 'pa6-cf', 'density': 100, 'up': '+X'}, 80, 48), ({'material': 'spruce', 'grain': 'X'}, 70, 70), ({'material': 'spruce', 'grain': 'Y'}, 2.6, 2.6),
    ({'material': 'acrylic'}, 110, 71), ({'material': 'xps'}, .379, .207)])
def test_a_solid_test_bar_gives_the_data_sheet_back(js, asked, bent, pulled):
    one, two = bar(js, 'bend', asked), bar(js, 'pull', asked)
    # the model adds the shear of a bent bar to its bending, which tells in thick foam
    assert one['stress'] == pytest.approx(bent, rel=.11 if asked['material'] == 'xps' else .07) and two['stress'] == pytest.approx(pulled, rel=.05)
    long, wide, thick = one['size']
    assert one['force'] == pytest.approx(one['stress'] * 2 * wide * thick**2 / (3 * one['span'])) and two['force'] == pytest.approx(two['stress'] * wide * thick)
    assert abs(one['at'][0] - long / 2) < 4 and one['low'] < one['force'] < one['high']


@PURE
@given(material=st.sampled_from(sorted(MATERIALS)), measured=st.fixed_dictionaries({}, optional={'main': st.floats(.2, 3), 'across': st.floats(.2, 3)}))
def test_what_a_person_measured_scales_only_the_strengths(js, material, measured):
    m, got = MATERIALS[material], js.run(('s', 'settle', {'material': material, 'measured': measured}), ('m', 'measuredMaterial', of('s')))
    main = measured.get('main', 1)
    across = measured.get('across', min(1, main))  # a weak spool is not taken to be strong across its layers
    if m['process'] == 'none' and not m.get('grain'):
        across = main
    along = {'strength_z', 'bending_z', 'crush_z'} if m.get('grain') else {'strength', 'bending', 'yields'}
    for key, value in m.items():
        if key in ('strength', 'bending', 'strength_z', 'bending_z', 'crush_z', 'shear', 'yields'):
            assert got[key] == pytest.approx(value * (main if key in along or key == 'yields' else across)), key
        elif key != 'url':
            assert got[key] == value


@pytest.mark.parametrize('factor', [.19, 3.1, 0, -1, 'much'])
def test_a_measured_bar_far_off_the_data_sheet_is_refused(js, factor):
    with pytest.raises(Refused, match='Your own strength'):
        js.run(('s', 'settle', {'material': 'pla', 'measured': {'main': factor}}))


@settings(max_examples=examples(6))
@given(main=st.floats(.3, 1), across=st.floats(.3, 1), density=st.integers(5, 100), up=st.sampled_from(['+Z', '+X']))
def test_a_part_breaks_at_the_share_that_the_bars_did(js, main, across, density, up):
    asked = {'material': 'petg', 'density': density, 'up': up}
    plain, own = (breaks(js, (80, 16, 12), {**asked, **more}, bricks=2500) for more in ({}, {'measured': {'main': main, 'across': across}}))
    assert min(main, across) * plain['force'] * .999 <= own['force'] <= max(main, across) * plain['force'] * 1.001
    both = breaks(js, (80, 16, 12), {**asked, 'measured': {'main': main, 'across': main}}, bricks=2500)
    assert both['force'] == pytest.approx(main * plain['force'], rel=1e-6) and both['at'] == plain['at']


# ------------------------------------------------------------------ strength: published tests of printed bars

# Bending, PLA, 80 x 10 x 4 mm on 60 mm (doi.org/10.3390/polym18131619): pattern, density, MPa
BENT = [('honeycomb', 50, 64), ('honeycomb', 70, 71), ('honeycomb', 90, 77), ('gyroid', 70, 69), ('gyroid', 90, 76), ('grid', 100, 81.93)]
# PLA+ printed on a Bambu Lab P1S, middle of the published lowest and highest (preprints.org/manuscript/202512.1115)
PLUS_BENT = [(20, 46.4), (60, 53.9), (100, 61.4)]
PLUS_PULLED = [(20, 26.6), (60, 31.6), (100, 42.9)]
# Pull, ABS, 3 walls, 3 top and bottom layers of 0.3 mm (Fernandez-Vicente and others 2016, 3D Printing and Additive Manufacturing 3(3))
PULLED = [('rectilinear', 20, 15.62), ('rectilinear', 50, 19.58), ('rectilinear', 100, 36.4), ('honeycomb', 20, 16.52), ('honeycomb', 50, 21.78)]
# Pull across the layers, PLA, 60% infill, 3 walls (pmc.ncbi.nlm.nih.gov/articles/PMC12788003)
UPRIGHT = [('grid', 21.91), ('honeycomb', 18.42), ('rectilinear', 16.65)]


def test_published_breaks_fall_in_the_range_that_is_shown(js, names):
    def share(stress, test, material, size, span=None, **asked):
        return stress / bar(js, test, {'material': material, **asked}, size=[80, *size], **({'span': span} if span else {}))['stress']

    along, across = {}, {}
    for pattern, density, stress in BENT:
        along[f'bent {pattern} {density}%'] = share(stress, 'bend', 'pla', (10, 4), 60, density=density, pattern=pattern, walls=2, skins=5)
    for density, stress in PLUS_BENT:
        along[f'PLA+ bent {density}%'] = share(stress, 'bend', 'pla', (10, 4), 64, density=density, walls=2, skins=4)
    for density, stress in PLUS_PULLED:
        along[f'PLA+ pulled {density}%'] = share(stress, 'pull', 'pla', (13, 3.2), density=density, walls=2, skins=4)
    for pattern, density, stress in PULLED:
        along[f'ABS pulled {pattern} {density}%'] = share(stress, 'pull', 'abs', (10, 6), density=density, pattern=pattern, walls=3, skins=3, layer=.28)
    for pattern, stress in UPRIGHT:
        across[f'upright {pattern}'] = share(stress, 'pull', 'pla', (12, 6), density=60, pattern=pattern, walls=3, up='+X')
    print({k: round(v, 2) for k, v in {**along, **across}.items()})
    for ratios, (low, high) in ((along, names['spread']['filament']), (across, names['spread']['layers'])):
        assert all(low < v < high for v in ratios.values()), ratios
    assert all(.8 < v < 1.25 for v in along.values()), along  # along the layers the number itself is close
    assert .95 < math.exp(np.mean(np.log(list(along.values())))) < 1.15


# ------------------------------------------------------------------ in the page

def test_the_page_code_has_no_address_and_ends_no_script():
    text = slicing.script()
    assert '</script' not in text.lower() and '<!--' not in text and 'MIRUM_MATERIALS' not in text
    names = {'http://schemas.microsoft.com/3dmanufacturing/core/2015/02', 'http://schemas.openxmlformats.org/package/2006/content-types',
             'http://schemas.openxmlformats.org/package/2006/relationships', 'http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel'}
    assert set(re.findall(r'https?://[^"\s<]+', text)) == names  # what a 3MF calls its parts; nothing is fetched from there
