"""Builds a design again and again for the editor: ``python -I edit_worker.py``, one job per line on stdin.

It stays alive between edits and keeps the body of every step, so a change rebuilds only what comes after it. It makes a
picture and nothing else. The files a person keeps come from ``worker.py``, built from nothing in a process of its own.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import signal
import sys
from pathlib import Path

if __package__ in (None, ''):  # run as a script: -I keeps this folder and the current one off sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mirum_terminal import use_backend  # noqa: E402

KEPT = 600  # bodies of steps, the ones used least recently dropped first
_kept: dict = {}


def step_keys(ir: dict) -> dict:
    """{step id: what decides its body}: its own numbers and those of everything it is made from. Names count, because
    each face remembers the names of the steps that made it."""
    keys: dict = {}
    for step in ir['construction']['steps']:
        inputs = []
        todo = list(step['args'].values())
        while todo:
            value = todo.pop()
            if value['kind'] == 'ref':
                inputs.append(value['target'].partition('.')[0])
            elif value['kind'] == 'list':
                todo += value['items']
        body = [step['id'], step['operation'], step['args'], [keys[i] for i in sorted({*inputs, *step.get('inputs', ())})]]
        keys[step['id']] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    return keys


class Keeper:
    """What ``build()`` asks for the body of an unchanged step. Bodies go in and out as copies, because the kernel
    changes its inputs in place."""

    def __init__(self, occt, keys: dict, origins: dict):
        self.occt, self.keys, self.origins, self.reused = occt, keys, origins, []

    def reuse(self, sid, shapes, signatures) -> bool:
        key = self.keys[sid]
        if key not in _kept:
            return False
        shape, signature, made_by = _kept[key] = _kept.pop(key)
        shapes[sid] = self.occt._copy(shape)
        if signature is not None:
            signatures[sid] = signature
        self.origins[sid] = list(zip(self.occt._faces(shapes[sid]), made_by, strict=True))  # a copy keeps the order of faces
        self.reused.append(sid)
        return True

    def store(self, sid, shape, signature) -> None:
        _kept[self.keys[sid]] = (self.occt._copy(shape), signature, [steps for _, steps in self.origins[sid]])
        while len(_kept) > KEPT:
            del _kept[next(iter(_kept))]


def _pack(values, kind: str) -> str:
    import numpy as np
    return base64.b64encode(np.asarray(values, dtype=kind).tobytes()).decode('ascii')


def _unique_edges(occt, shape) -> list:
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape
    found = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_EDGE, found)
    return [TopoDS.Edge_s(found.FindKey(k)) for k in range(1, found.Extent() + 1)]


def _middle(face) -> list:
    """The middle of a flat face, where a point for an assembly goes. Of a ring that is the middle of its hole."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    found = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, found)
    p = found.CentreOfMass()
    return [round(v, 7) for v in (p.X(), p.Y(), p.Z())]


