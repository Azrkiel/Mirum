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
from basic import EMPTY, BasicError

from mirum_terminal.solidworks.curves import Curve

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

    def GetErrorCode2(self, IsWarning):
        code, mild = self.doc.app.faults.get(self._name, (0, False))
        return code, (mild,)

    GetErrorCode2.outs = (0,)

    def GetNextFeature(self):
        if self not in self.doc.features:
            raise BasicError('The object invoked has disconnected from its clients', -2147417848)
        k = len(self.doc.features) - 1 - self.doc.features[::-1].index(self)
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
    Z = property(lambda self: float(self.sketch.points[self.k][2]) if len(self.sketch.points[self.k]) > 2 else 0.0)

    def Select4(self, append, data):
        return self.sketch.doc.select(self, append, data.Mark if data else 0)


class SketchSegment(Thing):
    def __init__(self, sketch, kind, ends, centre=None, left=True, radius=None):
        self.sketch, self.kind, self.ends, self.centre, self.left = sketch, kind, ends, centre, left
        self.radius, self.diameter, self.fixed, self.way = radius, None, False, ()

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

    def GetConstrainedStatus(self):
        return 2 if self.free else 3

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
        if self.segments and all(s.fixed for s in self.segments):
            if put:
                raise OverDefined('a size in a sketch that is fixed')
            return
        middles = [s.centre for s in self.segments if s.kind == 'arc']
        if len(set(middles)) < len(middles):
            return self._settle(heads, top, put)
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

    def _settle(self, heads, top, put):
        """The same for arcs that share a centre, where one place follows from another along an arc."""
        where = {key: k for k, key in enumerate(sorted({top((axis, h)) for h in set(heads) for axis in (0, 1)}))}
        x = np.zeros(len(where))
        for (axis, h), k in where.items():
            x[k] = self.points[h][axis] * MM

        def at(k, axis):
            return where[top((axis, heads[k]))]
        for _ in range(30):
            rows, off = [], []
            for key, value in put.items():
                rows.append(np.eye(len(x))[where[key]])
                off.append(x[where[key]] - value * MM)
            for s in self.segments:
                if s.kind == 'arc':
                    row, apart = np.zeros(len(x)), []
                    for end, way in zip(s.ends, (1, -1)):
                        by = [x[at(end, axis)] - x[at(s.centre, axis)] for axis in (0, 1)]
                        apart.append(math.hypot(*by))
                        for axis in (0, 1):
                            row[at(end, axis)] += way * by[axis] / apart[-1]
                            row[at(s.centre, axis)] -= way * by[axis] / apart[-1]
                    rows.append(row)
                    off.append(apart[0] - apart[1])
            step = np.linalg.lstsq(np.array(rows), np.array(off), rcond=1e-9)[0]
            x = x - step
            if np.abs(step).max() < 1e-12:
                break
        rank = np.linalg.matrix_rank(np.array(rows), tol=1e-6)
        if rank < len(rows):
            raise OverDefined('a size says again what an arc already holds')
        self.free = len(x) - rank
        self.points = [[float(x[at(k, axis)]) / MM for axis in (0, 1)] for k in range(len(self.points))]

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
            if s.kind == 'curve':
                out.append(('curve', *map(space, [a, *s.way[1:-1], b])))
                continue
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


class SpaceSketch(Thing):
    """A sketch in space: lines and arcs whose ends may be joined, each as its points in metres."""

    def __init__(self, doc):
        self.doc, self.points, self.segments, self.joined = doc, [], [], {}

    def add(self, kind, *at):
        made = SpaceSegment(self, kind, [self.point(at[0]), self.point(at[-1])], at[1] if kind == 'arc' else None)
        self.segments.append(made)
        return made

    def point(self, at):
        self.points.append(np.array(at, float))
        return len(self.points) - 1

    def head(self, k):
        while k in self.joined:
            k = self.joined[k]
        return k

    def merge(self, a, b):
        assert np.linalg.norm(self.points[a] - self.points[b]) < 1e-6 and self.head(a) != self.head(b)
        self.joined[self.head(b)] = self.head(a)

    def GetSketchPoints2(self):
        return [SketchPoint(self, k) for k in range(len(self.points)) if k not in self.joined]

    def GetSketchSegments(self):
        return list(self.segments) or EMPTY

    def way(self):
        """The pieces end to end, in millimetres: ('line', a, b) or ('arc', a, middle, b)."""
        left = list(self.segments)
        ends = [self.head(k) for s in left for k in s.ends]
        here = next(k for k in ends if ends.count(k) == 1)
        out = []
        while left:
            s = next(s for s in left if here in map(self.head, s.ends))
            left.remove(s)
            a, b = s.ends if self.head(s.ends[0]) == here else s.ends[::-1]
            out.append(tuple([s.kind, *(tuple(self.points[k] * MM) if not isinstance(k, np.ndarray) else tuple(k * MM)
                                        for k in ([a, b] if s.kind == 'line' else [a, s.middle, b]))]))
            here = self.head(b)
        return out


class SpaceSegment(Thing):
    def __init__(self, sketch, kind, ends, middle):
        self.sketch, self.kind, self.ends, self.middle = sketch, kind, ends, middle and np.array(middle, float)

    def Select4(self, append, data):
        return self.sketch.doc.select(self, append, data.Mark if data else 0)

    def GetLength(self):
        a, b = (self.sketch.points[k] for k in self.ends)
        if self.kind == 'line':
            return float(np.linalg.norm(b - a))
        return arc_of(a, self.middle, b)[3] * float(np.linalg.norm(a - arc_of(a, self.middle, b)[0]))


