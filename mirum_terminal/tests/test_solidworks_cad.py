"""The SolidWorks macros on real solids: the stand-in of ``pretend_solidworks.py`` with the CAD kernel behind it.

This is where the edges and faces that a macro looks for, and the volumes it compares, are those of true solids.
"""
import math
from pathlib import Path

import numpy as np
import pytest
from basic import Program
from engines.complete.mir import Group, Part, at, turn
from pretend_solidworks import SolidWorks, arc_of
from test_solidworks_engine import ALL, HERE, Made, machine

from engineering.program.adapters import _occt_construct_worker as occt
from mirum_terminal import build, reverie, solidworks
from mirum_terminal.solidworks import curves, engine, touch

cq = pytest.importorskip('cadquery')

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / 'backend/tests/fixtures/mel_v0_2'
DESIGNS = sorted((ROOT / 'mirum_terminal/designs').glob('*.mir'))
RIGHT = 'Every step has the volume and the place that it has in Mirum.'


class Solids:
    """Bodies as solids of the CAD kernel."""

    def __init__(self):
        occt._load_occ()

    @staticmethod
    def _wire(outline, n):
        edges = []
        for side in outline:
            at = [cq.Vector(*p) for p in side[1:] if isinstance(p, tuple)]
            if side[0] == 'circle':
                edges.append(cq.Edge.makeCircle(side[2], at[0], cq.Vector(*n)))
            elif side[0] == 'curve':
                edges.append(cq.Edge.makeSpline(at))
            else:
                edges.append((cq.Edge.makeLine if side[0] == 'line' else cq.Edge.makeThreePointArc)(*at))
        return cq.Wire.assembleEdges(edges)

    def measure(self, s):
        props = occt.volume_properties(s.wrapped)
        c = props.CentreOfMass()
        return props.Mass(), (c.X(), c.Y(), c.Z())

    def extrude(self, outline, n, by):
        return cq.Solid.extrudeLinear(self._wire(outline, n), [], cq.Vector(*by))

    def revolve(self, outline, n, axis, angle):
        end = cq.Vector(*axis) * (1 if angle > 0 else -1)
        return cq.Solid.revolve(self._wire(outline, n), [], abs(angle), cq.Vector(0, 0, 0), end)

    def move(self, s, by):
        return s.translate(cq.Vector(*by))

    def turn(self, s, axis, angle):
        return s.rotate(cq.Vector(0, 0, 0), cq.Vector(*axis), angle)

    def combine(self, how, a, rest):
        # The kernel now and then loses a body in one go. Mirum's own worker sees that and tries again.
        made = cq.Shape.cast(occt._sure_boolean(how, [s.wrapped for s in a.Solids()], [s.wrapped for r in rest for s in r.Solids()], 'test'))
        return made.Solids()[0] if len(made.Solids()) == 1 else made

    def refuses(self, shape, how):
        """SolidWorks keeps no body with a wall of no thickness, and adds no bodies that do not meet."""
        if how == 'union' and len(shape.Solids()) > 1:
            return 'The bodies do not meet.'
        return 'This would result in zero thickness geometry.' if touch.touches(shape) else ''

    def loft(self, outlines):
        from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
        maker = BRepOffsetAPI_ThruSections(True, len(outlines) == 2, 1e-6)
        for outline in outlines:
            maker.AddWire(self._wire(*outline).wrapped)
        maker.CheckCompatibility(False)
        maker.Build()
        return cq.Shape.cast(maker.Shape()).Solids()[0]

    def sweep(self, outline, n, path):
        return cq.Solid.sweep(self._wire(outline, n), [], self._wire(path, n))

    def tube(self, way, radius):
        from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipe
        a, b = (np.array(p) for p in way[0][1:3])
        first = b - a if way[0][0] == 'line' else arc_of(*way[0][1:])[2]
        ring = cq.Face.makeFromWires(cq.Wire.assembleEdges([cq.Edge.makeCircle(radius, cq.Vector(*a), cq.Vector(*first))]))
        return cq.Shape.cast(BRepOffsetAPI_MakePipe(self._wire(way, None).wrapped, ring.wrapped).Shape()).Solids()[0]

    def coil(self, outline, n, helix):
        """The profile goes round with the axis as its steady direction, from where the sketch is."""
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
        from OCP.BRepLib import BRepLib
        from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
        from OCP.Geom import Geom_CylindricalSurface
        from OCP.Geom2d import Geom2d_Line
        from OCP.gp import gp_Ax3, gp_Dir, gp_Dir2d, gp_Pnt, gp_Pnt2d
        from OCP.TopExp import TopExp
        out, along = helix['start'] - helix['centre'], gp_Dir(*map(float, helix['along']))
        surface = Geom_CylindricalSurface(gp_Ax3(gp_Pnt(*map(float, helix['centre'])), along, gp_Dir(*map(float, out))), float(np.linalg.norm(out)))
        line = Geom2d_Line(gp_Pnt2d(0, 0), gp_Dir2d(math.tau if helix['right'] else -math.tau, helix['pitch']))
        one, maker, first = math.hypot(math.tau, helix['pitch']), BRepBuilderAPI_MakeWire(), None
        for k in range(math.ceil(helix['turns'])):
            edge = BRepBuilderAPI_MakeEdge(line, surface, k * one, min(k + 1, helix['turns']) * one).Edge()
            BRepLib.BuildCurves3d_s(edge)
            maker.Add(edge)
            first = first or edge
        pipe = BRepOffsetAPI_MakePipeShell(maker.Wire())
        pipe.SetMode(along)
        pipe.SetTolerance(1e-5, 1e-5, 1e-3)
        pipe.Add(self._wire(outline, n).wrapped, TopExp.FirstVertex_s(first), False, False)
        pipe.Build()
        pipe.MakeSolid()
        made = cq.Shape.cast(pipe.Shape()).Solids()[0]
        BRepLib.OrientClosedSolid_s(made.wrapped)
        return made

    def furthest(self, s, way):
        points = np.array([v.toTuple() for v in s.tessellate(.01, .05)[0]])
        return points[np.argmax(points @ np.asarray(way))]

    # edges and faces: found again by a point in the middle, because a rebuild makes new ones

    def edges(self, s):
        return s.Edges()

    def faces(self, s):
        return s.Faces()

    def nearest(self, thing, p):
        from OCP.BRepExtrema import BRepExtrema_DistShapeShape, BRepExtrema_IsOnEdge
        found = BRepExtrema_DistShapeShape(cq.Vertex.makeVertex(*p).wrapped, thing.wrapped)
        at = found.PointOnShape2(1)
        u = 0.0
        if isinstance(thing, cq.Edge):
            u = thing._bounds()[0]
            if found.SupportTypeShape2(1) == BRepExtrema_IsOnEdge:
                got = found.ParOnEdgeS2(1)
                u = float(got[0] if isinstance(got, tuple) else got)
        return (at.X(), at.Y(), at.Z()), u

    def along(self, edge, u):
        from OCP.gp import gp_Pnt, gp_Vec
        p, d = gp_Pnt(), gp_Vec()
        edge._geomAdaptor().D1(u, p, d)
        return (p.X(), p.Y(), p.Z()), (d.X(), d.Y(), d.Z())

    def normal(self, face):
        return face.normalAt().toTuple() if face.geomType() == 'PLANE' else (0.0, 0.0, 0.0)

    def mark(self, thing):
        if isinstance(thing, cq.Edge):
            low, high = thing._bounds()
            return self.along(thing, low + .37 * (high - low))[0]
        return thing.Center().toTuple()

    def _again(self, things, marks):
        out = [min(things, key=lambda t: math.dist(self.nearest(t, m)[0], m)) for m in marks]
        return [t for k, t in enumerate(out) if not any(t.isSame(o) for o in out[:k])]

    def fillet(self, s, marks, size):
        return s.fillet(size, self._again(s.Edges(), marks))

    def chamfer(self, s, marks, size):
        return s.chamfer(size, None, self._again(s.Edges(), marks))

    def shell(self, s, marks, size):
        from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeThickSolid
        from OCP.TopTools import TopTools_ListOfShape
        gone = TopTools_ListOfShape()
        for face in self._again(s.Faces(), marks):
            gone.Append(face.wrapped)
        maker = BRepOffsetAPI_MakeThickSolid()
        maker.MakeThickSolidByJoin(s.wrapped, gone, size, 1e-6)
        maker.Build()
        assert maker.IsDone()
        return cq.Shape.cast(maker.Shape()).Solids()[0]


