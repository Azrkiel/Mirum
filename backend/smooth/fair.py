"""A loft that goes through its outlines and does not swell between them.

Each outline is a closed row of lines and arcs in parallel planes, as Reverie's sketches are. OpenCASCADE's smooth loft
passes near the outlines and swings past them in between; here every point of the skin follows a curve with continuous
curvature that is held between its neighbours. Corners that an outline has stay corners along the whole body. An end outline
that is tiny beside its neighbour closes the body to a rounded tip instead of a sharp one.

Numpy, scipy and OCP. Units: millimetres.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.interpolate import CubicSpline, PchipInterpolator, make_interp_spline

SWING = 0.002  # of the whole change: how far a curve may pass its neighbours
TIP = 0.12  # an end outline smaller than this part of the next one is a tip
SMOOTH = math.cos(math.radians(2.0))  # two pieces of an outline that meet flatter than this have no corner
ALONG = 49


def _pieces(segments: list[dict]) -> list:
    """Each piece of an outline as (length, point at a fraction, direction at the start, direction at the end)."""
    out = []
    for seg in segments:
        if seg['kind'] == 'line':
            a, b = np.array(seg['start'], float), np.array(seg['end'], float)
            d = (b - a) / np.linalg.norm(b - a)
            out.append((float(np.linalg.norm(b - a)), lambda t, a=a, b=b: a + np.outer(t, b - a), d, d))
            continue
        if seg['kind'] == 'circle':
            c, r, start, turn = np.array(seg['center'], float), float(seg['radius']), 0.0, 2 * math.pi
        else:
            a, m, b = (np.array(seg[k], float) for k in ('start', 'via', 'end'))
            c = _middle(a, m, b)
            r = float(np.linalg.norm(a - c))
            start = math.atan2(*(a - c)[::-1])
            to = [(math.atan2(*(p - c)[::-1]) - start) % (2 * math.pi) for p in (m, b)]
            turn = to[1] if to[0] < to[1] else to[1] - 2 * math.pi
        way = math.copysign(1.0, turn)

        def at(t, c=c, r=r, start=start, turn=turn):
            angle = start + turn * np.asarray(t)
            return np.stack([c[0] + r * np.cos(angle), c[1] + r * np.sin(angle)], axis=-1)

        def heading(angle, way=way):
            return np.array([-math.sin(angle), math.cos(angle)]) * way
        out.append((abs(turn) * r, at, heading(start), heading(start + turn)))
    return out


def _middle(a, m, b):
    """The centre of the circle through three points."""
    d = 2 * (a[0] * (m[1] - b[1]) + m[0] * (b[1] - a[1]) + b[0] * (a[1] - m[1]))
    sa, sm, sb = a @ a, m @ m, b @ b
    return np.array([sa * (m[1] - b[1]) + sm * (b[1] - a[1]) + sb * (a[1] - m[1]), sa * (b[0] - m[0]) + sm * (a[0] - b[0]) + sb * (m[0] - a[0])]) / d


def _turns(pieces) -> list[bool]:
    """Whether there is a corner at the start of each piece."""
    return [bool(pieces[k - 1][3] @ piece[2] < SMOOTH) for k, piece in enumerate(pieces)]


def _walk(pieces, count: int) -> np.ndarray:
    """``count`` points evenly spaced along a run of pieces, both ends included."""
    lengths = np.array([p[0] for p in pieces])
    edges = np.concatenate([[0], np.cumsum(lengths)])
    want = np.linspace(0, edges[-1], count)
    which = np.clip(np.searchsorted(edges, want, side='right') - 1, 0, len(pieces) - 1)
    out = np.empty((count, 2))
    for k, piece in enumerate(pieces):
        here = which == k
        if here.any():
            out[here] = piece[1]((want[here] - edges[k]) / lengths[k])
    return out


def _between(s, y, d, c, q):
    """The piecewise quintic with values ``y``, slopes ``d`` and second derivatives ``c`` at ``s``, read at ``q``. Twice continuously differentiable."""
    k = np.clip(np.searchsorted(s, q, side='right') - 1, 0, len(s) - 2)
    h = (s[k + 1] - s[k]).reshape(-1, *[1] * (y.ndim - 1))
    t = ((q - s[k]).reshape(h.shape)) / h
    rise = y[k + 1] - y[k]
    a, b = h * d[k], h * d[k + 1]
    e, f = h * h * c[k] / 2, h * h * c[k + 1] / 2
    return y[k] + t * (a + t * (e + t * ((10 * rise - 6 * a - 4 * b - 3 * e + f) + t * ((-15 * rise + 8 * a + 7 * b + 3 * e - 2 * f) + t * (6 * rise - 3 * (a + b) - e + f)))))


def hold(s: np.ndarray, values: np.ndarray, at: np.ndarray) -> np.ndarray:
    """Curves through ``values`` (outlines first) read at ``at``: twice continuously differentiable. Where nothing swings they are the
    natural cubic spline. Where one swings past its neighbours, slope and curvature at the ends of that stretch are drawn back,
    for all curves alike, towards those of a curve that only rises or only falls between two outlines."""
    free, calm = CubicSpline(s, values, axis=0, bc_type='natural'), PchipInterpolator(s, values, axis=0)(s, 1)
    slope, bend = free(s, 1), free(s, 2)
    allowed = SWING * np.maximum(np.ptp(values, axis=0), 1e-9 + 0.02 * np.ptp(values))
    kept = np.ones(len(s))
    shape = (-1, *[1] * (values.ndim - 1))
    for turn in range(14):
        w = kept.reshape(shape)
        d, c = w * slope + (1 - w) * calm, w * bend
        swings = np.zeros(len(s), bool)
        for k in range(len(s) - 1):
            seen = _between(s, values, d, c, s[k] + (s[k + 1] - s[k]) * np.linspace(0.02, 0.98, 25))
            low, high = np.minimum(values[k], values[k + 1]), np.maximum(values[k], values[k + 1])
            if (seen > high + allowed).any() or (seen < low - allowed).any():
                swings[k:k + 2] = True
        if not swings.any():
            break
        kept[swings] *= 0.7 if turn < 12 else 0
    return _between(s, values, d, c, at)


def _size(points: np.ndarray) -> float:
    return float(np.ptp(points, axis=0).max())


def skins(outlines: list[list[dict]], places: list[float]) -> tuple[list[np.ndarray], bool]:
    """(grids of points, whether the one grid closes on itself). Each grid is ``(along, around, 3)`` with x, y in the outlines' plane and z along."""
    pieces = [_pieces(o) for o in outlines]
    if len({len(p) for p in pieces}) != 1:
        raise ValueError('the outlines need the same number of pieces')
    corners = [any(turn) for turn in zip(*[_turns(p) for p in pieces])]
    count = len(corners)
    if any(corners):
        first = corners.index(True)
        order = [(first + k) % count for k in range(count)]
        runs, now = [], []
        for k in order:
            if corners[k] and now:
                runs.append(now)
                now = []
            now.append(k)
        runs.append(now)
    else:
        runs = [list(range(count))]
    z = np.array(places, float)
    rows = [[_walk([p[k] for k in run], 9 + 8 * min(len(run), 6) if any(corners) else 49) for p in pieces] for run in runs]
    sizes = [max(_size(run[k]) for run in rows) for k in range(len(z))]
    tips = sizes[0] < TIP * sizes[1], sizes[-1] < TIP * sizes[-2]
    span = z[-1] - z[0]
    t = np.clip((z - z[0]) / span, 0, 1)
    if tips == (True, True):
        s, back = np.arccos(1 - 2 * t) / np.pi, lambda q: (1 - np.cos(np.pi * q)) / 2
    elif tips[0]:
        s, back = np.arccos(1 - t) * 2 / np.pi, lambda q: 1 - np.cos(np.pi * q / 2)
    elif tips[1]:
        s, back = np.arcsin(t) * 2 / np.pi, lambda q: np.sin(np.pi * q / 2)
    else:
        s, back = t, lambda q: q
    along = np.linspace(0, 1, max(ALONG, 8 * len(z) + 1))
    # keep the asked places among the rows, so that the skin holds the outlines themselves and not a point beside them
    along = np.unique(np.concatenate([along[np.abs(along[:, None] - s[None]).min(axis=1) > 0.3 / len(along)], s]))
    grids = []
    for run in rows:
        flat = hold(s, np.stack(run), along)
        grids.append(np.concatenate([flat, np.broadcast_to((z[0] + span * back(along))[:, None, None], (*flat.shape[:2], 1))], axis=-1))
    return grids, not any(corners)