def _centre(edge) -> list | None:
    """The middle of an edge that goes all the way round."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Circle
    curve = BRepAdaptor_Curve(edge)
    if curve.GetType() != GeomAbs_Circle or abs(curve.LastParameter() - curve.FirstParameter()) < 2 * math.pi - 1e-6:
        return None
    p = curve.Circle().Location()
    return [round(v, 7) for v in (p.X(), p.Y(), p.Z())]


def picture(occt, shape, made_by) -> tuple[dict, list, list]:
    """(the mesh with the steps behind each face, its faces, its edges)."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_REVERSED
    from OCP.TopLoc import TopLoc_Location
    low_high = occt.measure(shape)
    box = low_high['bbox']
    size = max(math.dist(box[:3], box[3:]), 1e-3)
    BRepMesh_IncrementalMesh(shape, max(size / 2500, 0.005), False, 0.2, True)
    points, triangles, owner, flat, middle, faces, edges, counts, lines, round_ = [], [], [], [], [], [], [], [], [], []
    by_edge: dict = {}
    for n, face in enumerate(occt._faces(shape)):
        faces.append(face)
        normal, _ = occt._face_normal(face)
        flat.append(None if normal is None else [round(v, 9) for v in normal])
        middle.append(None if normal is None else _middle(face))
        place = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face, place)
        if mesh is None:
            continue
        start, move, moved = len(points), place.Transformation(), not place.IsIdentity()
        for k in range(1, mesh.NbNodes() + 1):
            p = mesh.Node(k)
            if moved:
                p = p.Transformed(move)
            points.append((p.X(), p.Y(), p.Z()))
        turned = face.Orientation() == TopAbs_REVERSED
        for k in range(1, mesh.NbTriangles() + 1):
            a, b, c = mesh.Triangle(k).Get()
            triangles.append((start + a - 1, start + (c if turned else b) - 1, start + (b if turned else c) - 1))
            owner.append(n)
        for edge in occt.explore(face, occt.O['TopAbs_EDGE']):
            edge = occt.O['TopoDS'].Edge_s(edge)
            line = BRep_Tool.PolygonOnTriangulation_s(edge, mesh, place)
            if line is not None and not BRep_Tool.IsClosed_s(edge, face):  # a seam is where a round face meets itself
                by_edge.setdefault(hash(edge), []).append((edge, start, line))
    for edge in _unique_edges(occt, shape):
        found = next(((s, line) for e, s, line in by_edge.get(hash(edge), ()) if e.IsSame(edge)), None)
        if found is None:
            continue
        nodes = [found[1].Node(k) for k in range(1, found[1].NbNodes() + 1)]
        edges.append(edge)
        round_.append(_centre(edge))
        counts.append(len(nodes))
        lines += [points[found[0] + k - 1] for k in nodes]
    return {'low': box[:3], 'high': box[3:], 'volume': low_high['volume'], 'points': _pack(points, '<f4'),
            'triangles': _pack(triangles, '<u4'), 'face': _pack(owner, '<u4'), 'flat': flat, 'middle': middle, 'round': round_,
            'made_by': [list(steps) for steps in made_by], 'edge_points': _pack(lines, '<f4'), 'edge_counts': counts}, faces, edges