def housing_by_hand():
    """{step: (volume, centre)} of the motor housing as it comes, worked out without a CAD kernel: rings, boxes and
    cylinders in closed form, and what they share by integrating across y."""
    def ring(r0, r1, z0, z1):
        return math.pi * (r1**2 - r0**2) * (z1 - z0), (0.0, 0.0, (z0 + z1) / 2)

    def join(*parts):
        volume = sum(v for v, _ in parts)
        return volume, tuple(sum(v * c[k] for v, c in parts) / volume for k in range(3))

    def less(whole, part):
        return join(whole, (-part[0], part[1]))

    def bar(y, low, high, z0, z1):
        """A body between x = low(y) and x = high(y)."""
        long = np.maximum(high - low, 0)
        area = np.trapezoid(long, y)
        return area * (z1 - z0), (np.trapezoid(long * (low + high) / 2, y) / area, np.trapezoid(long * y, y) / area, (z0 + z1) / 2)

    def around(part, count):
        """Copies about Z at the steps the design gives, which stop a millionth of a degree short of a full turn."""
        v, (x, y, z) = part
        turns = [math.radians(k * (360 - 1e-6) / count) for k in range(count)]
        return join(*((v, (x * math.cos(t) - y * math.sin(t), x * math.sin(t) + y * math.cos(t), z)) for t in turns))
    body = join(ring(17.5, 85, 0, 9), ring(17.5, 51, 9, 10), ring(45, 51, 10, 120))
    fin = 17 * 2.5 * 103, (56.5, 0.0, 56.0)
    y = np.linspace(-1.25, 1.25, 20001)
    finned = join(body, around(bar(y, np.sqrt(51**2 - y**2), np.full_like(y, 65), 9, 107.5), 30))
    pad = 20 * 32 * 32.0, (58.0, 0.0, 60.0)
    # The pad reaches from the wall to x = 68; what it adds leaves out the fins that are there already.
    y = np.linspace(-16, 16, 400001)
    wall = np.maximum(np.sqrt(51**2 - y**2), 48)
    padded = join(finned, bar(y, wall, np.full_like(y, 68), 44, 76))
    for k in range(-5, 6):
        t = math.radians(k * (360 - 1e-6) / 30)
        low, high = wall.copy(), np.full_like(y, 68)
        # Inside the fin: 48 <= x cos + y sin <= 65 and |y cos - x sin| <= 1.25.
        low, high = np.maximum(low, (48 - y * math.sin(t)) / math.cos(t)), np.minimum(high, (65 - y * math.sin(t)) / math.cos(t))
        if k:
            sides = np.sort([(y * math.cos(t) - 1.25) / math.sin(t), (y * math.cos(t) + 1.25) / math.sin(t)], axis=0)
            low, high = np.maximum(low, sides[0]), np.minimum(high, sides[1])
        else:
            high = np.where(np.abs(y) <= 1.25, high, low)
        if (high > low).any():
            padded = less(padded, bar(y, low, high, 44, 76))
    hole = math.pi * 64 * 31, (54.5, 0.0, 60.0)
    turn = np.linspace(-math.pi / 2, math.pi / 2, 20001)  # y = 8 sin, so that the round ends are smooth
    y, tall = 8 * np.sin(turn), 2 * (8 * np.cos(turn))**2
    low = np.sqrt(45**2 - y**2)
    taken = np.trapezoid((68 - low) * tall, turn)
    wired = less(padded, (taken, (np.trapezoid((68**2 - low**2) / 2 * tall, turn) / taken, 0.0, 60.0)))
    bolt = math.pi * 3.5**2 * 9, (77.0, 0.0, 4.5)
    drilled, groove = less(wired, around(bolt, 8)), ring(47, 49, 118, 120)
    return {'body': body, 'fin': fin, 'fins': around(fin, 30), 'finned': finned, 'pad': pad, 'padded': padded, 'cable_hole': hole,
            'wired': wired, 'bolt_hole': bolt, 'bolt_holes': around(bolt, 8), 'drilled': drilled, 'groove': groove,
            'housing': less(drilled, groove)}


