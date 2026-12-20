import cadquery as cq
from cad_utils import make_naca_wire_xz

chord = 300.0
length = 2000.0
half_thickness = 27.0

section_wire = make_naca_wire_xz(naca_code="0018", chord_length=chord)
thickness_scale = 2.0 * half_thickness / section_wire.BoundingBox().zlen
section_wire = section_wire.transformGeometry(cq.Matrix([
    [1.0, 0.0, 0.0, 0.0],
    [0.0, 1.0, 0.0, 0.0],
    [0.0, 0.0, thickness_scale, 0.0],
]))
section_face = cq.Face.makeFromWires(section_wire)

oml_solid = cq.Workplane("XZ").add(section_face).extrude(length)
result = (
    oml_solid
    .rotate((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), -90.0)
    .translate((-chord / 2.0, 0.0, -length / 2.0))
)

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
