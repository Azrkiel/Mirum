"""Hinges and slides with the real CAD kernel: what is hit and where, what a build says about it, and the editor. Needs the CAD kernel."""
import json
import math
import random
import time

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from hypothesis_profiles import examples

from mirum_terminal import assembly, build, placing, reverie, shapes, use_backend
from mirum_terminal.assembly import make_model
from mirum_terminal.steps import EditError
from mirum_terminal.tests.test_assembly import block, top

use_backend()
cq = pytest.importorskip('cadquery')

import mirum_recheck  # noqa: E402
from engineering.program import assembly_build, assembly_tree, motion  # noqa: E402
from engineering.program.source_map import source_map  # noqa: E402
from mirum_recheck.sweep import recheck_checks  # noqa: E402


def way(kind, low, high, moving, *still, axis='Z'):
    """The walk of one joint through the origin, of parts given as CAD shapes."""
    shapes_ = {'moving': moving.val().wrapped, **{f's{k}': s.val().wrapped for k, s in enumerate(still)}}
    boxes = {n: assembly_build.box(s) for n, s in shapes_.items()}
    asm = assembly_tree.Assembly('a', 'a', [assembly_tree.Item(k, n, assembly_tree.Part(n, boxes[n]), assembly_tree.IDENTITY) for k, n in enumerate(shapes_)])
    record = {'joints': [{'name': 'j', 'kind': kind, 'axis': axis, 'through': ['0', '0', '0'], 'from': str(low), 'to': str(high), 'at': '0', 'on': None, 'moves': ['moving']}]}
    out = motion.Walk(asm, record, 'j', assembly_build.kernel(shapes_))
    out.boxes = boxes
    return out.run()


def bar(length, wide, tall=4.0, x=0.0):
    """A bar from the hinge line outwards. Its upper side goes through the line."""
    return cq.Workplane('XY').box(length, wide, tall, centered=False).translate((x, -wide, 0))


def pin(r, far, angle, tall=4.0):
    return cq.Workplane('XY').circle(r).extrude(tall).translate((far * math.cos(angle), far * math.sin(angle), 0))


@settings(max_examples=examples(200), deadline=None)
@given(length=st.floats(10, 60), wide=st.floats(1, 6), r=st.floats(.3, 4), part=st.floats(.2, 1.15), angle=st.floats(30, 160))
def test_a_bar_that_turns_hits_a_pin_where_the_angles_say(length, wide, r, part, angle):
    """At each distance from the hinge line the pin begins at one angle and the bar ends at another. They meet where the least is
    left between the two."""
    far, end = length * part, math.hypot(length, wide)
    assume(far > r + 2)
    low, high = far - r, min(far + r, end)
    begin = None
    if low < high:
        begin = min(angle - math.degrees(math.acos(min(1, (x * x + far * far - r * r) / (2 * x * far)))) + math.degrees(math.acos(min(1, length / x)))
                    for x in (low + (high - low) * k / 3000 for k in range(3001)))
        assume(begin > 1)
    w = way('hinge', 0, 175, bar(length, wide), pin(r, far, math.radians(angle)))
    hits = [h for p in w.pairs for h in p.hits]
    if begin is None:
        assert not hits
    elif hits or high - low >= .1:
        mm = math.degrees(1 / min(end, far + r))
        assert len(hits) == 1 and begin - .01 <= hits[0][0] <= begin + .11 * mm + .01


@settings(max_examples=examples(120), deadline=None)
@given(size=st.floats(2, 20), r=st.floats(.3, 6), away=st.floats(15, 80), off=st.floats(-1.4, 1.4), axis=st.sampled_from('XY'))
def test_a_block_that_slides_hits_a_pin_where_it_stands(size, r, away, off, axis):
    side = off * size
    x, y = (away, side) if axis == 'X' else (side, away)
    w = way('slide', 0, 100, cq.Workplane('XY').box(size, size, 4), cq.Workplane('XY').circle(r).extrude(4).translate((x, y, -2)), axis=axis)
    hits = [h for p in w.pairs for h in p.hits]
    past = abs(side) - size / 2  # how far the pin's middle is beside the block
    if past >= r:
        assert not hits
        return
    begin = away - size / 2 - (r if past <= 0 else math.sqrt(r * r - past * past))
    assume(begin > .01)
    if r - past < .1 and not hits:
        return
    assert len(hits) == 1 and begin - 1e-6 <= hits[0][0] <= begin + .11 + 1e-3
    end = away + size / 2 + (r if past <= 0 else math.sqrt(r * r - past * past))
    assert hits[0][1] == pytest.approx(min(end, 100), abs=1.1)