def test_the_numbers_a_macro_checks_against_are_those_of_the_part():
    compiled = reverie.compile_design(DESIGNS[0].read_bytes())
    measured, by_hand = solidworks.measures(compiled.ir.model_dump(mode='json', exclude_none=True)), housing_by_hand()
    assert measured.keys() == by_hand.keys()
    for step, (volume, middle) in by_hand.items():
        assert measured[step][0] == pytest.approx(volume, rel=1e-7), step
        assert measured[step][1] == pytest.approx(middle, abs=1e-5), step


def rebuilt(source, **pretend):
    compiled = reverie.compile_design(source)
    ir = compiled.ir.model_dump(mode='json', exclude_none=True)
    measured = solidworks.measures(ir)
    made = solidworks.script(compiled, source, measured, title='Part')
    program, app = Program(made.text), SolidWorks(Solids(), **pretend)
    program.run(app)
    said, = program.said
    return said, app, measured[ir['output']], '\n'.join(next(iter(program.files.values())))


@pytest.mark.parametrize('path', DESIGNS, ids=lambda p: p.stem)
def test_the_ready_made_parts_come_back_as_the_same_solid(path):
    said, app, (volume, middle), trace = rebuilt(path.read_bytes())
    assert RIGHT in said, trace
    body, = app.doc.bodies()
    assert body.shape.isValid() and body.shape.Volume() == pytest.approx(volume, rel=1e-6)
    assert body.shape.Center().toTuple() == pytest.approx(middle, abs=1e-4)


