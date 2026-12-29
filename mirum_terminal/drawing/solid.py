"""Reads a solid into plain numbers: its faces, how they meet, and what is seen of it from a side.

The only module here that talks to the CAD kernel. Everything a drawing says is worked out from these numbers.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import cached_property

import numpy as np

NEAR = 1e-4  # mm; the kernel's own noise stays far below it, and no machine works to it
ANGLE = 1e-4  # rad


class CannotDraw(Exception):
    """No drawing of this shape, in words for the person who asked for it."""


@dataclass
class Face:
    kind: str  # plane, cylinder, cone, torus, sphere or other
    n: np.ndarray  # a plane's outward normal, or the axis of the others
    p: np.ndarray  # a point of the plane, or the centre
    r: float = 0.0  # radius; the large one of a torus, the one at ``p`` of a cone
    r2: float = 0.0  # small radius of a torus
    slope: float = 0.0  # half angle of a cone
    convex: bool = True  # the material is on the axis side
    sweep: float = 0.0  # angle covered around the axis
    area: float = 0.0
    low: np.ndarray = None
    high: np.ndarray = None
    mid: np.ndarray = None  # a point of the face itself


@dataclass
class Joint:
    """An edge where two faces meet."""
    faces: tuple
    smooth: bool
    kind: str  # line, circle or other
    ends: tuple
    centre: np.ndarray = None
    r: float = 0.0
    n: np.ndarray = None  # direction of a line, axis of a circle
    closed: bool = False
    edge: object = field(default=None, repr=False)
    turn: float = 0.0  # how much the surface turns there


@dataclass
class Solid:
    shape: object = field(repr=False)
    faces: list = field(repr=False)
    joints: list = field(repr=False)
    edges: list = field(repr=False)
    low: np.ndarray = None
    high: np.ndarray = None
    volume: float = 0.0

    @cached_property
    def mesh(self) -> 'Mesh':
        return Mesh(self.shape, float(np.linalg.norm(self.high - self.low)))


def _xyz(p) -> np.ndarray:
    return np.array([p.X(), p.Y(), p.Z()])


def _explore(shape, what, cast):
    from OCP.TopExp import TopExp_Explorer
    walk, out = TopExp_Explorer(shape, what), []
    while walk.More():
        out.append(cast(walk.Current()))
        walk.Next()
    return out


def load(path):
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise CannotDraw('The STEP file is damaged or cannot be opened.')
    reader.TransferRoots()
    return reader.OneShape()


def solids(shape) -> list:
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopoDS import TopoDS
    return [] if shape is None or shape.IsNull() else _explore(shape, TopAbs_SOLID, TopoDS.Solid_s)


def box(shape):
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box
    around = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, around, False, False)
    b = around.Get()
    return np.array(b[:3]), np.array(b[3:])


def _normal(face, u, v):
    """(point, outward normal) of a face at its surface parameters."""
    from OCP.BRepGProp import BRepGProp_Face
    from OCP.gp import gp_Pnt, gp_Vec
    p, n = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face).Normal(u, v, p, n)
    length = n.Magnitude()
    return _xyz(p), _xyz(n) / length if length > 1e-12 else np.zeros(3)


def _face(face) -> Face:
    from OCP.BRep import BRep_Tool
    from OCP.GeomLib import GeomLib_IsPlanarSurface
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus
    from OCP.GProp import GProp_GProps
    s = BRepAdaptor_Surface(face)
    kind = s.GetType()
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    mid, normal = _normal(face, (u0 + u1) / 2, (v0 + v1) / 2)
    amount = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, amount)
    low, high = box(face)
    common = dict(area=abs(amount.Mass()), low=low, high=high, mid=mid, sweep=u1 - u0)
    if kind == GeomAbs_Plane:
        return Face('plane', normal, mid, **common)
    if kind == GeomAbs_Cylinder:
        c = s.Cylinder()
        found = Face('cylinder', _xyz(c.Axis().Direction()), _xyz(c.Axis().Location()), c.Radius(), **common)
    elif kind == GeomAbs_Cone:
        c = s.Cone()
        found = Face('cone', _xyz(c.Axis().Direction()), _xyz(c.Axis().Location()), c.RefRadius(),
                     slope=c.SemiAngle(), **common)
    elif kind == GeomAbs_Torus:
        c = s.Torus()
        found = Face('torus', _xyz(c.Axis().Direction()), _xyz(c.Axis().Location()), c.MajorRadius(),
                     r2=c.MinorRadius(), **common)
        around = (mid - found.p) - found.n * np.dot(mid - found.p, found.n)
        found.convex = bool(np.dot(normal, mid - found.p - around / np.linalg.norm(around) * found.r) > 0)
        return found
    elif kind == GeomAbs_Sphere:
        c = s.Sphere()
        found = Face('sphere', _xyz(c.Position().Direction()), _xyz(c.Location()), c.Radius(), **common)
        found.convex = bool(np.dot(normal, mid - found.p) > 0)
        return found
    else:
        flat = GeomLib_IsPlanarSurface(BRep_Tool.Surface_s(face), 1e-5)  # a ruled loft between straight lines is one
        return Face('plane' if flat.IsPlanar() else 'other', normal, mid, **common)
    away = mid - found.p
    found.convex = bool(np.dot(normal, away - found.n * np.dot(away, found.n)) > 0)
    return found


def _joints(shape, faces) -> list:
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepGProp import BRepGProp_Face
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line
    from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape, TopTools_IndexedMapOfShape
    index, shared = TopTools_IndexedMapOfShape(), TopTools_IndexedDataMapOfShapeListOfShape()
    for f in faces:
        index.Add(f)
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, shared)

    def normal_at(edge, face, t):
        curve = BRep_Tool.CurveOnSurface_s(edge, face, 0.0, 0.0)
        if curve is None:
            return None
        uv, p, n = gp_Pnt2d(), gp_Pnt(), gp_Vec()
        curve.D0(t, uv)
        BRepGProp_Face(face).Normal(uv.X(), uv.Y(), p, n)
        return _xyz(n) / n.Magnitude() if n.Magnitude() > 1e-12 else None
    out = []
    for i in range(1, shared.Extent() + 1):
        edge = TopoDS.Edge_s(shared.FindKey(i))
        beside = list(dict.fromkeys(index.FindIndex(f) - 1 for f in shared.FindFromIndex(i)))
        if BRep_Tool.Degenerated_s(edge) or len(beside) != 2:
            continue  # the seam of a cylinder has one face twice, and is not a corner of the part
        curve = BRepAdaptor_Curve(edge)
        t0, t1 = curve.FirstParameter(), curve.LastParameter()
        ends = _xyz(curve.Value(t0)), _xyz(curve.Value(t1))
        normals = [normal_at(edge, faces[b], t0 + (t1 - t0) * 0.37) for b in beside]
        turn = math.acos(max(-1.0, min(1.0, float(np.dot(*normals))))) if all(n is not None for n in normals) else math.pi
        joint = Joint(tuple(beside), turn < 2e-3, 'other', ends, closed=bool(np.linalg.norm(ends[0] - ends[1]) < NEAR),
                      edge=edge, turn=turn)
        if curve.GetType() == GeomAbs_Line:
            joint.kind, joint.n = 'line', _xyz(curve.Line().Direction())
        elif curve.GetType() == GeomAbs_Circle:
            c = curve.Circle()
            joint.kind, joint.centre, joint.r, joint.n = 'circle', _xyz(c.Location()), c.Radius(), _xyz(c.Axis().Direction())
        out.append(joint)
    return out


def _turned_to_axes(shape, faces):
    """``shape`` turned so that its main directions are X, Y and Z, when its own axes are others."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Trsf
    weight: list = []
    for f in faces:
        if f.kind == 'other':
            continue
        for w in weight:
            if abs(abs(np.dot(w[0], f.n)) - 1) < ANGLE**2 * 5:
                w[1] += f.area
                break
        else:
            weight.append([f.n / np.linalg.norm(f.n), f.area])
    aligned = sum(a for n, a in weight if max(abs(n)) > 1 - 1e-8)
    if not weight or aligned >= 0.5 * sum(a for _, a in weight):
        return shape
    weight.sort(key=lambda w: -w[1])
    z = weight[0][0]
    x = next((n for n, _ in weight[1:] if abs(np.dot(n, z)) < ANGLE), None)
    if x is None:
        x = np.cross(z, np.eye(3)[int(np.argmin(abs(z)))])
    turn = gp_Trsf()
    turn.SetTransformation(gp_Ax3(gp_Pnt(0, 0, 0), gp_Dir(*map(float, z)), gp_Dir(*map(float, x))))
    return BRepBuilderAPI_Transform(shape, turn, True).Shape()


