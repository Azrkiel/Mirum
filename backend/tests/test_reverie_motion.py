"""Reverie 0.7: the way of a joint, measured with a kernel that knows only balls, so that every first contact has a formula."""
import math
from fractions import Fraction

import pytest
from hypothesis import assume, given, settings, strategies as st
from tests.hypothesis_profiles import examples

from engineering.program import assembly_tree as T
from engineering.program import motion


class Balls:
    """Parts named by their radius, each around its own origin."""

    def __init__(self):
        self.count = 0

    def __call__(self, a, b, rel):
        self.count += 1
        r, s = float(a), float(b)
        d = math.hypot(*(float(x) for x in rel[1]))
        return max(d - r - s, 0.0), self.shared(r, s, d)

    @staticmethod
    def shared(r, s, d):
        if d >= r + s:
            return 0.0
        if d <= abs(r - s):
            return 4 / 3 * math.pi * min(r, s) ** 3
        return math.pi * (r + s - d) ** 2 * (d * d + 2 * d * (r + s) - 3 * (r - s) ** 2) / (12 * d)


def model(joints, **placed):
    """An assembly of balls: name=(radius, x, y, z) or name=(radius, x, y, z, pattern)."""
    asm, boxes = T.Assembly('a', 'a'), {}
    for k, (name, (r, *at)) in enumerate(placed.items()):
        r = float(r)
        boxes[str(r)] = (-r, -r, -r, r, r, r)
        pattern = at[3] if len(at) > 3 else None
        count = math.prod(row[3] for row in pattern['grid']) if pattern else 1
        asm.items.append(T.Item(k, name, T.Part(str(r), boxes[str(r)]), (T.IDENTITY[0], tuple(Fraction(x) for x in at[:3])), pattern, count))
    return asm, {'joints': [{'on': None, 'at': '0', 'through': ['0', '0', '0'], **j} for j in joints]}, boxes


def hinge(moves, low=0, high=180, axis='Z', name='j', **more):
    return {'name': name, 'kind': 'hinge', 'axis': axis, 'from': str(low), 'to': str(high), 'moves': moves, **more}


def slide(moves, low=0, high=100, axis='X', name='j', **more):
    return {'name': name, 'kind': 'slide', 'axis': axis, 'from': str(low), 'to': str(high), 'moves': moves, **more}


def walk(joints, name='j', **placed):
    asm, record, boxes = model(joints, **placed)
    w = motion.Walk(asm, record, name, Balls())
    w.boxes = boxes
    return w.run()


@settings(max_examples=examples(300), deadline=None)
@given(r=st.floats(.2, 8), s=st.floats(.15, 8), far=st.floats(5, 60), other=st.floats(5, 60), up=st.floats(-10, 10), where=st.floats(5, 170), axis=st.sampled_from('XYZ'),
       line=st.tuples(*[st.integers(-20, 20)] * 3))
def test_the_first_contact_of_a_hinge_is_where_the_formula_puts_it(r, s, far, other, up, where, axis, line):
    """A ball turns towards another. They touch where the law of cosines says, or never."""
    a = 'XYZ'.index(axis)
    u, v = (a + 1) % 3, (a + 2) % 3

    def spot(radius, angle, along):
        p = [0.0] * 3
        p[a], p[u], p[v] = along, radius * math.cos(math.radians(angle)), radius * math.sin(math.radians(angle))
        return [x + c for x, c in zip(p, line)]
    apart = (r + s) ** 2 - up ** 2
    assume(math.dist(spot(far, 0, 0), spot(other, where, up)) > r + s + .01)
    w = walk([hinge(['arm'], 0, 175, axis, through=[str(x) for x in line])], arm=(r, *spot(far, 0, 0)), wall=(s, *spot(other, where, up)))
    cosine = (far ** 2 + other ** 2 - apart) / (2 * far * other)
    hits = [h for p in w.pairs for h in p.hits]
    if apart < 0 or cosine > 1:  # they pass
        assert not hits
        assert all(shared <= motion.OVERLAP for p in w.pairs for _, _, shared in p.places)
        return
    begin = where - math.degrees(math.acos(cosine))
    deep = (r + s) - math.hypot(far - other, up)  # how far they get into each other
    if deep < .1 and not hits:
        return
    assert len(hits) == 1
    # Balls share next to nothing at first: the place is right within 0.1 mm of way more than where their room becomes measurable.
    mm = math.radians(1) * min(far + r, other + s) * math.sqrt(3)
    assert begin - 1e-6 <= hits[0][0] <= begin + .3 / mm + math.degrees(.1 / min(far, other))
    assert hits[0][1] == pytest.approx(min(where + math.degrees(math.acos(cosine)), 175), abs=2.2 / mm + math.degrees(.1 / min(far, other)))


