"""The 2D drawing: whether it defines the part, says nothing twice, tells the truth and can be read.

A drawing is treated as a linear system. The unknowns are what a machinist has to know (positions, radii, depths,
angles), the ties are what the picture shows by itself, and each printed number is one equation. Then "complete" is full
rank, and "nothing repeated" is that no dimension can be taken out without losing rank.
"""
import io
import math
import re
from collections import Counter
from functools import cache

import numpy as np
import pytest
from hypothesis import assume, given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import drawing
from mirum_terminal.drawing import page, scheme, sheet, solid, threads
from mirum_terminal.drawing.features import Span

cq = pytest.importorskip('cadquery')


# ------------------------------------------------------------------ parts, from a plate to a block worked on every side

def slab(x, y, z):
    return cq.Workplane().box(x, y, z, centered=False)


def plate():
    return slab(80, 50, 6).cut(cq.Workplane().pushPoints([(10, 10), (70, 10), (10, 40), (70, 40)]).circle(3).extrude(6)).cut(
        cq.Workplane().center(40, 25).circle(10).extrude(6))


def bracket():
    b = slab(60, 40, 5).union(slab(5, 40, 45)).union(
        cq.Workplane('XZ', origin=(0, 22.5, 0)).polyline([(5, 5), (30, 5), (5, 30)]).close().extrude(5))
    b = b.cut(cq.Workplane().pushPoints([(45, 10), (45, 30)]).circle(3.3).extrude(5))
    return b.cut(cq.Workplane('YZ').pushPoints([(10, 32), (30, 32)]).circle(3.3).extrude(5)).edges('|Z and >X').fillet(6)


def shaft():
    s = cq.Workplane('XZ').polyline([(0, 0), (10, 0), (10, 25), (15, 25), (15, 65), (12.5, 65), (12.5, 100), (8, 100),
                                     (8, 130), (0, 130)]).close().revolve(360, (0, 0, 0), (0, 1, 0))
    s = s.faces('<Z').edges().chamfer(1).faces('>Z').edges().chamfer(1)
    s = s.cut(cq.Workplane('YZ', origin=(11, 0, 0)).center(0, 45).slot2D(22, 8, 90).extrude(10))
    return s.cut(cq.Workplane('XY', origin=(0, 0, 92)).circle(20).circle(11.5).extrude(1.3))


def flange():
    f = cq.Workplane().circle(50).extrude(12).faces('>Z').workplane().circle(25).extrude(20).faces('>Z').workplane().hole(30)
    return f.faces('>Z[1]').workplane(origin=(0, 0, 12)).polarArray(37.5, 0, 360, 6).cboreHole(6.6, 11, 6.5)


def sink_plate():
    c = cq.Workplane().polyline([(0, 0), (120, 0), (120, 40), (90, 70), (0, 70)]).close().extrude(8)
    c = c.faces('>Z').workplane(origin=(0, 0, 8)).pushPoints([(15, 15), (105, 15), (15, 55)]).cskHole(5.5, 11, 90)
    return c.cut(cq.Workplane(origin=(60, 40, 0)).slot2D(40, 10, 30).extrude(8))


def pocket_plate():
    r = slab(120, 80, 20).cut(slab(80, 50, 12).edges('|Z').fillet(6).translate((20, 15, 8)))
    r = r.cut(slab(40, 20, 5).edges('|Z').fillet(4).translate((40, 30, 3)))
    return r.faces('>Z').workplane(origin=(0, 0, 20)).pushPoints([(10, 10), (110, 10), (10, 70), (110, 70)]).cboreHole(5.5, 10, 5.5)