def arc_of(a, m, b):
    """(centre, x, y, sweep) of the arc from a through m to b: it is at centre + x cos t + y sin t."""
    a, m, b = (np.asarray(p, float) for p in (a, m, b))
    p, q = m - a, b - a
    n = np.cross(p, q)
    c = a + np.cross((p @ p) * q - (q @ q) * p, n) / (2 * n @ n)
    x = a - c
    y = np.cross(n / np.linalg.norm(n), x)
    return c, x, y, math.atan2((b - c) @ y, (b - c) @ x) % (2 * math.pi)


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
        held = self.doc.sizes.get(self.key)
        if held is None or held[0] is not self.shape:
            held = self.doc.sizes[self.key] = self.shape, self.doc.kernel.measure(self.shape)
        volume, (x, y, z) = self.doc.app.roughly(self.doc.kernel, self.shape, *held[1])
        return [x / MM, y / MM, z / MM, volume / MM**3, 0.0, volume / MM**3 * density, 0, 0, 0, 0, 0, 0]

    def Select2(self, append, data):
        return self.doc.select(self, append, data.Mark if data else 0)

    @property
    def Name(self):
        """The feature that made it, with a number when that made several."""
        f, k = self.key
        if self.doc.app.same_names:
            return 'Body'
        if self.key in self.doc.called:
            return self.doc.called[self.key]
        return f'{f.Name}[{k + 1}]' if (f, 1) in self.doc.shapes else f.Name

    def GetExtremePoint(self, x, y, z, px, py, pz):
        at = self.doc.kernel.furthest(self.shape, (x, y, z))
        return (False, (0.0, 0.0, 0.0)) if at is None else (True, tuple(c / MM for c in at))

    GetExtremePoint.outs = (3, 4, 5)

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
    writable = ('AddToDB', 'DisplayWhenAdded')
    DisplayWhenAdded = True

    def __init__(self, doc):
        self.doc, self.AddToDB, self.ActiveSketch = doc, False, None

    def InsertSketch(self, rebuild):
        doc = self.doc
        doc.app.burn()
        if doc.app.drew:
            doc.app.drew(doc)
        if self.ActiveSketch is not None:
            assert not self.AddToDB
            self.ActiveSketch.solve()
            self.ActiveSketch = None
            return
        (plane, _, _), = doc.selection
        self.ActiveSketch = Sketch(doc, plane.specific)
        self.ActiveSketch.feature = doc.add('Sketch', 'ProfileFeature', specific=self.ActiveSketch)

    def Insert3DSketch(self, rebuild):
        if self.ActiveSketch is None:
            self.ActiveSketch = SpaceSketch(self.doc)
            self.ActiveSketch.feature = self.doc.add('3DSketch', '3DProfileFeature', specific=self.ActiveSketch)
        else:
            assert not self.AddToDB and isinstance(self.ActiveSketch, SpaceSketch)
            self.ActiveSketch = None

    Insert3DSketch.gives_nothing = True

    def CreateFillet(self, radius, corners):
        """Rounds the corner of the two lines that are selected, and shortens them."""
        assert corners == 1 and not self.AddToDB
        if 'CreateFillet' in self.doc.app.refuse:
            return None
        s = self.ActiveSketch
        one, two = [t for t, _, _ in self.doc.selection]
        shared, = {s.head(k) for k in one.ends} & {s.head(k) for k in two.ends}
        ends = [next(k for k in side.ends if s.head(k) == shared) for side in (one, two)]
        others = [next(k for k in side.ends if s.head(k) != shared) for side in (one, two)]
        p = s.points[shared]
        u, v = ((s.points[k] - p) / np.linalg.norm(s.points[k] - p) for k in others)
        half = math.acos(np.clip(u @ v, -1, 1)) / 2
        back = radius / math.tan(half)
        if any(back > np.linalg.norm(s.points[k] - p) + 1e-12 for k in others):
            return None
        middle = p + (u + v) / np.linalg.norm(u + v) * (radius / math.sin(half) - radius)
        for side, k, way in ((one, ends[0], u), (two, ends[1], v)):
            side.ends[side.ends.index(k)] = s.point(p + way * back)
        s.segments.append(SpaceSegment(s, 'arc', [next(k for k in side.ends if k not in others) for side in (one, two)], tuple(middle)))
        gone = [x for x in s.segments if x.kind == 'line' and x.GetLength() < 1e-9]
        for x in gone:
            s.segments.remove(x)
            s.joined[x.ends[1]] = x.ends[0]
        s.points = list(s.points)
        for k in {k for k in range(len(s.points))} - {k for x in s.segments for k in x.ends} - set(s.joined):
            s.joined[k] = s.segments[0].ends[0]  # the corner that is no longer there
        return s.segments[-1]

    def CreateSpline2(self, points, natural):
        if 'CreateSpline2' in self.doc.app.refuse:
            return None
        return self.CreateSpline(points)

    def CreateSpline(self, points):
        rows = [tuple(points[k:k + 2]) for k in range(0, len(points), 3)]
        assert len(points) % 3 == 0 and not any(points[2::3]) and len(rows) > 2
        made = self._new('curve', rows[0], rows[-1])
        made.way = rows
        return made

    def _new(self, kind, *at):
        assert self.AddToDB, 'without this SolidWorks snaps what is drawn to what is near'
        s = self.ActiveSketch
        ends = tuple(s.add(p) for p in at[:2]) if kind != 'circle' else ()
        made = SketchSegment(s, kind, ends)
        s.segments.append(made)
        return made

    def CreateLine(self, x1, y1, z1, x2, y2, z2):
        if isinstance(self.ActiveSketch, SpaceSketch):
            return self.ActiveSketch.add('line', (x1, y1, z1), (x2, y2, z2))
        return self._new('line', (x1, y1), (x2, y2))

    def Create3PointArc(self, x1, y1, z1, x2, y2, z2, x3, y3, z3):
        if isinstance(self.ActiveSketch, SpaceSketch):
            return self.ActiveSketch.add('arc', (x1, y1, z1), (x3, y3, z3), (x2, y2, z2))
        made = self._new('arc', (x1, y1), (x2, y2))
        a, b, m = np.array([x1, y1]), np.array([x2, y2]), np.array([x3, y3])
        c = np.linalg.solve(2 * np.array([b - a, m - a]), [b @ b - a @ a, m @ m - a @ a])
        near = [o.centre for o in self.ActiveSketch.segments if o.centre is not None
                and np.abs(np.array(self.ActiveSketch.points[o.centre]) - c).max() < 1e-9]
        # As the first run of an engine showed: arcs round one place get one centre between them.
        made.centre = near[0] if near and not self.ActiveSketch.doc.app.contrary else self.ActiveSketch.add(c)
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

    def GetMassProperties2(self, Accuracy, Status, UseSelected):
        """Of the bodies that are selected, as finely as it goes."""
        assert Accuracy == 2
        if self.doc.app.stumbles('GetMassProperties2'):
            return None, (1,)
        bodies = [thing for thing, _, _ in self.doc.selection] if UseSelected else self.doc.bodies()
        if self.doc.app.stumbles('UseSelected'):
            bodies = self.doc.bodies()  # as SolidWorks 2027 seems to do
        assert bodies and all(isinstance(b, Body) for b in bodies)
        all_ = [self.doc.kernel.measure(b.shape) for b in bodies]
        volume = sum(v for v, _ in all_)
        x, y, z = (sum(v * c[k] for v, c in all_) / volume for k in range(3))
        volume *= self.doc.app.swollen
        return [x / MM, y / MM, z / MM, volume / MM**3, 0.0, volume / MM**3, 0, 0, 0, 0, 0, 0], (0,)

    GetMassProperties2.outs = (1,)

    def SaveAs(self, path, version, options, data, errors, warnings):
        assert version == 0 and options == 1 and data is None
        return self.doc.app.keep(self.doc, path), (0, 0)

    SaveAs.outs = (4, 5)

    def DeleteSelection2(self, options):
        assert options == 0
        gone = [thing for thing, _, _ in self.doc.selection]
        for thing in gone:
            self.doc.features.remove(thing)
        self.doc.shapes = {key: shape for key, shape in self.doc.shapes.items() if key[0] not in gone}
        self.doc.spent -= {key for thing in gone for key in thing.uses}
        self.doc.selection = []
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
    writable = ('EnableFeatureTree',)
    EnableFeatureTree = True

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
        self.doc.work(f)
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
        if len(rest) > self.doc.app.most or any(self.doc.kernel.measure(b.shape)[0] == self.doc.app.awkward for b in rest):
            return None
        if 'marks' in self.doc.app.refuse and ToolVar is None:
            return None
        keys = [b.key for b in rest]

        def combined():
            return self.doc.kernel.combine(kinds[OperationType], self.doc.shapes[first[0].key], [self.doc.shapes[k] for k in keys])
        ready = [combined()]
        why = self.doc.kernel.refuses(ready[0], kinds[OperationType]) if hasattr(self.doc.kernel, 'refuses') else ''
        if why:
            self.doc.app.says.append(why)
            return None

        def make(own):
            return [ready.pop() if ready else combined()]
        return self._solid('Combine', 'CombineBodies', make, uses=[*first, *rest])

    def InsertMoveCopyBody2(self, TransX, TransY, TransZ, TransDist, RotPointX, RotPointY, RotPointZ, RotAngleX, RotAngleY,
                            RotAngleZ, BCopy, NumCopies):
        assert NumCopies == (1 if BCopy else 0)
        way, turn = (TransX, TransY, TransZ), (RotAngleX, RotAngleY, RotAngleZ)
        assert not (any(way) and any(turn)), 'SolidWorks would turn the body and not move it'
        assert sum(map(bool, turn)) < 2, 'the order of the angles is not written down anywhere'
        bodies, kernel = self._marked(1, Body), self.doc.kernel
        assert bodies
        assert not TransDist, 'SolidWorks 2027 puts the body a metre away when the distance is 1, whatever the way'
        # The help pages name the angles about X, Y and Z. SolidWorks 2027 takes them about Z, Y and X.
        turn = tuple(-angle for angle in turn) if self.doc.app.contrary else turn[::-1]
        about = np.array((RotPointX, RotPointY, RotPointZ)) * MM

        def one(shape):
            if any(turn):
                k = next(k for k, angle in enumerate(turn) if angle)
                axis = tuple(float(i == k) for i in range(3))
                return kernel.move(kernel.turn(kernel.move(shape, tuple(-about)), axis, turn[k] * DEG), tuple(about))
            return kernel.move(shape, tuple(c * MM for c in way)) if any(way) else shape
        keys = [b.key for b in bodies]
        return self._solid('Body-Move/Copy', 'MoveCopyBody', lambda own: [one(self.doc.shapes[k]) for k in keys],
                           uses=() if BCopy else bodies)

    def InsertDeleteBody2(self, keep):
        assert not keep
        return self._solid('Body-Delete/Keep', 'DeleteBody', lambda own: [], uses=self._marked(0, Body))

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
        assert TwistCtrlOption == 0 and not (IsThinBody or Merge)
        path, = self._marked(4, Feature)
        if CircularProfile:
            assert path.kind == '3DProfileFeature' and not self._marked(1)
            if Direction != self.doc.app.contrary:
                return None
            return self._solid('Sweep', 'Sweep', lambda own: [self.doc.kernel.tube(path.specific.way(), own.now('D1') * MM / 2)],
                               sizes=[('D1', CircularProfileDiameter, 'mm')])
        profile = self._sketch(1)
        if path.kind == 'Helix':
            return self._solid('Sweep', 'Sweep', lambda own: [self.doc.kernel.coil(*profile.specific.outline(), path.specific())])
        assert profile.specific.closed and not path.specific.closed
        return self._solid('Sweep', 'Sweep', lambda own: [self.doc.kernel.sweep(*profile.specific.outline(),
                                                                                path.specific.outline()[0])])

    def InsertProtrusionBlend2(self, Closed, KeepTangency, ForceNonRational, TessToleranceFactor, StartMatchingType,
                               EndMatchingType, StartTangentLength, EndTangentLength, StartTangentDir, EndTangentDir, IsThinBody,
                               Thickness1, Thickness2, ThinType, Merge, UseFeatScope, UseAutoSelect, GuideCurveInfluence):
        assert not (Closed or IsThinBody or Merge)
        profiles = self._marked(1, Feature)
        assert len(profiles) > 1
        if self.doc.app.stubborn and self.doc.app.stubborn([p.specific.outline()[0] for p in profiles], KeepTangency, ForceNonRational):
            self.doc.app.says.append('The loft feature could not be completed.')
            return None
        return self._solid('Loft', 'Blend', lambda own: [self.doc.kernel.loft([p.specific.outline() for p in profiles])])


