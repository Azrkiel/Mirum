"""Reverie 0.5 (U3.4, U3.5, U3.7): build an assembly's distinct parts once, measure its checks, write its STEP.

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

import numpy as np
from fractions import Fraction
from pathlib import Path

from . import assembly_tree as T
from . import motion as M
from . import solid_build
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


def build_parts(graph, parts: dict, built: dict | None = None) -> tuple[dict, int]:
    """content hash -> built shape, for every distinct part; each is built once per request (``built`` is shared
    by every assembly unit of the request). Returns (shapes, builds so far)."""
    from engineering.program.adapters import _occt_construct_worker as W
    units = {h: {'ir': json.loads(u.compiled.ir_bytes), 'exports': [dict(e) for e in u.compiled.exports]}
             for h, u in graph.units.items() if u.compiled.unit_kind not in ('assembly', 'solid')}
    built = {} if built is None else built
    shapes = {}
    for h in parts:  # W._import builds a part (and the parts it imports) once per content hash
        shapes[h] = W._import('part', {'content_sha256': {'text': h}}, units, built)[0]
    builds = len(built)
    return shapes, builds


def part_shape(step_path: Path):
    """The one solid of a part's delivered STEP file."""
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    reader = STEPControl_Reader()
    if reader.ReadFile(str(step_path)) != IFSelect_RetDone:
        raise RuntimeError(f'could not read {step_path.name}')
    reader.TransferRoots()
    return reader.OneShape()


def local_environment() -> dict:
    """U4.2: this process's build environment (S2's BuildEnvironment: adapter version, OCP wheel hash, tolerance
    policy, C library), the key of every build-store entry it makes or reads. The construct workers it starts run
    the same interpreter and wheel."""
    from engineering.program.adapters import _occt_construct_worker as W
    from engineering.program.adapters.occt import CONSTRUCT_ADAPTER_VERSION
    from engineering.program.step_hash import BuildEnvironment
    env = W.environment()
    return BuildEnvironment(adapter_version=CONSTRUCT_ADAPTER_VERSION, ocp_wheel_sha256=env['ocp_wheel_sha256'],
                            tolerance_policy=env['tolerance_policy'], c_library=env['c_library']).as_dict()