def all_sides():
    """A block with a stepped blind hole in each of its six sides, all different."""
    b = slab(100, 80, 60)
    for k, (plane, x, y, way) in enumerate((('XY', 30, 25, 1), ('XZ', 70, 20, 1), ('YZ', 50, 40, 1))):
        for side in (0, 1):
            size = {'XY': 60, 'XZ': 80, 'YZ': 100}[plane]
            at = {'XY': (0, 0, side * size), 'XZ': (0, side * size, 0), 'YZ': (side * size, 0, 0)}[plane]
            inward = (-1 if side else 1) * (-1 if plane == 'XZ' else 1)
            n = 2 * k + side
            for r, deep in ((3 + n / 2, 15 + n), (5 + n / 2, 5)):
                b = b.cut(cq.Workplane(plane, origin=at).center(x + side * 5, y + side * 8).circle(r).extrude(inward * deep))
    return b


def grid():
    keep = [(12 + 13 * (7 * k % 11), 9 + 7 * (5 * k % 13)) for k in range(14)]
    return slab(160, 110, 6).cut(cq.Workplane().pushPoints(keep).circle(2.5).extrude(6))


PARTS = {f.__name__: f for f in (plate, bracket, shaft, flange, sink_plate, pocket_plate, all_sides, grid)}


@cache
def drawn(name):
    return drawing.draw(PARTS[name]().val().wrapped, title=name, model=f'{name}.step', date='2030-01-02')


def every(test):
    return pytest.mark.parametrize('name', PARTS)(test)


# ------------------------------------------------------------------ the numbers define the part

def matrix(rows, n):
    out = np.zeros((len(rows), n))
    for i, row in enumerate(rows):
        for k, v in row.items():
            out[i, k] = v
    return out


def rank(rows, n):
    return int(np.linalg.matrix_rank(matrix(rows, n), tol=1e-6)) if rows else 0


def system(d):
    """(rows known without a number, rows of each dimension, how many unknowns), of the finished page."""
    known = [dict(row) for row in scheme.ground(d.part, d.views).rows.values()]
    return known, [[row for n in dim.numbers for row in n.rows] for dim in d.dims], len(d.part.unknowns.names)


@every
def test_the_sizes_define_the_part_and_none_is_there_twice(name):
    d = drawn(name)
    known, dims, n = system(d)
    assert d.complete and rank(known + sum(dims, []), n) == n
    for k in range(len(dims)):
        rest = known + sum(dims[:k] + dims[k + 1:], [])
        assert rank(rest, n) < n, f'{d.dims[k].lines or d.dims[k].text} follows from the others'


@every
def test_the_printed_numbers_lead_back_to_the_part(name):
    """Solves the equations with the rounded numbers of the page and compares every unknown with the solid: the solution
    is the only one, and rounding is never blown up on the way to a feature."""
    d = drawn(name)
    truth = np.array(d.part.unknowns.values)
    known, _, n = system(d)
    rows, wants = list(known), [matrix([row], n)[0] @ truth for row in known]
    for dim in d.dims:
        for number in dim.numbers:
            for row in number.rows:
                a = matrix([row], n)[0]
                error = (float(number.text) - number.value) / (number.factor if number.factor else 1)
                rows.append(row)
                wants.append(a @ truth + error)
    found, *_ = np.linalg.lstsq(matrix(rows, n), np.array(wants), rcond=None)
    assert found == pytest.approx(truth, abs=0.02)  # each number is rounded to 0.01 at worst


@every
def test_each_printed_size_is_the_measured_size(name):
    d = drawn(name)
    low, high = d.part.solid.low, d.part.solid.high
    for dim in d.dims:
        for number in dim.numbers:
            assert abs(float(number.text) - number.value) <= 0.005 + 1e-9
        if dim.kind in ('linear', 'diameter'):
            a, b = dim.ends
            assert abs(b - a) == pytest.approx(dim.numbers[0].value * (len(dim.numbers) or 1) if dim.about != 'pitch' else b - a, abs=1e-6)
            assert low[dim.axis] - 1e-6 <= min(a, b) and max(a, b) <= high[dim.axis] + 1e-6


