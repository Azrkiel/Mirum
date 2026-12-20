# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
LENGTH = 50  # mm
WIDTH = 50  # mm
HEIGHT = 50  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq

result = cq.Workplane("XY").box(LENGTH, WIDTH, HEIGHT).edges().chamfer(3.0)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
