import cadquery as cq
import math


def affine(shape, rows):
    return shape.transformGeometry(cq.Matrix([
        list(rows[0]),
        list(rows[1]),
        list(rows[2]),
        [0.0, 0.0, 0.0, 1.0],
    ]))


def sphere(center, radius):
    return cq.Solid.makeSphere(
        radius, cq.Vector(*center), cq.Vector(0, 0, 1), -90, 90, 360
    )


unit_sphere = sphere((0, 0, 0), 1.0)


def ellipsoid(center, dimensions):
    x, y, z = center
    a, b, c = (0.5 * d for d in dimensions)
    return affine(unit_sphere, [
        [a, 0, 0, x],
        [0, b, 0, y],
        [0, 0, c, z],
    ])


def foreleg(x):
    ankle_z = 1.12
    return (
        cq.Workplane("XY", origin=(x, 4.4, ankle_z))
        .ellipse(0.85, 0.95)
        .workplane(offset=8.2 - ankle_z)
        .center(0, -2.4)
        .ellipse(1.2, 1.2)
        .loft(ruled=True, combine=False)
        .val()
    )


def leaning_frustum(base, tip, rx, ry, tip_rx):
    x0, y0, z0 = base
    x1, y1, z1 = tip
    r0, r1 = 1.0, tip_rx / rx
    if z1 < z0:
        x0, x1 = x1, x0
        y0, y1 = y1, y0
        z0, z1 = z1, z0
        r0, r1 = r1, r0
    h = z1 - z0
    cone = cq.Solid.makeCone(r0, r1, h)
    return affine(cone, [
        [rx, 0, (x1 - x0) / h, x0],
        [0, ry, (y1 - y0) / h, y0],
        [0, 0, 1, z0],
    ])


def make_tail():
    points = [cq.Vector(*p) for p in (
        (2.9, -3.6, 2.8),
        (5.0, -6.5, 1.4),
        (6.9, -10.4, 0.95),
        (9.1, -7.9, 0.90),
        (9.4, -4.0, 0.85),
        (8.2, -2.1, 0.90),
    )]
    tangents = [points[1] - points[0]]
    tangents.extend(
        (points[i + 1] - points[i - 1]) * 0.5
        for i in range(1, len(points) - 1)
    )
    tangents.append(points[-1] - points[-2])

    samples = [points[0]]
    for i in range(len(points) - 1):
        p, q = points[i], points[i + 1]
        m, n = tangents[i], tangents[i + 1]
        for j in range(1, 6):
            t = j / 5.0
            t2, t3 = t * t, t * t * t
            samples.append(
                p * (2 * t3 - 3 * t2 + 1)
                + m * (t3 - 2 * t2 + t)
                + q * (-2 * t3 + 3 * t2)
                + n * (t3 - t2)
            )

    distances = [0.0]
    for a, b in zip(samples, samples[1:]):
        distances.append(distances[-1] + (b - a).Length)
    radii = [0.85 - 0.45 * d / distances[-1] for d in distances]

    pieces = [sphere(samples[0].toTuple(), radii[0])]
    for i, (a, b) in enumerate(zip(samples, samples[1:])):
        chord = b - a
        pieces.append(cq.Solid.makeCone(
            radii[i] - 0.003,
            radii[i + 1] - 0.003,
            chord.Length,
            a,
            chord.normalized(),
        ))
        pieces.append(sphere(b.toTuple(), radii[i + 1]))
    return pieces[0].fuse(*pieces[1:])


def face_frame(center, radii, x, z, tilt):
    cx, cy, cz = center
    a, b, c = radii
    dx, dz = x - cx, z - cz
    dy = b * math.sqrt(1 - (dx / a) ** 2 - (dz / c) ** 2)
    normal = cq.Vector(dx / a**2, dy / b**2, dz / c**2).normalized()
    axis = cq.Vector(1, 0, 0)
    lateral = (axis - normal * axis.dot(normal)).normalized()
    up = lateral.cross(normal)
    u = lateral * math.cos(tilt) + up * math.sin(tilt)
    w = u.cross(normal)
    return cq.Vector(x, cy + dy, z), u, normal, w