class View(Thing):
    writable = ('EnableGraphicsUpdate',)
    EnableGraphicsUpdate = True


class PartDoc(Thing):
    writable = ('LengthUnit', 'MaterialPropertyValues')
    number = 1
    MaterialPropertyValues = EMPTY
    path = None

    def __init__(self, app):
        self.app, self.kernel, self.unit = app, app.kernel, app.unit
        self.features, self.selection, self.shapes, self.counts, self.hidden = [], [], {}, {}, []
        self.sizes: dict = {}  # body: what it was made of and measured, because measuring takes long
        self.spent: set = set()  # bodies that a feature has used up
        self.called: dict = {}  # bodies with another name than that of their feature
        self.saved: dict = {}  # path: what was there when it was saved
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

    def keep(self, path):
        self.saved[path] = list(self.features), dict(self.shapes), set(self.spent), dict(self.counts), list(self.hidden), dict(self.called)

    def restore(self, path, app):
        """As it is when the file is opened by another SolidWorks: what came after it was saved is gone."""
        features, shapes, spent, counts, hidden, called = self.saved[path]
        self.features, self.shapes, self.spent, self.counts = list(features), dict(shapes), set(spent), dict(counts)
        self.hidden, self.called, self.selection, self.app, self.path = list(hidden), dict(called), [], app, path
        self.SketchManager, self.FeatureManager = SketchManager(self), FeatureManager(self)
        if app.renames:
            self.called = {key: f'Body{k}' for k, key in enumerate(key for key in self.shapes if key not in self.spent)}

    def add(self, name, kind, **more):
        self.app.burn()
        self.counts[name] = self.counts.get(name, 0) + 1
        self.features.append(Feature(self, f'{name}{self.counts[name]}', kind, **more))
        return self.features[-1]

    def select(self, thing, append, mark):
        if not append:
            self.selection = []
        self.selection.append((thing, mark, None))
        return True

    def rebuild(self):
        self.shapes, self.spent = {}, set()
        for f in self.features:
            if f.kind == 'ProfileFeature' and f.specific is not self.SketchManager.ActiveSketch:
                f.specific.solve()
            elif f.make:
                self.work(f)

    def work(self, f):
        """Makes what one feature makes."""
        for k, shape in enumerate(f.make()):
            self.shapes[f, k] = shape
        self.spent |= set(f.uses)

    def bodies(self):
        return [Body(self, key) for key in self.shapes if key not in self.spent]

    # ---------------------------------------------------------- what the help pages list

    def GetPathName(self):
        return self.path or ''

    def GetNext(self):
        return self.app._next()

    def GetTitle(self):
        return self.path.rsplit('\\', 1)[-1] if self.path else f'Part{self.number}'

    def ActiveView(self):
        self.view = getattr(self, 'view', None) or View()
        return self.view

    def FirstFeature(self):
        return self.features[0]

    def FeatureByName(self, name):
        return next((f for f in self.features if f.Name == name and name not in self.app.loses), None)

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

    def InsertHelix(self, Reversed, Clockwised, Tapered, Outward, Helixdef, Height, Pitch, Revolution, TaperAngle, Startangle):
        """Stands on the circle of the sketch that is selected. Right-handed unless it is clockwise, seen from where it goes."""
        assert Helixdef == 0 and not (Tapered or Outward or Height or TaperAngle) and Pitch > 0 and Revolution > 0
        (ring, mark, _), = self.selection
        assert mark == 0 and ring.specific.segments[0].kind == 'circle'
        angle = -Startangle if self.app.contrary else Startangle
        clockwise = Clockwised != self.app.contrary

        def helix():
            (circle,), n = ring.specific.outline()
            go = ring.specific.plane.Transform.turn
            start = np.array(go[0]) * math.cos(angle) + np.array(go[1]) * math.sin(angle)
            return {'start': np.array(circle[1]) + circle[2] * start, 'centre': np.array(circle[1]), 'pitch': Pitch * MM, 'turns': Revolution,
                    'along': np.array(n) * (-1 if Reversed else 1),
                    'right': (not clockwise) != (self.app.contrary and Reversed)}
        self.add('Helix/Spiral', 'Helix', specific=helix)

    InsertHelix.gives_nothing = True

    def SketchAddConstraints(self, name):
        s, picked = self.SketchManager.ActiveSketch, [t for t, _, _ in self.selection]
        if isinstance(s, SpaceSketch):
            assert name == 'sgMERGEPOINTS' and len(picked) == 2
            return s.merge(*(p.k for p in picked))
        if name == 'sgFIXED':
            assert {p for p in picked if isinstance(p, SketchSegment)} == set(s.segments)
            for p in s.segments:
                p.fixed = True
            return s.solve()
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


