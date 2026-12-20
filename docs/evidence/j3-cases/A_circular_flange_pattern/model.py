# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
HEIGHT = 6  # mm
RADIUS = 30  # mm
RADIUS_2 = 22.50  # mm
COUNT = 6  # mm
DIAMETER = 5.50  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq

result = (
    cq.Workplane("XY")
    .cylinder(HEIGHT, RADIUS, centered=(True, True, True))
    .faces(">Z")
    .workplane()
    .polarArray(radius=RADIUS_2, startAngle=0, angle=360, count=COUNT)
    .hole(DIAMETER)
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