def test_the_page_of_the_plate_says_exactly_its_design():
    d = drawn('plate')
    said = Counter(line for dim in d.dims for line in (dim.lines or (dim.text,)))
    assert said == Counter(['80', '50', '6', '60', '30', '10', '10', '40', '25', '4X Ø6 THRU', 'Ø20 THRU'])


def test_a_hole_that_passes_another_and_goes_on_has_its_depth():
    """It said "TO Ø6 BORE", which would stop it at the first hole."""
    across = cq.Workplane().center(30, 20).circle(3).extrude(25)
    for deep, says in ((60, 'Ø4 \u21a7 60'), (30, 'Ø4 TO Ø6 BORE'), (90, 'Ø4 THRU')):
        body = slab(90, 40, 25).cut(across).cut(cq.Workplane('YZ').center(20, 12).circle(2).extrude(deep))
        d = drawing.draw(body.val().wrapped, title='p', model='p.step')
        assert d.complete and says in [line for dim in d.dims for line in dim.lines]


def hole_notes_are_true(d):
    """Pushes a thin pin along every hole, right through the part. THRU is true exactly when it meets no material."""
    whole = cq.Shape.cast(d.part.solid.shape)
    low, high = d.part.solid.low - 1, d.part.solid.high + 1
    for dim in d.dims:
        if dim.kind != 'callout' or not hasattr(dim.about, 'members') or not dim.about.members[0].steps:
            continue
        for r in dim.about.members:
            at = np.zeros(3)
            at[[(r.axis + 1) % 3, (r.axis + 2) % 3]] = r.centre
            at[r.axis] = low[r.axis]
            pin = cq.Solid.makeCylinder(min(s.r for s in r.steps) / 3, high[r.axis] - low[r.axis], cq.Vector(*at),
                                        cq.Vector(*np.eye(3)[r.axis]))
            free = whole.intersect(pin).Volume() < 1e-6
            assert free == dim.lines[0].endswith(' THRU'), (dim.lines, r.centre)


@every
def test_hole_notes_are_true(name):
    hole_notes_are_true(drawn(name))


def test_a_hole_in_one_wall_is_not_called_through():
    """THRU alone would have a shop drill the wall on the other side too."""
    box = slab(60, 40, 30).cut(slab(50, 30, 25).translate((5, 5, 5)))
    for deep, says in ((8, 'Ø4 THRU ONE WALL'), (60, 'Ø4 THRU')):
        d = drawing.draw(box.cut(cq.Workplane('YZ').center(20, 15).circle(2).extrude(deep)).val().wrapped, title='b', model='b.step')
        assert d.complete and says in [line for dim in d.dims for line in dim.lines]


SPOT = st.tuples(st.sampled_from(['XY', 'XZ', 'YZ']), st.integers(1, 9), st.integers(1, 5), st.sampled_from([1.5, 2, 3.1]),
                 st.sampled_from([0.3, 0.7, 1]))
POCKET = st.tuples(st.integers(0, 60), st.integers(0, 40), st.integers(12, 50), st.integers(12, 40), st.integers(2, 25))


@settings(max_examples=examples(10))
@given(st.lists(SPOT, max_size=5), st.lists(POCKET, max_size=2))
def test_any_block_with_holes_and_pockets_is_defined(holes, pockets):
    """Holes from three sides that may cross each other and break into pockets: full rank, and nothing over anything."""
    body = slab(100, 70, 40)
    for x, y, a, b, deep in pockets:
        body = body.cut(slab(a, b, deep).translate((x, y, 40 - deep)))
    for plane, i, j, r, share in holes:
        wide, high, through = {'XY': (100, 70, 40), 'XZ': (100, 40, 70), 'YZ': (70, 40, 100)}[plane]
        body = body.cut(cq.Workplane(plane).center(wide * i / 10, high * j / 6).circle(r).extrude(
            (-1 if plane == 'XZ' else 1) * through * share))
    assume(body.val().isValid() and len(body.solids().vals()) == 1)
    d = drawing.draw(body.solids().val().wrapped, title='p', model='p.step')
    known, dims, n = system(d)
    assert rank(known + sum(dims, []), n) == n and d.complete
    hole_notes_are_true(d)
    boxes = [box for box, _ in d.placed.sheet.text_boxes()]
    assert not any(a < w and x < c and b < z and y < e for i, (a, b, c, e) in enumerate(boxes) for x, y, w, z in boxes[:i])


