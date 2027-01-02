"""A stand-in for SolidWorks, for the calls that Mirum's macros make.

It follows the SolidWorks help pages: the names and the number of arguments of each call, which marks a selection needs,
metres and radians, which way each base plane faces, and that a feature uses bodies up. It is strict where SolidWorks may
be forgiving: corners must be joined, a size too many in a sketch is an error, and what it was not told about does not
exist. Where a run in SolidWorks itself showed something else, it does what SolidWorks did: a new part is in inches, and
setting ``LengthUnit`` does not change that. Beyond the pages and those runs (``docs/solidworks.md``) it says nothing about
how SolidWorks behaves.

What bodies look like is left to a kernel. ``Samples`` needs nothing but numpy: it knows a body by which of many fixed
points are inside it. ``test_solidworks_cad.py`` has one that uses the CAD kernel.
"""
from __future__ import annotations

import math
import re

import numpy as np
from basic import EMPTY

FRAMES = {'Front': ((1, 0, 0), (0, 1, 0), (0, 0, 1)), 'Top': ((1, 0, 0), (0, 0, -1), (0, 1, 0)),
          'Right': ((0, 0, -1), (0, 1, 0), (1, 0, 0))}
MM, DEG = 1000.0, 180 / math.pi


class OverDefined(AssertionError):
    pass


class Thing:
    writable: tuple = ()


class MathTransform(Thing):
    """Rows of ``turn`` are where the three axes go, as in SolidWorks."""

    def __init__(self, turn, move):
        self.turn, self.move = np.asarray(turn, float), np.asarray(move, float)

    @property
    def ArrayData(self):
        return (*(float(x) for x in self.turn.ravel()), *(float(x) for x in self.move), 1.0, 0.0, 0.0, 0.0)

    def back(self):
        return MathTransform(self.turn.T, -self.move @ self.turn.T)


class Dimension(Thing):
    writable = ('SystemValue',)

    def __init__(self, feature, name, value, unit):
        self.feature, self.Name, self.SystemValue, self.unit = feature, name, float(value), unit

    @property
    def FullName(self):
        return f'{self.Name}@{self.feature.Name}@Part1.Part'


class DisplayDimension(Thing):
    def __init__(self, dimension):
        self.dimension = dimension

    def GetDimension2(self, index):
        return self.dimension


class Feature(Thing):
    writable = ('Name',)

    def __init__(self, doc, name, kind, make=None, uses=(), specific=None):
        self.doc, self._name, self.kind, self.make = doc, name, kind, make
        self.uses, self.specific, self.dimensions = tuple(uses), specific, []

    @property
    def Name(self):
        return self._name

    @Name.setter
    def Name(self, name):
        if not any(f._name.lower() == name.lower() for f in self.doc.features):
            self._name = name

    def size(self, name, value, unit):
        self.dimensions.append(Dimension(self, name, value, unit))
        return self.dimensions[-1]

    def now(self, name):
        return next(d.SystemValue for d in self.dimensions if d.Name == name)

    def GetTypeName2(self):
        return self.kind

    def GetNextFeature(self):
        k = self.doc.features.index(self)
        return self.doc.features[k + 1] if k + 1 < len(self.doc.features) else None

    def GetSpecificFeature2(self):
        return self.specific

    def Select2(self, append, mark):
        return self.doc.select(self, append, mark)

    def GetFirstDisplayDimension(self):
        # SolidWorks also lists the sizes of the sketch under a feature.
        self.shown = [DisplayDimension(d) for d in [*self.dimensions, *getattr(self, 'borrowed', [])]]
        return self.shown[0] if self.shown else None

    def GetNextDisplayDimension(self, shown):
        k = self.shown.index(shown)
        return self.shown[k + 1] if k + 1 < len(self.shown) else None


class RefPlane(Thing):
    def __init__(self, frame, along=lambda: 0.0):
        self.frame, self.along = np.asarray(frame, float), along

    @property
    def Transform(self):
        return MathTransform(self.frame, self.frame[2] * self.along())


class SketchPoint(Thing):
    def __init__(self, sketch, k):
        self.sketch, self.k = sketch, k

    X = property(lambda self: float(self.sketch.points[self.k][0]))
    Y = property(lambda self: float(self.sketch.points[self.k][1]))

    def Select4(self, append, data):
        return self.sketch.doc.select(self, append, data.Mark if data else 0)


class SketchSegment(Thing):
    def __init__(self, sketch, kind, ends, centre=None, left=True, radius=None):
        self.sketch, self.kind, self.ends, self.centre, self.left = sketch, kind, ends, centre, left
        self.radius, self.diameter = radius, None

    def Select4(self, append, data):
        return self.sketch.doc.select(self, append, data.Mark if data else 0)


