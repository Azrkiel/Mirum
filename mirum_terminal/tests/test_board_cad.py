"""The solid of a board, built for real and measured: the plate against sums by hand, and every part against its corners. Needs the
CAD kernel."""
import math

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import build
from mirum_terminal.assembly import make_model
from mirum_terminal.circuits import solid

cq = pytest.importorskip('cadquery')
CELL = 6.0  # mm; one hole or one part in each cell of a grid, so that no two meet


def rounded(w, h, r):
    """A rectangle with round corners, as the engine tells an outline."""
    k = round(r * (1 - math.sqrt(0.5)), 6)  # the engine and KiCad count in nanometres
    if not r:
        c = [[0, 0], [w, 0], [w, h], [0, h]]
        return [{'line': [c[i], c[(i + 1) % 4]]} for i in range(4)]
    return [{'line': [[r, 0], [w - r, 0]]}, {'arc': [[w - r, 0], [w - k, k], [w, r]]}, {'line': [[w, r], [w, h - r]]}, {'arc': [[w, h - r], [w - k, h - k], [w - r, h]]},
            {'line': [[w - r, h], [r, h]]}, {'arc': [[r, h], [k, h - k], [0, h - r]]}, {'line': [[0, h - r], [0, r]]}, {'arc': [[0, r], [k, k], [r, 0]]}]


def cut_off(r):
    """What one round corner takes away: the triangle of its three points' chord, less the bow over that chord."""
    k = round(r * (1 - math.sqrt(0.5)), 6)
    chord, high = r * math.sqrt(2), (r - 2 * k) / math.sqrt(2)
    round_ = (chord ** 2 / 4 + high ** 2) / (2 * high)
    half = math.asin(chord / 2 / round_)
    return r * r / 2 - round_ ** 2 * (half - math.sin(half) * math.cos(half))


def two(v):
    return round(v, 2)