SIZES = st.integers(4, 60)


@settings(max_examples=examples(12))
@given(st.data())
def test_a_plate_can_be_made_again_from_the_text_of_its_pdf(data):
    """Reads the page like a shop does, from the PDF alone: outside sizes and hole notes give the volume of the solid."""
    import pypdfium2
    holes = data.draw(st.integers(0, 4))
    radii = data.draw(st.lists(st.sampled_from([1.5, 2.25, 3, 4.1]), min_size=holes, max_size=holes))
    # Three sizes that cannot be mistaken for each other or for a position on the plate.
    long, wide, thick = 151 + data.draw(SIZES), 81 + data.draw(st.integers(0, 40)), data.draw(st.sampled_from([2.5, 4.25, 7.75]))
    body = slab(long, wide, thick)
    for k, r in enumerate(radii):
        body = body.cut(cq.Workplane().center(20 + 31 * k, 17 + 13 * (k * k % 5)).circle(r).extrude(thick))
    d = drawing.draw(body.val().wrapped, title='plate', model='plate.step')
    text = pypdfium2.PdfDocument(sheet.pdf(d.placed.sheet))[0].get_textpage().get_text_range()
    volume = long * wide * thick
    for size in (long, wide, thick):
        assert re.search(rf'(?<![\d.]){size:g}(?![\d.])', text), f'{size:g} is not on the page'
    for count, diameter in re.findall(r'(?:(\d+)X )?Ø([\d.]+) THRU', text):
        volume -= int(count or 1) * math.pi / 4 * float(diameter) ** 2 * thick
    assert volume == pytest.approx(body.val().Volume(), rel=1e-6)


@pytest.mark.parametrize('k', range(9))
def test_changing_any_size_changes_the_page(k):
    """No two of these parts share a page: what a size does to the solid, it does to the numbers."""
    def numbers(v):
        long, wide, thick, x, y, r, deep, step, up = v
        body = slab(long, wide, thick).cut(slab(step, wide, up).translate((0, 0, thick - up)))
        body = body.cut(cq.Workplane(origin=(x, y, thick)).circle(r).extrude(-deep))
        d = drawing.draw(body.val().wrapped, title='p', model='p.step')
        assert d.complete
        return Counter(line for dim in d.dims for line in (dim.lines or (dim.text,)))
    base = [90, 50, 30, 60, 21, 6, 17, 25, 11]
    other = [v + (0.5 if i == k else 0) for i, v in enumerate(base)]
    assert numbers(base) != numbers(other)


ROWS = st.lists(st.dictionaries(st.integers(0, 5), st.integers(-3, 3).filter(bool), min_size=1, max_size=3), max_size=9)


@settings(max_examples=examples(300))
@given(ROWS)
def test_the_running_rank_is_the_rank(rows):
    span = Span()
    grew = [span.add({k: float(v) for k, v in row.items()}) for row in rows]
    for k in range(len(rows)):
        assert grew[k] == (rank(rows[:k + 1], 6) > rank(rows[:k], 6))
    assert len(span) == rank(rows, 6)


