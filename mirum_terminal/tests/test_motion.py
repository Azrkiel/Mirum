"""Hinges and slides with the real CAD kernel: what is hit and where, what a build says about it, and the editor. Needs the CAD kernel."""
import json
import math
import random
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from hypothesis_profiles import examples

from mirum_terminal import assembly, build, cli, describe, editor, placing, reverie, shapes, use_backend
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


def test_a_joint_is_built_somewhere_else_with_at(tmp_path, capsys):
    file = tmp_path / 'chest.mir'
    file.write_bytes(assembly.one_file(chest()))
    assert cli.main(['build', str(file), '--at', 'pull=7.5', '--at', 'hinge_line=-90 deg', '--out', str(tmp_path / 'out'), '--no-view']) == 0
    folder, = (tmp_path / 'out').iterdir()
    boxes = [s.BoundingBox() for s in cq.importers.importStep(str(folder / 'chest.step')).solids().vals()]
    assert sorted((round(b.ymin, 6), round(b.zmin, 6)) for b in boxes) == OPEN and any(b.xmin == pytest.approx(42.5) for b in boxes)
    assert 'hinge line at -90 deg and pull at 7.5 mm. A STEP file does not carry the movement' in ' '.join(capsys.readouterr().out.lower().replace('a step', 'A STEP').split())
    for at, says in (('lid=3', 'hinge_line=NUMBER or pull=NUMBER'), ('pull', 'takes'), ('pull=99', 'not between'), ('pull=3 deg', 'pull: ')):
        assert cli.main(['build', str(file), '--at', at, '--out', str(tmp_path / 'no'), '--no-view']) == 1
        assert says in capsys.readouterr().err
    assert not (tmp_path / 'no').exists()
    (tmp_path / 'one.mir').write_bytes(block('one'))
    assert cli.main(['build', str(tmp_path / 'one.mir'), '--at', 'pull=3', '--out', str(tmp_path / 'no'), '--no-view']) == 1


def test_a_description_with_a_collision_on_the_way_goes_back_to_be_fixed(tmp_path):
    with pytest.raises(build.BuildError, match='take up the same space: on the way of what moves, Pull: Drawer hits Stop from 20 mm to 30 mm'):
        make(chest(far='30'), tmp_path, strict=True)


def test_the_example_in_the_guide_for_descriptions_compiles():
    """The two joints that ChatGPT is shown, word for word, in an assembly with parts of those names."""
    lines = [line.strip() for line in describe.ASSEMBLY_GUIDE.splitlines() if line.strip().startswith(('joint ', 'check moves'))]
    assert len(lines) == 3
    points = 'export hinge_line = [0 mm, 5 mm, height];'
    text = '\n'.join(['language mirum "0.7";', 'assembly shown {', '  use part block_shape = block;', *(f'  place {n} = block_shape;' for n in ('body', 'cover', 'drawer')), *lines, '}'])
    assert len(record(make_model([text.encode(), block('block', exports=points)]))) == 2


# ------------------------------------------------------------------ in the pictures

def script(page) -> str:
    text = (Path(assembly.__file__).parent / page).read_text(encoding='utf-8')
    return text[text.index('// <motion>'):text.index('// </motion>')]


def test_both_pages_move_things_with_the_same_script():
    assert script('view.html') == script('editor.html')


@pytest.mark.skipif(shutil.which('node') is None, reason='needs Node')
def test_the_sliders_put_everything_where_the_engine_does():
    """50 positions of two joints on one another, worked out by the page's own script and by the engine."""
    rnd = random.Random(7)
    joints, asked, wanted = [], [], []
    for n in range(50):
        def joint(name, on):
            kind = rnd.choice(('hinge', 'slide'))
            return {'name': name, 'kind': kind, 'axis': rnd.choice('XYZ'), 'through': [str(rnd.randint(-50, 50)) for _ in range(3)], 'from': '-90', 'to': '180',
                    'at': str(rnd.randint(-90, 180)), 'on': on, 'moves': [name]}
        pair = [joint('a', None), joint('b', 'a')]
        values = {j['name']: rnd.uniform(-90, 180) for j in pair}
        now, then = assembly_tree.joint_moves({'joints': pair}, values), assembly_tree.joint_moves({'joints': pair})
        wanted.append([[float(x) for r, v in zip(*assembly_tree.compose(now[k], assembly_tree.inverse(then[k]))) for x in (*r, v)] for k in 'ab'])
        joints.append([{**j, 'axis': 'XYZ'.index(j['axis']), 'through': [float(x) for x in j['through']], 'at': float(j['at'])} for j in pair])
        asked.append(values)
    work = f'{script("view.html")}\nconst J = {json.dumps(joints)}, V = {json.dumps(asked)};\nconsole.log(JSON.stringify(J.map((j, k) => {{ const s = swing(j, V[k]); return [s.a, s.b]; }})));'
    said = json.loads(subprocess.run(['node', '-e', work], capture_output=True, text=True, check=True, timeout=60).stdout)
    for one, other in zip(said, wanted):
        for a, b in zip(one, other):
            assert a == pytest.approx(b, abs=1e-9)


