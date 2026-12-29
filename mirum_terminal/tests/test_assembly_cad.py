"""Assemblies built for real: what overlaps, what the files hold, and the editor's picture of them. Needs the CAD kernel."""
import csv
import json
import math
import re

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis_profiles import examples

from mirum_terminal import assembly, build, cli, edit_worker, editor, placing, reverie, shapes
from mirum_terminal.assembly import make_model
from mirum_terminal.build import BuildError
from mirum_terminal.tests.test_assembly import block, box, top

cq = pytest.importorskip('cadquery')


def make(model, root, name='thing', **job):
    return build.run({'title': 'Thing', 'shape': name, 'name': name, 'model': model.record(), **job}, name=name, timeout_s=600, root=root)


def failed(result):
    return [c['name'] for c in result['checks'] if not c['passed']]


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp('box')
    return make(box(), root, 'box-with-lid')


@pytest.fixture(scope='module')
def engine():
    made = editor.Engine()
    yield made
    made.close()


# ------------------------------------------------------------------ the files

def test_one_file_holds_every_part_in_its_place_under_its_name(built):
    folder, result = built
    assert not failed(result)
    whole = cq.importers.importStep(str(folder / 'box-with-lid.step'))
    solids = whole.solids().vals()
    assert len(solids) == 6
    volume = {n: cq.importers.importStep(str(folder / 'parts' / f'{n}.step')).val().Volume() for n in ('box', 'lid', 'screw')}
    assert sum(s.Volume() for s in solids) == pytest.approx(volume['box'] + volume['lid'] + 4 * volume['screw'], rel=1e-9)
    corners = sorted((round(s.Center().x), round(s.Center().y)) for s in solids if math.isclose(s.Volume(), volume['screw'], rel_tol=1e-6))
    assert corners == [(7, 7), (7, 63), (93, 7), (93, 63)]
    text = (folder / 'box-with-lid.step').read_text()
    assert all(f"PRODUCT('{n}'" in text for n in ('box_with_lid', 'box', 'lid', 'screw'))  # what a CAD program shows in its tree


def test_the_parts_list_counts_and_measures(built):
    folder, _ = built
    with open(folder / 'parts-list.csv', encoding='utf-8', newline='') as handle:
        rows = list(csv.DictReader(handle))
    assert [(r['part'], r['quantity']) for r in rows] == [('Box', '1'), ('Lid', '1'), ('Screw', '4')]
    assert float(rows[0]['length x (mm)']) == 100 and all((folder / r['file']).is_file() for r in rows)


def test_a_saved_assembly_builds_again_and_its_parts_do_too(built, tmp_path, capsys):
    folder, result = built
    assert cli.main(['build', str(folder / 'box-with-lid.mir'), '--out', str(tmp_path / 'again'), '--no-view']) == 0
    again, = (tmp_path / 'again').iterdir()
    assert (again / 'mirum.lock').read_bytes() == (folder / 'mirum.lock').read_bytes()
    assert cli.main(['drawing', str(folder / 'parts' / 'lid.step'), '--out', str(tmp_path / 'drawn')]) == 0  # a drawing is of one part
    assert len(list((tmp_path / 'drawn').glob('*/lid-drawing.pdf'))) == 1
    assert cli.main(['drawing', str(folder / 'box-with-lid.step'), '--out', str(tmp_path / 'whole')]) == 0  # and one of the whole
    assert [p.name for p in (tmp_path / 'whole').glob('*/*.pdf')] == ['box-with-lid-assembly.pdf']
    (tmp_path / 'alone.step').write_bytes((folder / 'box-with-lid.step').read_bytes())  # without the designs nobody knows its parts
    assert cli.main(['drawing', str(tmp_path / 'alone.step'), '--out', str(tmp_path / 'none')]) == 1
    assert 'holds 6 parts' in capsys.readouterr().err and not list((tmp_path / 'none').glob('*/*.pdf'))


def test_the_view_draws_each_part_once_and_places_it(built):
    folder, _ = built
    data = json.loads(re.search(r'^const data = (.*);$', (folder / 'view.html').read_text(encoding='utf-8'), re.M).group(1))
    assert [p['name'] for p in data['parts']] == ['Box', 'Lid', 'Screw']
    assert [p['mesh'] for p in data['placed']] == [0, 1, 2, 2, 2, 2]
    assert sorted((p['place'][3], p['place'][7]) for p in data['placed'][2:]) == [(7, 7), (7, 63), (93, 7), (93, 63)]


# ------------------------------------------------------------------ parts that overlap

