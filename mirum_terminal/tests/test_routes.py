"""The ways of wires through housings that nobody chose: every wire that has room gets one, none goes through anything by the exact solids, and none bends too tightly.
Needs the CAD kernel."""
import math
import random
from collections import namedtuple

import pytest
from hypothesis import example, given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal.electrical import wires

cq = pytest.importorskip('cadquery')
from mirum_terminal.electrical import routes  # noqa: E402

Leaf = namedtuple('Leaf', 'part matrix box')
HERE = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
SIDES = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]


def scene(solids):
    """What ``routes.find`` is given of an assembly."""
    shapes, leaves = {}, []
    for k, s in enumerate(solids):
        b = s.BoundingBox()
        shapes[k] = s.wrapped
        leaves.append(Leaf(k, HERE, (b.xmin, b.ymin, b.zmin, b.xmax, b.ymax, b.zmax)))
    box = [min(leaf.box[k] for leaf in leaves) for k in range(3)], [max(leaf.box[k + 3] for leaf in leaves) for k in range(3)]
    return leaves, shapes, box


def housing(seed: int):
    """(solids, wires) of a box with things in it that do not touch, and terminals on their sides with some air in front."""
    r = random.Random(seed)
    w, d, h = r.uniform(70, 130), r.uniform(60, 110), r.uniform(45, 90)
    shell = cq.Workplane().box(w, d, h).faces('+Z').shell(-2.5).val()
    lid = cq.Workplane().box(w, d, 2.5).translate((0, 0, h / 2 + 1.25)).val()
    solids, taken, spots = [shell, lid], [], []
    for _ in range(60):
        size = [r.uniform(8, 30) for _ in range(3)]
        at = [r.uniform(-s / 2 + 2.6 + a / 2, s / 2 - 2.6 - a / 2) for s, a in zip((w, d, h), size)]
        if any(all(abs(p - q) < (a + b) / 2 + 9 for p, q, a, b in zip(at, o, size, z)) for o, z in taken) or len(taken) > 6:
            continue
        taken.append((at, size))
        body = cq.Workplane().box(*size) if r.random() < 0.6 else cq.Workplane().cylinder(size[2], min(size[:2]) / 2)
        solids.append(body.translate(tuple(at)).val())
        for way in SIDES:
            k = next(i for i in range(3) if way[i])
            across = size[k] if k == 2 or body.val().Faces()[0].geomType() == 'PLANE' and len(body.val().Faces()) == 6 else min(size[:2])
            spot = [p + way[i] * across / 2 for i, p in enumerate(at)]
            if (w, d, h)[k] / 2 - 2.5 - abs(spot[k]) * (1 if spot[k] * way[k] > 0 else -1) > 14:
                spots.append((spot, way))
    r.shuffle(spots)
    # Air in front of a terminal, also past the other things.
    good = [(s, u) for s, u in spots if not any(all(abs(s[i] + u[i] * 7 - o[i]) < z[i] / 2 + (4 if not u[i] else 7) - (7 if u[i] else 0) * 0 for i in range(3)) and o is not None
            and not all(abs(s[i] - o[i]) <= z[i] / 2 + 1e-6 for i in range(3)) for o, z in taken)]
    out = []
    for n in range(min(r.randint(1, 5), len(good) // 2)):
        gauge = r.choice((28, 26, 24, 22, 20))
        out.append({'name': f'W{n}', 'across': wires.across(gauge), 'bare': wires.bare(gauge),
                    'ends': [{'name': f'T{2 * n + k}', 'at': list(good[2 * n + k][0]), 'way': list(good[2 * n + k][1])} for k in (0, 1)]})
    return solids, out


def shares(a, b) -> float:
    return a.intersect(b).Volume()


@settings(max_examples=examples(8))
@given(st.integers(0, 10 ** 6))
@example(75)  # once, the end of one wire went through another that was there before
@example(149)  # and here was a straight piece too short for the kernel
def test_wires_find_their_way_through_any_housing(seed):
    solids, wanted = housing(seed)
    if not wanted:
        return
    leaves, shapes, box = scene(solids)
    found = routes.find(leaves, shapes, box, wanted)
    assert [f['name'] for f in found] == [w['name'] for w in wanted]
    room = routes.Room(leaves, shapes, box)
    for f, w in zip(found, wanted):
        for s in solids:
            assert shares(f['solid'], s) < 1e-3
        assert f['radius'] is None or f['radius'] >= routes.BEND * w['across'] - 1e-6
        first, last = f['corners'][0], f['corners'][-1]
        assert math.dist(first, w['ends'][0]['at']) < 1e-3 and math.dist(last, w['ends'][1]['at']) < 1e-3
        # Never much longer than the shortest way that a point could take between the same two places.
        assert f['length'] <= 1.3 * shortest(room, w) + 4 * routes.WIDE_BEND * w['across']
    for i, f in enumerate(found):
        for g in found[i + 1:]:
            assert shares(f['solid'], g['solid']) < 1e-6


def test_a_wire_that_cannot_get_out_is_named_with_the_gap_that_it_needs():
    box = cq.Workplane().box(40, 40, 40).faces('+Z').shell(-2).val()
    lid = cq.Workplane().box(40, 40, 2).translate((0, 0, 21)).val()
    inside, outside = cq.Workplane().box(8, 8, 8).val(), cq.Workplane().box(8, 8, 8).translate((60, 0, 0)).val()
    wire = {'name': 'OUT_1', 'across': 1.4, 'bare': 0.5, 'ends': [{'name': 'A1.a', 'at': [0, 0, 4], 'way': [0, 0, 1]}, {'name': 'B1.a', 'at': [60, 0, 4], 'way': [0, 0, 1]}]}
    with pytest.raises(routes.NoWay, match='no way for a wire of 1.4 mm. Leave a gap') as caught:
        routes.find(*scene([box, lid, inside, outside]), [wire])
    assert caught.value.wire == 'OUT_1'
    # With a hole of the size that it asked for, it gets out.
    gap = float(str(caught.value).rpartition('at least ')[2].partition(' ')[0])
    open_ = box.cut(cq.Workplane('YZ').circle(gap / 2 + 0.4).extrude(40).val())
    found = routes.find(*scene([open_, lid, inside, outside]), [wire])
    assert shares(found[0]['solid'], open_) < 1e-6


def test_two_wires_on_one_terminal_lie_side_by_side():
    solids = [cq.Workplane().box(8, 8, 8).translate((x, 0, 0)).val() for x in (0, 50, 100)]
    ends = [{'name': f'P{k}.a', 'at': [x, 0, 4], 'way': [0, 0, 1]} for k, x in enumerate((0, 50, 100))]
    pair = [{'name': f'NET_{k + 1}', 'across': 1.4, 'bare': 0.5, 'ends': [dict(ends[k]), dict(ends[k + 1])]} for k in (0, 1)]
    a, b = routes.find(*scene(solids), pair)
    assert shares(a['solid'], b['solid']) == 0 and a['beside'] == b['beside'] == 2
    assert 1.4 <= math.dist(a['corners'][-1], b['corners'][0]) <= 1.6


def shortest(room, w) -> float:
    way = routes.Way(room, w)
    ends = [way.stub(e) for e in w['ends']]
    points = way.search(ends, 0.0, 2)
    return sum(math.dist(a, b) for a, b in zip(points, points[1:])) + sum(e[3] for e in ends)