@pytest.mark.parametrize('n', range(20))
def test_a_thin_fin_in_the_way_is_found(n):
    """A fin of 0.3 mm in the way of a bar of 100 mm, where looking at every degree would step over it."""
    rnd = random.Random(n)
    angle, inside = rnd.uniform(10, 165), rnd.uniform(60, 95)
    fin = cq.Workplane('XY').box(3, .3, 3, centered=(True, True, False)).translate((inside, 0, 0)).rotate((0, 0, 0), (0, 0, 1), angle)
    thin = cq.Workplane('XY').box(100, .3, 3, centered=(False, True, False))
    w = way('hinge', 0, 175, thin, fin)
    (begin, end, volume, _), = w.pairs[0].hits
    half = math.degrees(.3 / inside)  # both are 0.15 mm thick to either side
    assert begin == pytest.approx(angle - half, abs=.07) and volume > 0
    assert angle + half - math.degrees(1.1 / 100) <= end <= angle + half + .07  # the end is found within 1 mm of the bar's way


# ------------------------------------------------------------------ whole assemblies

HINGED = '''language mirum "0.7";
assembly chest {
  use part block_shape = block;
  place base = block_shape;
  place cover = block_shape { move = [0 mm, 0 mm, 10 mm]; }
  place wall = block_shape { move = [0 mm, 21 mm, 10 mm]; }
  place drawer = block_shape { move = [40 mm, 0 mm, 0 mm]; }
  place stop = block_shape { move = [70 mm, 0 mm, 0 mm]; }
  joint hinge_line = hinge { moves = [cover]; axis = "X"; through = [0 mm, 5 mm, 10 mm]; from = -90 deg; to = 0 deg; at = AT deg; }
  joint pull = slide { moves = [drawer]; axis = "X"; from = 0 mm; to = FAR mm; }
  check no_interference;
  check moves(hinge_line, pull);
}
'''


OPEN = [(-5, 0), (-5, 0), (-5, 0), (5, 10), (16, 10)]  # where each block begins in y and z with the cover turned back


def chest(at='0', far='15'):
    return make_model([HINGED.replace('AT', at).replace('FAR', far).encode(), block('block')])


def make(model, root, name='thing', **job):
    return build.run({'title': 'Thing', 'shape': name, 'name': name, 'model': model.record(), **job}, name=name, timeout_s=600, root=root)


def rechecked(folder, compiled):
    """Whether the rechecker agrees with the certificates of a build."""
    said = json.loads((folder / 'report.json').read_text())['certificates']
    sources = {compiled.hashes[n]: s for n, s in compiled.linked.items()}
    units = compiled.graph.units
    found = mirum_recheck.recheck_units({h: source_map(sources[h]) for h in units}, compiled.graph.root,
                                        ir_bytes={h: u.compiled.ir_bytes for h, u in units.items()}, sources=sources)
    assert all(r['agree'] for r in found.values()), found
    records = {h: r['record'] for h, r in found.items() if 'record' in r}
    return [recheck_checks(records, h, said[compiled.names[h]]) for h in records]


def test_a_build_says_what_is_in_the_way_and_where(tmp_path):
    folder, result = make(chest(far='30'), tmp_path)
    rows = {c['name']: c['passed'] for c in result['checks']}
    bad = [n for n, good in rows.items() if not good]
    assert 'Pull: Drawer hits Stop from 20 mm to 30 mm' in bad and not any('Hinge line: ' in n for n in bad)
    assert any(n.startswith('Hinge line: nothing in the way from -90 deg to 0 deg') for n in rows)
    assert any(n == 'Hinge line at -90 deg and Pull at 30 mm: Drawer hits Stop' for n in bad)
    assert all(r['agree'] for r in rechecked(folder, assembly.compile_model(chest(far='30'))))