class Sketch(Thing):
    def __init__(self, doc, plane):
        self.doc, self.plane, self.points, self.segments = doc, plane, [], []
        self.rules: list = []  # ('merge', a, b), ('same', axis, a, b), ('zero', axis, a), ('size', axis, a, way, Dimension)
        self.feature = None
        self.free = None

    @property
    def ModelToSketchTransform(self):
        return self.plane.Transform.back()

    def GetSketchPoints2(self):
        """One point for each group of joined ends."""
        heads = self._heads()
        return [SketchPoint(self, k) for k in range(len(self.points)) if heads[k] == k] or EMPTY

    def MergePoints(self, distance):
        raise AssertionError('not used')

    def add(self, at):
        self.points.append([float(at[0]), float(at[1])])
        return len(self.points) - 1

    def _heads(self):
        heads = list(range(len(self.points)))
        for rule in self.rules:
            if rule[0] == 'merge':
                a, b = sorted((heads[rule[1]], heads[rule[2]]))
                heads = [a if h == b else h for h in heads]
        return heads

    def solve(self):
        """Moves the points to where the relations and sizes put them. ``free`` counts what nothing sets."""
        heads = self._heads()
        group = {(axis, h): (axis, h) for h in set(heads) for axis in (0, 1)}

        def top(x):
            while group[x] != x:
                x = group[x]
            return x
        for rule in self.rules:
            if rule[0] == 'same':
                a, b = top((rule[1], heads[rule[2]])), top((rule[1], heads[rule[3]]))
                if a == b:
                    raise OverDefined(f'{rule} says again what is already so')
                group[b] = a
        put = {}
        for rule in self.rules:
            if rule[0] in ('zero', 'size'):
                key = top((rule[1], heads[rule[2]]))
                if key in put:
                    raise OverDefined(f'{rule} sets what is already set')
                put[key] = 0.0 if rule[0] == 'zero' else rule[3] * rule[4].SystemValue
        found = [[put.get(top((axis, heads[k]))) for axis in (0, 1)] for k in range(len(self.points))]
        self.free = 0
        for s in self.segments:
            if s.kind == 'arc':
                a, b = ([p if p is not None else q for p, q in zip(found[k], self.points[k])] for k in s.ends)
                c = found[s.centre]
                if c[0] is not None and c[1] is not None:
                    raise OverDefined('the centre of an arc is set twice')
                d = b[0] - a[0], b[1] - a[1]
                half = (a[0] + b[0]) / 2 * d[0] + (a[1] + b[1]) / 2 * d[1]
                if c[0] is not None:
                    c[1] = (half - c[0] * d[0]) / d[1]
                elif c[1] is not None:
                    c[0] = (half - c[1] * d[1]) / d[0]
                else:
                    self.free += 1
                    c[:] = self.points[s.centre]
            elif s.kind == 'circle':
                if s.diameter is None:
                    self.free += 1
                else:
                    s.radius = s.diameter.SystemValue / 2
        self.free += sum(found[h][axis] is None for h in set(heads) for axis in (0, 1)
                         if top((axis, h)) == (axis, h))
        self.points = [[p if p is not None else q for p, q in zip(f, was)] for f, was in zip(found, self.points)]

    def outline(self):
        """The sides end to end, in millimetres in space: ('line', a, b), ('arc', a, middle, b) or ('circle', centre, r)."""
        heads = self._heads()
        go = self.plane.Transform

        def space(p):
            return tuple(np.asarray([p[0], p[1], 0.0]) @ go.turn * MM + go.move * MM)
        out = []
        for k, s in enumerate(self.segments):
            if s.kind == 'circle':
                return [('circle', space(self.points[s.centre]), s.radius * MM)], self.normal()
            if k and heads[self.segments[k - 1].ends[1]] != heads[s.ends[0]]:
                raise AssertionError('the ends of two sides are not joined')
            a, b = self.points[s.ends[0]], self.points[s.ends[1]]
            if s.kind == 'line':
                out.append(('line', space(a), space(b)))
                continue
            c = self.points[s.centre]
            first = math.atan2(a[1] - c[1], a[0] - c[0])
            sweep = (math.atan2(b[1] - c[1], b[0] - c[0]) - first) % (2 * math.pi)
            if not s.left:
                sweep -= 2 * math.pi
            r = math.hypot(a[0] - c[0], a[1] - c[1])
            middle = c[0] + r * math.cos(first + sweep / 2), c[1] + r * math.sin(first + sweep / 2)
            out.append(('arc', space(a), space(middle), space(b)))
        return out, self.normal()

    def normal(self):
        return tuple(self.plane.Transform.turn[2])

    @property
    def closed(self):
        heads = self._heads()
        return self.segments[0].kind == 'circle' or heads[self.segments[-1].ends[1]] == heads[self.segments[0].ends[0]]


class SelectData(Thing):
    writable = ('Mark',)

    def __init__(self):
        self.Mark = 0


class SelectionManager(Thing):
    def __init__(self, doc):
        self.doc = doc

    def CreateSelectData(self):
        return SelectData()

    def GetSelectedObjectCount2(self, mark):
        return sum(mark in (-1, m) for _, m, _ in self.doc.selection)


class Body(Thing):
    def __init__(self, doc, key):
        self.doc, self.key = doc, key

    @property
    def shape(self):
        return self.doc.shapes[self.key]

    def GetMassProperties(self, density):
        volume, (x, y, z) = self.doc.kernel.measure(self.shape)
        return [x / MM, y / MM, z / MM, volume / MM**3, 0.0, volume / MM**3 * density, 0, 0, 0, 0, 0, 0]

    def Select2(self, append, data):
        return self.doc.select(self, append, data.Mark if data else 0)

    def GetEdges(self):
        return [self.doc.app.edge(self, e) for e in self.doc.kernel.edges(self.shape)]

    def GetFaces(self):
        return [self.doc.app.edge(self, f, face=True) for f in self.doc.kernel.faces(self.shape)]


class Edge(Thing):
    def __init__(self, body, own):
        self.body, self.own = body, own

    def GetClosestPointOn(self, x, y, z):
        p, u = self.body.doc.kernel.nearest(self.own, (x * MM, y * MM, z * MM))
        return [p[0] / MM, p[1] / MM, p[2] / MM, u, 0]

    def Evaluate2(self, u, derivatives):
        assert derivatives == 1
        p, d = self.body.doc.kernel.along(self.own, u)
        return [*(c / MM for c in p), *(c / MM for c in d), 1.0]


class Face(Thing):
    def __init__(self, body, own):
        self.body, self.own = body, own
        self.Normal = body.doc.kernel.normal(own)

    def GetClosestPointOn(self, x, y, z):
        p = self.body.doc.kernel.nearest(self.own, (x * MM, y * MM, z * MM))[0]
        return [p[0] / MM, p[1] / MM, p[2] / MM, 0.0, 0.0]