def test_the_saved_view_knows_what_moves_and_what_it_hits(tmp_path):
    from mirum_terminal import preview
    folder, _ = make(chest(far='30'), tmp_path)
    data = preview.read_view(folder / 'view.html')
    lid, pull = data['joints']
    assert (lid['name'], lid['kind'], lid['axis'], lid['hits']) == ('hinge_line', 'hinge', 0, []) and (pull['from'], pull['to'], pull['at']) == (0, 30, 0)
    hit, = pull['hits']
    assert hit['parts'] == ['Drawer', 'Stop'] and hit['from'] == pytest.approx(20, abs=.1) and hit['to'] == 30
    assert sorted(data['placed'][k]['name'] for k in hit['leaves']) == ['Drawer', 'Stop']
    assert {p['name']: p.get('joint') for p in data['placed']} == {'Base': None, 'Cover': 'hinge_line', 'Wall': None, 'Drawer': 'pull', 'Stop': None}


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


def record(model) -> list:
    return placing.Placing(model, model.root).record()['joints']


def test_a_part_becomes_a_hinge_or_a_slide_and_back():
    plain = make_model([top('place base = block_shape;', 'place cover = block_shape { attach = [bottom, base.top]; }', 'place far = block_shape { move = [30 mm, 0 mm, 1 mm]; }',
                            'check no_interference;'), block('block', exports='export top = [0 mm, 5 mm, height]; export bottom = [0 mm, 0 mm, 0 mm];')])
    model = edit(plain, **{'do': 'new joint', 'name': 'cover', 'motion': 'hinge'})
    assert 'language mirum "0.7";' in source(model) and 'check moves(cover_hinge);' in source(model) and plain.sources['block'] == model.sources['block']
    one, = record(model)
    assert (one['line'], one['through'], one['from'], one['to'], one['at'], one['checked']) == ({'point': 'base.top'}, [0, 5, 10], 0, 90, 0, True)
    assert one['lines'] == ['base.top', 'base.bottom', 'far.top', 'far.bottom']
    with pytest.raises(EditError, match='Cover moves already'):
        edit(model, **{'do': 'new joint', 'name': 'cover', 'motion': 'slide'})
    model = edit(model, do='joint', name='cover_hinge', field='to', text='120')
    model = edit(model, do='joint', name='cover_hinge', field='at', text='30 deg')
    model = edit(model, do='joint', name='cover_hinge', field='axis', text='Y')
    model = edit(model, do='joint', name='cover_hinge', field='through', text='far.top')
    assert (record(model)[0]['through'], record(model)[0]['to'], record(model)[0]['at'], record(model)[0]['axis']) == ([30, 5, 11], 120, 30, 1)
    model = edit(model, do='joint', name='cover_hinge', field='through', along=2, text='4')
    assert record(model)[0]['through'] == [30, 5, 4] and [a['text'] for a in record(model)[0]['line']['at']] == ['30 mm', '5 mm', '4 mm']
    for wrong, says in (({'field': 'at', 'text': '130'}, 'not between'), ({'field': 'axis', 'text': 'W'}, 'X, Y or Z'), ({'field': 'through', 'text': 'cover'}, 'point of another'), ({'field': 'speed', 'text': '3'}, 'does not know')):
        with pytest.raises(EditError, match=says):
            edit(model, do='joint', name='cover_hinge', **wrong)
    model = edit(model, do='rename', name='cover_hinge', to='Lid')
    assert record(model)[0]['name'] == 'lid' and 'check moves(lid);' in source(model)
    model = edit(model, **{'do': 'new joint', 'name': 'far', 'motion': 'slide', 'size': 33})
    assert record(model)[1]['to'] == 20 and len(assembly.compile_model(model).unit(model.root).record['checks']) == 3
    back = edit(edit(model, do='joint', name='lid', drop=True), do='joint', name='far_slide', drop=True)
    assert record(back) == [] and 'moves' not in source(back)


def test_the_editor_finds_what_is_in_the_way_a_little_at_a_time(tmp_path):
    (tmp_path / 'chest.mir').write_bytes(assembly.one_file(chest(far='30')))
    s = editor.Session(editor.open_design(str(tmp_path / 'chest.mir'), tmp_path), tmp_path)
    try:
        def ways():
            while not (found := s.measure({'number': s.number, 'ways': True})['measured'])['done']:
                pass
            return {j['name']: [(h['parts'], round(h['from'], 1), round(h['to'], 1)) for h in j['hits']] for j in found['joints']}
        assert ways() == {'hinge_line': [], 'pull': [(['Drawer', 'Stop'], 20, 30)]}
        shown = s.look({'number': s.number})['model']
        assert len(shown['edge_of']) == len(shown['edge_counts']) and {shown['made_by'][k][0] for k in shown['edge_of']} == {'base', 'cover', 'wall', 'drawer', 'stop'}
        assert 'refused' not in s.edit({'number': s.number, 'do': 'joint', 'name': 'pull', 'field': 'to', 'text': '19'})
        assert ways() == {'hinge_line': [], 'pull': []}
        assert s.edit({'number': s.number, 'do': 'undo'}).get('refused') is None and ways()['pull']
    finally:
        s.engine.close()


def test_a_part_on_something_that_moves_rides_on_it():
    plain = make_model([top('place base = block_shape;', 'place door = block_shape { move = [0 mm, 0 mm, 10 mm]; }', 'place drawer = block_shape { attach = [top, door.top]; }'), block('block')])
    model = edit(plain, **{'do': 'new joint', 'name': 'door', 'motion': 'hinge'})
    model = edit(model, **{'do': 'new joint', 'name': 'drawer', 'motion': 'slide', 'size': 10})
    door, drawer = record(model)
    assert drawer['on'] == 'door_hinge' and drawer['rides'] == 'door' and door['on'] is None and door['moves'] == ['door']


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