class Component(Thing):
    writable = ('Transform2',)

    def __init__(self, doc, path, transform):
        self.doc, self.path, self.at = doc, path, transform

    @property
    def Transform2(self):
        return self.at

    @Transform2.setter
    def Transform2(self, transform):
        if not self.doc.app.contrary:
            self.at = transform

    def SetTransformAndSolve2(self, transform):
        self.at = transform
        return True

    def Select4(self, append, data, popup):
        assert not popup
        return self.doc.select(self, append, 0)


class AssemblyDoc(Thing):
    writable = ()

    def __init__(self, app):
        self.app, self.components, self.selection, self.fixed, self.path = app, [], [], [], None
        self.Extension, self.FeatureManager, self.SketchManager = Extension(self), FeatureManager(self), SketchManager(self)

    select, ActiveView = PartDoc.select, PartDoc.ActiveView
    GetTitle, GetPathName, GetNext = PartDoc.GetTitle, PartDoc.GetPathName, PartDoc.GetNext
    ClearSelection2, ShowNamedView2, ViewZoomtofit2 = PartDoc.ClearSelection2, PartDoc.ShowNamedView2, PartDoc.ViewZoomtofit2

    def AddComponents3(self, names, transforms, systems):
        assert len(transforms) == 16 * len(names) and len(systems) == len(names) and not any(systems)
        if 'AddComponents3' in self.app.refuse:
            return None
        self.app.burn()
        for k, name in enumerate(names):
            a = transforms[16 * k:16 * k + 16]
            assert a[12] == 1 and not any(a[13:])
            self.components.append(Component(self, self._there(name), MathTransform(np.reshape(a[:9], (3, 3)), a[9:12])))
        return self.components[-len(names):]

    def AddComponent5(self, name, option, config, use, which, x, y, z):
        self.components.append(Component(self, self._there(name), MathTransform(np.eye(3), (x, y, z))))
        return self.components[-1]

    def _there(self, name):
        assert name in self.app.opened, f'{name} is not open'
        return name

    def FixComponent(self):
        self.app.burn()
        self.fixed += [c for c, _, _ in self.selection]

    FixComponent.gives_nothing = True

    def leaves(self, turn=np.eye(3), move=np.zeros(3), above=()):
        """(file, turn, place in mm) of every part, through all the assemblies inside."""
        for c in self.components:
            own = c.Transform2
            t, m = own.turn @ turn, own.move @ turn + move
            inner = self.app.disk[c.path]
            if isinstance(inner, AssemblyDoc):
                yield from inner.leaves(t, m)
            else:
                yield c.path.rsplit('\\', 1)[-1], t, m * MM