def read(shape) -> Solid:
    """The one solid in ``shape``, with faces that lie on the same surface joined."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS
    found = solids(shape)
    if len(found) != 1:
        raise CannotDraw('The file holds no solid part.' if not found else
                         f'The file holds {len(found)} parts. A drawing for making is of one part.')

    def faces_of(s):
        return _explore(s, TopAbs_FACE, TopoDS.Face_s)
    join = ShapeUpgrade_UnifySameDomain(found[0], True, True, False)
    join.Build()
    clean = solids(join.Shape())
    solid = clean[0] if len(clean) == 1 else found[0]
    turned = solids(_turned_to_axes(solid, [_face(f) for f in faces_of(solid)]))
    solid = turned[0]
    shapes = faces_of(solid)
    amount = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid, amount)
    low, high = box(solid)
    faces, joints = [_face(f) for f in shapes], _joints(solid, shapes)
    return Solid(solid, faces, joints, _shown(joints, [f.kind for f in faces]), low, high, abs(amount.Mass()))


# ------------------------------------------------------------------ what is seen from a side

@dataclass
class Line:
    """One edge as it is drawn, in the view's own millimetres. A circle or arc has ``centre``, a curve its points."""
    points: np.ndarray
    hidden: bool = False
    smooth: bool = False
    centre: np.ndarray = None
    r: float = 0.0
    sweep: tuple = ()  # start and end angle of an arc, counterclockwise; empty for a full circle


