import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.GeomAPI import GeomAPI_PointsToBSplineSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.gp import gp_Pnt, gp_Vec

radius = 25.0
diagonal = radius / 2.0**0.5
half_side = 20.0
height = 60.0
wall_thickness = 2.0

outer_loft = (
    cq.Workplane("XY")
    .moveTo(diagonal, diagonal)
    .threePointArc((0.0, radius), (-diagonal, diagonal))
    .threePointArc((-radius, 0.0), (-diagonal, -diagonal))
    .threePointArc((0.0, -radius), (diagonal, -diagonal))
    .threePointArc((radius, 0.0), (diagonal, diagonal))
    .close()
    .workplane(offset=height)
    .moveTo(half_side, half_side)
    .lineTo(-half_side, half_side)
    .lineTo(-half_side, -half_side)
    .lineTo(half_side, -half_side)
    .close()
    .loft(ruled=False)
)


def bisect(function, low, high):
    low_value = function(low)
    if low_value * function(high) > 0.0:
        raise ValueError("Offset intersection is not bracketed")
    for _ in range(40):
        mid = (low + high) / 2.0
        value = function(mid)
        if low_value * value > 0.0:
            low, low_value = mid, value
        else:
            high = mid
    return (low + high) / 2.0


def sew_normal_offset():
    bottom = outer_loft.faces("<Z").val()
    top = outer_loft.faces(">Z").val()
    exterior = [face for face in outer_loft.val().Faces() if face.geomType() != "PLANE"]
    side = max(exterior, key=lambda face: face.Center().y)
    surface = BRepAdaptor_Surface(side.wrapped)

    u0, u1 = surface.FirstUParameter(), surface.LastUParameter()
    v0, v1 = surface.FirstVParameter(), surface.LastVParameter()
    um, vm = (u0 + u1) / 2.0, (v0 + v1) / 2.0
    axial_is_v = abs(surface.Value(um, v1).Z() - surface.Value(um, v0).Z()) > height / 2.0

    if axial_is_v:
        s0, s1, a0, a1 = u0, u1, v0, v1
    else:
        s0, s1, a0, a1 = v0, v1, u0, u1

    def uv(s, a):
        return (s, a) if axial_is_v else (a, s)

    if surface.Value(*uv((s0 + s1) / 2.0, a0)).Z() > height / 2.0:
        a0, a1 = a1, a0

    def end_curve(s, a):
        limit = min(max(s, s0), s1)
        p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
        uu, vv, mixed = gp_Vec(), gp_Vec(), gp_Vec()
        delta = s - limit
        if delta:
            surface.D2(*uv(limit, a), p, du, dv, uu, vv, mixed)
        else:
            surface.D1(*uv(limit, a), p, du, dv)
        point = cq.Vector(p.X(), p.Y(), p.Z())
        d = du if axial_is_v else dv
        tangent = cq.Vector(d.X(), d.Y(), d.Z())
        if delta:
            d2 = uu if axial_is_v else vv
            curvature = cq.Vector(d2.X(), d2.Y(), d2.Z())
            point = point + tangent * delta + curvature * (0.5 * delta**2)
            tangent = tangent + curvature * delta
        return point, tangent

    middle = (s0 + s1) / 2.0
    right = max((s0, s1), key=lambda s: surface.Value(*uv(s, a0)).X())

    def offset_at_z(q, z):
        s = middle + q * (right - middle)
        lower, lower_tangent = end_curve(s, a0)
        upper, upper_tangent = end_curve(s, a1)
        ruling = upper - lower

        def offset(t):
            tangent = lower_tangent * (1.0 - t) + upper_tangent * t
            normal = tangent.cross(ruling).normalized()
            if normal.y < 0.0:
                normal = normal * -1.0
            return lower + ruling * t - normal * wall_thickness

        t = bisect(lambda t: offset(t).z - z, -0.1, 1.1)
        return offset(t)

    half_samples = 32
    height_samples = 24
    points = TColgp_Array2OfPnt(1, 2 * half_samples + 1, 1, height_samples + 1)

    for j in range(height_samples + 1):
        z = height * j / height_samples

        def diagonal_error(q):
            p = offset_at_z(q, z)
            return p.x - p.y

        seam = bisect(diagonal_error, 0.0, 1.05)
        for i in range(half_samples + 1):
            p = offset_at_z(seam * i / half_samples, z)
            x, y = p.x, p.y
            if i == 0:
                x = 0.0
            elif i == half_samples:
                x = y = (x + y) / 2.0
            points.SetValue(half_samples + 1 + i, j + 1, gp_Pnt(x, y, z))
            points.SetValue(half_samples + 1 - i, j + 1, gp_Pnt(-x, y, z))

    interpolator = GeomAPI_PointsToBSplineSurface()
    interpolator.Interpolate(points)
    inner_side = cq.Face(BRepBuilderAPI_MakeFace(interpolator.Surface(), 1.0e-7).Face())
    interior = [
        inner_side.rotate((0, 0, 0), (0, 0, 1), angle)
        for angle in (0, 90, 180, 270)
    ]

    def end_rim(cap, z):
        edges = [
            edge
            for face in interior
            for edge in face.Edges()
            if all(abs(vertex.Center().z - z) < 1.0e-6 for vertex in edge.Vertices())
        ]
        opening = cq.Wire.assembleEdges(edges)
        return cq.Face.makeFromWires(cap.outerWire(), [opening])

    shell = cq.Shell.makeShell(
        exterior + interior + [end_rim(bottom, 0.0), end_rim(top, height)]
    )
    solid = cq.Solid.makeSolid(shell)
    if not solid.isValid() or solid.Volume() <= 0.0:
        raise RuntimeError("The sewn duct is not a valid solid")
    return cq.Workplane("XY").newObject([solid])


try:
    result = outer_loft.faces(">Z or <Z").shell(-wall_thickness)
    if result.solids().size() != 1 or not result.val().isValid():
        result = None
except Exception:
    result = None

if result is None:
    result = sew_normal_offset()