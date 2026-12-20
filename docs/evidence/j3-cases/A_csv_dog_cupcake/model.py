import cadquery as cq


def wrap(shape):
    return cq.Workplane("XY").newObject([shape])


def ellipsoid(center, radii, tilt=0, axis=(0, 1, 0)):
    rx, ry, rz = radii
    matrix = cq.Matrix([
        [rx, 0, 0, 0],
        [0, ry, 0, 0],
        [0, 0, rz, 0],
        [0, 0, 0, 1],
    ])
    shape = cq.Workplane("XY").sphere(1).val().transformGeometry(matrix)
    if tilt:
        shape = shape.rotate((0, 0, 0), axis, tilt)
    return wrap(shape.translate(center))


def ball(center, radius):
    return cq.Workplane("XY").sphere(radius).translate(center)


def tapered_link(start, end, r0, r1):
    p = cq.Vector(*start)
    direction = cq.Vector(*end) - p
    return wrap(cq.Solid.makeCone(r0, r1, direction.Length, p, direction.normalized()))


body = ellipsoid((0, -4, 28), (17.5, 17, 22))
body = body.union(ellipsoid((0, -11, 14), (20, 17, 16.5)))

for side in (-1, 1):
    body = body.union(ellipsoid((side * 13, -8, 11), (10.5, 13, 13.5)))
    body = body.union(
        ellipsoid((side * 8.8, 10.5, 20), (5.5, 6, 18), 10, (1, 0, 0))
    )
    body = body.union(ellipsoid((side * 8.5, 14, 3.6), (6.4, 9, 5.3)))

tail_sections = [
    ((11.5, -22, 14), 4.3),
    ((16.5, -25, 11), 4.0),
    ((21.5, -23.2, 8.9), 3.75),
    ((24.6, -18.9, 8.6), 3.5),
    ((25.6, -14.2, 10.1), 3.2),
    ((24.8, -10.8, 12.6), 2.85),
    ((22.9, -9.5, 15.1), 2.45),
]
tail = ball(*tail_sections[0])
for (p, r0), (q, r1) in zip(tail_sections, tail_sections[1:]):
    tail = tail.union(tapered_link(p, q, r0, r1))
    tail = tail.union(ball(q, r1))
body = body.union(tail)

ground_trim = cq.Workplane("XY").box(180, 180, 24).translate((0, 0, -12))
body = body.cut(ground_trim)

body = body.union(ellipsoid((0, 0, 51), (12, 11, 13)))
body = body.union(ellipsoid((0, 8, 67), (16, 11, 11)))
body = body.union(ellipsoid((0, 5, 77), (20, 15, 17)))
body = body.union(ellipsoid((0, 16, 77), (16, 15, 9.5)))
body = body.union(ellipsoid((0, 15, 60.4), (13.5, 14, 5.4)))

body = body.union(ellipsoid((-13.5, 0, 91.3), (7.1, 6.1, 8.7)))
body = body.union(ellipsoid((-18, 0.2, 84.4), (6.8, 6.5, 12.8), 24))
body = body.union(ellipsoid((16.2, 1.6, 87), (6.5, 6, 8.4), -19))
body = body.union(ellipsoid((20.2, 2.5, 81.5), (6.1, 6.2, 12), -25))
body = body.union(ellipsoid((23, 3.2, 76.7), (5.5, 6.2, 7.7), -12))

mouth_cutter = ellipsoid((0, 34, 68.7), (13, 19, 8.5))
body = body.cut(mouth_cutter)

for side in (-1, 1):
    eye_recess = ellipsoid(
        (side * 10.1, 16.9, 85.4), (3.1, 3.55, 2.85), side * 13
    )
    body = body.cut(eye_recess)

body = body.union(ellipsoid((0, 30.1, 79.3), (6.5, 4.2, 3.25)))

for side in (-1, 1):
    canine = ellipsoid((side * 8.7, 23.8, 72.35), (2.05, 2.05, 3.8), side * 8)
    upper_tooth = ellipsoid((side * 3.0, 27.1, 76.1), (1.62, 1.68, 2.42))
    lower_tooth = ellipsoid((side * 5.7, 24.0, 62.1), (1.69, 1.76, 2.45), side * 8)
    body = body.union(canine).union(upper_tooth).union(lower_tooth)

collar = (
    cq.Workplane("XY", origin=(0, 0, 48.5))
    .ellipse(13.5, 12.5)
    .workplane(offset=5)
    .ellipse(13.5, 12.5)
    .loft(ruled=True)
)
body = body.union(collar)

for side in (-1, 1):
    loop = ellipsoid((side * 3.83, 13.05, 51), (3.58, 2.8, 3.32), -side * 14)
    crease = ellipsoid((side * 3.65, 15.98, 51.1), (1.9, 0.75, 0.52), -side * 16)
    body = body.union(loop.cut(crease))

body = body.union(ellipsoid((0, 14.7, 51), (2.2, 2.45, 2.7))).clean()

solids = body.solids().vals()
if len(solids) != 1 or not solids[0].isValid() or solids[0].Volume() <= 0:
    raise ValueError("The figurine must be one valid solid")

solid = solids[0]
center = solid.BoundingBox().center
result = wrap(solid.translate((-center.x, -center.y, -center.z)))