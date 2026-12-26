"""A new circuit board that fits a case: its outline is the inside of the case at the height of the posts, less a gap all round, and
over each post it has a screw hole.

``inside()`` runs in the process with the CAD kernel and gives numbers. ``source()`` writes the board from them, in Reverie 0.6.
"""
from __future__ import annotations

import math

MOST = 44  # corners of an outline; the solid of a board takes 45 lines and bows
CORNER = 0.05  # mm that a bow which becomes straight lines may stay away from where it was
SAME = 1e-6


class NoRoom(ValueError):
    """Why no board fits, in words for a person."""


# ------------------------------------------------------------------ in the process with the CAD kernel

def inside(shape, posts: list, *, gap: float, thickness: float) -> dict:
    """``{outline: {size, corner} or {points}, origin, away}`` of a board whose lower side lies on ``posts``, places in the
    coordinates of the case. ``away``: how much further than the gap it stays from a round wall, at most."""
    import cadquery as cq
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffset
    from OCP.GeomAbs import GeomAbs_Arc
    case, low = cq.Shape(shape), posts[0][2]
    if max(p[2] for p in posts) - min(p[2] for p in posts) > SAME:
        raise NoRoom('The points are not at the same height, so no flat board lies on all of them')
    box = case.BoundingBox()
    reach = 2 * max(box.xlen, box.ylen) + 10
    middle = cq.Vector((box.xmin + box.xmax) / 2, (box.ymin + box.ymax) / 2, low + thickness / 2)
    sheet = cq.Face.makePlane(reach, reach, middle, cq.Vector(0, 0, 1))
    free = [cq.Face(f.wrapped) for f in sheet.cut(case).Faces()]
    at = [cq.Vector(p[0], p[1], low + thickness / 2) for p in posts]
    holds = [f for f in free if all(_distance(f, cq.Vertex.makeVertex(*v.toTuple())) <= SAME for v in at)]
    if not holds:
        raise NoRoom('The case itself is in the way right above the points, or a wall stands between them')
    room = holds[0]
    if room.BoundingBox().xlen > reach - 1:
        raise NoRoom('The case is open at the side at that height, so it does not say how far a board may reach')
    if room.innerWires():
        raise NoRoom('Something of the case stands up through where the board would be')
    try:
        made = BRepOffsetAPI_MakeOffset(cq.Face.makeFromWires(room.outerWire()).wrapped, GeomAbs_Arc)
        made.Perform(-gap)
        wires = cq.Shape(made.Shape()).Wires()
    except Exception:  # noqa: BLE001 - the kernel gives up when nothing is left
        wires = []
    faces = [cq.Face.makeFromWires(w) for w in wires]
    faces = [f for f in faces if all(_distance(f, cq.Vertex.makeVertex(*v.toTuple())) <= SAME for v in at)]
    if not faces:
        raise NoRoom(f'With {gap:g} mm of gap all round, no board reaches all the points')
    edges = _around(faces[0].outerWire())
    lines, away = _rounded(edges), 0.0
    if lines is None:
        lines, away = _corners(edges)
    corners = lines.get('points') or [[lines['x'], lines['y']], [lines['x'] + lines['size'][0], lines['y'] + lines['size'][1]]]
    origin = [min(p[k] for p in corners) for k in (0, 1)]
    if 'points' in lines:
        ground = cq.Face.makeFromWires(cq.Wire.makePolygon([cq.Vector(*p, low + thickness / 2) for p in corners], close=True))
        found = BRepExtrema_DistShapeShape(ground.wrapped, room.outerWire().wrapped)
        if not ground.isValid() or found.Value() < gap - 1e-4:
            raise NoRoom('The inside of the case has a shape that a board cannot follow')
    # Nothing else of the case may reach in above or below the middle of the board.
    outline = ({'points': [[_round(x - origin[0]), _round(y - origin[1])] for x, y in lines['points']]} if 'points' in lines else
               {'size': [_round(v) for v in lines['size']], 'corner': _round(lines['corner'])})
    face = faces[0].moved(cq.Location(cq.Vector(0, 0, -thickness / 2 + 1e-4)))
    if face.wrapped is not None and cq.Solid.extrudeLinear(face, cq.Vector(0, 0, thickness - 2e-4)).intersect(case).Volume() > 1e-6:
        raise NoRoom('The case gets narrower within the thickness of the board')
    return {'outline': outline, 'origin': [*map(_round, origin), _round(low)], 'away': away}


def _distance(a, b) -> float:
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    return BRepExtrema_DistShapeShape(a.wrapped, b.wrapped).Value()


def _round(v: float) -> float:
    return round(v, 7) + 0.0