class MathUtility(Thing):
    def CreateTransform(self, a):
        return MathTransform(np.reshape(a[:9], (3, 3)), a[9:12])


class Frame(Thing):
    def __init__(self):
        self.said = []

    def SetStatusBarText(self, text):
        self.said.append(text)

    SetStatusBarText.gives_nothing = True


class ProgressBar(Thing):
    def __init__(self, app):
        self.app, self.at, self.top, self.title = app, None, None, ''

    def Start(self, low, high, title):
        assert self.at is None and low == 0
        self.at, self.top, self.title = 0, high, title
        self.app.bars.append(self)
        return True

    def UpdateProgress(self, at):
        assert self.at is not None and self.at < at <= self.top
        self.at = at
        return 0

    def End(self):
        self.at = None
        return True


class Gone(Exception):
    """SolidWorks closed by itself, and the macro with it."""


class SolidWorks(Thing):
    """``kernel`` makes the bodies. ``contrary`` turns every direction the help pages leave open the other way, ``shy``
    refuses the easy ways to select things, ``silent`` names features that are made without being given back, and
    ``refuse`` calls that never work. Every volume is ``swollen`` by that factor, and ``faults`` are the features that show
    a warning or an error: {name: (number, only a warning)}. ``rough`` says how far off the quick measurement of a shape is:
    a share of its volume, and a way in mm. Each file that was ever opened keeps ``leak`` handles of Windows, ``made`` is how
    many were new before the run, and after ``patience`` of them SolidWorks is gone. ``stubborn`` says which lofts it
    does not make."""
    writable = ('CommandInProgress',)
    CommandInProgress = False

    def __init__(self, kernel, *, contrary=False, shy=False, casts=True, silent=(), refuse=(), language='en', template=8, unit=3,
                 same_names=False, most=10**6, awkward=None, swollen=1.0, faults=None, rough=None, leak=0, made=0, patience=10**6, stubborn=None,
                 fuse=None, renames=False, loses=()):
        self.kernel, self.contrary, self.shy, self.casts = kernel, contrary, shy, casts
        self.silent, self.refuse, self.template = set(silent), set(refuse), template
        self.same_names, self.most, self.awkward = same_names, most, awkward
        self.swollen, self.faults, self.rough = swollen, faults or {}, rough
        self.leak, self.made, self.patience, self.numbers = leak, made, patience, {}
        self.stubborn, self.says = stubborn, []
        self.closing = None  # what is called when a file is closed
        self.drew = None  # what is called when a sketch is opened or closed
        self.fuse = fuse  # after how many of its calls (sketches, features, files, pieces) SolidWorks closes by itself
        self.renames, self.loses = renames, loses  # bodies get new names when a file is opened, and features not found then
        self.toggles, self.unit = {10: True, 100: True}, unit
        self.names = {k: v for k, v in zip(('Front', 'Top', 'Right'), {
            'en': ('Front Plane', 'Top Plane', 'Right Plane'), 'de': ('Ebene vorne', 'Ebene oben', 'Ebene rechts')}[language])}
        self.doc = None
        self.SldWorks = self  # Application.SldWorks
        self.disk, self.opened, self.files, self.Frame, self.shown = {}, set(), {}, Frame(), True
        self.bars: list = []  # every progress bar that was shown
        self.macro = 'C:\\Parts\\part-solidworks.swb'

    def handles(self, kind):
        return 900 + self.leak * self.made if kind == 0 else 1200

    def roughly(self, kernel, shape, volume, middle):
        """What a body says of itself. SolidWorks 2027 was up to 0.06 % out on curved faces, and the same each time."""
        share, way = self.rough(kernel, shape, volume, middle) if self.rough else (0.0, (0.0, 0.0, 0.0))
        return volume * self.swollen * (1 + share), tuple(c + w for c, w in zip(middle, way))

    def keep(self, doc, path):
        if 'save' in self.refuse or path in self.refuse:
            return False
        self.disk[path] = None  # half written
        self.files[path] = []
        self.burn()
        doc.path, self.disk[path] = path, doc
        if isinstance(doc, PartDoc):
            self.opened.discard(next((p for p in self.opened if self.disk.get(p) is doc), None))
            doc.keep(path)
        self.opened.add(path)
        return True

    def burn(self):
        if self.fuse is not None:
            self.fuse -= 1
            if self.fuse < 0:
                raise Gone('SolidWorks has encountered a problem and needs to close.')

    @property
    def GetFirstDocument(self):
        self._walk = [self.disk[path] for path in sorted(self.opened)]
        return self._next()

    def _next(self):
        return self._walk.pop(0) if self._walk else None

    def CloseDoc(self, title):
        if self.closing:
            self.closing(title)
        self.opened -= {path for path in self.opened if path.endswith('\\' + title)}

    CloseDoc.gives_nothing = True

    def OpenDoc6(self, path, kind, options, config, errors, warnings):
        assert options == 1 and kind == (2 if path.endswith('.SLDASM') else 1)
        self.burn()
        doc = self.disk.get(path) if path in self.files or path.endswith('.SLDASM') else None
        if doc is not None:
            self.opened.add(path)
            if path in getattr(doc, 'saved', ()):
                doc.restore(path, self)
        return doc, (0, 0)

    OpenDoc6.outs = (4, 5)

    def GetOpenFileName(self, title, start, kinds, options, config, shown):
        return self.chosen, (0, '', '')

    GetOpenFileName.outs = (3, 4, 5)
    chosen = ''

    def DocumentVisible(self, visible, kind):
        self.shown = visible

    DocumentVisible.gives_nothing = True

    def GetUserProgressBar(self, bar):
        return True, (ProgressBar(self),)

    GetUserProgressBar.outs = (0,)

    def GetErrorMessages(self, texts, numbers, kinds):
        said, self.says = self.says, []
        return len(said), (said, [0] * len(said), [0] * len(said))

    GetErrorMessages.outs = (0, 1, 2)

    def GetMathUtility(self):
        return None if 'MathUtility' in self.refuse else MathUtility()

    def edge(self, body, own, face=False):
        kinds = (SelectableFace, Face) if face else (SelectableEdge, Edge)
        return kinds[0 if self.casts else 1](body, own)

    def stumbles(self, name):
        return name in self.refuse

    def GetUserPreferenceStringValue(self, which):
        return {self.template: 'C:\\Templates\\Part.PRTDOT', 9: 'C:\\Templates\\Assembly.asmdot'}.get(which, '')

    def GetUserPreferenceToggle(self, which):
        return self.toggles[which]

    def SetUserPreferenceToggle(self, which, on):
        self.toggles[which] = on

    def NewDocument(self, template, paper, width, height):
        self.burn()
        self.made += 1
        if self.made > self.patience:
            raise Gone('SolidWorks has encountered a problem and needs to close.')
        self.doc = (PartDoc if template.lower().endswith('.prtdot') else AssemblyDoc)(self)
        self.doc.number = self.made
        return self.doc

    def NewPart(self):
        if 'NewPart' in self.refuse:
            return None
        self.doc = PartDoc(self)
        return self.doc

    def GetCurrentMacroPathName(self):
        return self.macro

    def RevisionNumber(self):
        return '25.0.0'