def test_parts_that_overlap_are_a_failed_check_with_how_much(tmp_path):
    model = placing.change(box(), 'box_with_lid', {'do': 'attach', 'name': 'cover', 'to': None}).model
    model = placing.change(model, 'box_with_lid', {'do': 'move', 'name': 'cover', 'along': 2, 'text': '38', 'own': True}).model
    folder, result = make(model, tmp_path)
    assert any(n.startswith('Body and Cover overlap by') for n in failed(result))
    found = json.loads((folder / 'report.json').read_text())['touching']['overlaps']
    assert ['Body', 'Cover'] in [o['parts'] for o in found]


def test_a_draft_with_parts_that_overlap_can_be_refused_instead(tmp_path):
    model = make_model([top('place a = block_shape;', 'place b = block_shape { move = [9 mm, 0 mm, 0 mm]; }'), block('block')])
    with pytest.raises(BuildError, match='Parts take up the same space: A and B overlap by 100 mm3'):
        make(model, tmp_path, strict=True)
    assert not list(tmp_path.iterdir())


def test_a_part_that_touches_nothing_is_said_not_failed(tmp_path):
    model = make_model([top('array row = block_shape { grid = [[10 mm, 0 mm, 0 mm, 3]]; }', 'place far = block_shape { move = [90 mm, 0 mm, 0 mm]; }'), block('block')])
    _, result = make(model, tmp_path)
    assert not failed(result) and any(n.startswith('Not touching the rest: Far.') for n in result['notes'])


def test_a_part_that_cannot_be_built_is_named(tmp_path):
    bad = block('bad', extra='').replace(b'}\n}\n', b'}\n  fillet round { target = body; edges = body.side_edges; radius = 40 mm; }\n}\n')
    with pytest.raises(BuildError, match='^Bad: '):
        make(make_model([top('place one = bad_shape;', uses=('bad',)), bad]), tmp_path)


SIDE, AT, TURN = st.integers(4, 20), st.integers(-24, 24), st.integers(0, 3)


@given(SIDE, SIDE, SIDE, SIDE, st.tuples(AT, AT, AT), TURN)
@settings(max_examples=examples(25), deadline=None, suppress_health_check=list(HealthCheck))
def test_two_blocks_overlap_by_the_volume_of_their_common_box(side, tall, other, high, at, quarter):
    """Against the exact answer for boxes, wherever one stands to the other. Blocks that only touch do not overlap."""
    job = {'unit': 'stack', 'timeout_s': 60, 'model': make_model([
        top('place a = one_shape;', f'place b = two_shape {{ turn = [["Z", {90 * quarter} deg]]; move = [{at[0]} mm, {at[1]} mm, {at[2]} mm]; }}', uses=('one', 'two')),
        block('one', size=side, height=tall), block('two', size=other, height=high)]).record()}
    from engineering.program.adapters import _occt_construct_worker as occt
    occt._load_occ()
    shared = [min(side / 2, at[k] + other / 2) - max(-side / 2, at[k] - other / 2) for k in (0, 1)] + [min(tall, at[2] + high) - max(0, at[2])]
    expected = math.prod(max(0, s) for s in shared)
    while not (found := edit_worker.run({**job, 'measure': True}, occt)['measured'])['done']:
        pass
    assert found['count'] == (expected > 0)
    if expected:
        assert found['overlaps'][0]['volume'] == pytest.approx(expected, rel=1e-6) and found['overlaps'][0]['placed'] == ['a', 'b']
    seen = edit_worker.run(job, occt)['model']
    assert seen['volume'] == pytest.approx(side**2 * tall + other**2 * high)
    assert seen['low'] == pytest.approx([min(-side / 2, at[0] - other / 2), min(-side / 2, at[1] - other / 2), min(0, at[2])], abs=1e-6)


# ------------------------------------------------------------------ the editor

def _session(engine, root, what=reverie.DESIGNS / 'box-with-lid' / 'box-with-lid.mir'):
    return editor.Session(editor.open_design(str(what), root), root, engine=engine)


def _edit(s, **asked):
    answer = s.edit({'number': s.number, **asked})
    assert 'refused' not in answer, answer
    return answer['state']


def _measured(s):
    while not (found := s.measure({'number': s.number})['measured'])['done']:
        pass
    return found