@pytest.mark.parametrize('path', [p for kind in ('fillet', 'chamfer', 'shell', 'sweep', 'loft', 'revolve')
                                  for p in sorted((SAMPLES / 'steps' / kind).glob('pos_*.mir'))],
                         ids=lambda p: f'{p.parent.name}-{p.stem}')
def test_edges_faces_and_curved_steps_come_back(path):
    said, app, (volume, _), trace = rebuilt(path.read_bytes(), contrary=True, casts=False)
    assert RIGHT in said, trace
    assert sum(b.shape.Volume() for b in app.doc.bodies()) == pytest.approx(volume, rel=1e-5) or 'bodies' in said


def test_a_rounding_is_checked_by_what_it_takes_away():
    """A small rounding hardly shows in the volume of a big block, so the macro must not take a body without it for right."""
    source = b'''language mirum "0.3";
design part {
  let r = 1 mm;
  sketch s { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "u", 200 mm, "horizontal"],
    ["line", "vertical", "v", 200 mm], ["line", "horizontal", "u", 0 mm], ["close"]]; }
  extrude block { profile = s; distance = 200 mm; }
  fillet round { target = block; edges = block.side_edge_1; radius = r; }
}
'''
    said, app, (volume, _), trace = rebuilt(source)
    assert RIGHT in said, trace
    assert volume == pytest.approx(200**3 - (1 - math.pi / 4) * 200, rel=1e-10)
    app.doc.equations.change('r', 5.0)
    body, = app.doc.bodies()
    assert body.shape.Volume() == pytest.approx(200**3 - (1 - math.pi / 4) * 25 * 200, rel=1e-9)
    lazy = Solids()
    lazy.fillet = lambda s, marks, size: s  # a rounding that does nothing
    compiled = reverie.compile_design(source)
    made = solidworks.script(compiled, source, solidworks.measures(compiled.ir.model_dump(mode='json', exclude_none=True)),
                             title='Part')
    program = Program(made.text)
    program.run(SolidWorks(lazy))
    assert 'Step "round" does not have the volume' in program.said[0]