def _surface(points: np.ndarray, closed: bool):
    from OCP.Geom import Geom_BSplineSurface
    from OCP.gp import gp_Pnt
    from OCP.TColgp import TColgp_Array2OfPnt
    from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal

    def through(values, at, ends=None):
        zero = np.zeros(values.shape[1:])
        kinds = ([(2, zero)], [(2, zero)]) if ends is None else ([(1, ends)], [(1, ends)])
        return make_interp_spline(at, values, k=3, bc_type=kinds)
    around = np.linspace(0, 1, points.shape[1])
    turned = np.moveaxis(points, 1, 0)
    ends = None
    if closed:  # the slope where the skin meets itself, from the curve that goes round and round
        turned[-1] = turned[0]
        ends = CubicSpline(around, turned, axis=0, bc_type='periodic')(0.0, 1)
    ring = through(turned, around, ends)
    chord = np.concatenate([[0], np.cumsum(np.sqrt(((np.diff(points, axis=0)) ** 2).sum(axis=-1)).mean(axis=1))])
    line = through(np.moveaxis(ring.c, 1, 0), chord / chord[-1])
    poles = line.c
    if closed:
        poles[:, -1] = poles[:, 0]
    net = TColgp_Array2OfPnt(1, poles.shape[0], 1, poles.shape[1])
    for i in range(poles.shape[0]):
        for j in range(poles.shape[1]):
            net.SetValue(i + 1, j + 1, gp_Pnt(*map(float, poles[i, j])))

    def knots(values):
        found, counts = np.unique(np.round(values, 12), return_counts=True)
        a, b = TColStd_Array1OfReal(1, len(found)), TColStd_Array1OfInteger(1, len(found))
        for k, (v, c) in enumerate(zip(found, counts), 1):
            a.SetValue(k, float(v))
            b.SetValue(k, int(c))
        return a, b
    (ku, mu), (kv, mv) = knots(line.t), knots(ring.t)
    return Geom_BSplineSurface(net, ku, kv, mu, mv, 3, 3)


