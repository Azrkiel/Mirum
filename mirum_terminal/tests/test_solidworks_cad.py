"""The SolidWorks macros on real solids: the stand-in of ``pretend_solidworks.py`` with the CAD kernel behind it.

This is where the edges and faces that a macro looks for, and the volumes it compares, are those of true solids.
"""
import math
from pathlib import Path

import pytest
from basic import Program
from pretend_solidworks import SolidWorks

from mirum_terminal import build, reverie, solidworks

cq = pytest.importorskip('cadquery')

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / 'backend/tests/fixtures/mel_v0_2'
DESIGNS = sorted((ROOT / 'mirum_terminal/designs').glob('*.mir'))
RIGHT = 'Every step has the volume and the place that it has in Mirum.'


class Solids:
    """Bodies as solids of the CAD kernel."""

    @staticmethod
    def _wire(outline, n):
        edges = []
        for side in outline:
            at = [cq.Vector(*p) for p in side[1:] if isinstance(p, tuple)]
            if side[0] == 'circle':
                edges.append(cq.Edge.makeCircle(side[2], at[0], cq.Vector(*n)))
            else:
                edges.append((cq.Edge.makeLine if side[0] == 'line' else cq.Edge.makeThreePointArc)(*at))
        return cq.Wire.assembleEdges(edges)

    def measure(self, s):
        return s.Volume(), s.Center().toTuple()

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
        made = {'union': a.fuse, 'subtract': a.cut, 'intersect': a.intersect}[how](*rest).clean()
        return made.Solids()[0] if len(made.Solids()) == 1 else made

    def loft(self, outlines):
        return cq.Solid.makeLoft([self._wire(*o) for o in outlines], len(outlines) == 2)

    def sweep(self, outline, n, path):
        return cq.Solid.sweep(self._wire(outline, n), [], self._wire(path, n))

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


def test_the_command_writes_the_same_script_as_the_build(tmp_path):
    source = DESIGNS[0].read_bytes()
    said = []
    file, made = build.script(source, name=DESIGNS[0].stem, into=tmp_path, say=said.append)
    assert file.name == f'{DESIGNS[0].stem}-solidworks.swb' and made['left_out'] == [] and len(made['tips']) == 2 and said
    assert [p.name for p in tmp_path.iterdir()] == [file.name]
    assert file.read_bytes().count(b'\r\nSub Step') == 20
    with pytest.raises(build.BuildError, match='MEL-'):
        build.script(b'language mirum "0.3";\ndesign x { let a = 1 mm; }\n', name='x', into=tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == [file.name]
