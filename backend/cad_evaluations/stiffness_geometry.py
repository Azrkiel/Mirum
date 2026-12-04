"""Witness the rectangular beam domain and fixture faces in a submitted STEP."""
import math


class InvalidGeometry(ValueError):
    def __init__(self, reason, *, boundary=None):
        super().__init__(reason)
        self.boundary = boundary


def _normal_matches(actual, required, tolerance):
    return all(abs(a - b) <= tolerance for a, b in zip(actual, required))


def _boundary(planes, role, fixture, rules):
    target = fixture["x_mm"]
    tolerance = rules["datum_tolerance_mm"]
    matches = [
        (face, center, normal) for face, center, normal in planes
        if target - tolerance <= center[0] <= target + tolerance
        and _normal_matches(normal, fixture["normal"], rules["normal_tolerance"])
    ]
    if len(matches) != 1:
        reason = "boundary_ambiguous" if matches else "boundary_missing"
        raise InvalidGeometry(reason, boundary={
            "role": role, "region": fixture["region"], "face_count": len(matches),
        })
    face, center, normal = matches[0]
    return {"region": fixture["region"], "centroid_mm": list(center),
            "outward_normal": list(normal), "area_mm2": face.Area()}


def inspect_beam(path, case):
    from verification.solid_set import inspect_step

    native = inspect_step(str(path))
    if any(native["checks"].get(check) is False for check in ("native_backend", "native_inspection")):
        raise RuntimeError("Native STEP inspection failed")
    if not native["passed"] or native["solid_count"] != 1:
        raise InvalidGeometry("single_valid_solid")

    import cadquery as cq
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader

    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise RuntimeError("Independent STEP reread disagreed with inspection")
    roots = reader.NbRootsForTransfer()
    if roots < 1 or reader.TransferRoots() != roots:
        raise RuntimeError("Independent STEP transfer disagreed with inspection")
    solids = cq.Shape.cast(reader.OneShape()).Solids()
    if len(solids) != 1:
        raise RuntimeError("Independent solid count disagreed with inspection")
    solid = solids[0]
    rules = case["geometry"]
    if native["max_topology_tolerance_mm"] > rules["topology_tolerance_mm"]:
        raise InvalidGeometry("topology_tolerance")

    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(solid.wrapped, box, False, False)
    bounds = box.Get()
    dimensions = [hi - lo for lo, hi in zip(bounds[:3], bounds[3:])]
    length, width, depth = dimensions
    planes = [(face, face.Center().toTuple(), face.normalAt().toTuple())
              for face in solid.Faces() if face.geomType() == "PLANE"]
    boundaries = {role: _boundary(planes, role, case[role], rules) for role in ("support", "load")}
    if any(abs(lo) > rules["datum_tolerance_mm"] for lo in bounds[:3]):
        raise InvalidGeometry("datum")
    size_tolerance = rules["dimension_tolerance_mm"]
    if (any(not nominal - size_tolerance <= actual <= nominal + size_tolerance
            for actual, nominal in ((length, rules["length_mm"]), (width, rules["width_mm"])))
            or not rules["depth_range_mm"][0] <= depth <= rules["depth_range_mm"][1]
            or max(width, depth) > length * rules["max_section_to_span"]):
        raise InvalidGeometry("unsupported_dimensions")

    edges = solid.Edges()
    if (len(planes) != 6 or len(solid.Faces()) != 6 or len(edges) != 12
            or len(solid.Vertices()) != 8 or any(edge.geomType() != "LINE" for edge in edges)):
        raise InvalidGeometry("unsupported_prism")
    relative = rules["prism_relative_tolerance"]
    for axis, section_area in enumerate((width * depth, length * depth, length * width)):
        for sign, bound in ((-1, bounds[axis]), (1, bounds[axis + 3])):
            normal = [0, 0, 0]
            normal[axis] = sign
            matches = [face for face, center, actual in planes
                       if abs(center[axis] - bound) <= rules["topology_tolerance_mm"]
                       and _normal_matches(actual, normal, rules["normal_tolerance"])]
            if len(matches) != 1 or not math.isclose(matches[0].Area(), section_area, rel_tol=relative):
                raise InvalidGeometry("unsupported_prism")
    if (not math.isclose(native["volume_mm3"], length * width * depth, rel_tol=relative)
            or not math.isclose(native["surface_area_mm2"],
                                2 * (length * width + length * depth + width * depth), rel_tol=relative)):
        raise InvalidGeometry("unsupported_prism")
    return {"bounds_mm": list(bounds), "dimensions_mm": dimensions, "boundaries": boundaries,
            "volume_mm3": native["volume_mm3"], "surface_area_mm2": native["surface_area_mm2"],
            "max_topology_tolerance_mm": native["max_topology_tolerance_mm"]}