@settings(max_examples=examples(200), deadline=None)
@given(r=st.floats(.1, 5), s=st.floats(.1, 5), way=st.floats(8, 90), off=st.floats(0, 12), axis=st.sampled_from('XYZ'))
def test_the_first_contact_of_a_slide_is_where_the_formula_puts_it(r, s, way, off, axis):
    a = 'XYZ'.index(axis)
    wall = [0.0] * 3
    wall[a], wall[(a + 1) % 3] = way, off
    assume(math.hypot(way, off) > r + s + .01)
    w = walk([slide(['tray'], 0, 100, axis)], tray=(r, 0, 0, 0), wall=(s, *wall))
    hits = [h for p in w.pairs for h in p.hits]
    if off >= r + s:
        assert not hits
    elif r + s - off > .02 or hits:
        half = math.sqrt((r + s) ** 2 - off ** 2)
        assert hits[0][0] == pytest.approx(way - half, abs=.12) and hits[0][1] == pytest.approx(min(way + half, 100), abs=1.12)


@pytest.mark.parametrize('n', range(20))
def test_something_thin_in_the_way_is_never_jumped_over(n):
    """A ball of 0.3 mm in the way of an arm of 200 mm: looking at every degree would miss it, because that is 3.5 mm."""
    angle = 7.37 + 8.111 * n
    wall = (.15, 199.9 * math.cos(math.radians(angle)), 199.9 * math.sin(math.radians(angle)), 0)
    w = walk([hinge(['arm'], 0, 175)], arm=(.15, 200, 0, 0), wall=wall)
    (begin, end, volume, _), = w.pairs[0].hits
    assert begin == pytest.approx(angle, abs=.12) and volume > motion.OVERLAP and w.count < 3000


def test_a_way_that_stays_clear_is_proven_and_one_that_brushes_past_is_not():
    clear = walk([hinge(['arm'])], arm=(1, 20, 0, 0), wall=(1, 0, 22.11, 0))
    assert not clear.pairs[0].hits and clear.pairs[0].proven and clear.count < 2000
    close = walk([hinge(['arm'])], arm=(1, 20, 0, 0), wall=(1, 0, 22.05, 0))
    assert not close.pairs[0].hits and not close.pairs[0].proven
    never = walk([hinge(['arm'])], arm=(1, 20, 0, 0), high=(1, 20, 0, 5), out=(1, 0, 40, 0))
    assert not never.pairs and never.count == 0  # neither can ever be reached, whatever the angle


def test_no_place_is_further_than_the_distance_allows():
    w = walk([hinge(['arm'], -90, 90)], arm=(2, 30, 0, 0), wall=(1, 30, 25, 1), post=(3, 10, 28, 0))
    for p in w.pairs:
        assert p.places[0][0] == -90
        for (v, d, shared), (v2, _, shared2) in zip(p.places, p.places[1:]):
            if shared <= motion.OVERLAP and shared2 <= motion.OVERLAP:
                assert math.radians(v2 - v) * p.reach <= max(d, motion.CLOSE) + 1e-9
        assert p.hits or p.places[-1][0] == 90


