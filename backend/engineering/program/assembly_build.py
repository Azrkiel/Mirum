"""MEL 0.5 (U3.4, U3.5, U3.7): build an assembly's distinct parts once, measure its checks, write its STEP.

Runs where OCP is available (a worker or the gate image). ``run`` is the whole job for one compiled unit graph:
each distinct part is built once (``parts_built`` counts the builds), its box measured, every check's candidate
pairs found by the spatial index, and one exact distance taken per pose class (OCCT's BRepExtrema between the
part and the other part moved by their exact relative transform). A pair at distance 0 is tested for overlap by
the common volume (above 1e-6 mm3: interference). ``main`` runs it in a process capped at a memory limit; going
over it is MEL-R012 with no partial output.
"""
from __future__ import annotations

import json
import sys
import time
from fractions import Fraction
from pathlib import Path

from . import assembly_tree as T
from . import spatial as S

TOL = 1e-6  # mm: a clearance holds when the distance is at least the limit minus TOL
OVERLAP = 1e-6  # mm3 (proposed, LANGUAGE-0.5.md section 7)
MEMORY_CAP = 4 * 1024 ** 3  # bytes (proposed, LANGUAGE-0.5.md section 8)


def _trsf(t):
    from OCP.gp import gp_Trsf
    r, v = t
    m = gp_Trsf()
    m.SetValues(float(r[0][0]), float(r[0][1]), float(r[0][2]), float(v[0]),
                float(r[1][0]), float(r[1][1]), float(r[1][2]), float(v[1]),
                float(r[2][0]), float(r[2][1]), float(r[2][2]), float(v[2]))
    return m


def _moved(shape, t):
    from OCP.TopLoc import TopLoc_Location
    return shape.Moved(TopLoc_Location(_trsf(t)))


def build_parts(graph, parts: dict) -> tuple[dict, int]:
    """content hash -> built shape, for every distinct part; each is built once. Returns (shapes, builds)."""
    from engineering.program.adapters import _occt_construct_worker as W
    W.O = W._occ()
    units = {h: {'ir': json.loads(u.compiled.ir_bytes), 'exports': [dict(e) for e in u.compiled.exports]}
             for h, u in graph.units.items() if u.compiled.unit_kind != 'assembly'}
    shapes, built = {}, {}
    builds = 0
    for h in parts:
        ir = units[h]['ir']
        out, _ = W.build(ir, units=units, built=built)
        shapes[h] = out[ir['output']]
        builds += 1
    return shapes, builds


def box(shape) -> tuple:
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box
    b = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, b, False, False)
    return b.Get()


def distance(shape_a, shape_b, rel) -> float:
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    d = BRepExtrema_DistShapeShape(shape_a, _moved(shape_b, rel))
    if not d.IsDone():
        raise RuntimeError('distance not computed')
    return d.Value()


def overlap(shape_a, shape_b, rel) -> float:
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    common = BRepAlgoAPI_Common(shape_a, _moved(shape_b, rel))
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(common.Shape(), props)
    return props.Mass()