def certify(graph, sources: dict, out_dir: Path, *, step: bool = True, brep_limit: int = 10_000,
            workers: int = 1, store=None, environment: dict | None = None, files: dict | None = None) -> dict:
    """Build, measure and certify every unit of an assembly request: each distinct part once in the construct
    worker (its certificate once), then every assembly unit, imports first, from the parts' delivered STEP files.
    U4.1: ``workers`` > 1 builds parts in that many construct workers at once (each part is independent: a worker
    builds a part's own imports); results are merged by content hash, so the order of completion changes nothing.
    U4.2: with ``store`` (a BuildStore) and ``environment``, each fresh part build is compared with the stored entry
    (a difference is a forged or stale entry, reported) and then stored; nothing stored reaches a certificate.
    ``files`` (Reverie 0.7): content hash of a STEP file -> its path, for the solids of the request.
    Returns {'certificates': content hash -> certificate, 'measurements', 'part_builds', 'part_certificates'}."""
    from concurrent.futures import ThreadPoolExecutor
    from engineering.program.adapters.occt import OcctConstructAdapter
    from engineering.program.certificate import certificate as part_certificate
    from engineering.program.source_map import source_map
    from . import assembly_certificate as AC
    adapter = OcctConstructAdapter()
    units = {h: {'ir': json.loads(u.compiled.ir_bytes), 'exports': [dict(e) for e in u.compiled.exports]}
             for h, u in graph.units.items() if u.compiled.unit_kind not in ('assembly', 'solid')}
    certs, measurements, shapes = {}, {}, {}
    counts = {'part_builds': 0, 'part_certificates': 0}
    store_checks: dict = {}
    order = _imports_first(graph)
    part_order = [h for h in order if graph.units[h].compiled.unit_kind not in ('assembly', 'solid')]
    for h in order:
        u = graph.units[h]
        if u.compiled.unit_kind == 'solid':
            shapes[h], measurements[h] = _solid(u.compiled, files or {})
            certs[h] = solid_build.certificate(u.compiled, measurements[h])

    def build_one(h):
        d = out_dir / ('part-' + h[:16])
        d.mkdir(parents=True, exist_ok=True)
        return adapter.build_sync(graph.units[h].compiled.ir, d, units)

    if workers > 1 and len(part_order) > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = dict(zip(part_order, pool.map(build_one, part_order)))
    else:
        results = {h: build_one(h) for h in part_order}
    for h in part_order:
        u = graph.units[h]
        result = results[h]
        counts['part_builds'] += 1
        m = ({'ok': True, 'measured': dict(result.measured), 'reread': dict(result.reread),
              'predicates': [dict(p) for p in result.predicates], 'step_sha256': result.step_sha256}
             if result.ok else {'ok': False})
        measurements[h] = m
        cert = part_certificate(u.compiled, source_map(sources[h]), measurement=m)
        cert['unit'] = {'kind': u.compiled.unit_kind, 'content_sha256': h,
                        'interface_sha256': u.compiled.interface_sha256}
        certs[h] = cert
        counts['part_certificates'] += 1
        if result.ok:
            shapes[h] = part_shape(result.step_path)
            if store is not None and environment is not None:
                data = result.step_path.read_bytes()
                store_checks[h] = store.check(h, environment, step=data, report=m, certificate=cert)
                if store_checks[h] != 'equal':
                    store.put(h, environment, step=data, report=m, certificate=cert)
    for h in order:
        u = graph.units[h]
        if u.compiled.unit_kind != 'assembly':
            continue
        if any(not measurements.get(p, {}).get('ok', True) for p in _part_closure(graph, h)):
            m = {'ok': False, 'error': 'a part did not build'}
        else:
            m = run(graph, unit=h, shapes=shapes, brep_limit=brep_limit,
                    step_path=(out_dir / 'model.step') if step and h == graph.root else None)
            m['parts_built'] = counts['part_builds']  # by the construct workers, each distinct part once
        measurements[h] = m
        certs[h] = AC.certificate(u.compiled, measurement=m, children=certs)
    out = {'certificates': certs, 'measurements': measurements, **counts}
    if store is not None:
        out['store'] = store_checks
    return out


def _solid(compiled, files: dict) -> tuple:
    """(the shape, the measurement) of a solid, or (None, why there is none)."""
    path = files.get(compiled.file_sha256)
    if path is None:
        return None, {'ok': False, 'code': solid_build.CODE, 'error': 'Its STEP file is not there'}
    try:
        return solid_build.read(path, compiled.file_sha256)
    except (OSError, solid_build.Refused) as exc:
        return None, {'ok': False, 'code': solid_build.CODE, 'error': str(exc)}


def _imports_first(graph) -> list:
    out, seen = [], set()

    def visit(h):
        if h in seen:
            return
        seen.add(h)
        for c in graph.units[h].children:
            visit(c)
        out.append(h)
    visit(graph.root)
    return out


def _part_closure(graph, h) -> set:
    out, stack = set(), list(graph.units[h].children)
    while stack:
        c = stack.pop()
        if c not in out:
            out.add(c)
            stack.extend(graph.units[c].children)
    return {c for c in out if graph.units[c].compiled.unit_kind != 'assembly'}


def box(shape) -> tuple:
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box
    b = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, b, False, False)
    return b.Get()


def bodies(shape) -> list:
    """The solids of a part: one, or for a solid of a STEP file (Reverie 0.7) as many as the file has."""
    from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    if shape.ShapeType() != TopAbs_COMPOUND:
        return [shape]
    out, at = [], TopExp_Explorer(shape, TopAbs_SOLID)
    while at.More():
        out.append(at.Current())
        at.Next()
    return out


def _pairs(shape_a, shape_b, rel) -> list | None:
    """[(how far their boxes are apart at least, a body, another)], nearest first, or None for one body and one body. The kernel
    looks inside a solid, but not inside a group of them, and it may not be asked for what groups of touching bodies share."""
    a, b = bodies(shape_a), bodies(shape_b)
    if len(a) == len(b) == 1:
        return None
    b = [_moved(s, rel) for s in b]
    boxes = [[_rough(s) for s in some] for some in (a, b)]

    def gap(p, q) -> float:
        return sum(max(0.0, p[k] - q[k + 3], q[k] - p[k + 3]) ** 2 for k in range(3)) ** .5
    return sorted(((gap(p, q), x, y) for p, x in zip(boxes[0], a) for q, y in zip(boxes[1], b)), key=lambda row: row[0])