@st.composite
def boards(draw):
    """(what the engine would say of a board, the volume of its plate)."""
    nx, ny = draw(st.integers(2, 4)), draw(st.integers(2, 3))
    w, h, t, r = nx * CELL + 4, ny * CELL + 4, draw(st.sampled_from([0.8, 1.6])), draw(st.sampled_from([0, 1.5]))
    area = w * h - (4 * cut_off(r) if r else 0)
    outline, holes, parts = [{'opening': False, 'pieces': rounded(w, h, r)}], [], []
    for i in range(nx * ny):
        x, y = 2 + CELL * (i % nx + 0.5), 2 + CELL * (i // nx + 0.5)
        kind = draw(st.sampled_from(['nothing', 'drill', 'slot', 'opening', 'box', 'box', 'can', 'pad']))
        wide, a = two(draw(st.floats(0.4, 2.4))), math.radians(draw(st.sampled_from([0, 30, 90, 137.5, 180, 270])))
        if kind == 'drill':
            holes.append({'at': [x, y], 'width': wide, 'plated': draw(st.booleans()), 'via': False})
            area -= math.pi * wide ** 2 / 4
        elif kind == 'slot':
            to = [x + 1.5 * math.cos(a), y + 1.5 * math.sin(a)]
            holes.append({'at': [x, y], 'to': to, 'width': wide, 'plated': True, 'via': False})
            area -= math.pi * wide ** 2 / 4 + 1.5 * wide
        elif kind == 'opening':
            outline.append({'opening': True, 'pieces': [{'circle': {'at': [x, y], 'radius': wide}}]})
            area -= math.pi * wide ** 2
        elif kind != 'nothing':
            deep = wide if kind == 'can' else two(draw(st.floats(0.4, 2.4)))
            corners = [[x + u * wide / 2 * math.cos(a) - v * deep / 2 * math.sin(a), y + u * wide / 2 * math.sin(a) + v * deep / 2 * math.cos(a)] for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            parts.append({'name': f'U{i}', 'corners': corners, 'round': kind == 'can', 'back': draw(st.booleans()), 'height': 0 if kind == 'pad' else two(draw(st.floats(0.3, 9)))})
    return {'size': [w, h], 'thickness': t, 'outline': outline, 'holes': holes, 'parts': parts}, area * t


@settings(max_examples=examples(5), deadline=None, suppress_health_check=list(HealthCheck))
@given(given_=boards())
def test_the_solid_has_the_volume_and_the_places_that_the_board_says(given_, tmp_path_factory):
    look, volume = given_
    model, notes = solid.model('a board', look)
    folder, said = build.run({'title': 'A board', 'notes': notes, 'model': model.record(), 'name': 'it', 'shape': 'it', 'sizes': []}, name='it', timeout_s=600, root=tmp_path_factory.mktemp('board'))
    assert not notes
    # A body stands on the plate and overlaps nothing.
    assert not [c['name'] for c in said['checks'] if not c['passed']]
    solids = cq.importers.importStep(str(folder / 'it.step')).solids().vals()
    t, standing = look['thickness'], [p for p in look['parts'] if p['height']]
    assert len(solids) == 1 + len(standing)
    plate = max(solids, key=lambda s: s.BoundingBox().xlen)
    assert plate.Volume() == pytest.approx(volume, rel=1e-9)
    box = plate.BoundingBox()
    assert (box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax) == pytest.approx((0, 0, 0, *look['size'], t), abs=1e-6)
    for p in standing:
        c, z = p['corners'], (-p['height'], 0) if p['back'] else (t, t + p['height'])
        x, y = ((c[0][k] + c[2][k]) / 2 for k in (0, 1))
        [body] = [s for s in solids if s is not plate and math.dist((s.Center().x, s.Center().y), (x, y)) < 1e-5]
        if p['round']:
            r = math.dist(c[0], c[1]) / 2
            assert body.Volume() == pytest.approx(math.pi * r * r * p['height'], rel=1e-9) and body.Center().z == pytest.approx(sum(z) / 2, abs=1e-6)
            continue
        # A molded body is as wide as its package in the middle of its height and a little less above and below.
        wide, deep, high = math.dist(c[0], c[1]), math.dist(c[1], c[2]), p['height']
        less = min(0.12, wide * 0.03, deep * 0.03)
        ends, mid = (wide - 2 * less) * (deep - 2 * less), wide * deep
        between = (wide - 2 * less) * (deep - 2 * less) + (wide + deep - 4 * less) * less + 4 / 3 * less ** 2
        assert body.Volume() == pytest.approx(high * between, rel=1e-4) and ends < between < mid
        found = [(v.X, v.Y, v.Z) for v in body.Vertices()]
        assert len(found) == 12 and (min(v[2] for v in found), max(v[2] for v in found)) == pytest.approx(z, abs=2e-5)
        for corner in ((*q, sum(z) / 2) for q in c):
            assert min(math.dist(corner, v) for v in found) < 5e-4, (p, corner)


def test_a_board_stands_on_posts_and_overlaps_none(tmp_path):
    """Four posts under the screw holes, set by the points of the board, touch its lower side and go no further. By the points of the
    upper side they would go through it, and the build has to find that."""
    w, h = 40, 30
    holes = [{'at': [x, y], 'width': 3.2, 'plated': False, 'via': False} for x, y in ((4, 4), (36, 4), (36, 26), (4, 26))]
    part = {'name': 'U1', 'corners': [[15, 10], [25, 10], [25, 20], [15, 20]], 'round': False, 'back': False, 'height': 2}
    board, _ = solid.model('pcb', {'size': [w, h], 'thickness': 1.6, 'outline': [{'opening': False, 'pieces': rounded(w, h, 0)}], 'holes': holes, 'parts': [part]})
    post = b'''language mirum "0.5";
part post export top = [0 mm, 0 mm, 6 mm]; {
  sketch outline { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 3 mm]]; }
  extrude body { profile = outline; distance = 6 mm; }
}
'''

    def built(point, name):
        posts = ' '.join(f'place leg_{i} = post {{ attach = [top, board.{point}_{i}]; }}' for i in range(1, 5))
        case = make_model([f'language mirum "0.5";\nassembly stand {{ use part post = post; use assembly pcb = pcb; place board = pcb; {posts} }}'.encode(), post, *(s for _, s in board.units)])
        folder, said = build.run({'title': name, 'notes': [], 'model': case.record(), 'name': name, 'shape': name, 'sizes': []}, name=name, timeout_s=600, root=tmp_path)
        return folder, [c['name'] for c in said['checks'] if not c['passed']]
    folder, bad = built('under_hole', 'stand')
    assert not bad, bad
    solids = cq.importers.importStep(str(folder / 'stand.step')).solids().vals()
    legs = [s for s in solids if s.Volume() == pytest.approx(math.pi * 9 * 6, rel=1e-9)]
    assert len(solids) == 6 and len(legs) == 4
    for leg in legs:
        box = leg.BoundingBox()
        assert (box.zmin, box.zmax) == pytest.approx((-6, 0), abs=1e-6)
        assert sum(leg.intersect(s).Volume() for s in solids if s is not leg) == pytest.approx(0, abs=1e-9)
    # The control: with the points of the upper side the same posts go through the plate, 1.6 mm deep, all four of them.
    folder, bad = built('hole', 'through')
    solids = cq.importers.importStep(str(folder / 'through.step')).solids().vals()
    legs = [s for s in solids if s.Volume() == pytest.approx(math.pi * 9 * 6, rel=1e-9)]
    assert len(legs) == 4 and max(s.BoundingBox().zmax for s in legs) == pytest.approx(1.6, abs=1e-6)
    assert len(bad) == 4 and all('overlap by 32.4 mm3' in said for said in bad)  # pi (3² - 1.6²) 1.6