class SelectableEdge(Edge):
    def Select4(self, append, data):
        return self.body.doc.select(self, append, data.Mark)


class SelectableFace(Face):
    def Select4(self, append, data):
        return self.body.doc.select(self, append, data.Mark)


class SketchManager(Thing):
    writable = ('AddToDB',)

    def __init__(self, doc):
        self.doc, self.AddToDB, self.ActiveSketch = doc, False, None

    def InsertSketch(self, rebuild):
        doc = self.doc
        if self.ActiveSketch is not None:
            assert not self.AddToDB
            self.ActiveSketch.solve()
            self.ActiveSketch = None
            return
        (plane, _, _), = doc.selection
        self.ActiveSketch = Sketch(doc, plane.specific)
        self.ActiveSketch.feature = doc.add('Sketch', 'ProfileFeature', specific=self.ActiveSketch)

    def _new(self, kind, *at):
        assert self.AddToDB, 'without this SolidWorks snaps what is drawn to what is near'
        s = self.ActiveSketch
        ends = tuple(s.add(p) for p in at[:2]) if kind != 'circle' else ()
        made = SketchSegment(s, kind, ends)
        s.segments.append(made)
        return made

    def CreateLine(self, x1, y1, z1, x2, y2, z2):
        return self._new('line', (x1, y1), (x2, y2))

    def Create3PointArc(self, x1, y1, z1, x2, y2, z2, x3, y3, z3):
        made = self._new('arc', (x1, y1), (x2, y2))
        a, b, m = np.array([x1, y1]), np.array([x2, y2]), np.array([x3, y3])
        c = np.linalg.solve(2 * np.array([b - a, m - a]), [b @ b - a @ a, m @ m - a @ a])
        made.centre = self.ActiveSketch.add(c)
        p, q = m - a, b - a
        made.left = bool(p[0] * q[1] - p[1] * q[0] > 0)
        return made

    def CreateCircleByRadius(self, x, y, z, radius):
        made = self._new('circle')
        made.centre, made.radius = self.ActiveSketch.add((x, y)), radius
        return made


class Extension(Thing):
    def __init__(self, doc):
        self.doc = doc

    def SelectByID2(self, name, kind, x, y, z, append, mark, callout, option):
        doc = self.doc
        if kind == 'SKETCH' and not doc.app.shy:
            hit = [f for f in doc.features if f.Name == name and f.kind == 'ProfileFeature']
        elif kind in ('EDGE', 'FACE'):
            hit = [e for b in doc.bodies() for e in (b.GetEdges() if kind == 'EDGE' else b.GetFaces())
                   if math.dist(e.GetClosestPointOn(x, y, z)[:3], (x, y, z)) < 1e-7][:1]
        else:
            hit = []
        return bool(hit) and doc.select(hit[0], append, mark)

    def SetUserPreferenceInteger(self, which, option, value):
        assert option == 0
        if 'units' in self.doc.app.refuse:
            return False
        if (which, value) in ((263, 5), (47, 0)):
            self.doc.unit = 0
            return True
        raise AssertionError((which, value))

    def MultiSelect2(self, things, append, data):
        if self.doc.app.shy:
            return 0
        for k, thing in enumerate(things):
            self.doc.select(thing, append or k > 0, data.Mark)
        return len(things)

    def DeleteSelection2(self, options):
        assert options == 0
        for thing, _, _ in self.doc.selection:
            self.doc.features.remove(thing)
        self.doc.selection = []
        self.doc.rebuild()
        return True


class EquationMgr(Thing):
    def __init__(self, doc):
        self.doc, self.held = doc, []

    def GetCount(self):
        return len(self.held)

    def Add2(self, index, text, solve):
        assert index == -1 and not solve
        m = re.fullmatch(r'"([^"]+)" = (.+)', text)
        if not m or 'Add2' in self.doc.app.refuse:
            return -1
        self.held.append((m[1], m[2]))
        try:
            self._work()
        except (KeyError, SyntaxError, NameError):
            self.held.pop()
            return -1
        return len(self.held) - 1

    def Delete(self, index):
        del self.held[index]
        return 0

    def _work(self):
        known, out = {}, []
        for name, expr in self.held:
            assert re.fullmatch(r'(?:"[^"]+"|sqr|[-+*/(). \d])+', expr), expr
            ready = re.sub(r'"([^"]+)"', lambda m: f'known[{m[1]!r}]', expr).replace('sqr(', 'root(')
            value = eval(ready, {'known': known, 'root': math.sqrt})  # noqa: S307 - checked just above
            if '@' in name:
                out.append((self.doc.Parameter(name), value))
                if out[-1][0] is None:
                    raise KeyError(name)
            else:
                known[name] = value
        return out

    def EvaluateAll(self):
        for dimension, value in self._work():
            dimension.SystemValue = value / {'mm': {0: MM, 3: MM / 25.4}[self.doc.unit], 'deg': DEG, '': 1.0}[dimension.unit]
        return 1

    def change(self, name, value):
        """What a person does in Tools > Equations."""
        k = next(k for k, (n, _) in enumerate(self.held) if n == name)
        self.held[k] = name, repr(value)
        self.EvaluateAll()
        self.doc.rebuild()