def test_the_editor_shows_what_overlaps_after_a_move(engine, tmp_path):
    s = _session(engine, tmp_path)
    state = s.state()
    assert [p['name'] for p in state['assembly']['placed']] == ['body', 'cover', 'screws'] and state['model']['open'] == 'box_with_lid'
    seen = s.look({})
    assert seen['failed'] is None and seen['model']['made_by'] == [['body'], ['cover']] + [['screws']] * 4
    assert _measured(s)['count'] == 0
    _edit(s, do='move', name='screws', along=2, text='41')
    found = _measured(s)
    assert found['count'] == 4 and all(o['placed'] == ['body', 'screws'] or o['placed'] == ['cover', 'screws'] for o in found['overlaps'])
    _edit(s, do='undo')
    assert _measured(s)['count'] == 0
    assert s.measure({'number': s.number - 1})['measured'] is None  # about a picture that is gone


def test_a_part_of_an_assembly_opens_with_its_steps_and_undo_goes_back_to_it(engine, tmp_path):
    s = _session(engine, tmp_path)
    before = s.look({})['model']['volume']
    state = _edit(s, do='open', design='box')
    assert state['assembly'] is None and state['design']['tree'] and s.look({})['model']['volume'] < before
    assert set(state['model']['shared']['length']) == {'Box with lid', 'Lid'}
    assert set(_edit(s, do='size', name='length', text='120')['also']) == {'Box with lid', 'Lid'}
    assert _edit(s, do='open', design='box_with_lid')['design']['sizes'][0]['worth'] == '120 mm'
    assert s.look({})['model']['high'][0] == pytest.approx(120)
    assert _edit(s, do='undo')['model']['open'] == 'box'  # where the change was made
    assert not s.unsaved
    refused = s.edit({'number': s.number, 'do': 'open', 'design': 'nothing'})
    assert 'not in the assembly' in refused['refused']


def test_a_part_that_cannot_be_built_is_named_in_the_assembly(engine, tmp_path):
    s = _session(engine, tmp_path)
    _edit(s, do='open', design='lid')
    kind = next(k for k, v in s.state()['design']['steps'].items() if v['kind'] == 'extrude')
    _edit(s, do='add', kind='fillet', edges=[f'{kind}.side_edges'], size=50)
    name = next(k for k, v in s.state()['design']['steps'].items() if v['kind'] == 'fillet')
    _edit(s, do='set', step=name, field='radius', text='900')
    _edit(s, do='open', design='box_with_lid')
    seen = s.look({})
    assert seen['model'] is None and seen['failed']['design'] == 'lid' and seen['failed']['why'].startswith('Lid: ')
    assert 'refused' in s.save()


def test_saving_an_assembly_makes_a_new_folder_and_keeps_the_first(engine, built, tmp_path):
    first, _ = built
    kept = {p: p.read_bytes() for p in first.rglob('*') if p.is_file()}
    s = _session(engine, tmp_path, first)
    _edit(s, do='new part', size=100, spot=[50, 35, 45])
    assert len(assembly.split(s.kept)) == 5
    saved = s.save()
    assert 'refused' not in saved and not s.unsaved, saved
    assert (s.folder / 'parts' / 'part-1.step').is_file() and s.folder.parent == tmp_path
    assert {p: p.read_bytes() for p in first.rglob('*') if p.is_file()} == kept
    again = _session(engine, tmp_path, s.folder)
    assert [p['name'] for p in again.state()['assembly']['placed']][-1] == 'part_1'


@pytest.mark.parametrize('first, step, count', [(45, 15, 24), (30, 60, 6), (0, 45, 8), (22.5, 45, 8), (10, 36, 10)])
def test_a_ring_whose_copies_mirror_each_other_is_where_the_design_puts_it(tmp_path, first, step, count):
    """Two turns that mirror each other differ by rounding in the numbers that should be equal, and were taken for one another."""
    pin = block('pin', size=2).replace(b'0 mm - size / 2, 0 mm - size / 2]', b'20 mm, 0 mm]').replace(b'"u", size / 2,', b'"u", 22 mm,').replace(b'"v", size / 2', b'"v", 2 mm').replace(b'"u", 0 mm - size / 2,', b'"u", 20 mm,')
    ring = top(f'array pins = pin_shape {{ turn = [["Z", {first} deg]]; ring = ["Z", {step} deg, {count}]; }}', name='crown', uses=('pin',))
    _, result = make(make_model([ring, pin]), tmp_path, 'crown')
    assert not failed(result) and dict(result['facts'])['Parts'] == str(count)


# ------------------------------------------------------------------ the ready-made one

def test_the_laptop_still_fits_together_at_another_size(tmp_path):
    shape = shapes.get('laptop-enclosure')
    model = shape.spec({'width': 340, 'depth': 235})
    _, result = make(model, tmp_path, 'laptop-enclosure')
    assert not failed(result), failed(result)
    assert dict(result['facts'])['Parts'] == '89' and dict(result['facts'])['Size'].startswith('340')
