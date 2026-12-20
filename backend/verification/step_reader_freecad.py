"""FreeCAD 1.0 re-read of a delivered STEP file (unification J1). Runs only inside FreeCADCmd.

FreeCADCmd runs this file as a script with no arguments of its own, so the input and output
paths come from the environment: MIRUM_STEP_IN and MIRUM_STEP_OUT. It measures with FreeCAD's
own Part API (``isValid``, ``isClosed``, ``Volume``, ``optimalBoundingBox``, cylinder faces) and
writes the same JSON shape as ``step_reader_occt_worker.py``. Grouping cylinders into holes is
done by the caller.
"""
import json
import math
import os


def _vec(v):
    return [float(v.x), float(v.y), float(v.z)]


def measure(path):
    import FreeCAD
    import Part
    version = '.'.join(str(x) for x in FreeCAD.Version()[:3])
    shape = Part.Shape()
    try:
        shape.read(path)
    except Exception:
        return dict(reader='freecad', version=version, failure='read_failed')
    solids = list(shape.Solids)
    in_solids = sum(len(s.Shells) for s in solids)
    loose_shells = max(0, len(shape.Shells) - in_solids)
    loose_faces = max(0, len(shape.Faces) - sum(len(sh.Faces) for sh in shape.Shells))
    out = dict(reader='freecad', version=version, solids=len(solids), loose_shells=loose_shells,
               loose_faces=loose_faces)
    if len(solids) != 1:
        return out
    solid = solids[0]
    out['valid'] = bool(solid.isValid())
    out['closed'] = bool(solid.Shells) and all(bool(sh.isClosed()) for sh in solid.Shells)
    out['free_edges'] = 0 if out['closed'] else None
    out['volume_mm3'] = float(solid.Volume)
    box = solid.optimalBoundingBox() if hasattr(solid, 'optimalBoundingBox') else solid.BoundBox
    out['bbox_min'] = [box.XMin, box.YMin, box.ZMin]
    out['bbox_max'] = [box.XMax, box.YMax, box.ZMax]
    cylinders = []
    for face in solid.Faces:
        surface = face.Surface
        if type(surface).__name__ != 'Cylinder':
            continue
        u0, u1, v0, v1 = face.ParameterRange
        u, v = (u0 + u1) / 2, (v0 + v1) / 2
        point = face.valueAt(u, v)
        normal = face.normalAt(u, v)  # follows the face orientation
        center, direction = surface.Center, surface.Axis
        rel = point - center
        radial = rel - direction * rel.dot(direction)
        cylinders.append(dict(radius=float(surface.Radius), axis_point=_vec(center), axis_dir=_vec(direction),
                              u_range=[float(u0), float(u1)], inward=bool(normal.dot(radial) < 0)))
    out['cylinders'] = cylinders
    return out


def _main():
    source, target = os.environ.get('MIRUM_STEP_IN'), os.environ.get('MIRUM_STEP_OUT')
    if not source or not target:
        return
    try:
        result = measure(source)
    except Exception as exc:
        result = dict(reader='freecad', failure='read_failed', detail=type(exc).__name__)
    for key, value in list(result.items()):
        if isinstance(value, float) and not math.isfinite(value):
            result[key] = None
    with open(target, 'w', encoding='utf-8') as stream:
        json.dump(result, stream)


_main()
