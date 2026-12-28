"""The drawing of an assembly: one number for every different part, on the part itself, and sizes and counts that are true.
Needs the CAD kernel."""
import math
from pathlib import Path

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis_profiles import examples

from mirum_terminal import assembly, build, cli
from mirum_terminal.assembly import make_model
from mirum_terminal.build import BuildError
from mirum_terminal.drawing import CannotDraw, Given, page, sheet, whole
from mirum_terminal.tests.test_assembly import block, box, top
from mirum_terminal.tests.test_drawing import crosses

cq = pytest.importorskip('cadquery')
X, Y, Z = np.eye(3)


# ------------------------------------------------------------------ what must hold for every one of them

def texts(sheet_) -> list:
    return [i.text for i in sheet_.items if isinstance(i, sheet.Text)]


def circled(sheet_) -> dict:
    """{number: middle of its circle}, each with the text that stands in it."""
    rings = [i for i in sheet_.items if isinstance(i, sheet.Circle) and i.r == whole.ROUND and i.layer == 'DIMENSION']
    out = {}
    for ring in rings:
        [inside] = [t.text for t in sheet_.items if isinstance(t, sheet.Text) and math.dist((t.x, t.y + 1.5), ring.centre) < 0.01]
        assert inside not in out, f'{inside} is there twice'
        out[inside] = ring.centre
    return out


def readable(sheet_) -> None:
    """No text on another, on a line or off the page."""
    boxes = sheet_.text_boxes()
    lines = [i for i in sheet_.items if isinstance(i, (sheet.Stroke, sheet.Circle))]
    for k, (a, text) in enumerate(boxes):
        assert a[0] > page.MARGIN and a[1] > page.MARGIN and a[2] < sheet_.size[0] - page.MARGIN and a[3] < sheet_.size[1] - page.MARGIN, text.text
        for b, other in boxes[k + 1:]:
            assert not (a[0] < b[2] - .01 and a[2] > b[0] + .01 and a[1] < b[3] - .01 and a[3] > b[1] + .01), (text.text, other.text)
        inner = a[0] + .05, a[1] + .05, a[2] - .05, a[3] - .05
        for line in lines:
            assert not crosses(line.points, inner), (text.text, line.layer)
    for line in lines:
        assert (line.points > page.MARGIN - .01).all() and (line.points < np.array(sheet_.size) - page.MARGIN + .01).all(), line.layer


def in_front(seen, point) -> int:
    """Which placed part is seen at a point of the page, found by a line of sight through every triangle on its own."""
    flat = seen.on_view(point)
    toward = np.cross(seen.right, seen.up)
    t = seen.scene.mesh.triangles
    u, v, w = t @ seen.right - flat[0], t @ seen.up - flat[1], t @ toward
    side = [u[:, a] * v[:, b] - u[:, b] * v[:, a] for a, b in ((1, 2), (2, 0), (0, 1))]
    area = sum(side)
    with np.errstate(divide='ignore', invalid='ignore'):
        part = [s / area for s in side]
    hit = (np.abs(area) > 1e-12) & np.all([p >= 0 for p in part], axis=0)
    assert hit.any(), 'the line ends beside every part'
    depth = np.where(hit, sum(p * w[:, k] for k, p in enumerate(part)), -np.inf)
    return int(seen.scene.owner[int(np.argmax(depth))])