@settings(max_examples=examples(200))
@given(st.lists(st.tuples(st.integers(0, 4), st.integers(0, 4), st.integers(1, 9)), min_size=4, max_size=14))
def test_the_cheapest_dimensions_are_chosen(edges):
    """Positions on a line are nodes and sizes between them edges, so the choice is a cheapest spanning tree: greedy is
    exact there, and an exchange cannot make it cheaper."""
    edges = [e for e in edges if e[0] != e[1]]
    span, chosen = Span(), []
    for a, b, cost in sorted(edges, key=lambda e: e[2]):
        if span.add({a: 1.0, b: -1.0}):
            chosen.append((a, b, cost))
    tree = {(a, b, c) for a, b, c in chosen}
    for out in chosen:
        for new in edges:
            swapped = [e for e in chosen if e != out] + [new]
            if new not in tree and rank([{a: 1, b: -1} for a, b, _ in swapped], 5) == len(chosen):
                assert new[2] >= out[2]


# ------------------------------------------------------------------ the views show it

@every
def test_a_side_with_much_on_it_has_a_view(name):
    """Every edge that some side of the part shows is drawn as seen in a view, but for a few that a hole note covers."""
    d = drawn(name)
    kept, eye = scheme.Views(d.part.solid), np.eye(3)
    sides = [kept.get('s', eye[b] * s, eye[c]) for b, c in ((0, 1), (0, 2), (1, 2)) for s in (1, -1)]
    could = np.any([kept.shows(v) for v in sides], axis=0)
    does = np.any([kept.shows(kept.get('v', v.right, v.up, v.section)) for v in d.views if not v.detail], axis=0)
    for v in sides:
        assert (kept.shows(v) & could & ~does).sum() * scheme.UNSEEN_COST <= scheme.VIEW_COST + 6 + 3


def test_a_block_worked_on_every_side_shows_every_side():
    looks = {(v.axis, v.side) for v in drawn('all_sides').views if not v.detail}
    assert len(looks) == 6
    assert len(drawn('plate').views) == 2 and len(drawn('flange').views) == 2


def test_holes_that_meet_inside_are_cut_open():
    b = slab(150, 60, 40).cut(cq.Workplane('YZ').center(20, 20).circle(6).extrude(150))
    b = b.cut(cq.Workplane(origin=(0, 0, 40)).pushPoints([(30, 20), (75, 20), (120, 20)]).circle(4).extrude(-20))
    b = b.cut(cq.Workplane('XZ').pushPoints([(30, 20), (75, 20), (120, 20)]).circle(3).extrude(-20))
    (cut,) = [v for v in drawing.draw(b.val().wrapped, title='m', model='m.step').views if v.section]
    assert cut.section[0] == 0 and min(abs(cut.section[1] - x) for x in (30, 75, 120)) < 1e-3


@every
def test_there_is_always_a_picture_from_a_corner(name):
    d = drawn(name)
    boxes = [(b.extent, b.origin) for b in d.placed.blocks]
    picture = [i for i in d.placed.sheet.items if isinstance(i, sheet.Stroke) and i.layer == 'FRAME'
               and i.points[:, 1].min() > page.MARGIN + page.FOOT and np.ptp(i.points) < 200]
    assert len(picture) >= 9
    for stroke in picture:
        for (x0, y0, x1, y1), (dx, dy) in boxes:
            inside = (stroke.points > (x0 + dx, y0 + dy)).all(axis=1) & (stroke.points < (x1 + dx, y1 + dy)).all(axis=1)
            assert not inside.any()


# ------------------------------------------------------------------ the page can be read

def crosses(points, box):
    """Whether a line passes through a box, by clipping (Liang and Barsky)."""
    x0, y0, x1, y1 = box
    for a, b in zip(points, points[1:]):
        t0, t1, d = 0.0, 1.0, b - a
        for p, q in ((-d[0], a[0] - x0), (d[0], x1 - a[0]), (-d[1], a[1] - y0), (d[1], y1 - a[1])):
            if abs(p) < 1e-12:
                t0 = t0 if q > 0 else 2.0
            elif p < 0:
                t0 = max(t0, q / p)
            else:
                t1 = min(t1, q / p)
        if t0 < t1 - 1e-9:
            return True
    return False