class FeatureManager(Thing):
    def __init__(self, doc):
        self.doc = doc

    def _marked(self, mark, kind=None):
        return [t for t, m, _ in self.doc.selection if m == mark and (kind is None or isinstance(t, kind))]

    def InsertRefPlane(self, FirstConstraint, FirstRef, SecondConstraint, SecondRef, ThirdConstraint, ThirdRef):
        assert FirstConstraint in (8, 264) and FirstRef > 0 and not (SecondConstraint or SecondRef or ThirdConstraint or ThirdRef)
        (parent, mark, _), = self.doc.selection
        assert mark == 0
        way = 1.0 if (FirstConstraint == 8) != self.doc.app.contrary else -1.0
        f = self.doc.add('Plane', 'RefPlane')
        f.size('D1', FirstRef, 'mm')
        f.specific = RefPlane(parent.specific.frame, lambda: parent.specific.along() + way * f.now('D1'))
        return f.specific

    def _sketch(self, mark):
        f, = [t for t in self._marked(mark, Feature) if t.kind == 'ProfileFeature']
        return f

    def _solid(self, name, kind, make, uses=(), sizes=(), sketch=None):
        if self.doc.app.stumbles(name):
            return None
        f = self.doc.add(name, kind, uses=[b.key for b in uses])
        for size in sizes:
            f.size(*size)
        f.make = lambda: make(f)
        if sketch is not None:
            f.borrowed = sketch.dimensions
        self.doc.rebuild()
        return None if name in self.doc.app.silent else f

    def FeatureExtrusion3(self, Sd, Flip, Dir, T1, T2, D1, D2, Dchk1, Dchk2, Ddir1, Ddir2, Dang1, Dang2, OffsetReverse1,
                          OffsetReverse2, TranslateSurface1, TranslateSurface2, Merge, UseFeatScope, UseAutoSelect, T0,
                          StartOffset, FlipStartOffset):
        assert Sd and T1 == T0 == StartOffset == 0 and D1 > 0 and not (Dchk1 or Merge)
        f = self._sketch(0)
        assert f.specific.closed

        def make(own):
            outline, n = f.specific.outline()
            by = -own.now('D1') * MM if Dir else own.now('D1') * MM
            return [self.doc.kernel.extrude(outline, n, tuple(by * c for c in n))]
        return self._solid('Boss-Extrude', 'Extrusion', make, sizes=[('D1', D1, 'mm')], sketch=f)

    def FeatureRevolve2(self, SingleDir, IsSolid, IsThin, IsCut, ReverseDir, BothDirectionUpToSameEntity, Dir1Type, Dir2Type,
                        Dir1Angle, Dir2Angle, OffsetReverse1, OffsetReverse2, OffsetDistance1, OffsetDistance2, ThinType,
                        ThinThickness1, ThinThickness2, Merge, UseFeatScope, UseAutoSelect):
        assert SingleDir and IsSolid and not (IsThin or IsCut or Merge) and Dir1Type == 0
        f, axis = self._sketch(0), self._marked(16, Feature)[0]
        way = -1.0 if ReverseDir != self.doc.app.contrary else 1.0

        def make(own):
            outline, n = f.specific.outline()
            return [self.doc.kernel.revolve(outline, n, axis.specific, way * own.now('D1') * DEG)]
        return self._solid('Revolve', 'Revolution', make, sizes=[('D1', Dir1Angle, 'deg')], sketch=f)

    def _copies(self, name, kind, sizes, move):
        bodies = self._marked(256, Body)
        assert bodies
        keys = [b.key for b in bodies]

        def make(own):
            count = own.now('D1')
            assert count == int(count) and count >= 2
            return [move(self.doc.shapes[key], k * own.now('D2')) for k in range(1, int(count)) for key in keys]
        return self._solid(name, kind, make, sizes=sizes)

    def FeatureCircularPattern5(self, Number, Spacing, FlipDirection, DName, GeometryPattern, EqualSpacing, VaryInstance,
                                SyncSubAssemblies, BDir2, BSymmetric, Number2, Spacing2, DName2, EqualSpacing2):
        assert not (EqualSpacing or VaryInstance or BDir2 or BSymmetric)
        axis, = self._marked(1, Feature)
        way = -1.0 if FlipDirection != self.doc.app.contrary else 1.0
        return self._copies('CirPattern', 'CirPattern', [('D1', Number, ''), ('D2', Spacing, 'deg')],
                            lambda s, by: self.doc.kernel.turn(s, axis.specific, way * by * DEG))

    def FeatureLinearPattern5(self, Num1, Spacing1, Num2, Spacing2, FlipDir1, FlipDir2, DName1, DName2, GeometryPattern,
                              VaryInstance, HasOffset1, HasOffset2, CtrlByNum1, CtrlByNum2, FromCentroid1, FromCentroid2,
                              RevOffset1, RevOffset2, Offset1, Offset2, D2PatternSeedOnly, SyncSubAssemblies):
        assert Num2 == 1 and not (VaryInstance or HasOffset1 or CtrlByNum1 or D2PatternSeedOnly)
        axis, = self._marked(1, Feature)
        way = -1.0 if FlipDir1 != self.doc.app.contrary else 1.0
        return self._copies('LPattern', 'LPattern', [('D1', Num1, ''), ('D2', Spacing1, 'mm')], lambda s, by:
                            self.doc.kernel.move(s, tuple(way * by * MM * c for c in axis.specific)))

    def InsertCombineFeature(self, OperationType, MainBody, ToolVar):
        kinds = {15903: 'union', 15902: 'subtract', 15901: 'intersect'}
        if MainBody is None and ToolVar is None:
            first, rest = self._marked(1, Body), self._marked(2, Body)
            if OperationType != 15902:
                first, rest = rest[:1], rest[1:]
        else:
            first, rest = ([MainBody], ToolVar) if OperationType == 15902 else (ToolVar[:1], ToolVar[1:])
            assert OperationType == 15902 or MainBody is None
        assert len(first) == 1 and rest
        if 'marks' in self.doc.app.refuse and ToolVar is None:
            return None
        keys = [b.key for b in rest]

        def make(own):
            return [self.doc.kernel.combine(kinds[OperationType], self.doc.shapes[first[0].key],
                                            [self.doc.shapes[k] for k in keys])]
        return self._solid('Combine', 'CombineBodies', make, uses=[*first, *rest])

    def InsertMoveCopyBody2(self, TransX, TransY, TransZ, TransDist, RotPointX, RotPointY, RotPointZ, RotAngleX, RotAngleY,
                            RotAngleZ, BCopy, NumCopies):
        assert BCopy and NumCopies == 1 and not (TransX or TransY or TransZ)
        keys = [b.key for b in self._marked(1, Body)]
        return self._solid('Body-Move/Copy', 'MoveCopyBody', lambda own: [self.doc.shapes[k] for k in keys])

    def _dress(self, name, kind, sizes, work):
        picked = self._marked(1, (Edge, Face))
        body, = {p.body.key: p.body for p in picked}.values()
        where = [self.doc.kernel.mark(p.own) for p in picked]
        return self._solid(name, kind, lambda own: [work(own, self.doc.shapes[body.key], where)], uses=[body], sizes=sizes)

    def FeatureFillet3(self, Options, R1, R2, Rho, Ftyp, OverflowType, ConicRhoType, Radii, Dist2Arr, RhoArr, SetBackDistances,
                       PointRadiusArray, PointDist2Array, PointRhoArray):
        assert Options & 1 and Options & 2 and Ftyp == 0 and R1 > 0
        return self._dress('Fillet', 'Fillet', [('D1', R1, 'mm')],
                           lambda own, s, w: self.doc.kernel.fillet(s, w, own.now('D1') * MM))

    def InsertFeatureChamfer(self, Options, ChamferType, Width, Angle, OtherDist, VertexChamDist1, VertexChamDist2,
                             VertexChamDist3):
        assert Options & 4
        if ChamferType in self.doc.app.refuse:
            return None
        if ChamferType == 1:
            assert abs(Angle - math.pi / 4) < 1e-12
            sizes = [('D1', Width, 'mm'), ('D2', Angle, 'deg')]
        else:
            assert Width == OtherDist == VertexChamDist1 == VertexChamDist2
            sizes = [('D1', Width, 'mm')] + [('D2', Width, 'mm')] * (ChamferType == 2)
        return self._dress('Chamfer', 'Chamfer', sizes, lambda own, s, w: self.doc.kernel.chamfer(s, w, own.now('D1') * MM))

    def InsertProtrusionSwept4(self, Propagate, Alignment, TwistCtrlOption, KeepTangency, BAdvancedSmoothing, StartMatchingType,
                               EndMatchingType, IsThinBody, Thickness1, Thickness2, ThinType, PathAlign, Merge, UseFeatScope,
                               UseAutoSelect, TwistAngle, BMergeSmoothFaces, CircularProfile, CircularProfileDiameter, Direction):
        assert TwistCtrlOption == 0 and not (IsThinBody or Merge or CircularProfile)
        profile, path = self._sketch(1), self._sketch(4)
        assert profile.specific.closed and not path.specific.closed
        return self._solid('Sweep', 'Sweep', lambda own: [self.doc.kernel.sweep(*profile.specific.outline(),
                                                                                path.specific.outline()[0])])

    def InsertProtrusionBlend2(self, Closed, KeepTangency, ForceNonRational, TessToleranceFactor, StartMatchingType,
                               EndMatchingType, StartTangentLength, EndTangentLength, StartTangentDir, EndTangentDir, IsThinBody,
                               Thickness1, Thickness2, ThinType, Merge, UseFeatScope, UseAutoSelect, GuideCurveInfluence):
        assert not (Closed or IsThinBody or Merge)
        profiles = self._marked(1, Feature)
        assert len(profiles) > 1
        return self._solid('Loft', 'Blend', lambda own: [self.doc.kernel.loft([p.specific.outline() for p in profiles])])


