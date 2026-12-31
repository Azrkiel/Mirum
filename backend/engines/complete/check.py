"""Do parts run into each other? Asked of meshes, for thousands of parts at many angles of the shaft.

Every kind of part is one closed mesh, not further than ``CHORD`` from the exact part. Two parts are compared by points on the skin of each, not more than ``step`` apart, and how deep they lie in the
other one. What lies deeper than the two meshes can be wrong by is a collision; what lies less deep only touches, as a screw touches what it holds. The same two kinds in the same position to each other are compared once."""
from __future__ import annotations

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
        clean.SetAbsoluteTolerance(1e-6)
        clean.Update()
        self.body = clean.GetOutput()
        p = vtk_to_numpy(self.body.GetPoints().GetData())
        t = vtk_to_numpy(self.body.GetPolys().GetData()).reshape(-1, 4)[:, 1:]
        self.box = p.min(0), p.max(0)
        self.corners = np.array([[self.box[(c >> k) & 1][k] for k in range(3)] for c in range(8)])
        self.p, self.t = p, t
        q = _skin(p, t, step)
        self.cell = max((self.box[1] - self.box[0]).max() / 40, 2.0)  # points stand sorted by cells, so that those near another part are found at once
        i = ((q - self.box[0]) / self.cell).astype(int)
        self.n = i.max(0) + 1
        i = (i[:, 0] * self.n[1] + i[:, 1]) * self.n[2] + i[:, 2]
        self.points = q[np.argsort(i, kind='stable')]
        self.first = np.concatenate([[0], np.cumsum(np.bincount(i, minlength=int(np.prod(self.n))))])
        self._field = None

    def within(self, lo, hi) -> np.ndarray:
        """Points of the skin in the cells that a box touches."""
        a = np.maximum(np.floor((lo - self.box[0]) / self.cell), 0).astype(int)
        b = np.minimum(np.floor((hi - self.box[0]) / self.cell), self.n - 1).astype(int)
        if (b < a).any():
            return self.points[:0]
        if (a == 0).all() and (b == self.n - 1).all():
            return self.points
        x, y = np.meshgrid(np.arange(a[0], b[0] + 1), np.arange(a[1], b[1] + 1), indexing='ij')
        row = ((x * self.n[1] + y) * self.n[2]).ravel()
        i, j = self.first[row + a[2]], self.first[row + b[2] + 1]
        w = j > i
        return np.concatenate([self.points[u:v] for u, v in zip(i[w], j[w])]) if w.any() else self.points[:0]

    def depth(self, q) -> np.ndarray:
        """How deep points lie in the part, below 0 outside."""
        import vtk
        from vtk.util.numpy_support import numpy_to_vtk, vtk_to_numpy
        if self._field is None:
            self._field = vtk.vtkImplicitPolyDataDistance()
            self._field.SetInput(self.body)
        out = vtk.vtkDoubleArray()
        src = numpy_to_vtk(np.ascontiguousarray(q, dtype=float), deep=0)
        self._field.EvaluateFunction(src, out)
        return -vtk_to_numpy(out)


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
        """The deepest that ``a`` and ``b`` lie in each other."""
        if a > b:
            a, b, ma, mb = b, a, mb, ma
        rel = np.linalg.inv(mb) @ ma
        key = a, b, np.round(rel[:3], 4).tobytes()
        if key not in self.known:
            A, B = self.kinds[a], self.kinds[b]
            best = Hit(a, b, -np.inf, (0, 0, 0), 0)
            for X, Y, m in ((A, B, rel), (B, A, np.linalg.inv(rel))):
                c = _apply(np.linalg.inv(m), Y.corners)
                q = _apply(m, X.within(c.min(0) - room, c.max(0) + room))
                w = ((q >= Y.box[0] - room - 0.01) & (q <= Y.box[1] + room + 0.01)).all(1)
                if not w.any():
                    continue
                q = q[w]
                d = Y.depth(q)
                k = int(np.argmax(d))
                if d[k] > best.depth:
                    here = q[k] if Y is B else _apply(rel, q[k][None])[0]
                    best = Hit(a, b, float(d[k]), tuple(np.round(here, 2)), int((d > DEEP).sum()))
                else:
                    best.points += int((d > DEEP).sum())
            self.known[key] = best
        return self.known[key]