def test_many_parts_come_back_as_the_same_solids_and_go_together(tmp_path):
    """Threads, pipes, curves, turns and smooth lofts, measured and made by the CAD kernel, in one macro with its folder."""
    tree = machine()
    made = Made(tree, Solids(), engine.measure(tree, workers=2)).at(tmp_path / 'out')
    assert made.run().startswith(ALL), made.said
    for name, part in tree.parts().items():
        ir = reverie.compile_design(part.text().encode()).ir.model_dump(mode='json', exclude_none=True)
        body, = made.disk[f'{HERE}SolidWorks\\{name}.SLDPRT'].bodies()
        want = made.measured[name][ir['output']]
        volume, middle = made.kernel.measure(body.shape)
        assert volume == pytest.approx(want[0], rel=5e-4) and middle == pytest.approx(want[1], abs=.01)


def test_a_part_that_mirum_cannot_build_is_named():
    top = Group('whole')
    apart = Part('apart', 'steel', 'loads', 'for a test')
    apart.join(apart.box((0, 1), (0, 1), (0, 1)), apart.box((5, 6), (0, 1), (0, 1)))
    top.put(apart)
    with pytest.raises(ValueError, match='could not build apart: .*2 solids'):
        engine.measure(top, workers=1)


@pytest.mark.parametrize('closed', [True, False])
def test_the_curve_that_the_macro_draws_is_the_one_that_mirum_builds(closed):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    points = [(10, 0), (7, 8), (0, 9), (-8, 5), (-9, -3), (-2, -8), (6, -6)]
    sides = [('loop', points)] if closed else [points[0], ('curve', points[1:])]
    p = Part('a', 'steel', 'loads', 'for a test')
    p.extrude(p.outline(sides), 5)
    ir = reverie.compile_design(p.text().encode()).ir.model_dump(mode='json', exclude_none=True)
    occt._load_occ()
    solid = cq.Shape.cast(occt.build(ir)[0][ir['output']])
    edges = [e for e in solid.Edges() if e.geomType() == 'BSPLINE' and abs(e.Center().z) < 1e-6]
    assert edges
    drawn = np.array([q for stretch in curves.through(points, closed, None) for q in stretch])
    for x, y in drawn[:, :2]:
        assert min(e.distance(cq.Vertex.makeVertex(float(x), float(y), 0)) for e in edges) < 1e-6


