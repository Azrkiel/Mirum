# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
WORKPLANE_PARAM = -55  # mm
ELLIPSE_PARAM = 14  # mm
ELLIPSE_PARAM_2 = 11  # mm
OFFSET = 11  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq

sections = cq.Workplane("XY", origin=(0.0, 0.0, WORKPLANE_PARAM)).ellipse(ELLIPSE_PARAM, ELLIPSE_PARAM_2)
for i in range(1, 11):
    z = -55.0 + 11.0 * i
    t = z / 55.0
    flare = t * t * (2.5 + 0.5 * t)
    sections = sections.workplane(offset=OFFSET).ellipse(12.0 + flare, 9.0 + flare)

result = sections.loft(ruled=False)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
