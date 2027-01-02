"""Simple solids that every part of the car is made of. Millimetres."""
from __future__ import annotations

import cadquery as cq
import numpy as np
from OCP.StdFail import StdFail_NotDone


def vec(p):
    return cq.Vector(*(float(x) for x in p))


def rod(a, b, radius, inner=0.0) -> cq.Shape:
    """A round bar or tube from a to b."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    way = b - a
    long = float(np.linalg.norm(way))
    whole = cq.Solid.makeCylinder(float(radius), long, vec(a), vec(way))
    return whole.cut(cq.Solid.makeCylinder(float(inner), long * 1.02, vec(a - way * 0.01), vec(way))) if inner > 0 else whole


def ball(p, radius) -> cq.Shape:
    return cq.Solid.makeSphere(float(radius), vec(p), vec((0, 0, 1)), -90, 90, 360)


def box(x, y, z, round_=0.0) -> cq.Shape:
    """Between two values along each axis."""
    (x0, x1), (y0, y1), (z0, z1) = (sorted(map(float, q)) for q in (x, y, z))
    w = cq.Workplane('XY').box(x1 - x0, y1 - y0, z1 - z0).translate(((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2))
    if round_ > 0:
        w = w.edges().fillet(min(round_, 0.45 * min(x1 - x0, y1 - y0, z1 - z0)))
    return w.val()


def pipe(points, radius, inner=0.0) -> cq.Shape:
    """A bent pipe through points: a smooth curve swept by a ring."""
    p = [vec(q) for q in points]
    path = cq.Edge.makeSpline(p) if len(p) > 2 else cq.Edge.makeLine(p[0], p[1])
    plane = cq.Plane(origin=path.startPoint(), normal=path.tangentAt(0))
    ring = cq.Workplane(plane).circle(float(radius))
    if inner > 0:
        ring = ring.circle(float(inner))
    return ring.sweep(cq.Workplane(cq.Wire.assembleEdges([path])), isFrenet=False).val()


def bent(points, radius, bend) -> cq.Shape:
    """A bar along straight lines with round corners."""
    p = [np.asarray(q, float) for q in points]
    keep = [p[0]]
    for q in p[1:]:
        if np.linalg.norm(q - keep[-1]) > 1.0:
            keep.append(q)
    corner = lambda a, b, c: np.arccos(np.clip((a - b) @ (c - b) / np.linalg.norm(a - b) / np.linalg.norm(c - b), -1, 1)) / 2  # noqa: E731
    k = 1
    while k < len(keep) - 1:  # a corner that is none
        if corner(*keep[k - 1:k + 2]) > np.radians(89):
            del keep[k]
        else:
            k += 1
    try:
        swept = _swept(keep, radius, bend, corner)
    except (StdFail_NotDone, ValueError):
        swept = None
    if swept is not None and swept.Solids() and swept.Volume() > 0:
        return swept
    # a corner too tight or too flat for a sweep: straight bars with balls between them
    return fuse([*[rod(a, b, radius) for a, b in zip(keep, keep[1:])], *[ball(q, radius) for q in keep[1:-1]]])


def _swept(keep, radius, bend, corner) -> cq.Shape:
    edges, at = [], keep[0]
    for a, b, c in zip(keep, keep[1:], keep[2:]):
        u, w = (a - b) / np.linalg.norm(a - b), (c - b) / np.linalg.norm(c - b)
        half = corner(a, b, c)
        r = min(bend, 0.45 * min(np.linalg.norm(a - b), np.linalg.norm(c - b)) * np.tan(half))
        cut = r / np.tan(half)
        start, end = b + u * cut, b + w * cut
        middle = b + (u + w) / np.linalg.norm(u + w) * (r / np.sin(half) - r)
        if np.linalg.norm(start - at) > 1e-3:
            edges.append(cq.Edge.makeLine(vec(at), vec(start)))
        edges.append(cq.Edge.makeThreePointArc(vec(start), vec(middle), vec(end)))
        at = end
    if np.linalg.norm(keep[-1] - at) > 1e-3:
        edges.append(cq.Edge.makeLine(vec(at), vec(keep[-1])))
    wire = cq.Wire.assembleEdges(edges)
    first = edges[0]
    plane = cq.Plane(origin=first.startPoint(), normal=first.tangentAt(0))
    whole = cq.Workplane(plane).circle(float(radius)).sweep(cq.Workplane(wire), transition='round').val()
    if not whole.isValid() or len(whole.Solids()) != 1:
        raise ValueError('not whole')
    return whole


def ring_y(x, z, rows, turn=360.0, start=0.0) -> cq.Shape:
    """A shape turned about an axle: ``rows`` of (radius, y) round a closed outline."""
    w = cq.Workplane('XY').polyline([(float(r), float(y)) for r, y in rows]).close().revolve(turn, (0, 0, 0), (0, 1, 0))
    s = w.val()
    if start:
        s = s.rotate(cq.Vector(0, 0, 0), cq.Vector(0, 1, 0), start)
    return s.moved(cq.Location(cq.Vector(float(x), 0, float(z))))


def plate(points, thick, plane='XZ', at=0.0) -> cq.Shape:
    """A flat outline with a thickness; on the side plane it lies from ``at`` to ``at + thick`` along y."""
    p = [(float(a), float(b)) for a, b in points]
    w = cq.Workplane(plane, origin=(0, 0, 0)).polyline(p).close().extrude(-float(thick) if plane == 'XZ' else float(thick))
    move = {'XZ': (0, float(at), 0), 'XY': (0, 0, float(at)), 'YZ': (float(at), 0, 0)}[plane]
    return w.translate(move).val()


def loft(sections) -> cq.Shape:
    """Between outlines given as lists of points in space, straight from one to the next."""
    wires = [cq.Wire.makePolygon([vec(p) for p in s], close=True) for s in sections]
    return cq.Solid.makeLoft(wires, True)


def mirrored(shape: cq.Shape) -> cq.Shape:
    return shape.mirror('XZ')


def one(shape) -> cq.Shape:
    """The largest solid of a cut, or all of them as one compound."""
    solids = [s if s.Volume() > 0 else cq.Solid(s.wrapped.Reversed()) for s in shape.Solids()]
    if len(solids) == 1:
        return solids[0]
    if not solids:
        raise ValueError('A cut left nothing')
    most = max(s.Volume() for s in solids)
    keep = [s for s in solids if s.Volume() > 0.002 * most]
    return keep[0] if len(keep) == 1 else cq.Compound.makeCompound(keep)


def fuse(shapes) -> cq.Shape:
    shapes = list(shapes)
    return shapes[0] if len(shapes) == 1 else shapes[0].fuse(*shapes[1:]).clean()


def wing_section(chord, thick=0.12, arch=0.05, turn=0.0, n=24) -> list:
    """Points (along, up) of a wing that presses down: an arched section upside down, turned nose down by ``turn`` degrees about its front."""
    t = (1 - np.cos(np.linspace(0, np.pi, n))) / 2
    half = 5 * thick * (0.2969 * np.sqrt(t) - 0.1260 * t - 0.3516 * t**2 + 0.2843 * t**3 - 0.1036 * t**4) + 0.002 * t
    line = np.where(t < 0.4, arch / 0.16 * (0.8 * t - t**2), arch / 0.36 * (0.2 + 0.8 * t - t**2))
    up = np.concatenate([line + half, (line - half)[::-1][:-1]])
    x = np.concatenate([t, t[::-1][:-1]])
    up = -up
    a = np.radians(turn)
    return [(float(chord * (p * np.cos(a) - q * -np.sin(a))), float(chord * (p * np.sin(a) + q * np.cos(a)))) for p, q in zip(x, up)]