class Mesh:
    """The part's surface as triangles, to tell which edges are behind it."""
    CELLS = 48
    CLOSED = False  # whole solids: what one hides is behind the side of it that faces the eye, and the rest need not be asked

    def __init__(self, shape, size: float, cells: int | None = None):
        from OCP.BRep import BRep_Tool
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
        from OCP.TopLoc import TopLoc_Location
        from OCP.TopoDS import TopoDS
        self.off = max(size / 4000, 0.002)
        if cells:  # how finely the page is divided to find what is in front. It changes the time and not the answer
            self.CELLS = cells
        BRepMesh_IncrementalMesh(shape, self.off, False, 0.1, False)
        faces = _explore(shape, TopAbs_FACE, TopoDS.Face_s)
        kinds = [_face(f).kind for f in faces]
        self.plain = [f for f, kind in zip(faces, kinds) if kind != 'other'] if is_sculpted(kinds) else None
        rows = []
        for face in faces:
            place = TopLoc_Location()
            mesh = BRep_Tool.Triangulation_s(face, place)
            if mesh is None:
                continue
            at = place.Transformation()
            points = np.array([_xyz(mesh.Node(i).Transformed(at)) for i in range(1, mesh.NbNodes() + 1)])
            corners = np.array([mesh.Triangle(i).Get() for i in range(1, mesh.NbTriangles() + 1)]) - 1
            rows.append(points[corners[:, ::-1] if face.Orientation() == TopAbs_REVERSED else corners])  # all turned outwards
        self.triangles = np.concatenate(rows) if rows else np.zeros((0, 3, 3))

    def seen_from(self, right, up):
        """A function from points of space to whether nothing of the part is in front of them."""
        toward = np.cross(right, up)
        t = np.stack([self.triangles @ right, self.triangles @ up, self.triangles @ toward], axis=-1)
        a, u, v = t[:, 0], t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
        twice = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
        flat = twice > 1e-9 if self.CLOSED else np.abs(twice) > 1e-9
        a, u, v, twice, t = a[flat], u[flat], v[flat], twice[flat], t[flat]
        low = t[:, :, :2].min(axis=(0, 1)) if len(t) else np.zeros(2)
        step = (np.ptp(t[:, :, :2].reshape(-1, 2), axis=0) if len(t) else np.ones(2)) / self.CELLS + 1e-9
        first = np.floor((t[:, :, :2].min(axis=1) - low) / step).astype(int).clip(0, self.CELLS)
        last = np.floor((t[:, :, :2].max(axis=1) - low) / step).astype(int).clip(0, self.CELLS)
        wide = last - first + 1
        many = wide[:, 0] * wide[:, 1]
        who = np.repeat(np.arange(len(t)), many)  # every triangle once for each cell that it reaches
        nth = np.arange(len(who)) - np.repeat(np.cumsum(many) - many, many)
        spot = (first[who, 0] + nth % wide[who, 0]) * (self.CELLS + 1) + first[who, 1] + nth // wide[who, 0]
        order = np.argsort(spot, kind='stable')
        names, starts = np.unique(spot[order], return_index=True)
        cells = {divmod(int(n), self.CELLS + 1): ids for n, ids in zip(names, np.split(who[order], starts[1:]))}
        inside = 1e-6 + self.off / 2  # a point on the rim of a face is not behind it

        ready: dict = {}

        def cell_of(cell):
            if cell not in ready:
                k = cells[cell]
                height = np.abs(twice[k]) / np.stack([  # each weight times the height over its side is a distance in mm
                    np.linalg.norm(v[k, :2], axis=1), np.linalg.norm(u[k, :2], axis=1),
                    np.linalg.norm(u[k, :2] - v[k, :2], axis=1)])
                ready[cell] = a[k], u[k], v[k], twice[k], height
            return ready[cell]

        def seen(points):
            q = np.stack([points @ right, points @ up, points @ toward], axis=-1)
            out = np.ones(len(q), bool)
            spots = np.floor((q[:, :2] - low) / step).astype(int)
            order = np.lexsort(spots.T)
            edges = np.flatnonzero(np.any(np.diff(spots[order], axis=0), axis=1)) + 1
            for ids in np.split(order, edges):
                cell = tuple(spots[ids[0]].tolist())
                if cell not in cells:
                    continue
                ca, cu, cv, ct, height = cell_of(cell)
                dx, dy = q[ids, 0][:, None] - ca[:, 0], q[ids, 1][:, None] - ca[:, 1]
                s = (dx * cv[:, 1] - dy * cv[:, 0]) / ct
                r = (cu[:, 0] * dy - cu[:, 1] * dx) / ct
                within = np.minimum(np.minimum(s * height[0], r * height[1]), (1 - s - r) * height[2]) > -1e-9
                front = ca[:, 2] + s * cu[:, 2] + r * cv[:, 2] - q[ids, 2][:, None] > 4 * self.off + 1e-6
                out[ids] = ~np.any(within & front, axis=1)
            return out

        def robust(points):
            """Seen when it is seen from beside it too: a wall that stands exactly in line hides nothing."""
            answer = seen(points)
            for dx, dy in ((1, .37), (-1, -.37), (.37, -1), (-.37, 1)):
                if answer.all():
                    break
                rest = np.flatnonzero(~answer)
                answer[rest] |= seen(points[rest] + (dx * right + dy * up) * inside * 2)
            return answer
        return robust

    @classmethod
    def of(cls, triangles, off: float, cells: int | None = None) -> 'Mesh':
        """One of triangles that are there already, such as those of parts put in their places."""
        out = cls.__new__(cls)
        out.triangles, out.off, out.plain, out.CLOSED = triangles, off, None, True
        if cells:
            out.CELLS = cells
        return out

    def rim(self, right, up, clear_of=None) -> list:
        """The outline of the part against the light, as chains of points on the page. For free-form skins: their
        strips have no edge where they turn away from the eye. ``clear_of`` says which points of space nothing else hides."""
        toward = np.cross(right, up)
        corners, names = np.unique(self.triangles.reshape(-1, 3).round(5), axis=0, return_inverse=True)
        tri = names.reshape(-1, 3)
        normal = np.cross(corners[tri[:, 1]] - corners[tri[:, 0]], corners[tri[:, 2]] - corners[tri[:, 0]])
        faces = normal @ toward > 1e-4 * np.linalg.norm(normal, axis=1)  # and not one seen from its side, give or take rounding
        pairs = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
        side = np.tile(faces, 3)
        _, which, count = np.unique(np.sort(pairs, axis=1), axis=0, return_inverse=True, return_counts=True)
        front = np.bincount(which.reshape(-1), weights=side)
        turning = np.flatnonzero((front > 0) & (front < count))
        first = np.full(len(count), -1)
        first[which.reshape(-1)] = np.arange(len(pairs))
        flat = np.stack([corners @ right, corners @ up], axis=1)
        a, b = (flat[pairs[first[turning], k]] for k in (0, 1))
        long = np.linalg.norm(b - a, axis=1)
        kept = long > 1e-4
        a, b, long = a[kept], b[kept], long[kept]
        across = np.stack([a[:, 1] - b[:, 1], b[:, 0] - a[:, 0]], axis=1) / long[:, None] * self.off * 4
        behind = float((corners @ toward).min()) - 1
        clear = self.seen_from(right, up)

        def bare(p):
            return clear(p[:, :1] * right + p[:, 1:] * up + behind * toward)
        rim = bare((a + b) / 2 + across) != bare((a + b) / 2 - across)
        if clear_of is not None and len(rim):
            rim &= clear_of(((corners[pairs[first[turning], 0]] + corners[pairs[first[turning], 1]]) / 2)[kept])
        return _chains(a[rim], b[rim], self.off * 8)