def _rough(shape) -> tuple:
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box
    b = Bnd_Box()
    BRepBndLib.Add_s(shape, b, False)
    return b.Get()


def distance(shape_a, shape_b, rel) -> float:
    pairs = _pairs(shape_a, shape_b, rel)
    if pairs is None:
        return _distance(shape_a, _moved(shape_b, rel))
    best = float('inf')
    for gap, a, b in pairs:
        if gap >= best or best == 0:
            break
        best = min(best, _distance(a, b))
    return best


def _distance(shape_a, shape_b) -> float:
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    d = BRepExtrema_DistShapeShape(shape_a, shape_b)
    if not d.IsDone():
        raise RuntimeError('distance not computed')
    return d.Value()


def overlap(shape_a, shape_b, rel) -> float:
    pairs = _pairs(shape_a, shape_b, rel)
    if pairs is None:
        return _overlap(shape_a, _moved(shape_b, rel))
    return sum(_overlap(a, b) for gap, a, b in pairs if gap <= TOL)


def _overlap(shape_a, shape_b) -> float:
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    common = BRepAlgoAPI_Common(shape_a, shape_b)
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(common.Shape(), props)
    return props.Mass()


def kernel(shapes: dict):
    """``measure`` for ``motion``: OCCT's distance between two parts, and the room that they share where they touch."""
    def measure(a, b, rel):
        d = distance(shapes[a], shapes[b], rel)
        return d, overlap(shapes[a], shapes[b], rel) if d <= TOL else 0.0
    return measure