def measure_checks(root, record: dict, shapes: dict) -> list[dict]:
    """Each check of the root assembly: its candidate pairs, pose classes, distances and verdict."""
    index = S.Index(root)
    names = S.placement_nodes(index, root)
    top = S.Search(index).node(root, T.IDENTITY, ())
    out = []
    for check in record['checks']:
        t0 = time.perf_counter()
        found = S.find(index, top, check, names)
        t1 = time.perf_counter()
        limit = float(Fraction(check.get('limit', '0')))
        rows = []
        for key, c in found.classes.items():
            a, b = c['example']
            rel = T.compose(T.inverse(a.t), b.t)
            dist = distance(shapes[a.obj.content_sha256], shapes[b.obj.content_sha256], rel)
            row = {'pairs': c['count'], 'distance': dist, 'example': [S.path_text(a.path), S.path_text(b.path)],
                   'pose': _pose_text(key)}
            if check['kind'] == 'no_interference':
                row['overlap'] = overlap(shapes[a.obj.content_sha256], shapes[b.obj.content_sha256], rel) \
                    if dist <= TOL else 0.0
                row['holds'] = row['overlap'] <= OVERLAP
            else:
                row['holds'] = dist >= limit - TOL
            rows.append(row)
        rows.sort(key=lambda r: (r['distance'], r['pose']))
        failing = [r for r in rows if not r['holds']]
        out.append({'id': check['id'], 'kind': check['kind'], 'text': check['text'],
                    'candidate_pairs': found.pairs, 'pose_classes': len(rows),
                    'min_distance': rows[0]['distance'] if rows else None,
                    'state': 'passed' if not failing else 'failed',
                    'failing_pairs': sum(r['pairs'] for r in failing), 'classes': rows,
                    'seconds': {'index': round(t1 - t0, 3), 'distances': round(time.perf_counter() - t1, 3)}})
    return out


def _pose_text(key) -> str:
    if key[0] == 'single':
        return 'single ' + key[1] + ' ' + key[2]
    ha, hb, (r, v) = key
    return f'{ha[:12]} {hb[:12]} R={list(r)} t={[str(x) for x in v]}'


def run(graph, *, step_path: Path | None = None, sample: int | None = None) -> dict:
    """The build, checks and STEP of an assembly graph."""
    from . import assembly_step
    t0 = time.perf_counter()
    root, _ = T.load(graph)
    parts = T.parts_of(root)
    shapes, builds = build_parts(graph, parts)
    for h, p in parts.items():
        p.box = box(shapes[h])
    t1 = time.perf_counter()
    record = graph.units[graph.root].compiled.record
    checks = measure_checks(root, record, shapes)
    t2 = time.perf_counter()
    result = {'ok': True, 'distinct_parts': len(parts), 'parts_built': builds, 'leaves': record['leaves'],
              'checks': checks, 'seconds': {'build': round(t1 - t0, 3), 'checks': round(t2 - t1, 3)}}
    if step_path is not None:
        written = assembly_step.write(root, shapes, step_path)
        t3 = time.perf_counter()
        back = assembly_step.reread(step_path)
        t4 = time.perf_counter()
        expected = sorted(_flat(t) for _, _, t in T.leaves(root))
        got = sorted(back.get('locations', []))
        worst = max((abs(a - b) for x, y in zip(expected, got) for a, b in zip(x, y)), default=None) \
            if len(expected) == len(got) else None
        result['step'] = {**written, 'reread_ok': back['ok'], 'reread_products': back.get('products'),
                          'reread_solids': back.get('solids'), 'max_placement_error_mm': worst,
                          'seconds': {'write': round(t3 - t2, 3), 'reread': round(t4 - t3, 3)}}
    return result


def _flat(t) -> tuple:
    r, v = t
    return tuple(float(x) for i in range(3) for x in (*r[i], v[i]))


def main(argv=None) -> int:
    """``python -m engineering.program.assembly_build request.json out.json``: one job under the memory cap."""
    import resource
    argv = sys.argv[1:] if argv is None else argv
    request = json.loads(Path(argv[0]).read_text())
    cap = int(request.get('memory_cap', MEMORY_CAP))
    resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    out_path = Path(argv[1])
    try:
        from engineering.language.units import compile_units
        store = {h: s.encode() for h, s in request['store'].items()}
        graph = compile_units(request['root'].encode(), store.get)
        result = run(graph, step_path=Path(request['step_path']) if request.get('step_path') else None)
    except MemoryError:
        result = {'ok': False, 'error': {'code': 'MEL-R012', 'message': f'the worker went over its {cap:,}-byte '
                                         'memory cap; nothing was written'}}
        if request.get('step_path'):
            Path(request['step_path']).unlink(missing_ok=True)
    out_path.write_text(json.dumps(result, default=str))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