def _chains(a, b, near: float) -> list:
    """Short pieces joined end to end into long rows of points, without the points that a straight line needs not."""
    ends: dict = {}
    place: dict = {}  # cell -> the first point there; a point next to one that is held is taken for the same

    def name(p):
        x, y = (int(v) for v in np.floor(p / near))
        for cell in ((x + i, y + j) for i in (0, -1, 1) for j in (0, -1, 1)):
            if cell in place and np.hypot(*(place[cell] - p)) < near:
                return cell
        place[x, y] = p
        return x, y
    names = [name(p) for p in np.concatenate([a, b])]
    links = sorted({tuple(sorted(pair)) for pair in zip(names[:len(a)], names[len(a):]) if pair[0] != pair[1]})
    for p, q in links:
        ends.setdefault(p, set()).add(q)
        ends.setdefault(q, set()).add(p)
    out = []
    for start in sorted(ends, key=lambda p: (len(ends[p]) == 2, p)):  # loose ends first, then the closed rows
        while ends[start]:
            row = [start]
            while ends[row[-1]]:
                following = min(ends[row[-1]])
                ends[row[-1]].discard(following)
                ends[following].discard(row[-1])
                row.append(following)
            out.append(_thin(np.array([place[p] for p in row]), near / 2))
    return out


