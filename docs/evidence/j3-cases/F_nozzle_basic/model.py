import cadquery as cq
from cad_utils import make_nozzle_profile, make_combustion_chamber, make_nacelle_cowl
from math import atan2, degrees, hypot, isclose

chamber_radius = 40.0
throat_radius = 15.0
exit_radius = 45.0
chamber_length = 80.0
contraction_length = 50.0
expansion_length = 120.0
wall_thickness = 4.0

overall_length = chamber_length + contraction_length + expansion_length
x_inlet = -overall_length / 2.0
x_chamber_end = x_inlet + chamber_length
x_throat = x_chamber_end + contraction_length
x_exit = overall_length / 2.0

nozzle = make_nozzle_profile(
    chamber_radius=chamber_radius,
    throat_radius=throat_radius,
    exit_radius=exit_radius,
    chamber_length=chamber_length,
    conv_half_angle_deg=degrees(atan2(chamber_radius - throat_radius, contraction_length)),
    div_half_angle_deg=degrees(atan2(exit_radius - throat_radius, expansion_length)),
    wall_thickness=wall_thickness,
)

bounds = nozzle.val().BoundingBox()
if not isclose(bounds.xlen, overall_length, abs_tol=1e-5):
    raise ValueError(f"Expected a {overall_length:g} mm axial extent; got {bounds.xlen:g} mm.")

nozzle = nozzle.translate((x_inlet - bounds.xmin, 0.0, 0.0))

def axial_stock(stations):
    axis = cq.Vector(1.0, 0.0, 0.0)
    segments = []
    for (x0, r0), (x1, r1) in zip(stations, stations[1:]):
        start = cq.Vector(x0, 0.0, 0.0)
        if r0 == r1:
            segment = cq.Solid.makeCylinder(r0, x1 - x0, start, axis)
        else:
            segment = cq.Solid.makeCone(r0, r1, x1 - x0, start, axis)
        segments.append(segment)
    return cq.Workplane("XY").newObject([segments[0].fuse(*segments[1:]).clean()])

inset = wall_thickness / 4.0
bore_stock = axial_stock([
    (x_inlet, chamber_radius + inset),
    (x_chamber_end, chamber_radius + inset),
    (x_throat, throat_radius + inset),
    (x_exit, exit_radius + inset),
])
bore = bore_stock.cut(nozzle)

conv_slope = (throat_radius - chamber_radius) / contraction_length
div_slope = (exit_radius - throat_radius) / expansion_length
conv_offset = wall_thickness * hypot(1.0, conv_slope)
div_offset = wall_thickness * hypot(1.0, div_slope)
x_outer_chamber_end = x_chamber_end + (wall_thickness - conv_offset) / conv_slope
x_outer_throat = x_throat + (div_offset - conv_offset) / (conv_slope - div_slope)
r_outer_throat = throat_radius + conv_offset + conv_slope * (x_outer_throat - x_throat)

outer = axial_stock([
    (x_inlet, chamber_radius + wall_thickness),
    (x_outer_chamber_end, chamber_radius + wall_thickness),
    (x_outer_throat, r_outer_throat),
    (x_exit, exit_radius + div_offset),
])
nozzle = outer.cut(bore)

solids = nozzle.solids().vals()
if len(solids) != 1 or not solids[0].isValid():
    raise ValueError("Expected one valid nozzle solid.")

chamber_faces = [
    face.BoundingBox()
    for face in solids[0].Faces()
    if face.geomType() == "CYLINDER"
]
if not any(
    isclose(box.xmin, x_inlet, abs_tol=1e-5)
    and isclose(box.xlen, chamber_length, abs_tol=1e-5)
    and isclose(box.ylen, 2.0 * chamber_radius, abs_tol=1e-5)
    and isclose(box.zlen, 2.0 * chamber_radius, abs_tol=1e-5)
    for box in chamber_faces
):
    raise ValueError("The internal cylindrical chamber must be 80 mm long and 80 mm in diameter.")

assembly = cq.Assembly()
assembly.add(nozzle, name="nozzle_body")
result = assembly

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
