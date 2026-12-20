# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
LENGTH = 60  # mm
WIDTH = 30  # mm
HEIGHT = 4  # mm
X_LEN = 20  # mm
Y_LEN = 5  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq

plate = cq.Workplane("XY").box(LENGTH, WIDTH, HEIGHT)

result = (
    plate.faces(">Z")
    .workplane(centerOption="ProjectedOrigin")
    .rect(X_LEN, Y_LEN)
    .cutThruAll()
    .faces(">Z")
    .workplane(centerOption="ProjectedOrigin")
    .pushPoints([(-22.0, 0.0), (22.0, 0.0)])
    .circle(3.0)
    .cutThruAll()
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