def measure_checks(root, record: dict, shapes: dict, placed=None, going=None) -> list[dict]:
    """Each check of the root assembly: its candidate pairs, pose classes, distances and verdict. ``placed``: the root with its
    joints at 0, for ``check moves`` (0.7). ``going``: called with that check after each of its measurements, and with False it ends there."""
    index = S.Index(root)
    names = S.placement_nodes(index, root)
    top = S.Search(index).node(root, T.IDENTITY, ())
    out = []
    for check in record['checks']:
        t0 = time.perf_counter()
        if check['kind'] == 'moves':
            boxes = {h: p.box for h, p in T.parts_of(placed).items()}
            for row in M.check(placed, record, check, kernel(shapes), boxes):
                if row is None and going is not None and going(check) is False:
                    row = M.not_evaluated(check, 'there was no time left for it')
                if row is not None:
                    break
            out.append({**row, 'seconds': {'moves': round(time.perf_counter() - t0, 3)}})
            continue
        found = S.find(index, top, check, names)
        t1 = time.perf_counter()
        limit = float(Fraction(check.get('limit', '0')))
        rows = []
        for key, c in found.classes.items():
            a, b = c['example']
            rel = T.compose(T.inverse(a.t), b.t)
            dist = distance(shapes[a.obj.content_sha256], shapes[b.obj.content_sha256], rel)
            row = {'key': key, 'pairs': c['count'], 'distance': dist, 'example': [S.path_text(a.path), S.path_text(b.path)],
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


def run(graph, *, unit: str | None = None, step_path: Path | None = None, brep_limit: int = 10_000,
        built: dict | None = None, shapes: dict | None = None, names: dict | None = None, going=None) -> dict:
    """The build, checks and STEP of one assembly unit of a graph (the root by default). ``names``: content hash ->
    what the STEP file calls that part or assembly, instead of its hash. ``going``: as in ``measure_checks``."""
    t0 = time.perf_counter()
    h = graph.root if unit is None else unit
    record = graph.units[h].compiled.record
    _, nodes = T.load(graph, loose=h)
    placed = nodes[h]
    root = T.with_joints(placed, record)
    parts = T.parts_of(root)
    if shapes is None:  # built here, each part once; certify() passes the parts its workers built instead
        built = {} if built is None else built
        shapes, builds = build_parts(graph, parts, built)
    else:
        builds = 0
    for ph, p in parts.items():
        p.box = box(shapes[ph])
    t1 = time.perf_counter()
    checks = measure_checks(root, record, shapes, placed, going)
    t2 = time.perf_counter()
    result = {'ok': True, 'distinct_parts': len(parts), 'parts_built': builds, 'leaves': record['leaves'],
              'boxes': {ph: list(p.box) for ph, p in sorted(parts.items())},
              'checks': checks, 'seconds': {'build': round(t1 - t0, 3), 'checks': round(t2 - t1, 3)}}
    if step_path is not None:
        result['step'] = step_check(root, shapes, step_path, brep_limit=brep_limit, names=names)
    return result


def step_check(root, shapes: dict, step_path: Path, *, brep_limit: int = 10_000, names: dict | None = None) -> dict:
    """Write the STEP, re-read it in OCCT and compare every placed part with the tree, within 1e-6 mm."""
    from . import assembly_step
    t0 = time.perf_counter()
    written = assembly_step.write(root, shapes, step_path, names)
    t1 = time.perf_counter()
    back = assembly_step.reread_model(step_path)
    t2 = time.perf_counter()
    exp_names, exp_mats = _expected(root, names)
    worst, count_ok = None, False
    if back['ok']:
        got_ids = back['leaf_names']
        got_names = np.array(back['names'], dtype=object)[got_ids] if len(got_ids) else np.array([], dtype=object)
        count_ok = len(got_ids) == len(exp_names)
        if count_ok:
            worst = _match(exp_names, exp_mats, got_names, back['leaf_matrices'])
    out = {**written, 'reread_ok': back['ok'], 'reread_products': back.get('products'),
           'reread_instances': back.get('instances'), 'reread_leaves': int(len(back.get('leaf_names', ()))),
           'expected_leaves': len(exp_names), 'max_placement_error_mm': worst,
           'matches': worst is not None and worst <= 1e-6,
           'bytes_per_instance': round(written['bytes'] / max(1, written['instances']), 1),
           'seconds': {'write': round(t1 - t0, 3), 'reread_model': round(t2 - t1, 3)}}
    del back
    if len(exp_names) <= brep_limit:  # OCCT's B-rep transfer as well: the placed solids and their locations
        brep = assembly_step.reread(step_path)
        locs = np.array(brep.get('locations', []), dtype=float).reshape(-1, 3, 4)
        flat = np.array([m for m, (_, p, _) in zip(exp_mats, T.leaves(root)) for _ in bodies(shapes[p.content_sha256])]).reshape(-1, 3, 4)
        nameless = np.zeros(len(flat), dtype=int)  # the B-rep keeps no names: only where the solids are is compared
        out['brep'] = {'ok': brep['ok'], 'solids': brep.get('solids'),
                       'max_placement_error_mm': _match(nameless, flat, nameless, locs) if len(locs) == len(flat) else None,
                       'seconds': round(time.perf_counter() - t2, 3)}
    return out


def _expected(root, names: dict | None = None):
    """(part names, (n, 3, 4) matrices) of every leaf of the tree, as the STEP names its parts."""
    n = root.leaves if isinstance(root, T.Assembly) else 1
    from .assembly_step import product_name
    called = np.empty(n, dtype=object)
    mats = np.empty((n, 3, 4))
    k = 0
    for _, p, (r, v) in T.leaves(root):
        called[k] = product_name(p, names)
        for i in range(3):
            mats[k, i] = (float(r[i][0]), float(r[i][1]), float(r[i][2]), float(v[i]))
        k += 1
    return called[:k], mats[:k]


def _match(en, em, gn, gm) -> float | None:
    """The largest coordinate difference after sorting both sides by part and rounded placement; None when the
    parts do not line up."""
    def order(names, mats):
        # Two turns that mirror each other differ in one number only by its sign, so the last digits must not decide which comes first. The
        # shift keeps ordinary numbers away from the place where rounding goes up or down.
        keys = np.round(mats.reshape(len(mats), -1) + 3.7e-5, 4)
        _, name_ids = np.unique(names, return_inverse=True) if len(names) else (None, np.array([], dtype=int))
        return np.lexsort(tuple(keys[:, k] for k in reversed(range(12))) + (name_ids,))
    a, b = order(en, em), order(gn, gm)
    if not np.array_equal(en[a], gn[b]):
        return None
    return float(np.abs(em[a] - gm[b]).max()) if len(a) else 0.0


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
