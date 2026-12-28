"""A new circuit board that fits a case. The first tests need no kernel; the others cut real cases and measure what comes out."""
import math

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import assembly, editor
from mirum_terminal.circuits import pocket
from mirum_terminal.circuits.board import compile_source
from mirum_terminal.tests.test_board_in_assembly import CASE
from mirum_terminal.tests.test_circuits import real


def test_the_board_is_written_in_the_language():
    square = {'outline': {'size': [40.0, 24.0], 'corner': 2.0}, 'origin': [3.0, 3.0, 7.0], 'away': 0.0}
    text = pocket.source('case_board', 'Case body', square, [[7, 7, 7], [39, 23, 7]], gap=1, thickness=1.6, drill=3.2)
    done = compile_source(text)
    assert done.name == 'case_board' and b'size = [40 mm, 24 mm]; corner = 2 mm;' in text and b'at = [36 mm, 20 mm]; drill = 3.2 mm;' in text
    odd = {'outline': {'points': [[0, 0], [10.5, 0], [0, 10.25]]}, 'origin': [-5.0, 0, 0], 'away': 0.02}
    assert b'points = [[0 mm, 0 mm], [10.5 mm, 0 mm], [0 mm, 10.25 mm]];' in (text := pocket.source('b', 'Case', odd, [[-3, 2, 0]], gap=.5, thickness=1, drill=2))
    assert b'at = [2 mm, 2 mm]' in text and compile_source(text)
    plain = {'outline': {'size': [40.0, 24.0], 'corner': 0.0}, 'origin': [0, 0, 0], 'away': 0.0}
    assert b'corner' not in pocket.source('b', 'Case', plain, [[1, 2, 0]], gap=.5, thickness=1, drill=2)


def test_corners_that_say_nothing_are_left_out():
    assert pocket._plain([(0, 0), (5, 0), (10, 0), (10, 0), (10, 10), (0, 10), (0, 5)]) == [(0, 0), (10, 0), (10, 10), (0, 10)]


# ------------------------------------------------------------------ with the kernel

@pytest.fixture(scope='module')
def cq():
    return pytest.importorskip('cadquery')


def fitted(cq, case, posts, **more):
    return pocket.inside(case.val().wrapped, posts, **{'gap': 1.0, 'thickness': 1.6, **more})


def drawn(found):
    """The corners of the board, in the case."""
    ox, oy, _ = found['origin']
    if 'points' in found['outline']:
        return [(x + ox, y + oy) for x, y in found['outline']['points']]
    (w, d), r = found['outline']['size'], found['outline']['corner']
    out = []
    for cx, cy, start in ((w - r, r, -90), (w - r, d - r, 0), (r, d - r, 90), (r, r, 180)):
        out += [(ox + cx + r * math.cos(math.radians(start + a)), oy + cy + r * math.sin(math.radians(start + a))) for a in range(0, 91, 15)]
    return out


@settings(max_examples=examples(12), deadline=None)
@given(width=st.integers(20, 90), depth=st.integers(20, 60), corner=st.integers(0, 8), gap=st.floats(0, 3), at=st.tuples(st.integers(-40, 40), st.integers(-40, 40)))
def test_a_rounded_box_gives_a_rounded_board_that_much_smaller(cq, width, depth, corner, gap, at):
    solid = cq.Workplane().box(width + 6, depth + 6, 30, centered=(True, True, False)).translate((*at, 0))
    room = cq.Workplane().box(width, depth, 40, centered=(True, True, False))
    if corner:
        room = room.edges('|Z').fillet(corner)
    found = fitted(cq, solid.cut(room.translate((*at, 3))), [[*at, 6]], gap=gap)
    assert found['outline']['size'] == pytest.approx([width - 2 * gap, depth - 2 * gap], abs=1e-6)
    assert found['outline']['corner'] == pytest.approx(max(corner - gap, 0), abs=1e-6) and found['away'] == 0
    assert found['origin'] == pytest.approx([at[0] - width / 2 + gap, at[1] - depth / 2 + gap, 6], abs=1e-6)


@settings(max_examples=examples(15), deadline=None)
@given(data=st.data(), gap=st.floats(.2, 2))
def test_a_room_of_any_corners_holds_its_board_with_the_gap(cq, data, gap):
    """Rooms with 4 to 8 corners around the middle, some of them rounded, and a quarter with a round post left standing in a corner."""
    n = data.draw(st.integers(4, 8))
    reach = data.draw(st.lists(st.floats(18, 40), min_size=n, max_size=n))
    pts = [(r * math.cos(math.tau * k / n), r * math.sin(math.tau * k / n)) for k, r in enumerate(reach)]
    room = cq.Workplane().polyline(pts).close().extrude(40)
    if data.draw(st.booleans()):
        room = room.edges('|Z').fillet(data.draw(st.sampled_from([.5, 1, 2])))
    if data.draw(st.booleans()):  # a round column at a wall, which the board has to go around
        room = room.cut(cq.Workplane().center(*((a + b) / 2 for a, b in zip(pts[0], pts[1]))).circle(3).extrude(40))
    case = cq.Workplane().box(110, 110, 30, centered=(True, True, False)).cut(room.translate((0, 0, 3)))
    found = fitted(cq, case, [[0, 0, 5]], gap=gap)
    corners = drawn(found)
    assert len(corners) <= pocket.MOST and found['away'] <= 1
    plate = cq.Workplane().polyline(corners).close().extrude(1.6).translate((0, 0, 5))
    assert plate.val().isValid() and sum(s.Volume() for s in plate.intersect(case).solids().vals()) < 1e-6
    away = plate.val().distance(cq.Workplane().add(case).val())  # to the floor it is 2, to the walls the gap
    assert away >= min(gap, 2) - 1e-3
    # And it uses the room: what the gap and the straight lines leave free is no more than a strip along the walls.
    room_area = room.faces('<Z').val().Area()
    around = room.faces('<Z').wires().val().Length()
    assert plate.faces('<Z').val().Area() >= room_area - around * (gap + found['away']) * 1.02 - 1e-6