@every
def test_no_text_touches_another_or_a_line_of_the_part(name):
    s = drawn(name).placed.sheet
    boxes = [box for box, _ in s.text_boxes()]
    for k, (a, b, c, d) in enumerate(boxes):
        assert page.MARGIN < a and c < s.size[0] - page.MARGIN and page.MARGIN < b and d < s.size[1] - page.MARGIN
        for w, x, y, z in boxes[:k]:
            assert c <= w or y <= a or d <= x or z <= b, 'two texts overlap'
    lines = [i.points for i in s.items if isinstance(i, sheet.Stroke) and i.layer in ('VISIBLE', 'HIDDEN', 'HATCH')]
    for box, text in s.text_boxes():
        assert not any(crosses(p, box) for p in lines), text.text


@every
def test_no_note_or_its_line_covers_an_arrowhead(name):
    for block in drawn(name).placed.blocks:
        notes = [box for box in block.boxes]
        for tip in block.heads:
            for x0, y0, x1, y1 in notes:
                assert not (tip[0] < x1 and x0 < tip[2] and tip[1] < y1 and y0 < tip[3])
            lines = [np.array(line).reshape(2, 2) for line in block.leaders]
            touching = [line for line in lines if crosses(line, tip)]
            assert len(touching) <= 1  # its own line, when it is the arrowhead of a note


@every
def test_the_files_open_and_are_true_to_size(name, tmp_path):
    import ezdxf
    import pypdfium2
    d = drawn(name)
    assert [f for f, _ in drawing.write(d, tmp_path, name)] == [f'{name}.pdf', f'{name}.dxf']
    pdf = pypdfium2.PdfDocument(tmp_path / f'{name}.pdf')
    assert len(pdf) == 1 and pdf[0].get_size() == pytest.approx([v * 72 / 25.4 for v in d.placed.sheet.size], abs=0.01)
    text = pdf[0].get_textpage().get_text_range()
    assert all(n.text in text for dim in d.dims for n in dim.numbers) and 'NOT GIVEN' in text
    doc = ezdxf.readfile(tmp_path / f'{name}.dxf')
    assert not doc.audit().has_errors
    circles = {round(c.dxf.radius, 3) for c in doc.modelspace().query('CIRCLE[layer=="VISIBLE"]')}
    radii = {round(s.r, 3) for r in d.part.rounds for s in r.steps + r.bosses} | {round(j.r, 3) for j in d.part.solid.joints}
    assert circles and circles <= radii | {round(r * v.larger, 3) for r in radii for v in d.views}


def test_the_same_part_gives_the_same_page():
    again = drawing.draw(PARTS['shaft']().val().wrapped, title='shaft', model='shaft.step', date='2030-01-02')
    assert sheet.pdf(again.placed.sheet) == sheet.pdf(drawn('shaft').placed.sheet)


def test_a_turned_or_moved_part_has_the_same_sizes():
    def said(d):
        return Counter(line for dim in d.dims for line in (dim.lines or (dim.text,)))
    moved = plate().rotate((0, 0, 0), (0, 0, 1), 90).translate((13.7, -200, 5))
    d = drawing.draw(moved.val().wrapped, title='plate', model='plate.step')
    assert d.complete and said(d) == said(drawn('plate'))


def test_paper_and_projection_can_be_european():
    d = drawing.draw(PARTS['bracket']().val().wrapped, title='b', model='b.step', paper='a4', first_angle=True)
    assert d.placed.sheet.size == sheet.SIZES['a4']
    where = {b.view.place: b.origin for b in d.placed.blocks}
    main = where[(0, 0)]
    for (x, y), at in where.items():  # what is seen from the right stands on the left, and from above below
        assert (at[0] - main[0]) * x <= 1e-6 and (at[1] - main[1]) * y <= 1e-6


# ------------------------------------------------------------------ only what was given is said

