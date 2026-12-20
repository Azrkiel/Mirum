import cadquery as cq
import math

from cad_utils import make_twisted_blade
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
from OCP.TopTools import TopTools_ListOfShape

try:
    from OCP.OSD import OSD_ThreadPool
except ImportError:
    OSD_ThreadPool = None

if OSD_ThreadPool is not None:
    pool = OSD_ThreadPool.DefaultPool_s(1)
    pool.SetNbDefaultThreadsToLaunch(1)

hub_radius = 30.0
hub_thickness = 40.0
bore_radius = 4.0

root_radius = 30.0
tip_radius = 330.0
root_chord = 60.0
tip_chord = 25.0
root_pitch = 30.0
tip_pitch = 12.0

design_span = tip_radius - root_radius
design_intervals = 24
station_spacing = design_span / design_intervals
inner_radius = root_radius - station_spacing
loft_span = tip_radius - inner_radius
station_count = design_intervals + 2
inner_chord = root_chord + (root_chord - tip_chord) / design_intervals
inner_pitch = root_pitch + (root_pitch - tip_pitch) / design_intervals


def make_native_blade(pitch_sign):
    blade = make_twisted_blade(
        naca_code="4412",
        root_chord=inner_chord,
        tip_chord=tip_chord,
        span=loft_span,
        root_pitch_deg=pitch_sign * inner_pitch,
        tip_pitch_deg=pitch_sign * tip_pitch,
        num_stations=station_count,
    )
    return blade.val() if isinstance(blade, cq.Workplane) else blade


def cap_points(blade, selector):
    cap = cq.Workplane("XZ").newObject([blade]).faces(selector).val()
    return cap.tessellate(0.01)[0]


def quarter_chord_offset(points, chord, pitch):
    angle = math.radians(pitch)
    dx, dz = math.cos(angle), math.sin(angle)
    projected = [(dx * point.x + dz * point.z, point) for point in points]
    aft_coordinate = max(value for value, _ in projected)
    forward_coordinate = min(value for value, _ in projected)
    if not math.isclose(aft_coordinate - forward_coordinate, chord, rel_tol=0.02):
        raise RuntimeError("Airfoil chord does not match its station dimension.")
    aft_points = [
        point for value, point in projected if aft_coordinate - value < 1.0e-6
    ]
    aft_x = sum(point.x for point in aft_points) / len(aft_points)
    aft_z = sum(point.z for point in aft_points) / len(aft_points)
    return aft_x - 0.75 * chord * dx, aft_z - 0.75 * chord * dz


def fuse_serial(base, *additions):
    arguments = TopTools_ListOfShape()
    arguments.Append(base.wrapped)
    tools = TopTools_ListOfShape()
    for addition in additions:
        tools.Append(addition.wrapped)

    operation = BRepAlgoAPI_Fuse()
    operation.SetRunParallel(False)
    operation.SetArguments(arguments)
    operation.SetTools(tools)
    operation.Build()
    if not operation.IsDone() or operation.Shape().IsNull():
        raise RuntimeError("Propeller fusion failed.")
    return cq.Shape.cast(operation.Shape())


native_blade = make_native_blade(1.0)
tip_points = cap_points(native_blade, ">Y")
front = min(tip_points, key=lambda point: point.x)
aft = max(tip_points, key=lambda point: point.x)

if aft.z < front.z:
    native_blade = make_native_blade(-1.0)
    tip_points = cap_points(native_blade, ">Y")

inner_points = cap_points(native_blade, "<Y")
inner_x, inner_z = quarter_chord_offset(inner_points, inner_chord, inner_pitch)
tip_x, tip_z = quarter_chord_offset(tip_points, tip_chord, tip_pitch)

if max(abs(inner_x), abs(inner_z), abs(tip_x), abs(tip_z)) > 1.0e-5:
    native_blade = native_blade.transformGeometry(
        cq.Matrix(
            [
                [1.0, (inner_x - tip_x) / loft_span, 0.0, -inner_x],
                [0.0, 1.0, 0.0, 0.0],
                [0.0, (inner_z - tip_z) / loft_span, 1.0, -inner_z],
            ]
        )
    )

oml_solid = native_blade.mirror((1.0, -1.0, 0.0)).translate(
    (inner_radius, 0.0, 0.0)
)
opposite_blade = oml_solid.rotate((0, 0, 0), (0, 0, 1), 180.0)

hub = (
    cq.Workplane("XY", origin=(0, 0, -hub_thickness / 2.0))
    .circle(hub_radius)
    .circle(bore_radius)
    .extrude(hub_thickness)
    .val()
)

solids = fuse_serial(hub, oml_solid, opposite_blade).clean().Solids()
if len(solids) != 1 or not solids[0].isValid() or solids[0].Volume() <= 0.0:
    raise RuntimeError("Propeller fusion did not produce one valid solid.")

solid = solids[0]
bounds = solid.BoundingBox()
if not (
    math.isclose(bounds.xmin, -tip_radius, abs_tol=0.05)
    and math.isclose(bounds.xmax, tip_radius, abs_tol=0.05)
):
    raise RuntimeError("Blade tip stations are not at the specified radial positions.")

result = cq.Workplane("XY").newObject([solid])

assembly = cq.Assembly()
assembly.add(result, name="integral_propeller")
assembly.save("output.step")
assembly.save("output.glb")