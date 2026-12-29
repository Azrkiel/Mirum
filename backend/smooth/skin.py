"""A smooth body as CAD: one B-spline surface per side with continuous curvature, through every section.

OpenCASCADE's own smooth loft fits a surface near the sections and may swell past them (``docs/smooth-bodies.md`` has the
numbers). Here the surface is interpolated on a grid of the law's own points instead, with the end conditions that make the
two halves meet with the same slope and curvature.
"""
from __future__ import annotations

import cadquery as cq
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing, BRepBuilderAPI_Transform
from OCP.BRepLib import BRepLib
from OCP.Geom import Geom_BSplineSurface
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf
from OCP.ShapeFix import ShapeFix_Solid
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
from OCP.TopoDS import TopoDS
from scipy.interpolate import make_interp_spline

from .law import Body

ALONG, AROUND = 61, 25


def _spline(at: np.ndarray, values: np.ndarray, start: int, end: int):
    """Cubic through ``values`` along axis 0 with the ``start``/``end`` derivative (1 or 2) zero there."""
    zero = np.zeros(values.shape[1:])
    return make_interp_spline(at, values, k=3, bc_type=([(start, zero)], [(end, zero)]))


def control_net(body: Body, along: int = ALONG, around: int = AROUND):
    """(poles (nu, nv, 3), knots u, knots v) of the right side."""
    s, v = np.linspace(0, 1, along), np.linspace(0, 1, around)
    points = body.grid(along, around)
    # Around: the body goes on as its mirror image, so across the middle y is odd and x, z are even.
    turned = np.moveaxis(points, 1, 0)
    rows = [_spline(v, turned[..., k], *((2, 2) if k == 1 else (1, 1))) for k in range(3)]
    net = np.moveaxis(np.stack([r.c for r in rows], axis=-1), 1, 0)  # (along, nv, 3)
    # Along: past a rounded tip the surface goes on to the other side of it, so x is even there and y, z are odd.
    cols = [_spline(s, net[..., k], (1 if k == 0 and body.round_nose else 2), (1 if k == 0 and body.round_tail else 2)) for k in range(3)]
    poles = np.stack([c.c for c in cols], axis=-1)
    if body.round_nose:
        poles[0] = points[0, 0]
    if body.round_tail:
        poles[-1] = points[-1, 0]
    poles[:, 0, 1] = poles[:, -1, 1] = 0.0
    return poles, cols[0].t, rows[0].t


def _knots(t: np.ndarray):
    values, counts = np.unique(np.round(t, 12), return_counts=True)
    knots, mults = TColStd_Array1OfReal(1, len(values)), TColStd_Array1OfInteger(1, len(values))
    for k, (value, count) in enumerate(zip(values, counts), 1):
        knots.SetValue(k, float(value))
        mults.SetValue(k, int(count))
    return knots, mults


def surface(body: Body, along: int = ALONG, around: int = AROUND) -> Geom_BSplineSurface:
    poles, tu, tv = control_net(body, along, around)
    net = TColgp_Array2OfPnt(1, poles.shape[0], 1, poles.shape[1])
    for i in range(poles.shape[0]):
        for j in range(poles.shape[1]):
            net.SetValue(i + 1, j + 1, gp_Pnt(*map(float, poles[i, j])))
    (ku, mu), (kv, mv) = _knots(tu), _knots(tv)
    return Geom_BSplineSurface(net, ku, kv, mu, mv, 3, 3)


def _cap(face, x: float):
    """The flat face that closes an open end: the end curve of the right side and its mirror image."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeWire
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.BRep import BRep_Tool
    found, explorer = [], TopExp_Explorer(face, TopAbs_EDGE)
    while explorer.More():
        edge = TopoDS.Edge_s(explorer.Current())
        if not BRep_Tool.Degenerated_s(edge):
            box = cq.Edge(edge).Vertices()
            middle = cq.Edge(edge).positionAt(0.5)
            if abs(middle.x - x) < 1e-6 and all(abs(p.X - x) < 1e-6 for p in box):
                found.append(edge)
        explorer.Next()
    wire = BRepBuilderAPI_MakeWire(found[0], _mirrored(found[0]))
    return BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()


def _mirrored(shape):
    flip = gp_Trsf()
    flip.SetMirror(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 1, 0)))
    made = BRepBuilderAPI_Transform(shape, flip, True).Shape()
    from OCP.TopAbs import TopAbs_EDGE
    return TopoDS.Edge_s(made) if made.ShapeType() == TopAbs_EDGE else made


def solid(body: Body, along: int = ALONG, around: int = AROUND) -> cq.Solid:
    """The closed body, or ``ValueError``."""
    side = BRepBuilderAPI_MakeFace(surface(body, along, around), 1e-7).Face()
    sewing = BRepBuilderAPI_Sewing(1e-4)
    sewing.Add(side)
    sewing.Add(_mirrored(side))
    for flat, x in ((not body.round_nose, 0.0), (not body.round_tail, body.length)):
        if flat:
            sewing.Add(_cap(side, x))
    sewing.Perform()
    sewn = sewing.SewedShape()
    shells = cq.Shape.cast(sewn).Shells()
    if len(shells) != 1:
        raise ValueError('The skin of this body does not close')
    made = BRepBuilderAPI_MakeSolid(shells[0].wrapped).Solid()
    BRepLib.OrientClosedSolid_s(made)
    fix = ShapeFix_Solid(made)
    fix.Perform()
    out = cq.Shape.cast(fix.Solid())
    if not out.isValid() or out.Volume() <= 0:
        raise ValueError('The skin of this body is not a valid solid')
    return out.Solids()[0]