def texts(d):
    return [i.text for i in d.placed.sheet.items if isinstance(i, sheet.Text)]


def test_nothing_that_was_not_given_is_made_up():
    said = ' '.join(texts(drawn('plate')))
    assert said.count('NOT GIVEN') == 3 and 'mm' in said
    assert not re.search(r'ISO|ASME|±|\bRa\b|STEEL|ALUM|DEBURR|\bM\d', said, re.I)


def test_what_was_given_is_on_the_page():
    given = drawing.Given('6061-T6 aluminum', 'as machined', '±0.1 mm', (threads.parse('6=M7x1'),), ('Break sharp edges',))
    d = drawing.draw(plate().val().wrapped, title='plate', model='plate.step', given=given)
    said = texts(d)
    assert {'6061-T6 aluminum', 'as machined', '±0.1 mm', '4X Ø6 THRU', 'M7×1', '1. Break sharp edges'} <= set(said)
    assert 'NOT GIVEN' not in said


@pytest.mark.parametrize('text, name, major, pitch', [
    ('5=M6x1', 'M6×1', 6, 1), ('5=M6', 'M6×1', 6, 1), ('7=M8x1', 'M8×1', 8, 1), ('2.5 = M3', 'M3×0.5', 3, .5),
    ('5.1=1/4-20 unc', '1/4-20 UNC', 6.35, 1.27), ('4.0=#10-32', '#10-32', 4.826, .79375)])
def test_threads_are_understood(text, name, major, pitch):
    t = threads.parse(text)
    assert (t.name, t.major, t.pitch) == (name, pytest.approx(major), pytest.approx(pitch))


@pytest.mark.parametrize('text', ['6=M6x1', '7=M8', 'M6', '5=', '=M6', '5=G1/4', '5=M6x', '3=M7.3', '5=1/0-20', 'x=M6', '-5=M6'])
def test_a_thread_that_does_not_fit_its_hole_is_refused(text):
    with pytest.raises(threads.ThreadError):
        threads.parse(text)


@settings(max_examples=examples(200))
@given(st.sampled_from(sorted(threads.COARSE)))
def test_the_usual_tap_drill_is_always_accepted(major):
    pitch = threads.COARSE[major]
    assert threads.parse(f'{major - pitch:g}=M{major:g}').pitch == pitch
    for wrong in (major, major - 2 * pitch):
        with pytest.raises(threads.ThreadError):
            threads.parse(f'{wrong:g}=M{major:g}')


def test_what_the_page_cannot_carry_is_refused():
    with pytest.raises(drawing.CannotDraw, match='too long'):
        drawing.Given(material='x' * 200)
    with pytest.raises(drawing.CannotDraw, match='Latin'):
        drawing.Given(finish='\u9ed1\u8272')
    body = plate().val().wrapped
    for thread, says in (('5=M6', 'no round hole'), ('6=M7x1 deep 12', 'not deep enough')):
        with pytest.raises(drawing.CannotDraw, match=says):
            drawing.draw(body, title='p', model='p.step', given=drawing.Given(threads=(threads.parse(thread),)))


# ------------------------------------------------------------------ shapes that a page cannot define

@pytest.mark.parametrize('chamfer, whole', [(0.4, True), (1.5, True), ((0.4, 0.8), False)])
def test_a_cut_edge_that_goes_round_a_rounded_corner_has_its_size(chamfer, whole):
    """The cone in the corner follows from the cut and the round. A cut that is steeper than 45 degrees has no size here."""
    body = cq.Workplane('XY').box(16, 16, 4).edges('|Z').fillet(2).faces('>Z').edges()
    made = body.chamfer(*chamfer) if isinstance(chamfer, tuple) else body.chamfer(chamfer)
    d = drawing.draw(made.val().wrapped, title='Key', model='key.step')
    assert d.complete is whole and ('4X R2' in texts(d)) and (not whole or any(f'{chamfer:g} × 45°' in t for t in texts(d)))