def test_a_build_with_free_ways_holds_and_stands_at_its_position(tmp_path):
    model = chest(at='-90')
    folder, result = make(model, tmp_path)
    assert all(c['passed'] for c in result['checks'])
    assert any('at any of their ends together' in c['name'] for c in result['checks'])
    assert any('looked every 0.1 mm' in n for n in result['notes'])  # the cover touches the base
    boxes = [s.BoundingBox() for s in cq.importers.importStep(str(folder / 'thing.step')).solids().vals()]
    assert sorted((round(b.ymin, 6), round(b.zmin, 6)) for b in boxes) == OPEN
    again, notes = assembly.load(folder / 'thing.mir')
    assert not notes and assembly.compile_model(again).hashes == assembly.compile_model(model).hashes
    checked = rechecked(folder, assembly.compile_model(model))
    assert checked and all(r['agree'] for r in checked), checked


def test_the_laptop_opens_and_closes_without_hitting_anything(tmp_path):
    model = shapes.get('laptop-enclosure').spec({})
    compiled = assembly.compile_model(model)
    since = time.perf_counter()
    measured = assembly_build.run(compiled.graph)
    spent = time.perf_counter() - since
    way_, = (c for c in measured['checks'] if c['kind'] == 'moves')
    assert way_['state'] == 'passed' and way_['seconds']['moves'] < 60 and spent < 120, spent
    near = way_['joints'][0]
    assert not near['proven'] and len(near['pairs']) > 200  # the lid lies on the two hinges, and could reach every key
    record = compiled.unit(model.root).record
    rows = [{k: v for k, v in way_.items() if k != 'seconds'}]
    only = {**record, 'checks': [c for c in record['checks'] if c['kind'] == 'moves']}
    records = {h: only if h == compiled.graph.root else u.compiled.record for h, u in compiled.graph.units.items() if u.compiled.unit_kind == 'assembly'}
    assert recheck_checks(records, compiled.graph.root, {'boxes': measured['boxes'], 'checks': rows})['agree']


def test_a_way_that_takes_too_long_is_not_called_free():
    compiled = assembly.compile_model(chest())
    measured = assembly_build.run(compiled.graph, going=lambda check: False)
    assert measured['checks'][1]['state'] == 'not_evaluated' and 'no time left' in measured['checks'][1]['why']


# ------------------------------------------------------------------ in the editor

def edit(model, **asked):
    return placing.change(model, model.root, asked).model


def source(model):
    return model.sources[model.root].decode()


def test_a_part_that_moves_can_be_renamed_and_deleted():
    model = chest()
    named = edit(model, do='rename', name='cover', to='Top half')
    assert 'moves = [top_half]' in source(named) and 'check moves(hinge_line, pull);' in source(named)
    gone = edit(model, do='delete', name='cover')
    assert 'hinge_line' not in source(gone) and 'check moves(pull);' in source(gone) and 'joint pull' in source(gone)
    assert 'moves(' not in source(edit(gone, do='delete', name='drawer'))
    more = make_model([source(model).replace('moves = [drawer];', 'moves = [drawer, stop]; on = wall;').encode(), block('block')])
    assert 'moves = [stop]; ' in ' '.join(source(edit(more, do='delete', name='drawer')).split())
    with pytest.raises(EditError, match='Pull is on it'):
        edit(more, do='delete', name='wall')


def test_new_parts_come_before_the_joints():
    model = edit(chest(), do='place', design='block', spot=[0, 0, 50])
    model = edit(model, do='again', name='base', size=20)
    assert source(model).index('place base_2') < source(model).index('joint hinge_line') and assembly.compile_model(model).placed == 7
    assert placing.Placing(model, model.root).record()['checks'] == ['No two parts may overlap', 'Hinge line and Pull: nothing in the way']


def test_an_assembly_with_joints_is_no_single_part():
    with pytest.raises(reverie.SizeError, match='assembly of several parts'):
        reverie.compile_design(source(chest()).encode())
    old = top('place one = block_shape;')
    assert assembly.is_assembly(old) and assembly.is_assembly(source(chest()).encode())