class PartDoc(Thing):
    writable = ('LengthUnit',)

    def __init__(self, app):
        self.app, self.kernel, self.unit = app, app.kernel, app.unit
        self.features, self.selection, self.shapes, self.counts, self.hidden = [], [], {}, {}, []
        self.SketchManager, self.FeatureManager = SketchManager(self), FeatureManager(self)
        self.SelectionManager, self.Extension = SelectionManager(self), Extension(self)
        self.equations = EquationMgr(self)
        for name in ('Front', 'Top', 'Right'):
            self.features.append(Feature(self, app.names[name], 'RefPlane', specific=RefPlane(FRAMES[name])))
        origin = Sketch(self, self.features[0].specific)
        origin.add((0, 0))
        self.features.append(Feature(self, 'Origin', 'OriginProfileFeature', specific=origin))
        self.origin = origin

    @property
    def LengthUnit(self):
        return self.unit

    @LengthUnit.setter
    def LengthUnit(self, unit):
        pass  # SolidWorks 2027 kept a part of an inch template in inches

    def SetUnits(self, unit, fractions, base, digits, rounds):
        if 'units' not in self.app.refuse:
            self.unit = unit

    SetUnits.gives_nothing = True

    # ---------------------------------------------------------- how it works inside

    def add(self, name, kind, **more):
        self.counts[name] = self.counts.get(name, 0) + 1
        self.features.append(Feature(self, f'{name}{self.counts[name]}', kind, **more))
        return self.features[-1]

    def select(self, thing, append, mark):
        if not append:
            self.selection = []
        self.selection.append((thing, mark, None))
        return True

    def rebuild(self):
        self.shapes = {}
        for f in self.features:
            if f.kind == 'ProfileFeature' and f.specific is not self.SketchManager.ActiveSketch:
                f.specific.solve()
            elif f.make:
                for k, shape in enumerate(f.make()):
                    self.shapes[f, k] = shape

    def bodies(self):
        used = {key for f in self.features for key in f.uses}
        return [Body(self, key) for key in self.shapes if key not in used]

    # ---------------------------------------------------------- what the help pages list

    def FirstFeature(self):
        return self.features[0]

    def ClearSelection2(self, everything):
        self.selection = []

    def GetBodies2(self, kind, visible_only):
        assert kind == 0 and not visible_only
        return self.bodies() or EMPTY

    def InsertAxis2(self, auto_size):
        (a, _, _), (b, _, _) = self.selection
        way = np.cross(a.specific.frame[2], b.specific.frame[2])
        self.add('Axis', 'RefAxis', specific=tuple(way if way.sum() > 0 else -way))
        return True

    def SketchAddConstraints(self, name):
        s, picked = self.SketchManager.ActiveSketch, [t for t, _, _ in self.selection]
        if name == 'sgMERGEPOINTS':
            for p in picked[1:]:
                s.rules.append(('merge', picked[0].k, p.k))
        elif name in ('sgHORIZONTAL2D', 'sgVERTICAL2D'):
            (side,), axis = picked, 1 if 'HOR' in name else 0
            a, b = (s.points[k][axis] for k in side.ends)
            assert abs(a - b) < 1e-9, 'this would turn the side'
            s.rules.append(('same', axis, *side.ends))
        elif name in ('sgHORIZONTALPOINTS2D', 'sgVERTICALPOINTS2D'):
            point, origin = picked
            axis = 1 if 'HOR' in name else 0
            assert origin.sketch is self.origin and abs(s.points[point.k][axis]) < 1e-9
            s.rules.append(('zero', axis, point.k))
        else:
            raise AssertionError(name)
        s.solve()

    def _from_origin(self, axis):
        assert self.app.toggles[10] is False, 'SolidWorks would stop and ask for the value'
        s, (point, origin) = self.SketchManager.ActiveSketch, [t for t, _, _ in self.selection]
        assert origin.sketch is self.origin
        at = s.points[point.k][axis]
        d = s.feature.size(f'D{len(s.feature.dimensions) + 1}', abs(at), 'mm')
        s.rules.append(('size', axis, point.k, 1 if at > 0 else -1, d))
        s.solve()
        return DisplayDimension(d)

    def AddHorizontalDimension2(self, x, y, z):
        return self._from_origin(0)

    def AddVerticalDimension2(self, x, y, z):
        return self._from_origin(1)

    def AddDimension2(self, x, y, z):
        (side, _, _), = self.selection
        assert side.kind == 'circle' and side.diameter is None
        f = side.sketch.feature
        side.diameter = f.size(f'D{len(f.dimensions) + 1}', 2 * side.radius, 'mm')
        return DisplayDimension(side.diameter)

    def InsertFeatureShell(self, thickness, outward):
        if self.app.stumbles('Shell'):
            return
        way = 1 if outward != self.app.contrary else -1
        self.FeatureManager._dress('Shell', 'Shell', [('D1', thickness, 'mm')],
                                   lambda own, s, w: self.kernel.shell(s, w, way * own.now('D1') * MM))

    def GetEquationMgr(self):
        return self.equations

    def Parameter(self, name):
        short, feature = name.split('@')
        return next((d for f in self.features if f.Name == feature for d in f.dimensions if d.Name == short), None)

    def ForceRebuild3(self, top_only):
        self.rebuild()
        return True

    def BlankRefGeom(self):
        self.hidden += [t.Name for t, _, _ in self.selection]

    def ShowNamedView2(self, name, view):
        return None

    def ViewZoomtofit2(self):
        return None

    ShowNamedView2.gives_nothing = ViewZoomtofit2.gives_nothing = BlankRefGeom.gives_nothing = True