def test_a_curved_surface_is_left_to_the_model_and_said_so():
    d = drawing.draw(cq.Workplane().box(60, 40, 20).cut(cq.Workplane().center(0, 0).sphere(8).translate((0, 0, 14))).val().wrapped,
                     title='s', model='s.step')
    ring = drawing.draw(cq.Workplane('XZ').center(30, 0).circle(5).revolve(360, (-30, 0, 0), (-30, 1, 0)).val().wrapped,
                        title='r', model='r.step')
    for one in (d, ring):
        assert one.complete or any('MAKE TO' in t for t in texts(one))
    assert not ring.complete


@pytest.mark.parametrize('shape', [
    lambda: cq.Workplane().box(5, 5, 5).add(cq.Workplane().box(5, 5, 5).translate((20, 0, 0))).combine(),
    lambda: cq.Workplane().rect(5, 5)])
def test_what_is_not_one_solid_is_refused(shape):
    held = shape()
    whole = cq.Compound.makeCompound(held.vals())
    with pytest.raises(drawing.CannotDraw):
        drawing.draw(whole.wrapped, title='x', model='x.step')


def test_outlines_of_curved_bodies_are_closed():
    """The outline of a free-form body comes from its mesh. That of a ball is the circle, all of it and nothing else."""
    mesh = solid.Mesh(cq.Workplane().sphere(20).val().wrapped, 70.0)
    for right, up in (((1, 0, 0), (0, 0, 1)), ((1, 0, 0), (0, 1, 0)), ((.6, .8, 0), (0, 0, 1))):
        rows = mesh.rim(np.array(right, float), np.array(up, float))
        points = np.concatenate([a + np.linspace(0, 1, 40)[:, None] * (b - a) for row in rows for a, b in zip(row, row[1:])])
        assert np.linalg.norm(points, axis=1) == pytest.approx(20, abs=0.15)
        turns = np.sort(np.arctan2(points[:, 1], points[:, 0]))
        assert np.diff(np.append(turns, turns[0] + 2 * math.pi)).max() < 0.04


def test_the_numbers_have_no_needless_digits():
    assert [scheme.number(v) for v in (80.0, 12.5, 0.125, 47.0096, 1 / 3, 1e-9)] == ['80', '12.5', '0.125', '47.01', '0.33', '0']
    assert io.BytesIO(sheet.pdf(sheet.Sheet((100, 100), 'x'))).read(5) == b'%PDF-'


# ------------------------------------------------------------------ a freely curved body with bores in it

@cache
def curved_body():
    """The body of a race car: one skin of two surfaces, cut by wheel wells, bores and a channel."""
    from mirum_terminal import use_backend
    use_backend()
    from dragsters.race import cars, solids
    return solids.body(cars.load('2025')).wrapped


@pytest.mark.parametrize('right, up', [((1, 0, 0), (0, 0, 1)), ((1, 0, 0), (0, 1, 0))])
def test_no_outline_of_a_curved_skin_leaves_the_part(right, up):
    # The kernel lays a curve through outline points that are right, and near the nose that curve shot 45 mm off the body and back.
    shape = curved_body()
    low, high = solid.box(shape)
    size = float(np.linalg.norm(high - low))
    points = np.concatenate([line.points for line in solid.project(shape, solid.Mesh(shape, size), solid.edges_of(shape), right, up)])
    right, up = np.array(right, float), np.array(up, float)
    assert np.all(points >= [low @ right - .05, low @ up - .05]) and np.all(points <= [high @ right + .05, high @ up + .05])


def test_a_cut_that_the_kernel_loses_is_said_and_not_drawn():
    with pytest.raises(solid.CannotDraw, match='could not be cut'):
        solid.cut(slab(10, 10, 10).val().wrapped, 0, -5.0, 1)  # nothing is left in front of this plane
