"""Whether a circuit board fits in its housing: each rule on solids that are made here, whatever the whole is turned by. Needs the CAD kernel, and no circuit
engine: the last tests go through the real build with a board that was made up."""
from collections import namedtuple
from fractions import Fraction
from types import SimpleNamespace

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import assembly, build, use_backend
from mirum_terminal.circuits import fit

cq = pytest.importorskip('cadquery')
use_backend()
from engineering.program import assembly_build, assembly_tree  # noqa: E402

Leaf = namedtuple('Leaf', 'path part item matrix box name t board')
OURS = ((0, 0),)
# 40 x 30 mm, with a screw hole in two corners and a pin header in the middle
LOOK = {'size': [40, 30], 'thickness': 1.6, 'origin': [0, 0], 'outline': [], 'holes': [
    {'at': [4, 4], 'width': 3.2, 'plated': False, 'via': False}, {'at': [36, 26], 'width': 3.2, 'plated': False, 'via': False},
    {'at': [18.7, 15], 'width': 1, 'plated': True, 'via': False, 'part': 'J1'}, {'at': [21.3, 15], 'width': 1, 'plated': True, 'via': False, 'part': 'J1'},
    {'at': [10, 10], 'width': 0.4, 'plated': True, 'via': True}], 'parts': [
    {'name': 'J1', 'value': '', 'footprint': 'board:header-2', 'at': [20, 15], 'turn': 0, 'back': False, 'corners': [[17, 13.5], [23, 13.5], [23, 16.5], [17, 16.5]], 'round': False, 'height': 8.5},
    {'name': 'R1', 'value': '1k', 'footprint': 'board:0805', 'at': [30, 10], 'turn': 0, 'back': False, 'corners': [[29, 9], [31, 9], [31, 11], [29, 11]], 'round': False, 'height': 0.6}]}


def box(x, y, z, w, d, h):
    return cq.Workplane('XY', origin=(x, y, z)).box(w, d, h, centered=False)


def post(x, y, z=-5.0, h=5.0, r=3.0):
    return cq.Workplane('XY', origin=(x, y, z)).circle(r).circle(1.25).extrude(h)


def posts(**more):
    return {'post 1': post(4, 4, **more), 'post 2': post(36, 26, **more)}


def case(opening=6.0, wall=2.0, high=30.0):
    """A closed box around the board, with one round opening in a wall."""
    made = box(-10, -10, -12, 60, 50, high + 14).cut(box(-10 + wall, -10 + wall, -12 + wall, 60 - 2 * wall, 50 - 2 * wall, high + 14 - 2 * wall))
    return made.cut(cq.Workplane('YZ', origin=(-12, 15, 8)).circle(opening / 2).extrude(8)) if opening else made


def look_at(around: dict, wanted=(('J1', 'outside'),), base=assembly_tree.IDENTITY, look=LOOK, touching=()):
    """fit.check of the board and what is ``around`` it, with everything placed by ``base``."""
    board = {'light_plate': box(0, 0, 0, 40, 30, 1.6).cut(cq.Workplane('XY').pushPoints([(4, 4), (36, 26)]).circle(1.6).extrude(2)), 'light_j1': box(17, 13.5, 1.6, 6, 3, 8.5)}
    leaves, shapes, places = [], {}, {}
    for k, (name, solid) in enumerate([*board.items(), *around.items()]):
        shapes[name] = solid.val().wrapped
        b = solid.val().BoundingBox()
        ours = name in board
        r, v = base
        places[name] = 0 if ours else k
        leaves.append(Leaf(((k, 0),), name, places[name], [float(x) for i in range(3) for x in (*r[i], v[i])], assembly_tree.box_of(base, (b.xmin, b.ymin, b.zmin, b.xmax, b.ymax, b.zmax)),
                           name, base, OURS if ours else None))
    record = SimpleNamespace(record=lambda: {'fit': fit.of_look(look)})
    compiled = SimpleNamespace(names={n: n for n in shapes}, model=SimpleNamespace(boards=(('light', record),), on_board={n: 'light' for n in board}))
    whole = [min(one.box[k] for one in leaves) for k in range(3)], [max(one.box[k + 3] for one in leaves) for k in range(3)]
    of = {one.name: one for one in leaves}
    return fit.check(leaves, [(of[a], of[b]) for a, b in touching], compiled, shapes, assembly_build, whole,
                     None if wanted is None else [{'board': 0, 'plug': plug, 'to': places.get(to, to)} for plug, to in wanted])


