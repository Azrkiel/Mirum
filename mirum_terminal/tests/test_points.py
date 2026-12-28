"""The points of a part that an assembly attaches things to: added by pointing at the part, changed and renamed in the editor."""
import base64

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import assembly, editor, placing, reverie, steps
from mirum_terminal.steps import Design, EditError, change

BOX = (reverie.DESIGNS / 'box-with-lid' / 'parts' / 'box.mir').read_bytes()


def do(source, **edit):
    made = change(source, {'do': 'point', **edit})
    Design(made.source)
    return made.source


def points(source):
    return {p['name']: [v['let'] or v['text'] for v in p['at']] for p in Design(source).points()}


def test_a_point_that_was_clicked_follows_the_size_it_lies_at():
    source = do(BOX, at=[50.0, 0.0, 40.0])  # half of length; length is 100, width 70 and height 40
    assert points(source) == {'rim': ['0 mm', '0 mm', 'height'], 'point_1': ['length / 2', '0 mm', 'height']}
    source = do(source, at=[12.3456789, -3.0, 7.0])
    assert points(source)['point_2'] == ['12.345679 mm', '-3 mm', 'screw_inset']
    longer = change(source, {'do': 'size', 'name': 'length', 'text': '200 mm'}).source
    assert [v['worth'] for v in Design(longer).points()[1]['at']] == ['100 mm', '0 mm', '40 mm']


def test_a_place_that_two_sizes_fit_stays_a_number():
    square = change(BOX, {'do': 'size', 'name': 'width', 'text': '100 mm'}).source
    assert points(do(square, at=[100.0, 50.0, 1.0]))['point_1'] == ['100 mm', '50 mm', '1 mm']


def test_a_point_changes_its_name_and_place_and_goes_again():
    source = do(BOX.replace(b'export rim', b'// where the lid goes\n  export rim'), at=[1, 2, 3])
    source = do(source, name='point_1', to='Cable hole')
    source = do(source, name='cable_hole', along=2, text='wall * 2')
    source = do(source, name='cable_hole', along=0, text='12')
    assert points(source)['cable_hole'] == ['12 mm', '2 mm', 'wall * 2'] and b'// where the lid goes' in source
    assert points(do(source, name='rim', drop=True)) == {'cable_hole': ['12 mm', '2 mm', 'wall * 2']}


@pytest.mark.parametrize('edit, says', [
    ({'at': [1, 2]}, 'read that place'), ({'at': [1, 2, 1e9]}, 'read that place'), ({'at': ['1', 2, 3]}, 'read that place'), ({}, 'read that change'),
    ({'name': 'gone', 'along': 0, 'text': '1'}, 'not in the part'), ({'name': 'rim', 'along': 3, 'text': '1'}, 'read that change'),
    ({'name': 'rim', 'along': 0, 'text': 'nothing'}, 'no size called nothing'), ({'name': 'rim', 'along': 0, 'text': '1]; }'}, 'Type a number'),
    ({'name': 'rim', 'to': 'height'}, 'called Height already'), ({'name': 'rim', 'to': '9'}, 'letter')])
def test_what_is_no_point_is_refused(edit, says):
    with pytest.raises(EditError, match=says):
        do(BOX, **edit)


def test_a_part_on_its_own_has_no_points():
    housing = (reverie.DESIGNS / 'motor-housing.mir').read_bytes()
    assert Design(housing).points() is None and Design(housing).record()['points'] is None
    with pytest.raises(EditError, match='Only a part of an assembly'):
        do(housing, at=[0, 0, 0])


def test_a_point_that_holds_something_does_not_disappear():
    box = reverie.DESIGNS / 'box-with-lid' / 'box-with-lid.mir'
    model, _ = assembly.load(box)
    for edit in ({'name': 'rim', 'drop': True}, {'name': 'rim', 'to': 'edge'}):
        with pytest.raises(EditError, match='rim'):
            placing.change(model, 'box', {'do': 'point', **edit})
    more = placing.change(model, 'box', {'do': 'point', 'at': [10, 20, 40]}).model
    now = placing.change(more, model.root, {'do': 'attach', 'name': 'cover', 'mine': 'under', 'to': 'body.point_1'}).model
    assert next(p for p in placing.Placing(now, now.root).record()['placed'] if p['name'] == 'cover')['at'] == ['10', '20', '40']


@settings(max_examples=examples(40), deadline=None)
@given(at=st.lists(st.floats(-900, 900), min_size=3, max_size=3))
def test_a_clicked_place_is_written_as_what_it_is(at):
    worth = [float(v['worth'].split()[0]) for v in Design(do(BOX, at=at)).points()[-1]['at']]
    assert worth == pytest.approx(at, abs=1e-4)


def test_the_picture_says_where_the_middles_are(tmp_path):
    pytest.importorskip('cadquery')
    import numpy as np
    session = editor.Session(editor.open_design(str(reverie.DESIGNS / 'box-with-lid' / 'box-with-lid.mir'), tmp_path), tmp_path)
    try:
        session.edit({'number': session.number, 'do': 'open', 'design': 'lid'})
        model = session.look({})['model']
    finally:
        session.engine.close()
    assert len(model['middle']) == len(model['flat']) and len(model['round']) == len(model['edge_counts'])
    assert all((m is None) == (f is None) for m, f in zip(model['middle'], model['flat']))
    # The lid is 100 x 70 x 3 with four screw holes: each has a round edge on both sides, and the rounded corners have none.
    found = sorted(tuple(c) for c in model['round'] if c)
    assert found == sorted((x, y, z) for x in (7, 93) for y in (7, 63) for z in (0, 3))
    top = next(m for m, f in zip(model['middle'], model['flat']) if f == [0, 0, 1])
    assert top == pytest.approx([50, 35, 3], abs=1e-6)
    points = np.frombuffer(base64.b64decode(model['points']), '<f4')
    assert points.size and steps.number(top[2]) == '3'