def choices(occt, faces: list, edges: list, signatures: dict) -> dict:
    """The names that the language has for the edges and faces of a body: {'edges': {name: [edge numbers]}, ...}."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Builder
    from OCP.BRepBndLib import BRepBndLib
    from OCP.TopoDS import TopoDS_Compound

    def boxed(shapes):
        out = []
        for s in shapes:
            box = Bnd_Box()
            BRepBndLib.Add_s(s, box, False)
            box.Enlarge(1e-3)
            out.append((s, box))
        return out
    near = {'edges': boxed(edges), 'faces': boxed(faces)}

    def numbers(signature, what):
        point = occt.pnt(signature[1])
        builder, some = BRep_Builder(), TopoDS_Compound()
        builder.MakeCompound(some)
        for s, box in near[what]:
            if signature[0] == 'plane' or not box.IsOut(point):  # a plane's point can lie off the face itself
                builder.Add(some, s)
        hits = occt.match(some, signature)
        return [k for k, (s, _) in enumerate(near[what]) if any(s.IsSame(h) for h in hits)]
    out: dict = {'edges': {}, 'faces': {}}
    for step, named in signatures.items():
        for selector, signs in named.items():
            what = 'edges' if 'edge' in selector else 'faces'
            found = [numbers(s, what) for s in signs]
            if all(found):
                out[what][f'{step}.{selector}'] = sorted({n for some in found for n in some})
    return out


_shapes: dict = {}  # content hash of a part -> its body
_pictures: dict = {}  # the same -> its mesh as numbers
_between: dict = {}  # two parts and how they lie to each other -> (distance, shared volume)
LOOSE_LIMIT = 1_500_000  # triangles of one picture; a browser gets slow beyond that
SLICE_S = 1.5  # how long one answer about overlaps may take, so that the next picture never waits long


def _part_shape(occt, name: str, compiled) -> object:
    from engineering.program.ir_v0_2 import canonical_json_v2
    h = compiled.hashes[name]
    if h not in _shapes and name in compiled.bought:
        _shapes[h] = _bought(occt, compiled.unit(name).file_sha256, label=name)
    if h not in _shapes:
        ir = json.loads(canonical_json_v2(compiled.unit(name).ir))
        origins: dict = {}
        shapes, _ = occt.build(ir, cache=Keeper(occt, step_keys(ir), origins), signatures={}, origins=origins)
        shape = shapes[ir['output']]
        if occt.measure(shape)['solids'] != 1:
            raise occt.StepFailure('MEL-X004', ir['output'], 'it leaves the part in separate pieces')
        _shapes[h] = shape
        while len(_shapes) > KEPT:
            gone = next(iter(_shapes))
            _pictures.pop(gone, None)
            del _shapes[gone]
    return _shapes[h]


def _bought(occt, digest: str, *, label: str):
    """The shape of a bought part, from the copy of its STEP file that Mirum keeps."""
    from engineering.program import solid_build
    from mirum_terminal import solids
    path = solids.file(digest)
    if path is None:
        raise occt.StepFailure(solid_build.CODE, label, 'its STEP file is not there any more. Add it again from its file')
    try:
        return solid_build.read(path, digest)[0]
    except solid_build.Refused as exc:
        raise occt.StepFailure(solid_build.CODE, label, f'it cannot be used. {exc}') from None


_turning: dict = {}  # what the parts of a joint measured: two parts and how they lie to each other -> (distance, shared volume)
_way: dict = {}  # the assembly whose joints are being checked, how far that is and what it found


def _ways(compiled, unit: str, shapes: dict, between) -> dict:
    """What the joints of an assembly hit on their way, a little further with every answer."""
    import time
    from engineering.program import assembly_build, assembly_tree, motion
    from mirum_terminal import worker
    h = compiled.hashes[unit]
    record = compiled.unit(unit).record
    if _way.get('of') != h:
        placed = assembly_tree.load(compiled.graph, loose=h)[1][h]
        kernel = assembly_build.kernel(shapes)
        boxes = {p: assembly_build.box(s) for p, s in shapes.items()}
        for p, part in assembly_tree.parts_of(placed).items():
            part.box = boxes[p]

        def measure(a, b, rel):  # a joint whose own numbers changed goes through many of the same places again
            key = a, b, tuple(round(float(x), 9) for r, v in zip(*rel) for x in (*r, v))
            if key not in _turning:
                _turning[key] = kernel(a, b, rel)
            return _turning[key]

        def work():
            for check in record['checks']:
                if check['kind'] == 'moves':
                    for row in motion.check(placed, record, check, measure, boxes):
                        if row is not None:
                            _way['found'].append(row)
                        yield
        if len(_turning) > 400_000:
            _turning.clear()
        _way.update(of=h, work=work(), found=[])
    began = time.monotonic()
    for _ in _way['work']:
        if time.monotonic() - began > SLICE_S:
            return {'done': False}
    rows, notes = worker._ways(_way['found'], between)
    return {'done': True, 'rows': rows, 'notes': notes, 'joints': [{'name': j['name'], 'hits': j['hits']} for j in worker._joints(record, _way['found'], between)]}


def assembly(job: dict, occt) -> dict:
    """A picture of an assembly as one mesh, with the placement that each face belongs to; or, with ``measure``, which of
    its parts overlap, a little more with every answer."""
    import time
    import numpy as np
    from engineering.program import assembly_build, assembly_tree
    from mirum_terminal.assembly import Model, compile_model, label
    from mirum_terminal.worker import Between
    compiled = compile_model(Model.of(job['model']))
    if 'pocket' in job:
        from mirum_terminal.circuits.pocket import NoRoom, inside
        try:
            return {'pocket': inside(_part_shape(occt, job['unit'], compiled), **job['pocket'])}
        except (NoRoom, occt.StepFailure) as exc:
            return {'pocket': {'refused': str(exc) if isinstance(exc, NoRoom) else exc.message}}
    top = assembly_tree.load(compiled.graph)[1][compiled.hashes[job['unit']]]
    shapes = {}
    for h, part in assembly_tree.parts_of(top).items():
        name = compiled.names[h]
        try:
            shapes[h] = _part_shape(occt, name, compiled)
        except occt.StepFailure as exc:
            return {'failed': {'step': None, 'design': name, 'message': f'{label(name)}: {exc.message}', 'code': exc.code}}
        part.box = assembly_build.box(shapes[h])
    between = Between.__new__(Between)
    between.place(top, compiled)
    if job.get('ways'):
        return {'measured': _ways(compiled, job['unit'], shapes, between)}
    if job.get('measure'):
        began, before = time.monotonic(), len(_between)
        for _ in between.measure(shapes, assembly_build, _between):
            if len(_between) > before and time.monotonic() - began > SLICE_S:
                return {'measured': {'done': False}}
        rows = sorted(between.overlaps, key=lambda o: -o[2])
        return {'measured': {'done': True, 'count': len(rows), 'loose': between.adrift(),
                             'overlaps': [{'parts': [a, b], 'volume': v, 'placed': between.items(a, b)} for a, b, v in rows[:50]]}}
    points, triangles, owner, made_by, lines, counts, edge_of, start, faces = [], [], [], [], [], [], [], 0, 0
    for leaf in between.leaves:
        if leaf.part not in _pictures:
            shape = shapes[leaf.part]
            m = picture(occt, shape, [()] * len(occt._faces(shape)))[0]
            _pictures[leaf.part] = {
                'points': np.frombuffer(base64.b64decode(m['points']), '<f4').reshape(-1, 3), 'edge_counts': m['edge_counts'],
                'triangles': np.frombuffer(base64.b64decode(m['triangles']), '<u4').reshape(-1, 3), 'volume': m['volume'],
                'edge_points': np.frombuffer(base64.b64decode(m['edge_points']), '<f4').reshape(-1, 3)}
        m, place = _pictures[leaf.part], np.array(leaf.matrix).reshape(3, 4)
        points.append(m['points'] @ place[:, :3].T + place[:, 3])
        lines.append(m['edge_points'] @ place[:, :3].T + place[:, 3])
        triangles.append(m['triangles'] + start)
        owner.append(np.full(len(m['triangles']), faces))
        counts += m['edge_counts']
        edge_of += [faces] * len(m['edge_counts'])
        made_by.append([top.items[leaf.item].name])
        start, faces = start + len(m['points']), faces + 1
        if sum(map(len, triangles)) > LOOSE_LIMIT:
            return {'failed': {'step': None, 'message': 'it has too much surface detail to show here', 'code': 'detail'}}
    low, high = between.box
    return {'model': {'low': low, 'high': high, 'volume': sum(_pictures[leaf.part]['volume'] for leaf in between.leaves),
                      'points': _pack(np.concatenate(points), '<f4'), 'triangles': _pack(np.concatenate(triangles), '<u4'),
                      'face': _pack(np.concatenate(owner), '<u4'), 'flat': [None] * faces, 'made_by': made_by,
                      'edge_points': _pack(np.concatenate(lines), '<f4'), 'edge_counts': counts, 'edge_of': edge_of, 'reused': 0}}


def run(job: dict, occt) -> dict:
    if 'model' in job:
        return assembly(job, occt)
    if 'solid' in job:
        try:
            shape = _bought(occt, job['solid'], label='solid')
        except occt.StepFailure as exc:
            return {'failed': {'step': None, 'message': exc.message, 'code': exc.code}}
        return {'model': {**picture(occt, shape, [()] * len(occt._faces(shape)))[0], 'reused': 0}}
    ir = job['ir']
    origins, signatures = {}, {}
    keeper = Keeper(occt, step_keys(ir), origins)
    try:
        shapes, _ = occt.build(ir, cache=keeper, signatures=signatures, origins=origins)
    except occt.StepFailure as exc:
        return {'failed': {'step': exc.step, 'message': exc.message, 'code': exc.code}}
    shape = shapes[ir['output']]
    made, faces, edges = picture(occt, shape, [steps for _, steps in origins[ir['output']]])
    if job.get('choices'):
        made['choices'] = choices(occt, faces, edges, signatures)
    made['reused'] = len(keeper.reused)
    return {'model': made}


def main() -> int:
    from mirum_terminal.worker import MEMORY_LIMIT, _limit_memory
    lines = os.fdopen(os.dup(1), 'w', encoding='utf-8', buffering=1)
    os.dup2(2, 1)  # the kernel prints there
    _limit_memory(MEMORY_LIMIT)
    use_backend()
    from engineering.program.adapters import _occt_construct_worker as occt
    occt._load_occ()
    for line in sys.stdin.buffer:  # ends when the editor closes the pipe, and also when the editor itself is gone
        job = json.loads(line)
        if hasattr(signal, 'alarm'):  # with the editor gone, nobody else would stop a build that never ends
            signal.alarm(int(job['timeout_s']) + 30)
        try:
            answer = run(job, occt)
        except MemoryError:
            for kept in (_kept, _shapes, _pictures, _between, _turning, _way):
                kept.clear()
            answer = {'failed': {'step': None, 'message': 'the part needs more memory than Mirum allows', 'code': 'memory'}}
        except Exception as exc:  # noqa: BLE001 - one line for the person, the traceback to the log
            import traceback
            traceback.print_exc()
            answer = {'failed': {'step': None, 'message': f'{type(exc).__name__}: {str(exc)[:200]}', 'code': 'unexpected'}}
        if hasattr(signal, 'alarm'):
            signal.alarm(0)
        lines.write(json.dumps(answer) + '\n')
    return 0


if __name__ == '__main__':
    code = main()
    sys.stderr.flush()
    os._exit(code)