def loft(outlines: list[list[dict]], places: list[float], world) -> 'object':
    """The solid (a ``TopoDS_Solid``). ``world(place, (u, v))`` puts a point of an outline into space."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_MakeWire, BRepBuilderAPI_Sewing
    from OCP.BRepLib import BRepLib
    from OCP.ShapeFix import ShapeFix_Solid
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_SHELL
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_ListOfShape
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    grids, closed = skins(outlines, places)
    frame = np.array([world(0.0, (0.0, 0.0)), world(0.0, (1.0, 0.0)), world(0.0, (0.0, 1.0)), world(1.0, (0.0, 0.0))], float)
    turn = frame[1:] - frame[0]
    sewing = BRepBuilderAPI_Sewing(1e-4)
    ends = [TopTools_ListOfShape(), TopTools_ListOfShape()]
    lift = turn[2] / np.linalg.norm(turn[2])
    for grid in grids:
        face = BRepBuilderAPI_MakeFace(_surface(grid @ turn + frame[0], closed), 1e-7).Face()
        sewing.Add(face)
        walk = TopExp_Explorer(face, TopAbs_EDGE)
        while walk.More():
            edge = TopoDS.Edge_s(walk.Current())
            walk.Next()
            if BRep_Tool.Degenerated_s(edge):
                continue
            curve = BRepAdaptor_Curve(edge)
            a, b = curve.FirstParameter(), curve.LastParameter()
            high = [np.dot([p.X(), p.Y(), p.Z()] - frame[0], lift) for p in (curve.Value(a + (b - a) * f) for f in (0, .3, .7, 1))]
            for which, place in enumerate((places[0], places[-1])):
                if max(abs(h - place) for h in high) < 1e-6:
                    ends[which].Append(edge)
    for edges in ends:
        wire = BRepBuilderAPI_MakeWire()
        wire.Add(edges)
        if not wire.IsDone():
            raise ValueError('an end of the loft does not close')
        cap = BRepBuilderAPI_MakeFace(wire.Wire(), True)
        if not cap.IsDone():
            raise ValueError('an end of the loft is not flat')
        sewing.Add(cap.Face())
    sewing.Perform()
    shells = TopExp_Explorer(sewing.SewedShape(), TopAbs_SHELL)
    if not shells.More():
        raise ValueError('the skin of the loft does not close')
    made = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(shells.Current())).Solid()
    BRepLib.OrientClosedSolid_s(made)
    fix = ShapeFix_Solid(made)
    fix.Perform()
    return fix.Solid()
