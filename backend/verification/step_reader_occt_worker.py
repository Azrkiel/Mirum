"""OCCT XDE re-read of a delivered STEP file (unification J1). Runs in its own process.

Usage: python step_reader_occt_worker.py <model.step> <out.json>

Reads through ``STEPCAFControl_Reader`` into an XCAF document (the XDE path), then measures
every solid with OCCT itself: validity (``BRepCheck_Analyzer``), free boundaries
(``ShapeAnalysis_FreeBounds``), volume (``BRepGProp``), optimal bounding box (``BRepBndLib``)
and every cylindrical face (radius, axis, angular range, whether it faces its axis). Grouping
cylinders into holes is done by the caller (``step_readers.group_holes``), the same for both
readers. Output is JSON; nothing is printed on success.
"""
import json
import math
import sys


def _vec(v):
    return [float(v.X()), float(v.Y()), float(v.Z())]


def _version() -> str:
    try:
        from importlib.metadata import version
        return 'cadquery-ocp ' + version('cadquery-ocp')
    except Exception:
        return 'unknown'


def measure(path: str) -> dict:
    from OCP.BRep import BRep_Builder
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp, BRepGProp_Face
    from OCP.BRepTools import BRepTools
    from OCP.Bnd import Bnd_Box
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.GProp import GProp_GProps
    from OCP.gp import gp_Pnt, gp_Vec
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDF import TDF_LabelSequence
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Compound
    from OCP.XCAFDoc import XCAFDoc_DocumentTool

    doc = TDocStd_Document(TCollection_ExtendedString('MDTV-XCAF'))
    reader = STEPCAFControl_Reader()
    if reader.ReadFile(path) != IFSelect_RetDone or not reader.Transfer(doc):
        return dict(reader='occt_xde', failure='read_failed')
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    labels = TDF_LabelSequence()
    tool.GetFreeShapes(labels)
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for i in range(1, labels.Length() + 1):
        builder.Add(compound, tool.GetShape_s(labels.Value(i)))

    solids = []
    explorer = TopExp_Explorer(compound, TopAbs_SOLID)
    while explorer.More():
        solids.append(TopoDS.Solid_s(explorer.Current()))
        explorer.Next()
    loose_shells = 0
    explorer = TopExp_Explorer(compound, TopAbs_SHELL, TopAbs_SOLID)
    while explorer.More():
        loose_shells += 1
        explorer.Next()
    loose_faces = 0
    explorer = TopExp_Explorer(compound, TopAbs_FACE, TopAbs_SHELL)
    while explorer.More():
        loose_faces += 1
        explorer.Next()
    out = dict(reader='occt_xde', version=_version(), solids=len(solids), loose_shells=loose_shells,
               loose_faces=loose_faces)
    if len(solids) != 1:
        return out
    solid = solids[0]
    out['valid'] = bool(BRepCheck_Analyzer(solid).IsValid())
    bounds = ShapeAnalysis_FreeBounds(solid, 1e-7, False, False)
    free = 0
    for wires in (bounds.GetClosedWires(), bounds.GetOpenWires()):
        explore = TopExp_Explorer(wires, TopAbs_EDGE)
        while explore.More():
            free += 1
            explore.Next()
    out['free_edges'] = free
    out['closed'] = free == 0
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid, props)
    out['volume_mm3'] = float(props.Mass())
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(solid, box, False, False)
    xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
    out['bbox_min'] = [xmin, ymin, zmin]
    out['bbox_max'] = [xmax, ymax, zmax]
    cylinders = []
    explorer = TopExp_Explorer(solid, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face_s(explorer.Current())
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() == GeomAbs_Cylinder:
            cylinder = surface.Cylinder()
            axis = cylinder.Axis()
            umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
            u, v = (umin + umax) / 2, (vmin + vmax) / 2
            point, normal = gp_Pnt(), gp_Vec()
            BRepGProp_Face(face).Normal(u, v, point, normal)  # oriented by the face
            origin, direction = axis.Location(), axis.Direction()
            rel = gp_Vec(origin, point)
            along = rel.Dot(gp_Vec(direction))
            radial = rel - gp_Vec(direction).Multiplied(along)
            inward = normal.Dot(radial) < 0
            cylinders.append(dict(radius=float(cylinder.Radius()), axis_point=_vec(origin),
                                  axis_dir=_vec(direction), u_range=[float(umin), float(umax)], inward=bool(inward)))
        explorer.Next()
    out['cylinders'] = cylinders
    return out


def main() -> int:
    if len(sys.argv) != 3:
        return 2
    try:
        result = measure(sys.argv[1])
    except Exception as exc:  # typed failure, never a traceback to the caller
        result = dict(reader='occt_xde', failure='read_failed', detail=type(exc).__name__)
    for key, value in list(result.items()):
        if isinstance(value, float) and not math.isfinite(value):
            result[key] = None
    with open(sys.argv[2], 'w', encoding='utf-8') as stream:
        json.dump(result, stream)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
