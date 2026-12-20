# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
LENGTH = 10  # mm
WIDTH = 10  # mm
HEIGHT = 10  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq

result = cq.Workplane("XY").box(LENGTH, WIDTH, HEIGHT, centered=(True, True, True))

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