def _thin(points, near: float):
    """Without the points closer than ``near`` to the straight line between their neighbours (Douglas-Peucker)."""
    keep, todo = {0, len(points) - 1}, [(0, len(points) - 1)]
    while todo:
        i, j = todo.pop()
        if j - i < 2:
            continue
        d, rest = points[j] - points[i], points[i + 1:j] - points[i]
        reach = np.linalg.norm(d)
        away = np.abs(rest[:, 0] * d[1] - rest[:, 1] * d[0]) / reach if reach > 1e-9 else np.linalg.norm(rest, axis=1)
        k = int(np.argmax(away)) + i + 1
        if away[k - i - 1] > near:
            keep.add(k)
            todo += [(i, k), (k, j)]
    return points[sorted(keep)]


SOFT = math.radians(12)  # curved bodies come as narrow strips; an edge between two that turns less is not a corner


def edges_of(shape) -> list:
    """(edge, whether the surface runs on smoothly across it) for every edge that a drawing shows."""
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS
    faces = _explore(shape, TopAbs_FACE, TopoDS.Face_s)
    return _shown(_joints(shape, faces), [_face(f).kind for f in faces])


def _shown(joints: list, kinds: list) -> list:
    sculpted = is_sculpted(kinds)
    soft = 3 * SOFT if sculpted else SOFT
    return [(j.edge, j.smooth) for j in joints if not (not j.smooth and j.turn < soft and (
        sculpted or any(kinds[f] == 'other' for f in j.faces))) and not (j.smooth and sculpted)]