def _around(wire) -> list:
    """The edges in order, each as ``(kind, start, end, a middle, radius)``, with lines that go on in the same direction made one."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepTools import BRepTools_WireExplorer
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line
    from OCP.TopAbs import TopAbs_REVERSED
    from OCP.TopoDS import TopoDS
    out, walk = [], BRepTools_WireExplorer(wire.wrapped)
    while walk.More():
        edge = TopoDS.Edge_s(walk.Current())
        curve = BRepAdaptor_Curve(edge)
        a, b = curve.FirstParameter(), curve.LastParameter()
        if edge.Orientation() == TopAbs_REVERSED:
            a, b = b, a
        spot = lambda t, curve=curve, a=a, b=b: (lambda p: (p.X(), p.Y()))(curve.Value(a + (b - a) * t))  # noqa: E731
        kind = {GeomAbs_Line: 'line', GeomAbs_Circle: 'arc'}.get(curve.GetType(), 'curve')
        out.append({'kind': kind, 'at': spot, 'radius': curve.Circle().Radius() if kind == 'arc' else None,
                    'centre': (curve.Circle().Location().X(), curve.Circle().Location().Y()) if kind == 'arc' else None, 'turn': abs(b - a)})
        walk.Next()
    return out


def _rounded(edges: list) -> dict | None:
    """A rectangle along X and Y, with or without four equal round corners. Anything else is None."""
    lines, arcs = [e for e in edges if e['kind'] == 'line'], [e for e in edges if e['kind'] == 'arc']
    if len(lines) != 4 or len(arcs) not in (0, 4) or len(edges) != len(lines) + len(arcs):
        return None
    ends = [e['at'](t) for e in lines for t in (0, 1)]
    if any(min(abs(e['at'](0)[k] - e['at'](1)[k]) for k in (0, 1)) > SAME for e in lines):
        return None
    x, y = (min(p[k] for p in ends) for k in (0, 1))
    size = [max(p[k] for p in ends) - low for k, low in enumerate((x, y))]
    corner = arcs[0]['radius'] if arcs else 0.0
    if any(abs(a['radius'] - corner) > SAME or abs(a['turn'] - math.pi / 2) > SAME for a in arcs):
        return None
    want = {(x + sx * size[0], y + sy * size[1]) for sx in (0, 1) for sy in (0, 1)}
    for a in arcs:  # round towards the outside
        if min(math.hypot(abs(a['centre'][0] - c[0]) - corner, abs(a['centre'][1] - c[1]) - corner) for c in want) > 1e-5:
            return None
    return {'x': x, 'y': y, 'size': size, 'corner': corner}


def _corners(edges: list) -> tuple[dict, float]:
    """(straight lines that stay inside, how far they are from the bows at most)."""
    pts = [e['at'](t / 8) for e in edges for t in range(8)]
    area = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(pts, pts[1:] + pts[:1]))
    way = 1 if area > 0 else -1
    allowed = CORNER
    while True:
        out, away = [], 0.0
        for e in edges:
            a = e['at'](0)
            out.append(a)
            if e['kind'] == 'line':
                continue
            if e['kind'] == 'curve':
                raise NoRoom('The inside of the case is curved in a way that a board cannot follow. A board has straight sides and round corners')
            b, m, c, r = e['at'](1), e['at'](.5), e['centre'], e['radius']
            n = max(1, math.ceil(e['turn'] / (2 * math.acos(max(1 - allowed / r, 0.0)))))
            step = e['turn'] / n
            outward = ((m[0] - a[0]) * (b[1] - a[1]) - (m[1] - a[1]) * (b[0] - a[0])) * way > 0
            if outward:  # the line between two places on the bow is inside
                out += [e['at'](k / n) for k in range(1, n)]
                away = max(away, r * (1 - math.cos(step / 2)))
            else:  # the board goes around it, so the corners of the lines that touch it are inside
                far = r / math.cos(step / 2)
                for k in range(n):
                    q = e['at']((k + .5) / n)
                    out.append((c[0] + (q[0] - c[0]) / r * far, c[1] + (q[1] - c[1]) / r * far))
                away = max(away, far - r)
        out = _plain(out)
        if len(out) <= MOST:
            return {'points': out}, away
        if allowed > 1:
            raise NoRoom('The inside of the case has too many corners for a board')
        allowed *= 1.6


def _plain(points: list) -> list:
    """Without places that are twice there, or in the middle of a straight line."""
    out = []
    for k, p in enumerate(points):
        before, after = (out or points[-1:])[-1], points[(k + 1) % len(points)]
        if math.dist(p, before) < 1e-6:
            continue
        if abs((p[0] - before[0]) * (after[1] - p[1]) - (p[1] - before[1]) * (after[0] - p[0])) < 1e-9 * max(math.dist(p, before), 1e-3):
            continue
        out.append(p)
    return out


# ------------------------------------------------------------------ in Mirum itself

def source(name: str, case: str, found: dict, posts: list, *, gap: float, thickness: float, drill: float) -> bytes:
    """The board in Reverie 0.6."""
    from ..steps import mm
    outline, (ox, oy, _) = found['outline'], found['origin']
    if 'size' in outline:
        shape = f'size = [{", ".join(map(mm, outline["size"]))}];' + (f' corner = {mm(outline["corner"])};' if outline['corner'] > 1e-6 else '')
    else:
        shape = 'points = [' + ', '.join(f'[{mm(x)}, {mm(y)}]' for x, y in outline['points']) + '];'
    holes = [f'  hole H{i} {{ at = [{mm(_round(p[0] - ox))}, {mm(_round(p[1] - oy))}]; drill = {mm(drill)}; }}' for i, p in enumerate(posts, 1)]
    return '\n'.join(['language mirum "0.6";', '', f'// Made to fit {case}: the inside of it less {gap:g} mm all round, with a screw hole over each post.',
                      '// Add the parts and nets of your circuit here.', f'board {name} {{', f'  stack {{ layers = 2; thickness = {mm(thickness)}; }}',
                      f'  outline {{ {shape} }}', *holes, '', '  check rules;', '}', '']).encode()
