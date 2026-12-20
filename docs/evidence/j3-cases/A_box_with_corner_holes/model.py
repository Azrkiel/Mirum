# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
LENGTH = 100  # mm
WIDTH = 60  # mm
HEIGHT = 20  # mm
PUSHPOINTS_PARAM = -20  # mm
DIAMETER = 5  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq

result = (
    cq.Workplane("XY")
    .box(LENGTH, WIDTH, HEIGHT)
    .faces(">Z")
    .workplane()
    .pushPoints([(-40.0, PUSHPOINTS_PARAM), (-40.0, 20.0), (40.0, -20.0), (40.0, 20.0)])
    .hole(DIAMETER)
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
