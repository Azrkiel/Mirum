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
    points, triangles, owner, flat, faces, edges, counts, lines = [], [], [], [], [], [], [], []
    by_edge: dict = {}
    for n, face in enumerate(occt._faces(shape)):
        faces.append(face)
        normal, _ = occt._face_normal(face)
        flat.append(None if normal is None else [round(v, 9) for v in normal])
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
        counts.append(len(nodes))
        lines += [points[found[0] + k - 1] for k in nodes]
    return {'low': box[:3], 'high': box[3:], 'volume': low_high['volume'], 'points': _pack(points, '<f4'),
            'triangles': _pack(triangles, '<u4'), 'face': _pack(owner, '<u4'), 'flat': flat,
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


def run(job: dict, occt) -> dict:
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
            _kept.clear()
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
