# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
LENGTH = 24  # mm
WIDTH = 14  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq

tip_z = 34.0
tip_radius = 1.0
base_x_radius = 10.0
base_y_radius = 5.0

symmetric_loft = (
    cq.Workplane("XY")
    .ellipse(base_x_radius, base_y_radius)
    .workplane(offset=tip_z)
    .circle(tip_radius)
    .workplane(offset=tip_z)
    .ellipse(base_x_radius, base_y_radius)
    .loft(ruled=False)
)

trim_volume = cq.Workplane("XY", origin=(0.0, 0.0, -1.0)).box(LENGTH, WIDTH, tip_z + 1.0, centered=(True, True, False)
)
body = symmetric_loft.intersect(trim_volume)

tip = cq.Solid.makeSphere(
    tip_radius,
    cq.Vector(0.0, 0.0, tip_z),
    cq.Vector(0.0, 0.0, 1.0),
    0.0,
    90.0,
    360.0,
)

result = body.union(tip)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
