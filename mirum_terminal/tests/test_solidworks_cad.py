"""The SolidWorks macros on real solids: the stand-in of ``pretend_solidworks.py`` with the CAD kernel behind it.

This is where the edges and faces that a macro looks for, and the volumes it compares, are those of true solids.
"""
import math
from pathlib import Path

import numpy as np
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