class SolidWorks(Thing):
    """``kernel`` makes the bodies. ``contrary`` turns every direction the help pages leave open the other way, ``shy``
    refuses the easy ways to select things, ``silent`` names features that are made without being given back, and
    ``refuse`` calls that never work."""

    def __init__(self, kernel, *, contrary=False, shy=False, casts=True, silent=(), refuse=(), language='en', template=8, unit=3):
        self.kernel, self.contrary, self.shy, self.casts = kernel, contrary, shy, casts
        self.silent, self.refuse, self.template = set(silent), set(refuse), template
        self.toggles, self.unit = {10: True}, unit
        self.names = {k: v for k, v in zip(('Front', 'Top', 'Right'), {
            'en': ('Front Plane', 'Top Plane', 'Right Plane'), 'de': ('Ebene vorne', 'Ebene oben', 'Ebene rechts')}[language])}
        self.doc = None
        self.SldWorks = self  # Application.SldWorks

    def edge(self, body, own, face=False):
        kinds = (SelectableFace, Face) if face else (SelectableEdge, Edge)
        return kinds[0 if self.casts else 1](body, own)

    def stumbles(self, name):
        return name in self.refuse

    def GetUserPreferenceStringValue(self, which):
        return 'C:\\Templates\\Part.PRTDOT' if which == self.template else ''

    def GetUserPreferenceToggle(self, which):
        return self.toggles[which]

    def SetUserPreferenceToggle(self, which, on):
        self.toggles[which] = on

    def NewDocument(self, template, paper, width, height):
        assert template.lower().endswith('.prtdot')
        self.doc = PartDoc(self)
        return self.doc

    def NewPart(self):
        if 'NewPart' in self.refuse:
            return None
        self.doc = PartDoc(self)
        return self.doc

    def GetCurrentMacroPathName(self):
        return 'C:\\Parts\\part-solidworks.swb'

    def RevisionNumber(self):
        return '25.0.0'


# ------------------------------------------------------------------ a kernel of fixed points

def _flat(outline):
    """Corners along an outline, with each arc as 48 short chords."""
    out = []
    for side in outline:
        if side[0] == 'line':
            out.append(np.array(side[1]))
            continue
        a, m, b = (np.array(p) for p in side[1:])
        p, q = m - a, b - a
        n = np.cross(p, q)
        c = a + np.cross((p @ p) * q - (q @ q) * p, n) / (2 * n @ n)
        x = a - c
        y = np.cross(n / np.linalg.norm(n), x)
        sweep = math.atan2((b - c) @ y, (b - c) @ x) % (2 * math.pi)
        out += [c + x * math.cos(t) + y * math.sin(t) for t in np.linspace(0, sweep, 49)[:-1]]
    return np.array(out)