def oriented_oval(center, u, v, w, a, b, c):
    return affine(unit_sphere, [
        [u.x * a, v.x * b, w.x * c, center.x],
        [u.y * a, v.y * b, w.y * c, center.y],
        [u.z * a, v.z * b, w.z * c, center.z],
    ])


head_center = (0, 1.8, 14.4)
muzzle_radii = (1.24, 1.17, 0.82)
body = cq.Workplane("XY").newObject([
    ellipsoid((0, -0.6, 7.1), (8.2, 8.4, 12.6))
])

for s in (-1, 1):
    body = body.union(
        ellipsoid((s * 3.1, -1.3, 3.4), (6.6, 8.2, 7.3)),
        clean=False,
    )
    body = body.union(foreleg(s * 1.7), clean=False)
    body = body.union(
        ellipsoid((s * 1.7, 4.4, 0.65), (2.3, 3.5, 1.6)),
        clean=False,
    )

body = body.union(ellipsoid(head_center, (8.5, 6.2, 6.1)), clean=False)

for s in (-1, 1):
    ear_tip = (s * 3.4, 1.65, 19.265)
    body = body.union(
        leaning_frustum((s * 2.3, 1.6, 15.8), ear_tip, 1.3, 1.0, 0.10),
        clean=False,
    )
    body = body.union(ellipsoid(ear_tip, (0.28, 0.23, 0.27)), clean=False)
    body = body.union(
        ellipsoid((s * 0.9, 4.28, 13.4), tuple(2 * r for r in muzzle_radii)),
        clean=False,
    )

nose_top = (0, 4.98, 14.03)
nose_tip = (0, 5.16, 13.53)
body = body.union(ellipsoid(nose_top, (1.20, 0.84, 0.40)), clean=False)
body = body.union(
    leaning_frustum(nose_top, nose_tip, 0.59, 0.40, 0.24),
    clean=False,
)
body = body.union(ellipsoid(nose_tip, (0.30, 0.24, 0.27)), clean=False)
body = body.union(make_tail(), clean=False)

for s in (-1, 1):
    p, u, v, w = face_frame(
        head_center, (4.25, 3.1, 3.05), s * 1.83, 15.06, s * 0.14
    )
    p = p + v * 0.155
    upper = oriented_oval(p + w * 0.19, u, v, w, 1.05, 0.36, 0.47)
    lower = oriented_oval(p - w * 0.19, u, v, w, 1.05, 0.36, 0.47)
    body = body.cut(upper.intersect(lower), clean=False)

    cheek = (s * 0.9, 4.28, 13.4)
    for x, z, tilt in ((1.62, 13.56, 0.18), (1.61, 13.25, -0.12)):
        p, u, v, w = face_frame(cheek, muzzle_radii, s * x, z, s * tilt)
        groove = oriented_oval(p + v * 0.082, u, v, w, 0.43, 0.16, 0.075)
        body = body.cut(groove, clean=False)

trim = cq.Workplane("XY").box(50, 50, 8).translate((0, 0, -4))
body = body.cut(trim, clean=False)
solid, = body.solids().vals()

bb = solid.BoundingBox()
sx, sy, sz = (20000.0 / length for length in (bb.xlen, bb.ylen, bb.zlen))
solid = affine(solid, [
    [sx, 0, 0, -sx * bb.center.x],
    [0, sy, 0, -sy * bb.center.y],
    [0, 0, sz, -sz * bb.center.z],
])
bb = solid.BoundingBox()
solid = solid.translate((-bb.center.x, -bb.center.y, -bb.center.z))

result = cq.Workplane("XY").newObject([solid])
appearance = cq.Assembly(
    result, name="cat_sculpture", color=cq.Color(0.49, 0.34, 0.22)
)