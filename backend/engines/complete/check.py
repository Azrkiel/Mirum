"""Do parts run into each other? Asked of meshes, for thousands of parts at many angles of the shaft.

Every kind of part is one closed mesh, not further than ``CHORD`` from the exact part (``mirum_terminal.mesh``; the tolerance of CadQuery's own ``tessellate`` is not in millimetres). Two parts are compared by points on the skin of each, not more than ``step`` apart, and how deep they lie in the
other one. What lies deeper than the two meshes can be wrong by is a collision; what lies less deep only touches, as a screw touches what it holds. The same two kinds in the same position to each other are compared once."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

CHORD = 0.05
DEEP = 0.1  # mm: twice the error of a mesh


@dataclass
class Hit:
    a: str
    b: str
    depth: float  # mm, below 0 when they are free of each other: then the smallest distance found
    at: tuple  # in the frame of b
    points: int


class Kind:
    """The mesh of a part with points on its skin."""

    def __init__(self, name, points, faces, step=1.0):
        import vtk
        from vtk.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray, vtk_to_numpy
        self.name = name
        body = vtk.vtkPolyData()
        v = vtk.vtkPoints()
        v.SetDataTypeToDouble()
        v.SetData(numpy_to_vtk(np.ascontiguousarray(points, dtype=float), deep=1))
        body.SetPoints(v)
        cells = vtk.vtkCellArray()
        cells.SetCells(len(faces), numpy_to_vtkIdTypeArray(np.hstack([np.full((len(faces), 1), 3), faces]).astype('i8').ravel(), deep=1))
        body.SetPolys(cells)
        clean = vtk.vtkCleanPolyData()
        clean.SetInputData(body)
        clean.ToleranceIsAbsoluteOn()
        clean.SetAbsoluteTolerance(1e-5)
        clean.Update()
        self.body = clean.GetOutput()
        p = vtk_to_numpy(self.body.GetPoints().GetData())
        t = vtk_to_numpy(self.body.GetPolys().GetData()).reshape(-1, 4)[:, 1:]
        self.box = p.min(0), p.max(0)
        self.corners = np.array([[self.box[(c >> k) & 1][k] for k in range(3)] for c in range(8)])
        self.p, self.t = p, t
        # points stand sorted by small cells, and these by big ones, so that those near another part are found at once
        q = _skin(p, t, step)
        self.small = min(max((self.box[1] - self.box[0]).max() / 25, 1.0), 4.0)
        self.big = self.small * 5
        i = ((q - self.box[0]) / self.small).astype(int)
        j = i // 5
        i -= j * 5
        self.n = j.max(0) + 1
        j = (j[:, 0] * self.n[1] + j[:, 1]) * self.n[2] + j[:, 2]
        key = j * 125 + i[:, 0] * 25 + i[:, 1] * 5 + i[:, 2]
        order = np.argsort(key, kind='stable')
        self.points, key = q[order], key[order]
        self.start = np.concatenate([[0], np.flatnonzero(np.diff(key)) + 1, [len(key)]])  # of every small cell among the points
        self.first = np.concatenate([[0], np.cumsum(np.bincount(key[self.start[:-1]] // 125, minlength=int(np.prod(self.n))))])  # of every big cell among the small ones
        self.lead = self.points[self.start[:-1]]
        far = np.linalg.norm(self.points - np.repeat(self.lead, np.diff(self.start), axis=0), axis=1)
        self.reach = np.maximum.reduceat(far, self.start[:-1])
        self._field = self._cast = None

    def within(self, lo, hi) -> np.ndarray:
        """Numbers of the small cells in the big ones that a box touches."""
        a = np.maximum(np.floor((lo - self.box[0]) / self.big), 0).astype(int)
        b = np.minimum(np.floor((hi - self.box[0]) / self.big), self.n - 1).astype(int)
        if (b < a).any():
            return np.zeros(0, int)
        x, y = np.meshgrid(np.arange(a[0], b[0] + 1), np.arange(a[1], b[1] + 1), indexing='ij')
        row = ((x * self.n[1] + y) * self.n[2]).ravel()
        return _runs(self.first[row + a[2]], self.first[row + b[2] + 1])

    def depth(self, q) -> np.ndarray:
        """How deep points lie in the part, below 0 outside."""
        import vtk
        from vtk.util.numpy_support import numpy_to_vtk, vtk_to_numpy
        if self._field is None:
            self._field = vtk.vtkImplicitPolyDataDistance()
            self._field.SetInput(self.body)
        out = vtk.vtkDoubleArray()
        q = np.ascontiguousarray(q, dtype=float)
        self._field.EvaluateFunction(numpy_to_vtk(q, deep=0), out)
        d = -vtk_to_numpy(out)
        k = np.flatnonzero(d > 0.02)  # its sign is wrong here and there beside needles of the mesh, so what is said to lie inside is counted
        if len(k):
            d[k] = np.where(self.inside(q[k]), d[k], -d[k])
        return d

    def inside(self, q) -> np.ndarray:
        """Whether a line from each point goes out through an odd number of triangles."""
        if self._cast is None:
            self._cast = _Cast(self.p, self.t)
        return self._cast.odd(q)


WAY = np.linalg.qr(np.array([[0.5377, 1.8339, -2.2588], [0.8622, 0.3188, -1.3077], [-0.4336, 0.3426, 3.5784]]))[0]  # a frame that nothing drawn is in line with


class _Cast:
    """Triangles seen along one slanted way, sorted into the squares of a grid across it."""

    def __init__(self, p, t):
        v = p @ WAY
        self.a, self.b, self.c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
        lo, hi = np.minimum(np.minimum(self.a, self.b), self.c), np.maximum(np.maximum(self.a, self.b), self.c)
        self.top = hi[:, 2]
        self.low = v[:, :2].min(0) - 1e-6
        size = v[:, :2].max(0) - self.low
        self.n = int(min(max(math.sqrt(len(t)) * 0.7, 4), 160))
        self.cell = size.max() / self.n + 1e-9
        i, j = ((lo[:, :2] - self.low) / self.cell).astype(int), ((hi[:, :2] - self.low) / self.cell).astype(int)
        w = j - i + 1
        tri = np.repeat(np.arange(len(t)), w[:, 0] * w[:, 1])
        k = _runs(np.zeros(len(t), int), w[:, 0] * w[:, 1])
        cell = (i[tri, 0] + k // w[tri, 1]) * self.n + i[tri, 1] + k % w[tri, 1]
        order = np.argsort(cell, kind='stable')
        self.tri = tri[order]
        self.first = np.concatenate([[0], np.cumsum(np.bincount(cell, minlength=self.n * self.n))])

    def odd(self, q) -> np.ndarray:
        q = q @ WAY
        g = np.floor((q[:, :2] - self.low) / self.cell).astype(int)
        inside = ((g >= 0) & (g < self.n)).all(1)
        out = np.zeros(len(q), bool)
        who = np.flatnonzero(inside)
        for part in np.array_split(who, max(1, len(who) // 50000)):
            c = g[part, 0] * self.n + g[part, 1]
            i, j = self.first[c], self.first[c + 1]
            pt = np.repeat(part, j - i)
            tri = self.tri[_runs(i, j)]
            w = self.top[tri] > q[pt, 2]
            pt, tri = pt[w], tri[w]
            a, b, c = self.a[tri], self.b[tri], self.c[tri]
            x = q[pt]

            def side(u, v):
                # the same edge gives the same number, with the other sign, from the triangle beside it
                swap = (u[:, 0] > v[:, 0]) | ((u[:, 0] == v[:, 0]) & (u[:, 1] > v[:, 1]))
                l, h = np.where(swap[:, None], v, u), np.where(swap[:, None], u, v)
                s = (h[:, 0] - l[:, 0]) * (x[:, 1] - l[:, 1]) - (h[:, 1] - l[:, 1]) * (x[:, 0] - l[:, 0])
                return (s > 0) ^ swap, np.where(swap, -s, s)
            (p1, e1), (p2, e2), (p3, e3) = side(a, b), side(b, c), side(c, a)
            hit = (p1 == p2) & (p2 == p3)
            pt = pt[hit]
            e1, e2, e3 = e1[hit], e2[hit], e3[hit]
            total = e1 + e2 + e3
            z = (e2 * a[hit, 2] + e3 * b[hit, 2] + e1 * c[hit, 2]) / np.where(total == 0, 1, total)
            out ^= (np.bincount(pt[z > x[hit, 2]], minlength=len(q)) % 2).astype(bool)
        return out


def _skin(p, t, step) -> np.ndarray:
    """Corners of the mesh and points on its triangles, in rows not more than ``step`` apart."""
    a, b, c = p[t[:, 0]], p[t[:, 1]], p[t[:, 2]]
    side = np.stack([np.linalg.norm(b - a, axis=1), np.linalg.norm(c - b, axis=1), np.linalg.norm(a - c, axis=1)])
    k = side.argmax(0)
    long = side.max(0)
    w = long > step
    if not w.any():
        return p
    q = np.stack([a, b, c])[:, w]
    k, i = k[w], np.arange(w.sum())
    a, b, c, long = q[k, i], q[(k + 1) % 3, i], q[(k + 2) % 3, i], long[w]  # a to b is the longest side
    high = np.linalg.norm(np.cross(b - a, c - a), axis=1) / long
    rows = np.maximum(1, np.ceil(high / step)).astype(int)
    tri = np.repeat(i, rows)
    r = (np.arange(len(tri)) - np.repeat(np.cumsum(rows) - rows, rows)) / rows[tri]
    n = np.maximum(1, np.ceil(long[tri] * (1 - r) / step)).astype(int) + 1
    row = np.repeat(np.arange(len(tri)), n)
    f = (np.arange(len(row)) - np.repeat(np.cumsum(n) - n, n)) / (n[row] - 1)
    tri, r = tri[row], r[row][:, None]
    f = f[:, None]
    e = (a[tri] * (1 - f) + b[tri] * f) * (1 - r) + c[tri] * r
    return np.vstack([p, e])


def _runs(i, j) -> np.ndarray:
    """i[0], i[0] + 1, ... j[0] - 1, i[1], ..."""
    n = j - i
    i, n = i[n > 0], n[n > 0]
    return np.repeat(i - (np.cumsum(n) - n), n) + np.arange(n.sum()) if len(n) else np.zeros(0, int)


def _apply(m, q):
    return q @ m[:3, :3].T + m[:3, 3]


def near(boxes, room=0.0, moved=None) -> np.ndarray:
    """Pairs of boxes (n x 6: lowest, highest) that come closer than ``room``. With ``moved`` only pairs with at least one of these."""
    n = len(boxes)
    lo, hi = boxes[:, :3] - room / 2, boxes[:, 3:] + room / 2
    order = np.argsort(lo[:, 2])
    out = []
    z = lo[order, 2]
    for k in range(n):
        i = order[k]
        last = np.searchsorted(z, hi[i, 2], 'right')
        js = order[k + 1:last]
        ok = (lo[js] <= hi[i]).all(1) & (hi[js] >= lo[i]).all(1)
        if moved is not None and not moved[i]:
            ok &= moved[js]
        js = js[ok]
        if len(js):
            out.append(np.stack([np.minimum(i, js), np.maximum(i, js)], 1))
    return np.vstack(out) if out else np.zeros((0, 2), int)


class Check:
    def __init__(self, kinds: dict):
        self.kinds = kinds
        self.known: dict = {}

    def boxes(self, leaves) -> np.ndarray:
        """Boxes of leaves [(kind, frame)], exact to the mesh for turned parts too when the box would grow much."""
        out = np.zeros((len(leaves), 6))
        for i, (k, m) in enumerate(leaves):
            q = _apply(m, self.kinds[k].p if len(self.kinds[k].p) < 20000 else self.kinds[k].corners)
            out[i] = [*q.min(0), *q.max(0)]
        return out

    def pair(self, a, ma, b, mb, room=0.0) -> Hit:
        """The deepest that ``a`` and ``b`` lie in each other, or the smallest distance as far as it is below ``room``."""
        if a > b:
            a, b, ma, mb = b, a, mb, ma
        rel = np.linalg.inv(mb) @ ma
        key = a, b, np.round(rel[:3], 4).tobytes()
        if key not in self.known:
            A, B = self.kinds[a], self.kinds[b]
            best = Hit(a, b, -np.inf, (0, 0, 0), 0)
            back = np.linalg.inv(rel)
            for X, Y, m, n in ((A, B, rel, back), (B, A, back, rel)):
                c = _apply(n, Y.corners)
                cells = X.within(c.min(0) - room - 0.01, c.max(0) + room + 0.01)
                if not len(cells):
                    continue
                q, r = _apply(m, X.lead[cells]), X.reach[cells]
                w = ((q >= Y.box[0] - room - 0.01 - r[:, None]) & (q <= Y.box[1] + room + 0.01 + r[:, None])).all(1)
                if not w.any():
                    continue
                cells, q, r = cells[w], q[w], r[w]
                d = Y.depth(q)
                least = max(best.depth, float(d.max()), -room - 0.01)
                more = cells[d + r > least]  # no point of the other cells can lie deeper
                if len(more):
                    q = np.vstack([q, _apply(m, X.points[_runs(X.start[more], X.start[more + 1])])])
                    d = np.concatenate([d, Y.depth(q[len(d):])])
                k = int(np.argmax(d))
                if d[k] > best.depth:
                    here = q[k] if Y is B else _apply(rel, q[k][None])[0]
                    best = Hit(a, b, float(d[k]), tuple(np.round(here, 2)), int((d > DEEP).sum()))
            self.known[key] = best
        return self.known[key]


def common(a: str, b: str, rel) -> float:
    """mm3 that two exact parts share: files of the kernel, ``rel`` puts the first into the frame of the second. For the few pairs about which the meshes are too coarse to tell."""
    from engineering.program.assembly_build import _overlap
    from OCP.BRep import BRep_Builder
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Trsf
    from OCP.TopoDS import TopoDS_Shape
    shapes = []
    for f in (a, b):
        s = TopoDS_Shape()
        BRepTools.Read_s(s, f, BRep_Builder())
        shapes.append(s)
    t = gp_Trsf()
    u, _, v = np.linalg.svd(rel[:3, :3])
    r = u @ v
    t.SetValues(*[float(x) for row in range(3) for x in (*r[row], rel[row, 3])])
    return _overlap(BRepBuilderAPI_Transform(shapes[0], t, True).Shape(), shapes[1])