def _within(corners, x, y):
    inside = np.zeros(len(x), bool)
    for (x0, y0), (x1, y1) in zip(corners, np.roll(corners, -1, axis=0)):
        crosses = (y0 > y) != (y1 > y)
        with np.errstate(divide='ignore', invalid='ignore'):
            inside ^= crosses & (x < (x1 - x0) * (y - y0) / (y1 - y0) + x0)
    return inside


def _basis(n):
    n = np.asarray(n, float)
    u = np.cross(n, (0, 0, 1) if abs(n[2]) < .5 else (1, 0, 0))
    u /= np.linalg.norm(u)
    return u, np.cross(n, u)


class Shape:
    def __init__(self, inside, edges=()):
        self.inside, self.edges, self.held = inside, list(edges), None


class Samples:
    """Bodies as the sample points they hold. The "volume" is their number, so two bodies are the same only when they hold
    exactly the same points. Roundings and bevels are found but change nothing."""

    def __init__(self, points):
        self.points = np.asarray(points)
        self.dressed: list = []

    def measure(self, shape):
        if shape.held is None:
            hit = shape.inside(self.points)
            shape.held = float(hit.sum()), tuple(self.points[hit].mean(axis=0)) if hit.any() else (0.0, 0.0, 0.0)
        return shape.held

    def extrude(self, outline, n, by):
        n, by = np.asarray(n, float), np.asarray(by, float)
        length = by @ n
        u, v = _basis(n)
        edges = []
        if outline[0][0] == 'circle':
            c, r = np.array(outline[0][1]), outline[0][2]
            level = c @ n
            edges = [('ring', c + k * by, r, n) for k in (0, 1)]

            def flat(p):
                return (p @ u - c @ u) ** 2 + (p @ v - c @ v) ** 2 < r * r
        else:
            corners = _flat(outline)
            level, shown = corners[0] @ n, np.stack([corners @ u, corners @ v], axis=1)
            for side in outline:
                edges.append(('straight', np.array(side[1]), np.array(side[1]) + by))
                if side[0] == 'line':
                    edges += [('straight', np.array(side[1]) + k * by, np.array(side[2]) + k * by) for k in (0, 1)]

            def flat(p):
                return _within(shown, p @ u, p @ v)

        def inside(p):
            along = (p @ n - level) / length
            return (along > 0) & (along < 1) & flat(p)
        return Shape(inside, edges)

    def revolve(self, outline, n, axis, angle):
        axis = np.asarray(axis, float)
        side = np.cross(n, axis)
        if outline[0][0] == 'circle':
            c, r = np.array(outline[0][1]), outline[0][2]
            corners = np.array([c + r * (axis * math.cos(t) + side * math.sin(t)) for t in np.linspace(0, 2 * math.pi, 97)[:-1]])
        else:
            corners = _flat(outline)
        shown = np.stack([corners @ axis, corners @ side], axis=1)
        way = 1.0 if shown[:, 1].sum() > 0 else -1.0
        shown[:, 1] *= way
        side = side * way
        other = np.cross(axis, side) * (1 if angle > 0 else -1)

        def inside(p):
            a, b = p @ side, p @ other
            return _within(shown, p @ axis, np.hypot(a, b)) & (np.degrees(np.arctan2(b, a)) % 360 < abs(angle))
        return Shape(inside)

    def move(self, shape, by):
        return Shape(lambda p: shape.inside(p - np.asarray(by)))

    def turn(self, shape, axis, angle):
        x, y, z = axis
        k = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
        t = math.radians(angle)
        turned = np.eye(3) + math.sin(t) * k + (1 - math.cos(t)) * k @ k
        return Shape(lambda p: shape.inside(p @ turned))

    def combine(self, how, a, rest):
        def tools(p):
            return np.logical_or.reduce([r.inside(p) for r in rest])

        def inside(p):
            here = a.inside(p)
            if how == 'union':
                return here | tools(p)
            if how == 'subtract':
                return here & ~tools(p)
            return np.logical_and.reduce([here, *(r.inside(p) for r in rest)])
        return Shape(inside, [*a.edges, *(e for r in rest for e in r.edges)])

    def loft(self, outlines):
        n = np.asarray(outlines[0][1], float)
        u, v = _basis(n)

        def corners(o):
            if o[0][0] == 'circle':
                c, r = np.array(o[0][1]), o[0][2]
                return np.array([c + r * (u * math.cos(t) + v * math.sin(t)) for t in np.linspace(0, 2 * math.pi, 97)[:-1]])
            return _flat(o)
        rows = sorted((corners(o) for o, _ in outlines), key=lambda c: c[0] @ n)

        def inside(p):
            hit = np.zeros(len(p), bool)
            for a, b in zip(rows, rows[1:]):
                low, high = a[0] @ n, b[0] @ n
                for k in np.flatnonzero((p @ n > low) & (p @ n < high)):
                    t = (p[k] @ n - low) / (high - low)
                    c = a + (b - a) * t
                    hit[k] = _within(np.stack([c @ u, c @ v], axis=1), p[k:k + 1] @ u, p[k:k + 1] @ v)[0]
            return hit
        return Shape(inside)

    # edges, for finding the ones to round

    def edges(self, shape):
        return shape.edges

    def nearest(self, edge, p):
        p = np.asarray(p, float)
        if edge[0] == 'straight':
            a, b = edge[1:]
            u = min(1.0, max(0.0, (p - a) @ (b - a) / ((b - a) @ (b - a))))
            return a + u * (b - a), u
        _, c, r, n = edge
        flat = p - c - n * ((p - c) @ n)
        if np.linalg.norm(flat) < 1e-9:
            flat = _basis(n)[0]
        x, y = _basis(n)
        return c + r * flat / np.linalg.norm(flat), math.atan2(flat @ y, flat @ x)

    def along(self, edge, u):
        if edge[0] == 'straight':
            return edge[1] + u * (edge[2] - edge[1]), edge[2] - edge[1]
        _, c, r, n = edge
        x, y = _basis(n)
        return c + r * (x * math.cos(u) + y * math.sin(u)), r * (y * math.cos(u) - x * math.sin(u))

    def mark(self, edge):
        return edge

    def fillet(self, shape, edges, size):
        self.dressed.append((len(edges), size))
        return Shape(shape.inside, [e for e in shape.edges if not any(e is x for x in edges)])

    chamfer = fillet