# ------------------------------------------------------------------ a kernel of fixed points

def _flat(outline):
    """Corners along an outline, with each arc as 48 short chords and each curve as 16 from point to point."""
    out = []
    for side in outline:
        if side[0] == 'line':
            out.append(np.array(side[1]))
            continue
        if side[0] in ('curve', 'mirum'):  # as SolidWorks may draw it, and as Mirum does
            c = Curve(side[1:], natural=True) if side[0] == 'curve' else side[1]
            fine = 17 if side[0] == 'curve' else 101
            at = np.concatenate([np.linspace(a, b, fine)[:-1] for a, b in zip(c.t, c.t[1:])])
            line = c.at(at)
            if side[0] == 'mirum' and side[2]:
                out_ = np.cross(np.gradient(line, axis=0), side[3])
                line = line + side[2] * out_ / np.linalg.norm(out_, axis=1)[:, None]
            out += list(line)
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
                if side[0] == 'mirum':
                    continue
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

    def _again(self, shape, turned, by):
        """The same body somewhere else: as large as it was, and with its centre where that went."""
        by = np.asarray(by, float)
        made = Shape(lambda p: shape.inside((p - by) @ turned))
        volume, middle = self.measure(shape)
        made.held = volume, tuple(map(float, turned @ np.array(middle) + by))
        if hasattr(shape, 'furthest'):
            made.furthest = lambda way: turned @ shape.furthest(np.asarray(way) @ turned) + by
        return made

    def move(self, shape, by):
        return self._again(shape, np.eye(3), by)

    def turn(self, shape, axis, angle):
        x, y, z = axis
        k = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
        t = math.radians(angle)
        turned = np.eye(3) + math.sin(t) * k + (1 - math.cos(t)) * k @ k
        return self._again(shape, turned, (0.0, 0.0, 0.0))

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

    def tube(self, way, radius):
        def inside(p):
            hit = np.zeros(len(p), bool)
            for piece in way:
                if piece[0] == 'line':
                    a, d = np.array(piece[1]), np.array(piece[2]) - np.array(piece[1])
                    t = (p - a) @ d / (d @ d)
                    hit |= (t > 0) & (t < 1) & (np.linalg.norm(p - a - t[:, None] * d, axis=1) < radius)
                    continue
                c, x, y, sweep = arc_of(*piece[1:])
                r = np.linalg.norm(x)
                u, v = (p - c) @ x / r, (p - c) @ y / r
                off = np.linalg.norm(p - c - np.outer(u, x / r) - np.outer(v, y / r), axis=1)
                hit |= (np.arctan2(v, u) % (2 * math.pi) < sweep) & (np.hypot(np.hypot(u, v) - r, off) < radius)
            return hit
        return Shape(inside)

    def coil(self, outline, n, helix):
        """A screw motion of an outline that lies in a plane with the axis."""
        along, centre = helix['along'], helix['centre']
        out = helix['start'] - centre
        side = np.cross(along, out) * (1 if helix['right'] else -1)
        radius = np.linalg.norm(out)
        corners = _flat(outline) if outline[0][0] != 'circle' else np.array(
            [np.array(outline[0][1]) + outline[0][2] * (along * math.cos(t) + out / radius * math.sin(t)) for t in np.linspace(0, 2 * math.pi, 97)[:-1]])
        # What the sketch is to the start of the helix decides what it sweeps, wherever the sketch is.
        shown = np.stack([(corners - centre) @ along, (corners - centre) @ out / radius], axis=1)
        level = (helix['start'] - centre) @ along
        fits = abs(shown[:, 1].mean() - radius) < .7 * (np.ptp(shown[:, 1]) + 1e-9) and abs(shown[:, 0].mean() - level) < np.ptp(shown[:, 0])

        def inside(p):
            a, b, h = (p - centre) @ out / radius, (p - centre) @ side / radius, (p - centre) @ along
            hit, turn = np.zeros(len(p), bool), np.arctan2(b, a) % (2 * math.pi) / (2 * math.pi)
            for k in range(math.ceil(helix['turns'])):
                hit |= (turn + k < helix['turns']) & _within(shown, h - helix['pitch'] * (turn + k), np.hypot(a, b))
            return hit & fits

        def furthest(way):
            t = np.linspace(0, helix['turns'], int(360 * helix['turns']) + 1)[:, None, None]
            spin = out / radius * np.cos(2 * math.pi * t) + side / radius * np.sin(2 * math.pi * t)
            all_ = (centre + along * (shown[None, :, :1] + helix['pitch'] * t) + spin * shown[None, :, 1:]).reshape(-1, 3)
            return all_[np.argmax(all_ @ np.asarray(way))]
        made = Shape(inside)
        made.furthest = furthest
        return made

    def furthest(self, shape, way):
        return shape.furthest(way) if hasattr(shape, 'furthest') else None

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