def holds(made, kinds, placed) -> None:
    n = len(kinds)
    first, second = made.sheets[:2]
    lists = [s for s in made.sheets[1:] if 'QTY' in texts(s)]
    for s in {id(s): s for s in (first, second, *lists)}.values():
        readable(s)
    assert set(circled(second)) == {str(k) for k in range(1, n + 1)}
    assert set(made.exploded.ends) == set(range(1, n + 1))
    for number, tip in made.exploded.ends.items():
        assert placed[in_front(made.exploded, tip)].kind == number - 1, number
        start = min((i.points[0] for i in second.items if isinstance(i, sheet.Stroke) and i.layer == 'DIMENSION' and np.allclose(i.points[-1], tip)),
                    key=lambda p: math.dist(p, circled(second)[str(number)]))
        assert math.dist(start, circled(second)[str(number)]) == pytest.approx(whole.ROUND)
    # the list, read row by row from where its texts stand
    rows = {}
    for k, s in enumerate(lists):
        for t in s.items:
            if isinstance(t, sheet.Text) and t.y > page.MARGIN + page.FOOT:
                rows.setdefault((k, round(t.y, 2)), []).append((t.x, t.text))
    counted = [sum(p.kind == k for p in placed) for k in range(n)]
    listed = {}
    for row in rows.values():
        cells = [t for _, t in sorted(row)]
        for i in range(0, len(cells) - 4, 5) if len(cells) >= 5 else ():
            if cells[i].isdecimal():
                listed[int(cells[i])] = cells[i + 1:i + 5]
    assert sorted(listed) == list(range(1, n + 1))
    for k, kind in enumerate(kinds):
        assert int(listed[k + 1][1]) == counted[k] == kind.count
    # the outside sizes, against points on the surface of everything that is placed: at most a little less than the size
    on = [np.array([v.toTuple() for v in cq.Shape(k.shape).copy().tessellate(0.002, 0.05)[0]]) for k in kinds]
    points = np.concatenate([on[p.kind] @ p.place[:, :3].T + p.place[:, 3] for p in placed])
    for name, size in zip(('width', 'depth', 'height'), np.ptp(points, axis=0)):
        shown = made.sizes[name][0]
        assert shown in texts(first) and -0.006 <= float(shown) - size <= 0.02, (name, shown, size)
    assert [s.number.text for s in made.sheets] == [f'{k} OF {len(made.sheets)}' for k in range(1, len(made.sheets) + 1)]


# ------------------------------------------------------------------ made up at random

def solid_of(form: int, a: float, b: float, c: float):
    base = cq.Workplane('XY')
    made = [lambda: base.box(a, b, c), lambda: base.circle(a / 2).extrude(c), lambda: base.circle(a / 2).circle(a / 4).extrude(b),
            lambda: base.box(a, b, c).faces('>Z').shell(-min(a, b, c) / 8), lambda: base.box(a, b, c).cut(base.box(a, b, c).translate((a / 2, 0, c / 2))),
            lambda: base.sphere(a / 2)][form]()
    return made.val().wrapped


def turned(axis, angle) -> np.ndarray:
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    k = np.cross(np.eye(3), np.eye(3)[axis])
    return np.eye(3) + s * k.T + (1 - c) * k @ k


sizes = st.integers(4, 60).map(float)
spots = st.integers(-80, 80).map(float)


@st.composite
def assemblies(draw, most=10):
    """(kinds, where everything is, hinges and slides): parts anywhere, turned, repeated, and through one another."""
    kinds, placed = [], []
    for k in range(draw(st.integers(2, most))):
        shape = solid_of(draw(st.integers(0, 5)), draw(sizes), draw(sizes), draw(sizes))
        for g in range(draw(st.integers(1, 2))):
            r = turned(draw(st.integers(0, 2)), draw(st.sampled_from([0, 0, 90, 180, 270, 30, 17.5])))
            at, step = np.array([draw(spots) for _ in range(3)]), draw(st.integers(5, 40))
            for i in range(draw(st.sampled_from([1, 1, 1, 2, 5]))):
                placed.append(whole.Placed(k, np.column_stack([r, at + [i * step, 0, 0]]), (k, g)))
        kinds.append(whole.Kind(draw(st.sampled_from(['Lid', 'A rather long name for one small part of it', 'Ø5 pin', 'Fuß'])) + f' {k}', sum(p.kind == k for p in placed),
                                f'parts/part-{k}.step', shape, given=Given(material=draw(st.sampled_from(['', 'steel', '6061-T6 aluminum, clear anodized'])))))
    moves = []
    if draw(st.booleans()):
        axis, group = draw(st.integers(0, 2)), placed[draw(st.integers(0, len(placed) - 1))].group
        slides, ends = draw(st.booleans()), {}
        for value in (0.0, draw(st.sampled_from([15.0, 90.0, 120.0]))):
            r, v = (np.eye(3), np.eye(3)[axis] * value) if slides else (turned(axis, value), np.zeros(3))
            ends[value] = {i: np.column_stack([r @ p.place[:, :3], r @ p.place[:, 3] + v]) for i, p in enumerate(placed) if p.group == group}
        moves.append(whole.Move('Door', slides, axis, 0.0, max(ends), 0.0, ends))
    return kinds, placed, moves


