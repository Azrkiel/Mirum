import cadquery as cq
from cad_utils import make_planform_wires
from math import isclose, radians, tan

root_chord = 60.0
tip_chord = 30.0
span = 80.0
sweep_le_deg = 25.0
tip_le_offset = span * tan(radians(sweep_le_deg))
chord_tol = 0.05

root_wire, tip_wire = make_planform_wires(
    naca_code="0008",
    root_chord=root_chord,
    tip_chord=tip_chord,
    span=span,
    sweep_le_deg=sweep_le_deg,
    dihedral_deg=0.0,
    twist_tip_deg=0.0,
)

solid = cq.Solid.makeLoft([tip_wire, root_wire], ruled=True)
if not solid.isValid() or solid.Volume() <= 0.0:
    raise ValueError("The winglet loft must be a valid solid with positive volume.")

center = solid.BoundingBox().center
solid = solid.translate((-center.x, -center.y, -center.z))

local_frame = cq.Plane(
    origin=(0, 0, 0),
    xDir=(1, 0, 0),
    normal=(0, 1, 0),
)
oml_solid = cq.Workplane(local_frame).newObject([solid])

root_face = oml_solid.faces("<Y").val()
tip_face = oml_solid.faces(">Y").val()
root_box = root_face.BoundingBox()
tip_box = tip_face.BoundingBox()

if root_face.geomType() != "PLANE" or tip_face.geomType() != "PLANE":
    raise ValueError("Both winglet end caps must be planar.")
if not isclose(root_box.xlen, root_chord, rel_tol=0.0, abs_tol=chord_tol):
    raise ValueError("Root cap chord must be 60.0 mm.")
if not isclose(tip_box.xlen, tip_chord, rel_tol=0.0, abs_tol=chord_tol):
    raise ValueError("Tip cap chord must be 30.0 mm.")
if not isclose(tip_face.Center().y - root_face.Center().y, span, rel_tol=0.0, abs_tol=0.001):
    raise ValueError("Root-to-tip span must be 80.0 mm.")
if not isclose(tip_box.xmin - root_box.xmin, tip_le_offset, rel_tol=0.0, abs_tol=chord_tol):
    raise ValueError("The tip leading edge must have the specified 25-degree sweep.")

result = oml_solid

assembly = cq.Assembly(name="winglet")
assembly.add(result, name="wing_skin")
assembly.save("output.glb")
assembly.save("output.step")

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
