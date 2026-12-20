# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
RADIUS = 38.10  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq

result = cq.Workplane("XY").sphere(RADIUS)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