def mimic(ir, *, kernel=None, seed=1, each=300, aside=0.0):
    """(kernel, {step: (volume, centre)}, {step: [shape]}) of a compiled design, made of sample points the way Mirum's own
    worker makes it of solids. With a ``kernel``, its points are used instead of new ones. Free curves are ``aside`` of
    where they belong, by so many mm."""
    from engineering.program import construct_geometry as G
    rng = np.random.default_rng(seed)
    sketches, clouds, order = {}, {}, []
    steps = ir['construction']['steps']

    def outline(name):
        s = sketches[name]
        out = []
        for side in s['segments']:
            if side['kind'] == 'circle':
                out.append(('circle', G.world(s, side['center']), side['radius']))
            elif 'points' in side:
                out.append(('mirum', Curve([G.world(s, p) for p in side['points']], side['kind'] == 'loop'), aside,
                            np.array(G.PLANE_FRAMES[s['plane']][2], float)))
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

    def places(a):
        """What a pattern or a move does to a point, once for each copy."""
        if 'by' in a:
            turns = [(r['items'][0]['text'], r['items'][1]['value']) for r in a['turn']['items']]
            return [(turns, tuple(q['value'] for q in a['by']['items']))]
        many = range(int(a['count']['value']))
        if a['arrangement']['text'] == 'linear':
            way = np.array(G.AXIS_VECTORS[a['direction']['text']])
            return [([], tuple(way * k * a['spacing']['value'])) for k in many]
        return [([(a['axis']['text'], k * a['step']['value'])], (0.0, 0.0, 0.0)) for k in many]

    def way(a):
        return G.pipe_way([tuple(q['value'] for q in p['items']) for p in a['points']['items']], a['bend']['value'])[0]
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
        elif op == 'coil':
            flat, t = spread(a['profile']['target']), rng.uniform(-.05, a['turns']['value'] + .05, each)
            hand, along = (1 if a['hand']['text'] == 'right' else -1), np.array(G.AXIS_VECTORS[a['axis']['text']])
            clouds[sid] = np.array([G.rotate(p, a['axis']['text'], hand * 360 * x) + along * a['pitch']['value'] * x
                                    for p, x in zip(flat, t)])
        elif op == 'pipe':
            rows, r = [], a['radius']['value']
            for piece in way(a):
                t = rng.uniform(0, 1, (each // 2, 1))
                if piece[0] == 'line':
                    on = np.array(piece[1]) + t * (np.array(piece[2]) - np.array(piece[1]))
                else:
                    c, x, y, sweep = arc_of(*piece[1:])
                    on = c + x * np.cos(t * sweep) + y * np.sin(t * sweep)
                rows.append(on + rng.uniform(-r, r, (each // 2, 3)))
            clouds[sid] = np.concatenate(rows)
        elif op == 'loft':
            clouds[sid] = np.concatenate([spread(r['target']) for r in a['profiles']['items']])
            clouds[sid] = clouds[sid][rng.permutation(len(clouds[sid]))][:each]
            n = np.array(outline(a['profiles']['items'][0]['target'])[1])
            levels = [sketches[r['target']]['offset'] for r in a['profiles']['items']]
            clouds[sid] += n * (rng.uniform(levels[0], levels[-1], (each, 1)) - clouds[sid] @ n[:, None])
        elif op in ('pattern', 'move'):
            few = clouds.get(a['target']['target'], np.zeros((0, 3)))[:60 if op == 'pattern' else each]
            clouds[sid] = np.concatenate([np.array([G.moved(*place, p) for p in few]).reshape(-1, 3) for place in places(a)])
        elif op in ('boolean', 'group'):
            held = [a['target'], a['tool']] if op == 'boolean' else a['solids']['items']
            clouds[sid] = np.concatenate([clouds.get(r['target'], np.zeros((0, 3))) for r in held])
            clouds[sid] = clouds[sid][rng.permutation(len(clouds[sid]))][:each]
        order.append(sid)
    kernel = kernel or Samples(np.concatenate(list(clouds.values())))
    shapes = {}
    for s in steps:
        sid, op, a = s['id'], s['operation'].split('.')[1], s['args']
        if op == 'extrude':
            o, n = outline(a['profile']['target'])
            shapes[sid] = [kernel.extrude(o, n, tuple(a['distance']['value'] * c for c in n))]
        elif op == 'revolve':
            o, n = outline(a['profile']['target'])
            shapes[sid] = [kernel.revolve(o, n, G.AXIS_VECTORS[a['axis']['text']], a['angle']['value'])]
        elif op == 'loft':
            shapes[sid] = [kernel.loft([outline(r['target']) for r in a['profiles']['items']])]
        elif op == 'coil':
            o, n = outline(a['profile']['target'])
            flat = sketches[a['profile']['target']]
            start = np.array(G.world(flat, G.profile_area_centroid(flat)[1] if 'points' not in flat['segments'][0] else flat['segments'][0]['start']))
            along = np.array(G.AXIS_VECTORS[a['axis']['text']])
            shapes[sid] = [kernel.coil(o, n, {'start': start, 'centre': along * (start @ along), 'pitch': a['pitch']['value'],
                                              'turns': a['turns']['value'], 'along': along, 'right': a['hand']['text'] == 'right'})]
        elif op == 'pipe':
            shapes[sid] = [kernel.tube(way(a), a['radius']['value'])]
            if a['hole']['value']:
                shapes[sid] = [kernel.combine('subtract', shapes[sid][0], [kernel.tube(way(a), a['hole']['value'])])]
        elif op in ('pattern', 'move'):
            shapes[sid] = []
            for turns, by in places(a):
                for shape in shapes[a['target']['target']]:
                    for axis, angle in turns:
                        shape = kernel.turn(shape, G.AXIS_VECTORS[axis], angle)
                    shapes[sid].append(kernel.move(shape, by))
        elif op == 'group':
            shapes[sid] = [shape for r in a['solids']['items'] for shape in shapes[r['target']]]
        elif op == 'boolean':
            shapes[sid] = [kernel.combine(a['operation']['text'], shapes[a['target']['target']][0], shapes[a['tool']['target']])]
        elif op in ('fillet', 'chamfer'):
            shapes[sid] = [Shape(shapes[a['target']['target']][0].inside)]
    measured = {}
    for sid, made in shapes.items():
        found = [kernel.measure(m) for m in made]
        volume = sum(v for v, _ in found)
        measured[sid] = volume, tuple(sum(v * c[k] for v, c in found) / max(volume, 1) for k in range(3))
    return kernel, measured, shapes
