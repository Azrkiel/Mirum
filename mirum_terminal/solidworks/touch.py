"""Where a body touches itself along a line or in a point, and which way to move a cut so that it does not.

Two holes that just meet, or a hole as wide as the rounding it runs into, leave a wall of no thickness. Mirum's kernel keeps
such a body, and SolidWorks refuses the whole cut. ``apart`` finds the cut and a way of ``HAIR`` mm that parts the two.
"""
from __future__ import annotations

import numpy as np

HAIR = .02  # mm
NEAR = 2e-4  # mm, how near to touching counts


def touches(shape) -> list:
    """[(point, a direction across the wall)] for plane and round walls. ``shape`` is a shape of the CAD kernel."""
    import cadquery as cq
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    shape = cq.Shape.cast(shape) if not isinstance(shape, cq.Shape) else shape
    out = []

    def outward(face, p):
        """The way out of the body at ``p``, which may lie just past the edge of the face."""
        surface = BRepAdaptor_Surface(face.wrapped)
        if surface.GetType() != GeomAbs_Cylinder:
            return np.array(face.normalAt(cq.Vector(*map(float, p))).toTuple())
        c = surface.Cylinder()
        at, way = _xyz(c.Axis().Location()), _xyz(c.Axis().Direction())

        def spoke(q):
            return (q - at - ((q - at) @ way) * way) / c.Radius()
        middle = surface.Value((surface.FirstUParameter() + surface.LastUParameter()) / 2, (surface.FirstVParameter() + surface.LastVParameter()) / 2)
        out_ = np.array(face.normalAt(cq.Vector(middle)).toTuple())
        return spoke(np.array(p)) * np.sign(out_ @ spoke(_xyz(middle)))

    def across(a, b, p):
        """The way across the wall at ``p`` when the faces look away from each other there, or nothing."""
        ways = [outward(f, p) for f in (a, b)]
        return ways[0] if ways[0] @ ways[1] < -.99 else None

    def far(face, p):
        return face.distance(cq.Vertex.makeVertex(*map(float, p)))
    joined = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape.wrapped, TopAbs_EDGE, TopAbs_FACE, joined)
    for k in range(1, joined.Extent() + 1):
        edge, faces = TopoDS.Edge_s(joined.FindKey(k)), [cq.Face(TopoDS.Face_s(f)) for f in joined.FindFromIndex(k)]
        if len(faces) > 2 and not BRep_Tool.Degenerated_s(edge):
            p = cq.Edge(edge).positionAt(.5).toTuple()
            ways = [w for i, a in enumerate(faces) for b in faces[i + 1:] if (w := across(a, b, p)) is not None]
            if ways:
                out.append((np.array(p), ways[0]))
    round_, flat = [], []
    for face in shape.Faces():
        surface, box = BRepAdaptor_Surface(face.wrapped), face.BoundingBox()
        ends = np.array([box.xmin, box.ymin, box.zmin]), np.array([box.xmax, box.ymax, box.zmax])
        if surface.GetType() == GeomAbs_Cylinder:
            c = surface.Cylinder()
            round_.append((face, _xyz(c.Axis().Location()), _xyz(c.Axis().Direction()), c.Radius(), *ends))
        elif surface.GetType() == GeomAbs_Plane:
            p = surface.Plane()
            flat.append((face, _xyz(p.Location()), _xyz(p.Axis().Direction()), 0.0, *ends))

    def along(a, b, foot, way):
        """Whether both faces have a point of this line inside them, and look away from each other there."""
        low, high = np.maximum(a[4], b[4]) - 1e-3, np.minimum(a[5], b[5]) + 1e-3
        if (low > high).any():
            return
        k = int(np.argmax(abs(way)))
        for t in np.linspace((low[k] - foot[k]) / way[k], (high[k] - foot[k]) / way[k], 25)[1:-1]:
            p = foot + t * way
            if all(BRepClass_FaceClassifier(f.wrapped, gp_Pnt(*map(float, p)), 1e-5).State() == TopAbs_IN for f in (a[0], b[0])):
                if (w := across(a[0], b[0], p)) is not None:
                    out.append((p, w))
                    return
    for k, a in enumerate(round_):
        _, at, way, radius, *_ = a
        for b in flat:
            gap = (b[1] - at) @ b[2]
            if abs(way @ b[2]) < 1e-6 and abs(abs(gap) - radius) < NEAR:
                along(a, b, at + gap * b[2], way)
        for b in round_[k + 1:]:
            normal = np.cross(way, b[2])
            size = np.linalg.norm(normal)
            if size > 1e-3:
                # Two of one width that cross touch in a point on each side, and the edge of a face may be just short of it.
                if abs(radius - b[3]) < NEAR and abs((b[1] - at) @ normal / size) < NEAR:
                    turn = way @ b[2]
                    s = np.linalg.solve([[1, -turn], [turn, -1]], [(b[1] - at) @ way, (b[1] - at) @ b[2]])[0]
                    for side in (1, -1):
                        p = at + s * way + side * radius * normal / size
                        if max(far(a[0], p), far(b[0], p)) < .5 and (w := across(a[0], b[0], p)) is not None:
                            out.append((p, w))
            elif size < 1e-6:
                between = b[1] - at
                between = between - (between @ way) * way
                gap = np.linalg.norm(between)
                if gap > 1e-6 and min(abs(gap - radius - b[3]), abs(gap - abs(radius - b[3]))) < NEAR:
                    towards = between / gap * (1 if abs(gap - radius - b[3]) < NEAR or radius > b[3] else -1)
                    along(a, b, at + radius * towards, way)
    return out