def box(cq, inner=(40, 30), z=3):
    return cq.Workplane().box(inner[0] + 4, inner[1] + 4, 20, centered=(True, True, False)).cut(cq.Workplane().box(*inner, 30, centered=(True, True, False)).translate((0, 0, z)))


@pytest.mark.parametrize('what, says', [
    ('uneven', 'not at the same height'), ('open', 'open at the side'), ('column', 'stands up through'), ('two rooms', 'wall stands between'),
    ('no room', 'no board reaches'), ('buried', 'in the way'), ('narrower', 'gets narrower'), ('oval', 'curved in a way')])
def test_a_case_that_takes_no_board_is_refused_in_words(cq, what, says):
    case, posts, more = box(cq), [[0, 0, 5]], {}
    if what == 'uneven':
        posts = [[0, 0, 5], [5, 5, 6]]
    elif what == 'open':
        posts = [[0, 0, 20]]
    elif what == 'column':
        case = case.union(cq.Workplane().center(8, 8).circle(2).extrude(15))
    elif what == 'two rooms':
        case, posts = case.union(cq.Workplane().box(2, 30, 18, centered=(True, True, False))), [[-9, 0, 5], [9, 0, 5]]
    elif what == 'no room':
        more = {'gap': 16.0}
    elif what == 'buried':
        posts = [[0, 0, 1]]
    elif what == 'narrower':
        case = case.union(cq.Workplane().box(4, 30, 3, centered=(True, True, False)).translate((18, 0, 6.3)))
    else:
        case = cq.Workplane().box(60, 60, 20, centered=(True, True, False)).cut(cq.Workplane().ellipse(20, 12).extrude(30).translate((0, 0, 3)))
    with pytest.raises(pocket.NoRoom, match=says):
        fitted(cq, case, posts, **more)


# ------------------------------------------------------------------ in the editor

@real
@pytest.mark.parametrize('quarter', [0, 1, 2, 3])
def test_a_new_board_stands_on_the_posts_of_its_case(tmp_path, cq, quarter):
    s = editor.Session(editor.open_design(str(CASE), tmp_path), tmp_path)
    do = lambda what, **asked: getattr(s, what)({'number': s.number, **asked})
    try:
        for name in ('screw_1', 'screw_2', 'lamp_board'):
            assert 'refused' not in do('edit', do='delete', name=name)
        if quarter:
            assert 'refused' not in do('edit', do='turn', name='case_body', k=0, axis='Z')
            assert 'refused' not in do('edit', do='turn', name='case_body', k=0, text=f'{90 * quarter} deg')
        fit = {'name': 'case_body', 'points': ['post_1', 'post_2'], 'gap': 1, 'thickness': 1.6, 'drill': 3.2}
        reply = do('fit_board', **fit)
        assert reply['state']['undo'] == 'Added Case board' and 'said' not in reply
        name, record = s.source.boards[-1]
        assert name == 'case_board' and record.good and record.record()['size'] == [40, 24, 1.6] and not record.record()['file']
        while not (found := s.measure({'number': s.number})['measured'])['done']:
            pass
        assert found['count'] == 0 and not any('Case board' in g for g in found['loose'])
        # Its other hole is over the other post too, whichever way the case is turned.
        joined = do('edit', do='attach', name='case_board', mine='under_hole_2', to='case_body.post_2')
        where = lambda state: next(p for p in state['assembly']['placed'] if p['name'] == 'case_board')['at']
        assert 'refused' not in joined and where(joined['state']) == where(reply['state'])

        source = record.record()['source']
        thinner = do('add', board='case_board', text=source.replace('thickness = 1.6 mm', 'thickness = 1 mm'))
        assert thinner['state']['undo'] == 'Made Case board again' and s.source.boards[-1][1].record()['size'][2] == 1
        with pytest.raises(assembly.SizeError, match='line'):
            do('add', board='case_board', text=source.replace('outline', 'outlin'))
        before = s.source
        for wrong, says in (({'points': []}, 'Choose the points'), ({'points': ['post_1', 'post_1']}, 'Choose the points'), ({'points': ['rim']}, 'open at the side'),
                            ({'gap': 'wide'}, 'as numbers'), ({'gap': float('nan')}, 'gap is between'), ({'gap': 9}, 'no board reaches'), ({'thickness': 40}, 'thickness is between'),
                            ({'name': 'gone'}, 'as numbers'), ({'number': -1}, 'another window')):
            assert says in do('fit_board', **{**fit, **wrong})['refused']
        assert s.source is before and s.progress == ''
    finally:
        s.engine.close()