def wrong(*args, **more):
    return [c['name'].removeprefix('Light circuit board: ') for c in look_at(*args, **more)[0] if not c['passed']]


def test_a_board_that_fits_has_a_check_for_each_rule():
    rows, notes = look_at({**posts(), 'case': case()})
    assert all(c['passed'] for c in rows) and not notes
    assert [c['name'].removeprefix('Light circuit board: ') for c in rows] == [
        'it is held at each of its 2 screw holes', 'there is room for the soldered legs under it', 'there is room for the plug on J1', 'a wire finds its way from J1 to the outside']


@pytest.mark.parametrize('around, says', [
    ({'post 1': post(4, 4)}, 'nothing holds it at hole_2.'),
    (posts(z=-5.6), 'nothing holds it at hole_1 and hole_2.'),  # they end 0.6 mm under it
    ({'post 1': post(4, 4), 'post 2': post(36, 20)}, 'nothing holds it at hole_2.'),
    ({'post 1': post(4, 4), 'screw': cq.Workplane('XY', origin=(36, 26, 1.6)).circle(3).extrude(2)}, 'nothing holds it at hole_2.'),  # its head alone holds nothing
    ({**posts(), 'floor': box(0, 0, -5, 40, 30, 3.2)}, 'the soldered legs of J1 hit floor. They stand out 2 mm'),
    ({**posts(), 'lid': box(-5, -5, 18, 50, 40, 2)}, 'no room for the plug on J1, because lid is in the way. A plug on a pin header reaches 17 mm'),
    ({**posts(), 'case': case(opening=0)}, 'a wire of 2 mm finds no way from J1 to the outside. The housing needs an opening of at least 5 mm'),
    ({**posts(), 'case': case(opening=1.9)}, 'a wire of 2 mm finds no way from J1 to the outside.')])
def test_what_does_not_fit_is_said(around, says):
    found = wrong(around)
    assert len(found) == 1 and found[0].startswith(says)
    rows, notes = look_at(around, wanted=None)  # nobody said that it has to: it is told, and fails nothing
    assert not rows and len(notes) == 1 and notes[0].removeprefix('Light circuit board: ')[:26] == says[:26]


def test_a_board_can_hang_from_a_ceiling_or_be_held_without_screws():
    assert not wrong({'ceiling': box(-5, -5, 1.6, 50, 40, 3).cut(box(15, 11, 0, 10, 8, 10))}, wanted=[('J1', 'outside')])
    bare = {**LOOK, 'holes': [h for h in LOOK['holes'] if h['plated']]}
    shelf = {'shelf': box(0, 0, -3, 8, 30, 3)}
    assert wrong(shelf, look=bare) == ['nothing holds it. It has no screw holes, and touches nothing']
    assert not wrong(shelf, look=bare, touching=[('light_plate', 'shelf')])


def test_a_wire_leads_to_another_part_past_walls():
    motor = box(43, 5, 0, 5, 20, 20)
    inside = {**posts(), 'case': case(opening=0), 'motor': motor}
    assert not wrong(inside, wanted=[('J1', 'motor')])
    wall = box(41, -9, -11, 1, 48, 41)
    shut = {**inside, 'wall': wall}
    assert [w[:51] for w in wrong(shut, wanted=[('J1', 'motor')])] == ['a wire of 2 mm finds no way from J1 to motor. Leave']
    assert not wrong({**inside, 'wall': wall.cut(box(40, 0, 20, 5, 6, 6))}, wanted=[('J1', 'motor')])