@settings(max_examples=examples(16), deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
@given(assemblies(), st.sampled_from(['letter', 'a4']), st.booleans())
def test_every_part_has_one_number_and_every_size_and_count_is_true(made_up, paper, first_angle):
    kinds, placed, moves = made_up
    made = whole.draw(kinds, placed, placed, moves, title='Made up', model='x.step', paper=paper, first_angle=first_angle, more=lambda: False)
    holds(made, kinds, placed)
    assert [k for k, _ in made.left_out] == list(range(len(kinds)))


@pytest.mark.parametrize('n, paper', [(13, 'letter'), (40, 'letter'), (75, 'a4'), (100, 'letter')])
def test_a_long_list_goes_on_more_sheets_and_every_number_still_finds_its_part(n, paper):
    kinds = [whole.Kind(f'Block {k}', 1, f'parts/block-{k}.step', solid_of(0, 8.0, 6.0 + k % 5, 4.0 + k % 3)) for k in range(n)]
    placed = [whole.Placed(k, np.column_stack([np.eye(3), [12.0 * (k % 10), 14.0 * (k // 10), 0]]), (k,)) for k in range(n)]
    made = whole.draw(kinds, placed, placed, [], title='Many', model='many.step', paper=paper, more=lambda: False)
    holds(made, kinds, placed)
    assert len({s.size for s in made.sheets}) == 1


def test_what_stands_in_a_case_comes_out_above_it_and_what_is_under_it_below():
    case = cq.Workplane('XY').box(100, 60, 40).faces('>Z').shell(-3).val().wrapped  # its walls are higher than what stands in it
    parts = {'case': (case, 0), 'battery': (solid_of(0, 60.0, 30.0, 10.0), -12), 'cover': (solid_of(0, 100.0, 60.0, 2.0), 21), 'foot': (solid_of(1, 8.0, 8.0, 3.0), -23)}
    placed = [whole.Placed(k, np.column_stack([np.eye(3), [0, 0, z]]), (k,)) for k, (_, z) in enumerate(parts.values())]
    size = 100.0
    seen = whole.explode([whole.Body(s, size) for s, _ in parts.values()], placed, (200.0, 160.0))
    up = dict(zip(parts, (float(p.place[2, 3]) - z for p, (_, z) in zip(seen.scene.placed, parts.values()))))
    assert seen.columns == 1 and up['foot'] == 0 and up['cover'] > up['battery'] > up['case'] > 0


def test_the_end_positions_of_a_hinge_and_a_slide_are_shown_in_the_view_across_them():
    door, slab = solid_of(0, 40.0, 4.0, 30.0), solid_of(0, 80.0, 60.0, 4.0)
    kinds = [whole.Kind('Slab', 1, 'parts/slab.step', slab), whole.Kind('Door', 1, 'parts/door.step', door)]
    at = np.column_stack([np.eye(3), [20.0, 0, 17.0]])
    placed = [whole.Placed(0, np.column_stack([np.eye(3), [0, 0, 0]]), (0,)), whole.Placed(1, at, (1,))]
    r = turned(2, 90)
    for slides, there, reach in ((False, np.column_stack([r, r @ at[:, 3]]), [(2, 40)]), (True, np.column_stack([np.eye(3), at[:, 3] + [30, 0, 0]]), [(0, 70), (0, 70)])):
        axis = 0 if slides else 2
        move = whole.Move('door', slides, axis, 0.0, 30.0 if slides else 90.0, 0.0, {0.0: {1: at}, (30.0 if slides else 90.0): {1: there}})
        made = whole.draw(kinds, placed, placed, [move], title='Door', model='door.step', more=lambda: False)
        faint = [i for i in made.sheets[0].items if i.layer == 'PHANTOM']
        assert faint and not [i for i in made.sheets[1].items if i.layer == 'PHANTOM']
        said = ' '.join(texts(made.sheets[0]))
        assert ('DOOR SLIDES FROM 0 mm TO 30 mm. SHOWN AT 0 mm.' if slides else 'DOOR TURNS FROM 0° TO 90°. SHOWN AT 0°.') in said
        wide = np.ptp(np.concatenate([i.points for i in faint]), axis=0) / made.scale
        # the door alone, where it ends: 40 x 30 from the front for the slide, 4 x 40 from above for the hinge
        assert np.allclose(wide, [40, 30] if slides else [4, 40], atol=0.1), wide
        assert made.sizes['width'][0] == '80'


def test_the_same_assembly_gives_the_same_pages():
    kinds = [whole.Kind(str(k), 1, 'x', solid_of(k, 20.0, 12.0, 9.0)) for k in range(3)]
    placed = [whole.Placed(k, np.column_stack([np.eye(3), [0, 0, 15.0 * k]]), (k,)) for k in range(3)]
    one, two = (sheet.pdf(*whole.draw(kinds, placed, placed, [], title='Same', model='same.step').sheets) for _ in range(2))
    assert one == two


# ------------------------------------------------------------------ through the app

def make(model, root, name='thing', **more):
    return build.run({'title': 'Thing', 'shape': name, 'name': name, 'model': model.record()}, name=name, timeout_s=600, root=root, **more)


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    return make(box(), tmp_path_factory.mktemp('box'), 'box-with-lid')


def pages(path) -> list:
    import pypdfium2
    return [' '.join(p.get_textpage().get_text_range().split()) for p in pypdfium2.PdfDocument(path)]


def test_a_finished_assembly_comes_with_its_drawing(built):
    import ezdxf
    folder, result = built
    first, second, *parts = pages(folder / 'box-with-lid-assembly.pdf')
    assert '6 PARTS, 3 DIFFERENT' in first and '1 OF 5' in first and all(size in first for size in ('100', '70'))
    assert 'Screw 4 NOT GIVEN parts/screw.step' in second and [t for t in ('1. BOX', '2. LID', '3. SCREW') if t in parts[int(t[0]) - 1]] == ['1. BOX', '2. LID', '3. SCREW']
    for path in (folder / 'box-with-lid-assembly.dxf', *(folder / 'parts' / f'{n}-drawing.dxf' for n in ('box', 'lid', 'screw'))):
        assert not ezdxf.readfile(path).audit().has_errors
    names = [name for name, _ in result['files']]
    assert len(names) == len(set(names)) and 'box-with-lid-assembly.pdf' in names
    assert 'box-with-lid-assembly.pdf' in (folder / 'view.html').read_text(encoding='utf-8')
    assert [(p['name'], p['material']) for p in result['parts']] == [('Box', ''), ('Lid', ''), ('Screw', '')]


def test_every_part_can_have_a_material_of_its_own(built, capsys):
    folder, _ = built
    assert cli.main(['drawing', str(folder), '--material', 'ABS', '--material', 'screw=A2 steel', '--material', '2=PMMA', '--tolerance', '±0.2 mm']) == 0
    _, second, *parts = pages(folder / 'box-with-lid-assembly.pdf')
    assert 'Box 1 ABS' in second and 'Lid 1 PMMA' in second and 'Screw 4 A2 steel' in second
    assert ['ABS' in parts[0], 'PMMA' in parts[1], 'A2 steel' in parts[2]] == [True] * 3 and all('±0.2 mm' in p for p in parts)
    said = capsys.readouterr().out
    assert 'NOT GIVEN for the finish.' in said and '--material' not in said.split('NOT GIVEN')[1]


@pytest.mark.parametrize('given, says', [
    (['--material', 'hinge=ABS'], 'No part is called hinge. The parts are 1 Box, 2 Lid, 3 Screw'), (['--thread', '5=M6x1'], 'belongs to one part'),
    (['--fit', '20=H7'], 'belongs to one part'), (['--sizes'], 'those of one part'), (['--material', 'lid=' + 'long ' * 40], 'too long')])
def test_what_the_drawing_of_an_assembly_cannot_carry_is_refused(built, capsys, given, says):
    assert cli.main(['drawing', str(built[0]), *given]) == 1
    assert says in ' '.join(capsys.readouterr().err.split())


def test_what_belongs_to_a_part_of_an_assembly_is_refused_for_a_single_part(built, tmp_path, capsys):
    assert cli.main(['drawing', str(built[0] / 'parts' / 'lid.step'), '--out', str(tmp_path), '--material', 'lid=ABS']) == 1
    assert 'this is a single part' in ' '.join(capsys.readouterr().err.split())


def test_a_design_that_was_changed_since_is_not_drawn_with_the_old_parts(built, tmp_path):
    import shutil
    folder = tmp_path / 'changed'
    shutil.copytree(built[0], folder)
    path = folder / 'parts' / 'lid.mir'
    path.write_bytes(path.read_bytes().replace(b'3 mm', b'4 mm', 1))
    with pytest.raises(BuildError, match='was changed after its parts were made'):
        build.draw(folder / 'box-with-lid.mir', title='Thing', into=folder)


class Person:
    """Someone at the terminal who gives these answers, in this order."""

    def __init__(self, *answers):
        self.left, self.said = list(answers), []

    def ask(self, text):
        self.said.append(text)
        return self.left.pop(0)

    def line(self, text=''):
        self.said.append(str(text))

    def __getattr__(self, name):
        return lambda text='', *a, **k: text


def test_the_menu_asks_for_the_material_of_every_part(built):
    folder, result = built
    person = Person('d', 'ABS', '=', 'x' * 200, 'steel', '±0.1', '')
    cli.finish_drawing(person, folder, folder / 'box-with-lid.mir', 'Thing', dict(build.GIVEN), True, parts=result['parts'])
    assert not person.left and any('too long' in t for t in person.said)
    second = pages(folder / 'box-with-lid-assembly.pdf')[1]
    assert 'Box 1 ABS' in second and 'Lid 1 ABS' in second and 'Screw 4 steel' in second and '±0.1' in second


def test_a_circuit_board_is_one_part_that_refers_to_its_files(tmp_path):
    model, _ = assembly.load(Path('examples/assemblies/lamp-case/lamp-case.mir').resolve())
    folder, result = make(model, tmp_path, 'lamp-case')
    first, second, *parts = pages(folder / 'lamp-case-assembly.pdf')
    assert '5 PARTS, 4 DIFFERENT' in first and 'CIRCUIT BOARD boards/' in second and 'NO. 2: CIRCUIT BOARD' in second
    assert len(parts) == 3 and [p['board'] for p in result['parts']] == [False, True, False, False]


def test_an_assembly_within_an_assembly_is_pulled_apart_too_and_a_joint_is_drawn_closed(tmp_path):
    inner = top('place one = a_shape;', 'place two = b_shape { move = [0 mm, 0 mm, 10 mm]; }', name='pair', uses=('a', 'b'))
    outer = b'''language mirum "0.7";
assembly stack {
  use part b_shape = b;
  use assembly pair_shape = pair;
  place low = pair_shape;
  place high = pair_shape { move = [40 mm, 0 mm, 0 mm]; }
  place arm = b_shape { move = [0 mm, 40 mm, 0 mm]; }
  joint swing = hinge { moves = [arm]; axis = "Z"; through = [0 mm, 60 mm, 0 mm]; from = 0 deg; to = 90 deg; at = 30 deg; }
}
'''
    model = make_model([outer, inner, block('a'), block('b', size=6)])
    folder, result = make(model, tmp_path, 'stack')
    assert not [c for c in result['checks'] if not c['passed'] and 'overlap' in c['name'].lower()]
    first, second, *_ = pages(folder / 'stack-assembly.pdf')
    assert 'SWING TURNS FROM 0° TO 90°. SHOWN AT 30°.' in first and '5 PARTS, 2 DIFFERENT' in first
    assert 'A 2 NOT GIVEN' in second and 'B 3 NOT GIVEN' in second


def test_a_part_that_cannot_be_drawn_is_named_and_the_rest_is_there(monkeypatch):
    from mirum_terminal import drawing
    kinds = [whole.Kind(n, 1, f'parts/{n}.step', solid_of(0, 20.0, 12.0, 9.0)) for n in ('good', 'bad')]
    placed = [whole.Placed(k, np.column_stack([np.eye(3), [0, 0, 15.0 * k]]), (k,)) for k in range(2)]
    real = drawing.draw

    def draw(shape, *, title, **more):
        if 'bad' in title:
            raise CannotDraw('it has no flat side')
        return real(shape, title=title, **more)
    monkeypatch.setattr(drawing, 'draw', draw)
    made = whole.draw(kinds, placed, placed, [], title='Two', model='two.step')
    assert made.left_out == [(1, 'it has no flat side')] and len(made.sheets) == 3