def _xyz(p):
    return np.array([p.X(), p.Y(), p.Z()])


def apart(ir: dict, shapes: dict) -> dict:
    """{step: (x, y, z)} for the cuts of a part that have to move by a hair. ``shapes`` has the body of each step."""
    import cadquery as cq
    steps = {s['id']: s for s in ir['construction']['steps']}
    used: dict = {}
    for s in steps.values():
        a = s['args']
        for name in [a[k]['target'] for k in ('target', 'tool') if k in a] + [r['target'] for r in a.get('solids', {}).get('items', ())]:
            used[name] = used.get(name, 0) + 1

    def leaves(name):
        if steps[name]['operation'].endswith('.group'):
            return [x for r in steps[name]['args']['solids']['items'] for x in leaves(r['target'])]
        return [name]
    out: dict = {}
    for s in steps.values():
        if not s['operation'].endswith('.boolean') or s['args']['operation']['text'] != 'subtract':
            continue
        places = touches(shapes[s['id']])
        if not places:
            continue
        tools = {name: cq.Shape.cast(shapes[name]) for name in leaves(s['args']['tool']['target']) if used[name] == 1 and name not in out}
        ways: dict = {}  # tool: [(number of the place, the way into the tool)]
        for k, (p, way) in enumerate(places):
            spot = cq.Vertex.makeVertex(*map(float, p))
            sides: dict = {1: [], -1: []}
            for name, tool in tools.items():
                box = tool.BoundingBox()
                near = all(low - .01 < x < high + .01 for x, low, high in zip(
                    p, (box.xmin, box.ymin, box.zmin), (box.xmax, box.ymax, box.zmax)))
                if near and min(shell.distance(spot) for shell in tool.Shells()) < 1e-3:
                    inside = any(b.isInside(cq.Vector(*map(float, p + .01 * way))) for b in tool.Solids())
                    sides[1 if inside else -1].append(name)
            # All the cuts on one side of the wall have to move, so the side with one is taken, and both may be.
            fewest = min((len(names) for names in sides.values() if names), default=0)
            for sign, names in sides.items():
                if len(names) == fewest == 1:
                    ways.setdefault(names[0], []).append((k, sign * way))
        left = set(range(len(places)))
        while left and ways:
            name = max(ways, key=lambda n: (len({k for k, _ in ways[n]} & left), -tools[n].Volume()))
            mine = [(k, w) for k, w in ways.pop(name) if k in left]
            if not mine:
                break
            by = sum(w for _, w in mine)
            if min(abs(by @ w) for _, w in mine) < .5:
                by = mine[0][1]  # it touches on both sides
            by = HAIR * by / np.linalg.norm(by)
            left -= {k for k, w in mine if abs(by @ w) > HAIR / 2}
            out[name] = tuple(float(round(x, 6)) + 0.0 for x in by)
    return out