ANY = st.tuples(st.sampled_from('XYZ'), st.sampled_from([0, 90, 180, 270]) | st.integers(1, 359), st.lists(st.integers(-300, 300), min_size=3, max_size=3))


@settings(max_examples=examples(14))
@given(st.floats(5, 12) | st.floats(0.5, 1.9), st.floats(1.5, 6), ANY)
def test_an_opening_of_5_mm_is_always_enough_and_one_that_the_wire_does_not_fit_never(opening, wall, place):
    axis, angle, move = place
    base = assembly_tree.rotation(axis, angle), tuple(Fraction(m) for m in move)
    assert len(wrong({**posts(), 'case': case(opening=opening, wall=wall)}, base=base)) == (opening < 5)


@settings(max_examples=examples(12))
@given(st.floats(0.75, 2), st.floats(0, 3))
def test_the_opening_that_is_asked_for_is_enough_with_larger_cells_too(cell, more):
    old = fit.FINEST
    fit.FINEST = cell  # what a housing gets that is too large for fine cells
    try:
        around = {**posts(), 'case': case(opening=0)}
        asked = int(wrong(around)[0].split('at least ')[1].split(' mm')[0])
        assert asked >= 5
        if asked + more < 14:  # the wall has room for it
            assert not wrong({**posts(), 'case': case(opening=asked + more)})
    finally:
        fit.FINEST = old


@settings(max_examples=examples(25))
@given(st.floats(-3, 3), st.floats(-3, 3), ANY)
def test_legs_and_plugs_are_measured_to_the_tenth(under, over, place):
    axis, angle, move = place
    base = assembly_tree.rotation(axis, angle), tuple(Fraction(m) for m in move)
    if min(abs(under), abs(over)) < 0.05:
        return
    around = {**posts(z=-9, h=9), 'floor': box(15, 10, -fit.LEGS - under - 1, 10, 10, 1), 'lid': box(10, 5, 1.6 + fit.PLUG + over, 20, 20, 2)}
    found = wrong(around, base=base, wanted=[])
    assert [f[:10] for f in found] == ['the solder'] * (under < 0) + ['no room fo'] * (over < 0)


# ------------------------------------------------------------------ in a real build

def test_a_build_checks_the_fit_and_refuses_it_only_where_it_can_be_repaired(tmp_path):
    from mirum_terminal.tests.test_assembly_cad import make
    from mirum_terminal.tests.test_board_in_assembly import alone, block, top, with_boards
    board = alone(look={**LOOK, 'outline': [{'opening': False, 'pieces': [
        {'line': [a, b]} for a, b in (([0, 0], [40, 0]), ([40, 0], [40, 30]), ([40, 30], [0, 30]), ([0, 30], [0, 0]))]}]})
    record = board.boards[0][1].record()
    assert 'fit' not in record  # a board from before this: nothing is said about it
    model = with_boards(top('place foot = block_shape;', 'place light_board = light { attach = [under_hole_1, foot.top]; }', light=True), board, parts=[block('block')])
    assert not any('Light circuit board: ' in c['name'] and 'held' in c['name'] for c in make(model, tmp_path)[1]['checks'])
    known = assembly.Model(model.units, ((model.boards[0][0], assembly.BoardRecord.of({**record, 'fit': fit.of_look(LOOK)})),))
    wires = [{'board': 'light_board', 'plug': 'J1', 'to': 'outside'}]
    _, result = make(known, tmp_path, wires=wires)
    failed = [c['name'] for c in result['checks'] if not c['passed']]
    assert len(failed) == 1 and 'nothing holds it at hole_2' in failed[0]
    _, noted = make(known, tmp_path)
    assert all(c['passed'] for c in noted['checks']) and any('nothing holds it at hole_2' in n for n in noted['notes'])
    with pytest.raises(build.BuildError, match=f'^{assembly.MISFIT}: Light circuit board: nothing holds it at hole_2'):
        make(known, tmp_path, wires=wires, strict=True)
