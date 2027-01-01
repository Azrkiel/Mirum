# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
HEIGHT = 120  # mm
RADIUS = 65  # mm
WORKPLANE_PARAM = -61  # mm
RADIUS_2 = 60  # mm
DISTANCE = 116  # mm
RADIUS_3 = 36  # mm
COUNT = 6  # mm
DIAMETER = 8  # mm
HOLE_PARAM = 6  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq

body = cq.Workplane("XY").cylinder(HEIGHT, RADIUS)
cavity = cq.Workplane("XY", origin=(0, 0, WORKPLANE_PARAM)).circle(RADIUS_2).extrude(DISTANCE)
result = (
    body.cut(cavity)
    .faces(">Z")
    .workplane()
    .polarArray(radius=RADIUS_3, startAngle=0, angle=360, count=COUNT)
    .hole(DIAMETER, depth=HOLE_PARAM)
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
