# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
LENGTH = 80  # mm
WIDTH = 80  # mm
HEIGHT = 10  # mm
TRANSLATE_PARAM = -5  # mm
WORKPLANE_PARAM = 53  # mm
ELLIPSE_PARAM = 12.50  # mm
ELLIPSE_PARAM_2 = 12  # mm
OFFSET = 7  # mm
RADIUS = 9  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq

def affine(shape, y_scale, y_shear, x_scale=1.0, z_scale=1.0):
    matrix = cq.Matrix([
        [x_scale, 0.0, 0.0, 0.0],
        [0.0, y_scale, y_shear, 0.0],
        [0.0, 0.0, z_scale, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ])
    return shape.transformGeometry(matrix)

def ellipsoid(rx, ry, rz, x, y, z):
    sphere = cq.Workplane("XY").sphere(1.0).val()
    solid = affine(sphere, ry, 0.0, rx, rz).translate((x, y, z))
    return cq.Workplane("XY").newObject([solid])

def frustum(z0, z1, w0, w1, y0, y1, aspect):
    span = z1 - z0
    lean = (y1 - y0) / span
    cone = cq.Solid.makeCone(w0 / 2.0, w1 / 2.0, span)
    solid = affine(cone, aspect, lean).translate((0.0, y0, z0))
    return cq.Workplane("XY").newObject([solid])

def checked_solid(part):
    solids = part.solids().vals()
    if len(solids) != 1:
        raise ValueError("Expected a single solid")
    solid = solids[0]
    if not solid.isValid() or solid.Volume() <= 0.0:
        raise ValueError("Invalid solid")
    if any(face.Area() < 1.0e-6 for face in solid.Faces()):
        raise ValueError("Degenerate face")
    return solid

paw = ellipsoid(11.5, 12.5, 5.7, 0.0, 6.0, 2.8)
sole_trim = cq.Workplane("XY").box(LENGTH, WIDTH, HEIGHT).translate((0.0, 0.0, TRANSLATE_PARAM))
paw = paw.cut(sole_trim)

stations = [
    (8.0, 18.0, 17.0, 3.0),
    (19.0, 15.0, 16.0, -1.0),
    (31.0, 19.0, 20.0, -6.0),
    (44.0, 23.0, 24.0, -4.0),
    (53.0, 25.0, 24.0, 0.0),
]

instep = frustum(2.0, 8.0, 19.4, 18.0, 5.0, 3.0, 17.0 / 18.0)
leg = paw.union(instep)

for lower, upper in zip(stations, stations[1:]):
    z0, w0, d0, y0 = lower
    z1, w1, d1, y1 = upper
    a0 = d0 / w0
    a1 = d1 / w1
    zm = (z0 + z1) / 2.0
    wm = (w0 + w1) / 2.0
    ym = (y0 + y1) / 2.0
    clearance = 0.14 if a1 > a0 else -0.14
    bottom = frustum(z0, zm, w0, wm - clearance, y0, ym, a0)
    top = frustum(zm, z1, wm + clearance, w1, ym, y1, a1)
    leg = leg.union(bottom).union(top)

shoulder = (
    cq.Workplane("XY", origin=(0.0, 0.0, WORKPLANE_PARAM))
    .ellipse(ELLIPSE_PARAM, ELLIPSE_PARAM_2)
    .workplane(offset=OFFSET)
    .circle(RADIUS)
    .loft(ruled=False, combine=False)
)
leg = leg.union(shoulder)
checked_solid(leg)

for x in (-5.0, 0.0, 5.0):
    front = 6.0 + 12.5 * (1.0 - (x / 11.5) ** 2) ** 0.5
    for offset in (1.60, 1.72, 1.84):
        groove = ellipsoid(0.62, 2.35, 1.7, x, front + offset, 2.8)
        try:
            candidate = leg.cut(groove)
            checked_solid(candidate)
        except (ValueError, RuntimeError):
            continue
        leg = candidate
        break
    else:
        raise ValueError("Could not cut a valid toe groove")

solid = checked_solid(leg)
center = solid.BoundingBox().center
result = cq.Workplane("XY").newObject([
    solid.translate((-center.x, -center.y, -center.z))
])

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
