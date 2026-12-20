# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
WORKPLANE_PARAM = -210  # mm
OFFSET = 210  # mm
OFFSET_2 = 210  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq
from math import cos, radians, sin, sqrt

def rounded_rectangle(wp, width, depth, radius):
    a = width / 2.0
    b = depth / 2.0
    r = radius
    d = r / sqrt(2.0)
    return (
        wp.moveTo(-a + r, -b)
        .lineTo(a - r, -b)
        .threePointArc((a - r + d, -b + r - d), (a, -b + r))
        .lineTo(a, b - r)
        .threePointArc((a - r + d, b - r + d), (a - r, b))
        .lineTo(-a + r, b)
        .threePointArc((-a + r - d, b - r + d), (-a, b - r))
        .lineTo(-a, -b + r)
        .threePointArc((-a + r - d, -b + r - d), (-a + r, -b))
        .close()
    )

def circular_profile(wp, diameter):
    radius = diameter / 2.0

    def point(angle):
        theta = radians(angle)
        return radius * cos(theta), radius * sin(theta)

    angles = [-112.5 + 45.0 * i for i in range(8)]
    vertices = [point(angle) for angle in angles]
    wp = wp.moveTo(*vertices[0])
    for i, angle in enumerate(angles):
        wp = wp.threePointArc(point(angle + 22.5), vertices[(i + 1) % 8])
    return wp.close()

result = rounded_rectangle(
    circular_profile(
        rounded_rectangle(
            cq.Workplane("XY", origin=(0.0, 0.0, WORKPLANE_PARAM)),
            width=50.0,
            depth=50.0,
            radius=5.0,
        ).workplane(offset=OFFSET, centerOption="ProjectedOrigin"),
        diameter=35.0,
    ).workplane(offset=OFFSET_2, centerOption="ProjectedOrigin"),
    width=60.0,
    depth=40.0,
    radius=5.0,
).loft(ruled=False)

def check_end_face(selector, z, width, depth):
    face = result.faces(selector).val()
    bbox = face.BoundingBox()
    tol = 0.001
    assert face.geomType() == "PLANE"
    assert abs(bbox.zmin - z) < tol and abs(bbox.zmax - z) < tol
    assert abs(bbox.xmin + width / 2.0) < tol
    assert abs(bbox.xmax - width / 2.0) < tol
    assert abs(bbox.ymin + depth / 2.0) < tol
    assert abs(bbox.ymax - depth / 2.0) < tol

assert result.solids().size() == 1
assert result.val().Volume() > 0.0
assert abs(result.val().BoundingBox().zlen - 420.0) < 0.001
check_end_face("<Z", -210.0, 50.0, 50.0)
check_end_face(">Z", 210.0, 60.0, 40.0)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
