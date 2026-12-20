# ── Parameters ─────────────────────────────────────────────
# Edit these values and click 'Run' to update the model
ASSEMBLEEDGES_PARAM = 5  # mm
MAKELINE_PARAM = 200  # mm
# ────────────────────────────────────────────────────────

import cadquery as cq
from cad_utils import make_nozzle_profile, make_combustion_chamber, make_nacelle_cowl

result = make_nacelle_cowl(
    highlight_radius=120.0,
    throat_radius=95.0,
    fan_face_radius=100.0,
    intake_length=200.0,
    cowl_thickness=10.0,
    lip_radius=5.0,
)

def point(radius, z):
    return cq.Vector(radius, 0.0, z)

def wall_interval(z0, z1, r0, r1):
    poles = [
        point(r0 if i < 3 else r1, z0 + (z1 - z0) * i / 5.0)
        for i in range(6)
    ]
    return cq.Edge.makeBezier(poles)

section = cq.Wire.assembleEdges([
    cq.Edge.makeThreePointArc(
        point(125.0, ASSEMBLEEDGES_PARAM), point(120.0, 0.0), point(115.0, 5.0)
    ),
    wall_interval(5.0, 80.0, 115.0, 95.0),
    wall_interval(80.0, 200.0, 95.0, 100.0),
    cq.Edge.makeLine(point(100.0, MAKELINE_PARAM), point(110.0, 200.0)),
    wall_interval(200.0, 80.0, 110.0, 105.0),
    wall_interval(80.0, 5.0, 105.0, 125.0),
])

cowl = (
    cq.Workplane("XZ")
    .add(section)
    .toPending()
    .revolve(360.0, (0.0, 0.0), (0.0, 1.0), combine=False)
)

for child in tuple(result.children):
    result.remove(child.name)

result.add(cowl, name="outer_cowl")

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
