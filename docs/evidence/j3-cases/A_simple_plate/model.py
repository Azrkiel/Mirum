# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
LENGTH = 100  # mm
WIDTH = 60  # mm
HEIGHT = 5  # mm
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
