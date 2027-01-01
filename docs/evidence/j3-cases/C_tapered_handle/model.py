# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
WORKPLANE_PARAM = -60  # mm
ELLIPSE_PARAM = 12.50  # mm
ELLIPSE_PARAM_2 = 10  # mm
OFFSET = 120  # mm
ELLIPSE_PARAM_3 = 9  # mm
ELLIPSE_PARAM_4 = 7  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq

result = (
    cq.Workplane("XY", origin=(0.0, 0.0, WORKPLANE_PARAM))
    .ellipse(ELLIPSE_PARAM, ELLIPSE_PARAM_2)
    .workplane(offset=OFFSET)
    .ellipse(ELLIPSE_PARAM_3, ELLIPSE_PARAM_4)
    .loft(ruled=False)
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