def is_sculpted(kinds: list) -> bool:
    """Whether the part is mostly free-form skin. Its sizes live in the model, not in edges that can be measured."""
    return kinds.count('other') > 40


def project(shape, mesh: Mesh, edges: list, right, up) -> list:
    """The edges of ``shape`` drawn on the plane of ``right`` and ``up``, exactly, with the hidden ones marked."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepLib import BRepLib
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from OCP.HLRAlgo import HLRAlgo_Projector
    from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape, HLRBRep_TypeOfResultingEdge
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopoDS import TopoDS
    right, up = np.asarray(right, float), np.asarray(up, float)
    toward = np.cross(right, up)  # from the part to the eye
    work = HLRBRep_Algo()
    if mesh.plain is None:
        work.Add(shape)
    for face in mesh.plain or ():  # only the outlines of the bores and such: those of the skin come from the mesh
        work.Add(face)
    work.Projector(HLRAlgo_Projector(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(*map(float, toward)), gp_Dir(*map(float, right)))))
    work.Update()  # without Hide(): on crossing bores seen from the side that step takes a minute
    get, seen = HLRBRep_HLRToShape(work), mesh.seen_from(right, up)
    size = float(np.linalg.norm(np.ptp(mesh.triangles.reshape(-1, 3), axis=0)))
    curves = [(BRepAdaptor_Curve(edge), smooth) for edge, smooth in edges]
    outline = get.CompoundOfEdges(HLRBRep_TypeOfResultingEdge.HLRBRep_OutLine, True, True)
    if outline is not None and not outline.IsNull():
        BRepLib.BuildCurves3d_s(outline)
        found = [BRepAdaptor_Curve(e) for e in _explore(outline, TopAbs_EDGE, TopoDS.Edge_s)]
        curves += [(c, False) for c in found if not _strays(c, shape, size)]
    rim = [Line(points) for points in mesh.rim(right, up)] if mesh.plain is not None else []
    if not curves:
        return rim

    def at(curve, ts):
        return [_xyz(curve.Value(float(t))) for t in ts]
    samples, rows = [], []  # every curve's sample points in one go: asking edge by edge is ten times slower
    for curve, _ in curves:
        t0, t1 = curve.FirstParameter(), curve.LastParameter()
        rough = np.array(at(curve, np.linspace(t0, t1, 9)))
        count = int(np.clip(np.linalg.norm(np.diff(rough, axis=0), axis=1).sum() / size * 250, 6, 250))
        ts = np.linspace(t0, t1, count + 1)
        rows.append((ts[1:] + ts[:-1]) / 2)
        samples += at(curve, rows[-1])
    states = np.split(seen(np.array(samples)), np.cumsum([len(ts) for ts in rows])[:-1])
    changes = [(k, ts[i], ts[i + 1], state[i]) for k, (ts, state) in enumerate(zip(rows, states))
               for i in np.flatnonzero(state[1:] != state[:-1])]
    if changes:
        low, high = (np.array([c[n] for c in changes]) for n in (1, 2))
        for _ in range(18):
            middle = (low + high) / 2
            same = seen(np.array([at(curves[c[0]][0], [t])[0] for c, t in zip(changes, middle)])) == [c[3] for c in changes]
            low, high = np.where(same, middle, low), np.where(same, high, middle)
        changes = [(c[0], t) for c, t in zip(changes, (low + high) / 2)]
    out = []
    for k, (curve, smooth) in enumerate(curves):
        cuts = [curve.FirstParameter(), *(t for c, t in changes if c == k), curve.LastParameter()]
        for i, (a, b) in enumerate(zip(cuts[:-1], cuts[1:])):
            visible = bool(states[k][0]) != bool(i % 2)
            out += flat_edge(curve, a, b, not visible, smooth, lambda p: (float(p @ right), float(p @ up)))
    return _once([line for line in out if not (line.smooth and line.hidden)] + rim)


def _strays(curve, shape, size: float) -> bool:
    """Whether an outline that the kernel found on a freely curved skin shoots off it and back: the points it goes through are
    right, the curve it lays through them is not."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.GeomAbs import GeomAbs_BSplineCurve
    from OCP.gp import gp_Pnt
    if curve.GetType() != GeomAbs_BSplineCurve:
        return False
    points = np.array([_xyz(curve.Value(float(t))) for t in np.linspace(curve.FirstParameter(), curve.LastParameter(), 97)])
    steps = np.linalg.norm(np.diff(points, axis=0), axis=1)
    if steps.max() <= max(5 * float(np.median(steps)), NEAR):
        return False
    worst = points[int(np.argmax(np.linalg.norm(points - (points[0] + points[-1]) / 2, axis=1)))]
    away = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float, worst))).Vertex(), shape)
    return bool(away.IsDone() and away.Value() > 2e-3 * size)


