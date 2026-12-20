# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
RADIUS = 2.50  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq
from math import sqrt

thickness = 1.5
width = 30.0
inside_radius = 3.0
outside_radius = inside_radius + thickness
flange_outer_x = -25.0
base_free_x = 25.0
base_underside_z = -20.0
flange_top_z = 20.0

bend_x = flange_outer_x + outside_radius
bend_z = base_underside_z + outside_radius
flange_inner_x = flange_outer_x + thickness
base_top_z = base_underside_z + thickness
s = 1.0 / sqrt(2.0)

section_plane = cq.Plane(
    origin=(0.0, width / 2.0, 0.0),
    xDir=(1.0, 0.0, 0.0),
    normal=(0.0, -1.0, 0.0),
)

bracket = (
    cq.Workplane(section_plane)
    .moveTo(base_free_x, base_underside_z)
    .lineTo(bend_x, base_underside_z)
    .threePointArc(
        (bend_x - outside_radius * s, bend_z - outside_radius * s),
        (flange_outer_x, bend_z),
    )
    .lineTo(flange_outer_x, flange_top_z)
    .lineTo(flange_inner_x, flange_top_z)
    .lineTo(flange_inner_x, bend_z)
    .threePointArc(
        (bend_x - inside_radius * s, bend_z - inside_radius * s),
        (bend_x, base_top_z),
    )
    .lineTo(base_free_x, base_top_z)
    .close()
    .extrude(width)
)

hole_cutters = (
    cq.Workplane("XY", origin=(0.0, 0.0, base_underside_z - 1.0))
    .pushPoints([(base_free_x - 10.0, 0.0), (base_free_x - 40.0, 0.0)])
    .circle(RADIUS)
    .extrude(thickness + 2.0)
)

result = bracket.cut(hole_cutters)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