def mimic(ir, *, kernel=None, seed=1, each=300):
    """(kernel, {step: (volume, centre)}, {step: shape}) of a compiled design, made of sample points the way Mirum's own worker
    makes it of solids. With a ``kernel``, its points are used instead of new ones."""
    from engineering.program import construct_geometry as G
    rng = np.random.default_rng(seed)
    sketches, clouds, order = {}, {}, []

    def outline(name):
        s = sketches[name]
        out = []
        for side in s['segments']:
            if side['kind'] == 'circle':
                out.append(('circle', G.world(s, side['center']), side['radius']))
            else:
                out.append((side['kind'], *(G.world(s, side[k]) for k in ('start', 'via', 'end') if k in side)))
        return out, G.PLANE_FRAMES[s['plane']][2]

    def spread(name):
        """Points of the sketch plane over and just around an outline."""
        o, n = outline(name)
        if o[0][0] == 'circle':
            u, v = _basis(n)
            c = np.array([np.array(o[0][1]) + o[0][2] * (a * u + b * v) for a in (-1, 1) for b in (-1, 1)])
        else:
            c = _flat(o)
        low, high = c.min(axis=0), c.max(axis=0)
        reach = (high - low) * .05
        return rng.uniform(low - reach, high + reach, (each, 3))
    steps = ir['construction']['steps']
    for s in steps:
        sid, op, a = s['id'], s['operation'].split('.')[1], s['args']
        if op == 'sketch':
            sketches[sid] = G.sketch_from_args(a)
            continue
        if op == 'extrude':
            n = np.array(outline(a['profile']['target'])[1])
            clouds[sid] = spread(a['profile']['target']) + n * rng.uniform(-.05, 1.05, (each, 1)) * a['distance']['value']
        elif op == 'revolve':
            flat, angle = spread(a['profile']['target']), a['angle']['value']
            t = np.where(np.arange(each) % 3 > 0, rng.uniform(0, angle, each), rng.uniform(0, 360, each))
            clouds[sid] = np.array([G.rotate(p, a['axis']['text'], x) for p, x in zip(flat, t)])
        elif op == 'loft':
            clouds[sid] = np.concatenate([spread(r['target']) for r in a['profiles']['items']])
            clouds[sid] = clouds[sid][rng.permutation(len(clouds[sid]))][:each]
            n = np.array(outline(a['profiles']['items'][0]['target'])[1])
            levels = [sketches[r['target']]['offset'] for r in a['profiles']['items']]
            clouds[sid] += n * (rng.uniform(levels[0], levels[-1], (each, 1)) - clouds[sid] @ n[:, None])
        elif op == 'pattern':
            few = clouds.get(a['target']['target'], np.zeros((0, 3)))[:60]
            ways = []
            for k in range(int(a['count']['value'])):
                if a['arrangement']['text'] == 'linear':
                    ways.append(few + k * a['spacing']['value'] * np.array(G.AXIS_VECTORS[a['direction']['text']]))
                else:
                    ways.append(np.array([G.rotate(p, a['axis']['text'], k * a['step']['value']) for p in few]).reshape(-1, 3))
            clouds[sid] = np.concatenate(ways)
        order.append(sid)
    kernel = kernel or Samples(np.concatenate(list(clouds.values())))
    shapes, sets = {}, {}
    for s in steps:
        sid, op, a = s['id'], s['operation'].split('.')[1], s['args']
        if op == 'extrude':
            o, n = outline(a['profile']['target'])
            shapes[sid] = kernel.extrude(o, n, tuple(a['distance']['value'] * c for c in n))
        elif op == 'revolve':
            o, n = outline(a['profile']['target'])
            shapes[sid] = kernel.revolve(o, n, G.AXIS_VECTORS[a['axis']['text']], a['angle']['value'])
        elif op == 'loft':
            shapes[sid] = kernel.loft([outline(r['target']) for r in a['profiles']['items']])
        elif op == 'pattern':
            seed_, made = shapes[a['target']['target']], []
            for k in range(int(a['count']['value'])):
                if a['arrangement']['text'] == 'linear':
                    way = np.array(G.AXIS_VECTORS[a['direction']['text']]) * k * a['spacing']['value']
                    made.append(kernel.move(seed_, way) if k else seed_)
                else:
                    made.append(kernel.turn(seed_, G.AXIS_VECTORS[a['axis']['text']], k * a['step']['value']) if k else seed_)
            sets[sid] = made
        elif op == 'boolean':
            tool = a['tool']['target']
            shapes[sid] = kernel.combine(a['operation']['text'], shapes[a['target']['target']], sets.get(tool) or [shapes[tool]])
        elif op in ('fillet', 'chamfer'):
            shapes[sid] = Shape(shapes[a['target']['target']].inside)
    measured = {sid: kernel.measure(shape) for sid, shape in shapes.items()}
    for sid, made in sets.items():
        found = [kernel.measure(m) for m in made]
        volume = sum(v for v, _ in found)
        measured[sid] = volume, tuple(sum(v * c[k] for v, c in found) / max(volume, 1) for k in range(3))
    return kernel, measured, shapes