def _as_circle(points):
    """(centre, radius, sweep) when a curve looks like a circle or an arc from here: a hole through a round wall does."""
    a, b, c = points[0], points[len(points) // 3], points[2 * len(points) // 3]
    twice = 2 * ((b - a)[0] * (c - a)[1] - (b - a)[1] * (c - a)[0])
    size = float(np.max(np.linalg.norm(points - a, axis=1)))
    if abs(twice) < 1e-3 * size * size or size < 0.01:
        return None
    u, v = b - a, c - a
    centre = a + np.array([v[1] * (u @ u) - u[1] * (v @ v), u[0] * (v @ v) - v[0] * (u @ u)]) / twice
    away = np.linalg.norm(points - centre, axis=1)
    if np.ptp(away) > 2e-4 * max(1.0, size) or away[0] > 20 * size:
        return None
    if np.linalg.norm(points[0] - points[-1]) < NEAR:
        return centre, float(away.mean()), ()
    turned = np.unwrap(np.arctan2(points[:, 1] - centre[1], points[:, 0] - centre[0]))
    first, last = sorted((float(turned[0]), float(turned[-1])))
    if last - first < 0.05:
        return None
    start = first % (2 * math.pi)
    return centre, float(away.mean()), (start, start + last - first)


def flat_edge(curve, t0, t1, hidden, smooth, place) -> list:
    """One curve between two of its parameters as it is drawn. ``place`` puts a point of space on the page."""
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line
    a, b = (np.array(place(_xyz(curve.Value(t)))) for t in (t0, t1))
    if curve.GetType() == GeomAbs_Line:
        return [Line(np.array([a, b]), hidden, smooth)] if np.linalg.norm(a - b) > NEAR else []
    if curve.GetType() == GeomAbs_Circle:
        c = curve.Circle()
        if (t1 - t0) * c.Radius() < NEAR:
            return []
        centre, steps = np.array(place(_xyz(c.Location()))), max(8, int((t1 - t0) / 0.08))
    else:
        centre, steps = None, 48
    points = np.array([place(_xyz(curve.Value(t0 + (t1 - t0) * k / steps))) for k in range(steps + 1)])
    if centre is not None and np.all(np.abs(np.linalg.norm(points - centre, axis=1) - c.Radius()) < 1e-6 * max(1, c.Radius())):
        angles = [math.atan2(*(q - centre)[::-1]) for q in (points[0], points[1], points[-1])]
        sweep = ()
        if t1 - t0 < 2 * math.pi - 1e-6:
            turn = (angles[1] - angles[0] + math.pi) % (2 * math.pi) - math.pi
            first = (angles[0] if turn > 0 else angles[2]) % (2 * math.pi)
            sweep = (first, first + (t1 - t0))
        return [Line(points, hidden, smooth, centre, c.Radius(), sweep)]
    if np.linalg.norm(np.diff(points, axis=0), axis=1).sum() < NEAR:
        return []
    if centre is None and (round_ := _as_circle(points)) is not None:
        return [Line(points, hidden, smooth, *round_)]
    far = points[int(np.argmax(np.linalg.norm(points - points[0], axis=1)))] - points[0]
    if (reach := np.linalg.norm(far)) > NEAR:  # a curve seen from its side is a straight line
        across = far / reach
        if np.max(np.abs((points - points[0]) @ np.array([-across[1], across[0]]))) < NEAR:
            along = (points - points[0]) @ across
            points = np.array([points[0] + across * along.min(), points[0] + across * along.max()])
    return [Line(points, hidden, smooth)]


def _once(lines: list) -> list:
    """Without the parts of straight lines that lie on each other, and with a seen line winning over a hidden one."""
    groups: dict = {}
    out = []
    for line in lines:
        if len(line.points) != 2 or line.centre is not None:
            out.append(line)
            continue
        a, b = line.points
        d = (b - a) / np.linalg.norm(b - a)
        if d[0] < -1e-9 or (abs(d[0]) <= 1e-9 and d[1] < 0):
            d = -d
        away = float(d[0] * a[1] - d[1] * a[0])
        key = (round(math.atan2(d[1], d[0]), 5), round(away, 3))
        for other in [(key[0], round(key[1] + s, 3)) for s in (0, -0.001, 0.001)]:
            if other in groups:
                key = other
                break
        groups.setdefault(key, (d, away, []))[2].append((sorted((float(a @ d), float(b @ d))), line))
    for d, away, held in groups.values():
        taken: list = []
        across = np.array([-d[1], d[0]])
        for rank in (lambda s: not s.hidden and not s.smooth, lambda s: s.smooth and not s.hidden, lambda s: s.hidden):
            spans = sorted(span for span, line in held if rank(line))
            merged: list = []
            for low, high in spans:
                if merged and low <= merged[-1][1] + NEAR:
                    merged[-1][1] = max(merged[-1][1], high)
                else:
                    merged.append([low, high])
            fresh = []
            for low, high in merged:
                cuts = [[low, high]]
                for t0, t1 in taken:
                    cuts = [c for lo, hi in cuts for c in ([lo, min(hi, t0)], [max(lo, t1), hi]) if c[1] - c[0] > NEAR]
                fresh += cuts
            sample = next((line for _, line in held if rank(line)), None)
            out += [Line(np.array([d * lo + across * away, d * hi + across * away]), sample.hidden, sample.smooth)
                    for lo, hi in fresh]
            taken += merged
    seen_arcs = [a for a in out if a.centre is not None and not a.hidden]
    return [a for a in out if not (a.centre is not None and a.hidden and any(
        np.linalg.norm(a.centre - s.centre) < NEAR and abs(a.r - s.r) < NEAR and _covers(s.sweep, a.sweep)
        for s in seen_arcs))]


def _covers(outer: tuple, inner: tuple) -> bool:
    if not outer:
        return True
    if not inner:
        return False
    start = (inner[0] - outer[0] + 1e-6) % (2 * math.pi)
    return start + (inner[1] - inner[0]) <= outer[1] - outer[0] + 1e-5


def cut(shape, axis: int, at: float, toward: int):
    """(what is left when everything on the ``toward`` side of the plane is taken away, its cut faces as loops of
    3D points)."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS
    low, high = box(shape)
    margin = float(np.max(high - low)) + 1
    a, b = low - margin, high + margin
    if toward > 0:
        b[axis] = at
    else:
        a[axis] = at
    keep = BRepAlgoAPI_Common(shape, BRepPrimAPI_MakeBox(gp_Pnt(*map(float, a)), gp_Pnt(*map(float, b))).Shape())
    rest = keep.Shape() if keep.IsDone() else None
    if rest is None or not _explore(rest, TopAbs_FACE, TopoDS.Face_s):  # the kernel can fail on a freely curved skin without saying so
        raise CannotDraw('The section could not be cut.')
    caps = []
    for f in _explore(rest, TopAbs_FACE, TopoDS.Face_s):
        found = _face(f)
        if found.kind == 'plane' and abs(abs(found.n[axis]) - 1) < 1e-9 and abs(found.p[axis] - at) < 1e-6 \
                and found.n[axis] * toward > 0:
            caps.append(f)
    return rest, caps


def loops(face, right, up) -> list:
    """The outline of a flat face as closed rows of points on the page, for hatching."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopoDS import TopoDS

    def place(p):
        return float(p @ right), float(p @ up)
    out = []
    for edge in _explore(face, TopAbs_EDGE, TopoDS.Edge_s):
        curve = BRepAdaptor_Curve(edge)
        out += [line.points for line in flat_edge(curve, curve.FirstParameter(), curve.LastParameter(), False, False, place)]
    return out