def test_a_collision_at_the_start_and_one_that_lasts_to_the_end_are_found():
    w = walk([slide(['tray'], 0, 10)], tray=(2, 0, 0, 0), near=(2, 1, 0, 0), far=(2, 12, 0, 0))
    hits = {p.still.path[0][0]: p.hits[0] for p in w.pairs}
    assert hits[1][0] == 0 and hits[1][1] == pytest.approx(5, abs=1.1)
    assert hits[2][0] == pytest.approx(8, abs=.1) and hits[2][1] == 10


def test_a_drawer_rides_on_the_door_and_turns_with_it():
    """The door stands open at 90 degrees, so its drawer slides along Y where it was placed to slide along X."""
    door = hinge(['door'], 0, 120, name='door_joint', at='90')
    drawer = slide(['drawer'], 0, 30, name='pull', on='door_joint')
    parts = dict(door=(1, 10, 0, 0), drawer=(1, 20, 0, 0))
    hit = walk([door, drawer], 'pull', **parts, wall=(1, 0, 40, 0))
    assert hit.pairs and hit.pairs[0].hits[0][0] == pytest.approx(18, abs=.1)
    free = walk([door, drawer], 'pull', **parts, wall=(1, 40, 0, 0))
    assert not free.pairs or not free.pairs[0].hits
    # And when the door turns, the drawer goes with it.
    swings = walk([door, drawer], 'door_joint', **parts, wall=(1, 0, 20, 0))
    assert [p.moving.path[0][0] for p in swings.pairs if p.hits] == [1]


def test_a_row_of_things_moves_as_one():
    row = {'grid': [['5', '0', '0', 4]]}
    w = walk([hinge(['row'])], row=(1, 10, 0, 0, row), wall=(1, 0, 25, 0))
    assert [p.moving.path for p in w.pairs if p.hits] == [((0, (3,)),)]


def test_joints_put_their_items_where_at_says():
    asm, record, _ = model([hinge(['arm', 'row'], at='90'), slide(['far'], 0, 5, 'Z', 's', on='j', at='5')],
                           arm=(1, 10, 0, 0), row=(1, 20, 0, 0, {'grid': [['5', '0', '0', 2]]}), far=(1, 0, 7, 0), still=(1, 9, 9, 9))
    asm.leaves = 5
    where = [tuple(t[1]) for _, _, t in T.leaves(T.with_joints(asm, record))]
    assert where == [(0, 10, 0), (0, 20, 0), (0, 25, 0), (-7, 0, 5), (9, 9, 9)]
    assert all(T.is_exact(t) for _, _, t in T.leaves(T.with_joints(asm, record)))
    assert T.with_joints(asm, record, {'j': Fraction(0), 's': Fraction(0)}) is asm


def test_the_ends_of_two_joints_are_tried_together():
    """Two flaps that clear everything alone and meet when both are closed."""
    left, right = slide(['a'], 0, 9, name='left'), slide(['b'], -9, 0, name='right')
    asm, record, boxes = model([left, right], a=(1, 0, 0, 0), b=(1, 19, 0, 0), roof=(1, 0, 30, 0))
    done = [r for r in motion.check(asm, record, {'id': 'check.1', 'text': 't', 'joints': ['left', 'right']}, Balls(), boxes)][-1]
    assert not any(j['hits'] for j in done['joints']) and done['state'] == 'failed'
    assert [(e['values'], sum(v > motion.OVERLAP for *_, v in e['pairs'])) for e in done['ends']] == [
        ({'left': '0', 'right': '-9'}, 0), ({'left': '0', 'right': '0'}, 0), ({'left': '9', 'right': '-9'}, 1), ({'left': '9', 'right': '0'}, 0)]


def test_a_check_that_takes_too_long_is_not_passed():
    asm, record, boxes = model([slide(['a'], 0, 100)], a=(1, 0, 0, 0), rail=(1, 0, 2.01, 0), other=(1, 50, 2.01, 0))
    done = [r for r in motion.check(asm, record, {'id': 'check.1', 'text': 't', 'joints': ['j']}, Balls(), boxes, most=20)][-1]
    assert done['state'] == 'not_evaluated' and '20 measurements' in done['why']