def test_the_command_writes_the_same_script_as_the_build(tmp_path):
    source = DESIGNS[0].read_bytes()
    said = []
    file, made = build.script(source, name=DESIGNS[0].stem, into=tmp_path, say=said.append)
    assert file.name == f'{DESIGNS[0].stem}-solidworks.swb' and made['left_out'] == [] and len(made['tips']) == 2 and said
    assert [p.name for p in tmp_path.iterdir()] == [file.name]
    assert file.read_bytes().count(b'\r\nSub Step') == 20
    guide = (ROOT / 'docs/solidworks.md').read_text(encoding='utf-8')
    shown = guide.split('```vb\n')[1].split('\n')[0]  # the line that the guide explains word by word
    assert shown.startswith('Extrude "bolt_hole"') and f'    {shown}\r\n'.encode() in file.read_bytes()
    with pytest.raises(build.BuildError, match='MEL-'):
        build.script(b'language mirum "0.3";\ndesign x { let a = 1 mm; }\n', name='x', into=tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == [file.name]


# ------------------------------------------------------------------ what SolidWorks refused in the W18

def _alone(draw, tmp_path, apart=True, **pretend):
    """One part as a whole engine, with what Mirum measures of it. Without ``apart`` its cuts stay where they are."""
    top = Group('whole')
    made = Part('piece', 'steel', 'loads', 'for a test')
    draw(made)
    top.put(made)
    measured = engine._measure(made.text().encode())
    assert not isinstance(measured, str), measured
    found = measured.apart
    if not apart:
        measured.apart = {}
    run = Made(top, Solids(), {'piece': measured}).at(tmp_path / 'out')
    run.run(**pretend)
    return run, found


def _crossing(p):
    """A hole with a flat end that just touches one across it, as in the pump head."""
    p.cut(p.box((0, 40), (-15, 15), (-15, 15)), p.cyl(2, -20, 20, at(13, 0, 0)), p.cyl(5, 0, 30, at(15, 0, 0) @ turn('Y', 90)),
          p.cyl(1, -20, 20, at(32, 9, 0)))


def _slot(p):
    """A slot whose floor just touches a round hole, as in the housing of the turbo."""
    p.cut(p.cyl(30, -20, 20), p.cyl(12, -30, 30), p.box((-7, 7), (-16, -12), (-25, 25)))


def _rounded(p):
    """A hole as wide as the rounding that it runs into, as at the bolts of the block. It touches the outside in a point."""
    p.cut(p.join(p.cyl(4.5, -20, 20), p.box((0, 30), (-4.5, 4.5), (-20, 20))), p.cyl(4.5, -10, 10, turn('X', 90)))


@pytest.mark.parametrize('draw', [_crossing, _slot, _rounded])
def test_a_wall_of_no_thickness_is_opened_by_a_hair(draw, tmp_path):
    """SolidWorks refused these, and they stayed in loose pieces. The cut moves by 0.02 mm in the script, and when the script
    does not know of it, the macro finds the way itself."""
    run, found = _alone(draw, tmp_path)
    assert len(found) == 1 and math.isclose(math.hypot(*next(iter(found.values()))), touch.HAIR)
    assert run.said.startswith('Test: 1 of 1 parts'), run.said
    assert len(run.disk[HERE + 'SolidWorks\\piece.SLDPRT'].bodies()) == 1
    run, _ = _alone(draw, tmp_path / 'again', apart=False)
    assert run.said.startswith('Test: 1 of 1 parts') and 'only just touched, so it is moved by' in '\n'.join(run.new), run.new
    assert 'SolidWorks said: This would result in zero thickness geometry.' in '\n'.join(run.new)


def test_holes_that_only_come_near_stay_where_they_are():
    for gap in (-.5, .5):
        measured = engine._measure(_text(lambda p: p.cut(p.cyl(30, -20, 20), p.cyl(12, -30, 30), p.box((-7, 7), (-16 - gap, -12 - gap), (-25, 25)))))
        assert measured.apart == {}


def _text(draw):
    made = Part('piece', 'steel', 'loads', 'for a test')
    draw(made)
    return made.text().encode()


def _tapered(p):
    """From a wide outline with long sides to one that is nearly round, as at the exhaust ports. SolidWorks 2027 refused it."""
    def oval(middle, half, r):
        return [(middle - r, -half), ('arc', middle, -half - r, middle + r, -half), (middle + r, half), ('arc', middle, half + r, middle - r, half)]
    p.loft([(56, oval(28, 14.4, 20)), (82, oval(33, .4, 27))], 'ruled', 'YZ')


@pytest.mark.parametrize('ways, said', [(0, 'the loft is made in way 4'), (1, 'the loft is made in way 1'), (3, 'the loft is made in way 3'),
                                        (5, 'is made in three pieces')])
def test_a_loft_that_solidworks_refuses_is_made_another_way(ways, said, tmp_path):
    tries = []

    def refused(outlines, *_):
        tries.append(len(outlines[0]))
        return len(tries) <= ways
    run, _ = _alone(_tapered, tmp_path, stubborn=refused)
    assert run.said.startswith('Test: 1 of 1 parts') and len(run.disk[HERE + 'SolidWorks\\piece.SLDPRT'].bodies()) == 1, run.said
    text = '\n'.join(run.new)
    assert said in text
    assert text.count('SolidWorks said: The loft feature could not be completed.') == ways
    assert tries == [4] * min(ways + 1, 5) + ([2, 2, 4] if ways == 5 else [])
