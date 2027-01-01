"""OCCT worker for MEL 0.2 construction programs. Run as a script in an owned subprocess.

Reads one JSON request on stdin: {"ir": ProgramIR v0.2 record, "out_dir": path, "measure": [...]}.
Builds every step in order with OCP, writes the output solid to out_dir/model.step, re-reads that STEP
independently, measures it and evaluates the measured requirement predicates. Prints exactly one JSON
line. A failure names the step (``{"error": {"code", "step", "message"}}``); nothing else is guessed.
Stdlib plus OCP only; the pure geometry comes from engineering.program.construct_geometry.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from engineering.program import construct_geometry as G  # noqa: E402

TOL = 1e-5  # mm: selector matching tolerance (signatures are exact points of the defining geometry)
VOLUME_EPS = 1e-10  # relative precision of the adaptive volume integration
SPAN_EPS = 1e-4  # asked of the integral that goes piece by piece along splines
SPAN_EPS_CLOSE = 1e-6  # the same where it does not agree with the usual one: right to about a millionth, and slow
SPAN_SLACK = 1e-5  # how far two integrals may be apart for the same body


class StepFailure(Exception):
    def __init__(self, code: str, step: str, message: str):
        super().__init__(message)
        self.code, self.step, self.message = code, step, message


def _occ():
    from OCP import BRepAlgoAPI, BRepBuilderAPI, BRepFilletAPI, BRepOffsetAPI, BRepPrimAPI
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape, BRepExtrema_IsVertex
    from OCP.BRepGProp import BRepGProp
    from OCP.Bnd import Bnd_Box
    from OCP.GC import GC_MakeArcOfCircle, GC_MakeSegment
    from OCP.GProp import GProp_GProps
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopTools import TopTools_ListOfShape
    from OCP.TopoDS import TopoDS, TopoDS_Compound
    from OCP.BRep import BRep_Builder
    from OCP.gp import gp_Ax1, gp_Ax2, gp_Circ, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
    from OCP.ShapeFix import ShapeFix_Shape
    from OCP.APIHeaderSection import APIHeaderSection_MakeHeader
    from OCP.TCollection import TCollection_HAsciiString
    return locals()


O = None


def pnt(p):
    return O['gp_Pnt'](float(p[0]), float(p[1]), float(p[2]))


def vec(v):
    return O['gp_Vec'](float(v[0]), float(v[1]), float(v[2]))


def explore(shape, kind):
    exp = O['TopExp_Explorer'](shape, kind)
    out = []
    while exp.More():
        out.append(exp.Current())
        exp.Next()
    return out


def solids(shape):
    return explore(shape, O['TopAbs_SOLID'])


# ---------------------------------------------------------------- sketches

def wire_of(sketch: dict, step: str):
    BB = O['BRepBuilderAPI']
    segs = sketch['segments']
    if segs[0]['kind'] == 'circle':
        c = G.world(sketch, segs[0]['center'])
        n = G.PLANE_FRAMES[sketch['plane']][2]
        circ = O['gp_Circ'](O['gp_Ax2'](pnt(c), O['gp_Dir'](*n)), segs[0]['radius'])
        edge = BB.BRepBuilderAPI_MakeEdge(circ).Edge()
        return BB.BRepBuilderAPI_MakeWire(edge).Wire()
    maker = BB.BRepBuilderAPI_MakeWire()
    for seg in segs:
        a, b = pnt(G.world(sketch, seg['start'])), pnt(G.world(sketch, seg['end']))
        if seg['kind'] == 'line':
            curve = O['GC_MakeSegment'](a, b).Value()
        elif 'points' in seg:  # Reverie 0.10
            curve = _spline([G.world(sketch, p) for p in seg['points']], seg['kind'] == 'loop')
        else:
            curve = O['GC_MakeArcOfCircle'](a, pnt(G.world(sketch, seg['via'])), b).Value()
        maker.Add(BB.BRepBuilderAPI_MakeEdge(curve).Edge())
    if not maker.IsDone():
        raise StepFailure('MEL-X002', step, 'the profile does not form a connected wire')
    return maker.Wire()


def _spline(points: list, closed: bool):
    """The cubic spline through points, by chord length: slope and curvature do not jump, closed or not (Reverie 0.10)."""
    if closed:
        return _closed_spline(points)
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.TColgp import TColgp_HArray1OfPnt
    array = TColgp_HArray1OfPnt(1, len(points))
    for k, p in enumerate(points, 1):
        array.SetValue(k, pnt(p))
    maker = GeomAPI_Interpolate(array, False, 1e-9)
    maker.Perform()
    return maker.Curve()


def _closed_spline(points: list):
    """The periodic cubic spline through points. It is worked out here: the kernel's own periodic interpolation lets the curvature jump at
    the first point, so its shape depends on which point that is. Each control point belongs to three knots that follow each other, and
    the curve passes a point as a mix of the control points before it, at it and after it."""
    import numpy as np
    from OCP.Geom import Geom_BSplineCurve
    from OCP.TColgp import TColgp_Array1OfPnt
    from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
    n = len(points)
    h = [math.dist(points[i], points[(i + 1) % n]) for i in range(n)]
    matrix = np.zeros((n, n))
    for i in range(n):
        a, b, c, d = h[i - 2], h[i - 1], h[i], h[(i + 1) % n]
        before, after = c * c / (a + b + c) / (b + c), b * b / (b + c + d) / (b + c)
        matrix[i, i - 1] += before
        matrix[i, (i + 1) % n] += after
        matrix[i, i] += 1 - before - after
    control = np.linalg.solve(matrix, np.array(points, float))
    poles, knots, times = TColgp_Array1OfPnt(1, n), TColStd_Array1OfReal(1, n + 1), TColStd_Array1OfInteger(1, n + 1)
    for i in range(n):
        poles.SetValue(i + 1, pnt(tuple(map(float, control[i - 1]))))
    for i in range(n + 1):
        knots.SetValue(i + 1, math.fsum(h[:i]))
        times.SetValue(i + 1, 1)
    return Geom_BSplineCurve(poles, knots, times, 3, True)


def face_of(sketch: dict, step: str):
    BB = O['BRepBuilderAPI']
    maker = BB.BRepBuilderAPI_MakeFace(wire_of(sketch, step), True)
    if not maker.IsDone():
        raise StepFailure('MEL-X002', step, 'the closed profile does not bound a planar face')
    return maker.Face()


# ---------------------------------------------------------------- selectors

def _parallel(a, b, sign: bool) -> bool:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return False
    d = sum(x * y for x, y in zip(a, b)) / (na * nb)
    return d > 1 - 1e-9 if sign else abs(d) > 1 - 1e-9


def _vertex(p):
    return O['BRepBuilderAPI'].BRepBuilderAPI_MakeVertex(pnt(p)).Vertex()


def _dist(a, b) -> float:
    d = O['BRepExtrema_DistShapeShape'](a, b)
    return d.Value() if d.IsDone() else math.inf


def _face_normal(face):
    adaptor = O['BRepAdaptor_Surface'](face)
    if adaptor.GetType() != O['GeomAbs_Plane']:
        return None, None
    plane = adaptor.Plane()
    d = plane.Axis().Direction()
    n = (d.X(), d.Y(), d.Z())
    from OCP.TopAbs import TopAbs_REVERSED
    if face.Orientation() == TopAbs_REVERSED:
        n = (-n[0], -n[1], -n[2])
    loc = plane.Location()
    return n, (loc.X(), loc.Y(), loc.Z())


def match(shape, signature):
    kind = signature[0]
    if kind == 'edge':
        _, p, t = signature
        v = _vertex(p)
        out = []
        for e in explore(shape, O['TopAbs_EDGE']):
            edge = O['TopoDS'].Edge_s(e)
            if _dist(v, edge) > TOL:
                continue
            curve = O['BRepAdaptor_Curve'](edge)
            ext = O['BRepExtrema_DistShapeShape'](v, edge)
            if not ext.IsDone() or ext.NbSolution() < 1:
                continue
            try:
                if ext.SupportTypeShape2(1) == O['BRepExtrema_IsVertex']:  # a full circle starts and ends at its point
                    param = O['BRep_Tool'].Parameter_s(O['TopoDS'].Vertex_s(ext.SupportOnShape2(1)), edge)
                else:
                    param = ext.ParOnEdgeS2(1)
                param = float(param[0] if isinstance(param, tuple) else param)
            except Exception:
                continue
            pt, d1 = O['gp_Pnt'](), O['gp_Vec']()
            curve.D1(param, pt, d1)
            if t is None or _parallel((d1.X(), d1.Y(), d1.Z()), t, False):
                out.append(edge)
        return _unique(out)
    if kind == 'face_point':
        v = _vertex(signature[1])
        return _unique([O['TopoDS'].Face_s(f) for f in explore(shape, O['TopAbs_FACE'])
                        if _dist(v, O['TopoDS'].Face_s(f)) <= TOL])
    # plane: ('plane', point, normal) with an oriented normal, or ('plane', point, None, axis) unsigned
    point = signature[1]
    normal = signature[2] if signature[2] is not None else signature[3]
    signed = signature[2] is not None
    out = []
    for f in explore(shape, O['TopAbs_FACE']):
        face = O['TopoDS'].Face_s(f)
        n, loc = _face_normal(face)
        if n is None or not _parallel(n, normal, signed):
            continue
        off = sum((point[i] - loc[i]) * n[i] for i in range(3))
        if abs(off) <= TOL:
            out.append(face)
    return _unique(out)


def _unique(shapes):
    out = []
    for s in shapes:
        if not any(s.IsSame(t) for t in out):
            out.append(s)
    return out


def resolve(shape, refs: list[str], signatures: dict, step: str, want: str):
    found = []
    for ref in refs:
        owner, selector = ref.split('.')
        hits = []
        for sig in signatures[owner][selector]:
            m = match(shape, sig)
            if not m:
                raise StepFailure('MEL-X003', step, f'{ref} no longer matches the body')
            hits += m
        found += hits
    return _unique(found)


# ---------------------------------------------------------------- steps

def build(ir: dict, times: list | None = None, cache: 'StepCache | None' = None, geometry: dict | None = None,
          units: dict | None = None, built: dict | None = None, signatures: dict | None = None,
          origins: dict | None = None):
    """``geometry`` (MEL speed S3): step ids whose shapes a cached verdict measures; each gets the SHA-256 of its
    B-rep text taken right after the step is built or reused, before a later step can change it in place.
    ``units`` (MEL 0.4, U2): content hash -> {"ir", "exports"} of every imported part; each part is built once
    per request (``built``) and each import gets a copy of its output and the signatures of its exports.
    ``origins`` (MEL roadmap M5): step id -> [(face, origin step id)] for every solid step, from the kernel's own
    history of each step; recording it changes no shape. Not used with ``cache`` (a reused step has no history)."""
    global O, _HIST
    O = _occ()
    steps = ir['construction']['steps']
    shapes: dict[str, object] = {}
    sketches: dict[str, dict] = {}
    signatures = {} if signatures is None else signatures
    built = {} if built is None else built
    volumes: dict[str, float] = {}  # of the steps of this unit, each measured once
    for step in steps:
        sid, op, a = step['id'], step['operation'].split('.')[1], step['args']
        try:
            if op == 'sketch':
                sketches[sid] = G.sketch_from_args(a)
                continue
            if op == 'import':  # U2: the imported part, built from its own IR once per content hash
                shapes[sid], signatures[sid] = _import(sid, a, units or {}, built)
                if origins is not None:  # M5: every face of an imported part comes from its import line
                    origins[sid] = [(f, (sid,)) for f in _faces(shapes[sid])]
                if geometry is not None and sid in geometry:
                    geometry[sid] = geometry_sha256(shapes[sid])
                continue
            if cache is not None and cache.reuse(sid, shapes, signatures):
                if geometry is not None and sid in geometry:
                    geometry[sid] = geometry_sha256(shapes[sid])
                continue
            t0 = time.perf_counter_ns()
            _HIST = [] if origins is not None else None
            try:
                make = _step if step['operation_version'] == '0.2.0' else _step_v0_10
                shapes[sid] = make(op, sid, a, shapes, sketches, signatures)
                if origins is not None:
                    _carry(op, sid, a, shapes[sid], _HIST, origins)
            finally:
                _HIST = None
            if times is not None:
                times.append([f'step:{op}:{sid}', time.perf_counter_ns() - t0])
        except StepFailure:
            raise
        except Exception as exc:  # any kernel exception is a typed failure at this step
            raise StepFailure('MEL-X002', sid, f'{type(exc).__name__}: {str(exc)[:200]}') from None
        if step['produces'] != 'solid_set':
            found = solids(shapes[sid])
            if len(found) != 1:
                raise StepFailure('MEL-X004', sid, f'the step produced {len(found)} solids, not 1')
            if not O['BRepCheck_Analyzer'](shapes[sid]).IsValid():
                raise StepFailure('MEL-X004', sid, 'the step produced an invalid solid')
            _postcheck(op, sid, a, shapes, volumes, strict=step['operation_version'] != '0.2.0', sketches=sketches)
        elif op == 'move':
            _postcheck(op, sid, a, shapes, volumes)
        if geometry is not None and sid in geometry:
            geometry[sid] = geometry_sha256(shapes[sid])
        if cache is not None:
            cache.store(sid, shapes[sid], signatures.get(sid))
    return shapes, sketches


# ---------------------------------------------------------------- step cache (MEL speed S2)
# Live shapes are kept in this process only. A B-rep written out and read back does not give the same STEP
# bytes (a negative zero becomes positive; evidence/mel-speed/S2.md), so nothing is serialized or shared
# between processes. The cache holds an in-memory copy of each step's shape and hands out copies. Each entry carries its step hash, the build-environment key and the cache version, and a
# fingerprint (SHA-256 of the shape's B-rep text without triangulation, its selector signatures and that
# metadata). An entry is used only if all of them match what this build expects; otherwise it is dropped and
# the step is rebuilt.

CACHE_VERSION = 'mirum_step_cache_v0_1'
CACHE_MAX_ENTRIES = 512
TOLERANCE_POLICY = (f'selector_tol={TOL};volume_eps={VOLUME_EPS};span_eps={SPAN_EPS},{SPAN_EPS_CLOSE};shell_join=1e-6;loft=1e-6;'
                    'unify_same_domain=edges,faces,concat_bsplines')
_CACHE: dict = {}  # step hash -> entry; insertion order is least recently used first


def environment() -> dict:
    """This worker's build environment: the OCP wheel's content hash (its RECORD lists every file's hash),
    the C library and the tolerance policy."""
    import platform
    from importlib import metadata
    record = ''
    for name in ('cadquery-ocp', 'cadquery_ocp'):
        try:
            record = metadata.distribution(name).read_text('RECORD') or ''
            break
        except metadata.PackageNotFoundError:
            continue
    lib, ver = platform.libc_ver()
    return {'ocp_wheel_sha256': hashlib.sha256(record.encode('utf-8')).hexdigest(),
            'c_library': f'{lib or "unknown"} {ver or "unknown"}', 'tolerance_policy': TOLERANCE_POLICY}


def _fingerprint(shape, signatures, meta: dict) -> str:
    import io
    from OCP.BRepTools import BRepTools
    from OCP.TopTools import TopTools_FormatVersion
    stream = io.BytesIO()
    # No triangles and no normals: geometry and topology only. Written to memory, never read back as a shape.
    # Hashed through one copy, so a freshly built shape and a reused copy of it give the same text.
    BRepTools.Write_s(_copy(shape), stream, False, False, TopTools_FormatVersion.TopTools_FormatVersion_VERSION_3)
    data = stream.getvalue()
    extra = json.dumps({'signatures': signatures, 'meta': meta}, sort_keys=True, default=list).encode('utf-8')
    return hashlib.sha256(data + b'\0' + extra).hexdigest()


def _copy(shape):
    """An independent copy of a shape (new topology, copied geometry, no mesh). OCCT operations such as
    booleans change their input shapes in place (tolerances, curves on surfaces), so the cache keeps its own
    copy, taken right after the step is built and checked, and hands out a fresh copy on every reuse."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    return BRepBuilderAPI_Copy(shape, True, False).Shape()


class StepCache:
    """One build's view of the process cache: which step has which hash, and what was reused or rebuilt."""

    def __init__(self, step_hashes: dict, env_key: str):
        self.hashes, self.env_key = step_hashes, env_key
        self.reused: list = []
        self.rebuilt: list = []
        self.rejected: list = []

    def _meta(self, sid):
        return {'step_hash': self.hashes[sid], 'env_key': self.env_key, 'cache_version': CACHE_VERSION}

    def reuse(self, sid, shapes, signatures) -> bool:
        key = self.hashes.get(sid)
        entry = _CACHE.get(key)
        if entry is None:
            self.rebuilt.append(sid)
            return False
        reason = None
        if entry['meta'] != self._meta(sid):
            reason = 'version'
        else:
            try:
                if _fingerprint(entry['shape'], entry['signatures'], entry['meta']) != entry['fingerprint']:
                    reason = 'fingerprint'
            except Exception:  # an entry that cannot even be fingerprinted is never used
                reason = 'fingerprint'
        if reason is not None:
            del _CACHE[key]
            self.rejected.append({'step': sid, 'reason': reason})
            self.rebuilt.append(sid)
            return False
        _CACHE[key] = _CACHE.pop(key)  # most recently used
        shapes[sid] = _copy(entry['shape'])  # the entry itself is never handed out, so it is never modified
        if entry['signatures'] is not None:
            signatures[sid] = entry['signatures']
        self.reused.append(sid)
        return True

    def store(self, sid, shape, sigs) -> None:
        key = self.hashes.get(sid)
        if key is None or key in _CACHE:
            return
        meta = self._meta(sid)
        try:
            pristine = _copy(shape)
            fingerprint = _fingerprint(pristine, sigs, meta)
        except Exception:  # not cacheable: the build goes on, the step is simply not stored
            return
        _CACHE[key] = {'shape': pristine, 'signatures': sigs, 'meta': meta, 'fingerprint': fingerprint}
        while len(_CACHE) > CACHE_MAX_ENTRIES:
            del _CACHE[next(iter(_CACHE))]

    def report(self) -> dict:
        return {'reused': self.reused, 'rebuilt': self.rebuilt, 'rejected': self.rejected,
                'entries': len(_CACHE)}


# ---------------------------------------------------------------- verdict cache (MEL speed S3)
# A requirement verdict may be carried only when what it measured is unchanged. Its key is the SHA-256 of the
# measured geometry (the B-rep text, without mesh, of each shape the predicate measures), the canonical predicate
# without its span, and the measure worker's version. Only clearance_ge verdicts are cached: mass_le and
# envelope_le are measured on the delivered output, and that measurement is always fresh (S3.4). Entries live in
# this process only, beside the step cache; each one carries its own hash, checked on every read.

VERDICT_CACHE_VERSION = 'mirum_verdict_cache_v0_1'
VERDICT_MAX_ENTRIES = 1024
_VERDICTS: dict = {}  # key -> entry; insertion order is least recently used first
_MEASURE_VERSION: list = []


def measure_version() -> str:
    """This worker's measure version: its own source file, the OCP wheel and the verdict cache version."""
    if not _MEASURE_VERSION:
        payload = {'worker': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                   'ocp': environment()['ocp_wheel_sha256'], 'cache': VERDICT_CACHE_VERSION}
        _MEASURE_VERSION.append(hashlib.sha256(_canonical(payload)).hexdigest())
    return _MEASURE_VERSION[0]


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')


def geometry_sha256(shape) -> str:
    import io
    from OCP.BRepTools import BRepTools
    from OCP.TopTools import TopTools_FormatVersion
    stream = io.BytesIO()
    # Hashed through one copy, so a freshly built shape and a reused copy of it give the same text.
    BRepTools.Write_s(_copy(shape), stream, False, False, TopTools_FormatVersion.TopTools_FormatVersion_VERSION_3)
    return hashlib.sha256(stream.getvalue()).hexdigest()


VERDICT_KEY_FIELDS = ('id', 'kind', 'limit', 'inputs', 'comparison', 'evaluation')


def verdict_key(predicate: dict, geometry: list, version: str) -> str:
    # S3.1: the predicate's own content only. Subjects are named by their geometry, so a rename carries the
    # verdict; span is a position and reads names the lets the limit came from, so neither is content.
    canonical = {k: predicate.get(k) for k in VERDICT_KEY_FIELDS}
    return hashlib.sha256(_canonical({'version': VERDICT_CACHE_VERSION, 'predicate': canonical,
                                      'geometry': geometry, 'measure': version})).hexdigest()


def _entry_check(key: str, value, state: str) -> str:
    return hashlib.sha256(_canonical({'key': key, 'value': value, 'state': state})).hexdigest()


class VerdictCache:
    """One build's view of the verdict cache: which verdicts were carried, measured or rejected."""

    def __init__(self, version: str):
        self.version = version
        self.carried: list = []
        self.measured: list = []
        self.rejected: list = []

    def get(self, key: str):
        entry = _VERDICTS.get(key)
        if entry is None:
            return None
        if entry.get('check') != _entry_check(key, entry.get('value'), entry.get('state')):
            del _VERDICTS[key]
            self.rejected.append(key)
            return None
        _VERDICTS[key] = _VERDICTS.pop(key)
        return entry

    def put(self, key: str, value, state: str) -> None:
        _VERDICTS[key] = {'value': value, 'state': state, 'check': _entry_check(key, value, state)}
        while len(_VERDICTS) > VERDICT_MAX_ENTRIES:
            del _VERDICTS[next(iter(_VERDICTS))]

    def report(self) -> dict:
        return {'carried': self.carried, 'measured': self.measured, 'rejected': self.rejected,
                'entries': len(_VERDICTS), 'measure_version': self.version}


def _tamper(request: dict) -> dict:
    """Test hook (only when MIRUM_CONSTRUCT_CACHE_TEST_HOOKS=1 in this worker's environment): damage one
    cached entry so a test can show that it is detected and rebuilt, never used."""
    import os
    if os.environ.get('MIRUM_CONSTRUCT_CACHE_TEST_HOOKS') != '1':
        return {'ok': False, 'error': {'code': 'hooks_off'}}
    how = request.get('how')
    if how == 'verdict':  # a cached verdict whose state was flipped without its hash
        target = _VERDICTS.get(request.get('key'))
        if target is None:
            return {'ok': False, 'error': {'code': 'no_entry'}}
        target['state'] = 'failed' if target['state'] == 'passed' else 'passed'
        return {'ok': True}
    entry = _CACHE.get(request.get('step_hash'))
    if entry is None:
        return {'ok': False, 'error': {'code': 'no_entry'}}
    if how == 'shape':  # a different solid under the same key
        entry['shape'] = O['BRepPrimAPI'].BRepPrimAPI_MakeBox(1.0, 2.0, 3.0).Shape()
    elif how == 'signatures':
        entry['signatures'] = {'poisoned': [['face_point', [0.0, 0.0, 0.0]]]}
    elif how == 'env':  # built under another OCP wheel or tolerance policy
        entry['meta'] = dict(entry['meta'], env_key='0' * 64)
    elif how == 'cache_version':
        entry['meta'] = dict(entry['meta'], cache_version='mirum_step_cache_v0_0')
    elif how == 'step_hash':
        entry['meta'] = dict(entry['meta'], step_hash='f' * 64)
    else:
        return {'ok': False, 'error': {'code': 'unknown_tamper'}}
    return {'ok': True}


def _many_spans(shape) -> bool:
    """Whether a face or an edge of the shape is a spline of more than one piece."""
    from OCP.GeomAbs import GeomAbs_BSplineCurve, GeomAbs_BSplineSurface
    for f in _faces(shape):
        s = O['BRepAdaptor_Surface'](f)
        if s.GetType() == GeomAbs_BSplineSurface and (s.NbUKnots() > 2 or s.NbVKnots() > 2):
            return True
    for e in explore(shape, O['TopAbs_EDGE']):
        edge = O['TopoDS'].Edge_s(e)
        if O['BRep_Tool'].Degenerated_s(edge):
            continue
        c = O['BRepAdaptor_Curve'](edge)
        if c.GetType() == GeomAbs_BSplineCurve and c.NbKnots() > 2:
            return True
    return False


def volume_properties(shape):
    """Volume and centre of a shape. The kernel's adaptive integral takes a face for one smooth piece. Where a spline of several pieces bounds
    it, the integral can be off (by 4 % for a cam of 96 points) and still report an error of 1e-16. The integral that goes piece by piece has no such
    fault, but is coarse unless it is asked for more than most bodies need. So it checks the first: quickly, and closely where the two part."""
    def measured(piecewise: float = 0.0):
        props = O['GProp_GProps']()
        if piecewise:
            O['BRepGProp'].VolumePropertiesGK_s(shape, props, piecewise, False, True, True, False, True)
        else:
            O['BRepGProp'].VolumeProperties_s(shape, props, VOLUME_EPS, False)
        return props
    usual = measured()
    if _many_spans(shape):
        for eps in (SPAN_EPS, SPAN_EPS_CLOSE):
            check = measured(eps)
            if abs(check.Mass() - usual.Mass()) <= SPAN_SLACK * abs(usual.Mass()):
                return usual
        return check
    return usual


def _volume(shape) -> float:
    return volume_properties(shape).Mass()


def _usual_volume(shape) -> float:
    props = O['GProp_GProps']()
    O['BRepGProp'].VolumeProperties_s(shape, props, VOLUME_EPS, False)
    return props.Mass()


def _slack(*bodies) -> float:
    """How far the volumes of these bodies may be off, as a part of them."""
    return SPAN_SLACK if any(map(_many_spans, bodies)) else 1e-9


def _postcheck(op: str, sid: str, a: dict, shapes: dict, volumes: dict, strict: bool = False, sketches: dict | None = None) -> None:
    """The post-conditions with the kernel's usual volumes, which are quick. What those say is broken counts only if closely measured volumes
    (``volume_properties``) say so too."""
    try:
        _postconditions(op, sid, a, shapes, volumes, _usual_volume, strict, sketches)
    except StepFailure:
        _postconditions(op, sid, a, shapes, {}, _volume, strict, sketches)


def _postconditions(op: str, sid: str, a: dict, shapes: dict, volumes: dict, measured, strict: bool, sketches: dict | None) -> None:
    """Mathematical post-conditions a kernel result must meet; a result that breaks one is a kernel failure
    (MEL-X002), never accepted. OCCT can return its input unchanged instead of failing (for example a shell
    thicker than the body), so every modifying step must change the volume in the direction it implies."""
    def volume(name: str) -> float:
        if name not in volumes:
            volumes[name] = measured(shapes[name])
        return volumes[name]
    if op in ('coil', 'pipe'):  # Reverie 0.10: against the closed form
        want, slack = _closed_form(op, sid, a, sketches or {})
        if abs(volume(sid) - want) > slack * want:
            raise StepFailure('MEL-X002', sid, f'the {op} came out with {volume(sid):.6g} mm3 instead of {want:.6g} mm3')
        return
    if op not in ('boolean', 'fillet', 'chamfer', 'shell', 'move'):
        return
    result = volume(sid)
    target = volume(a['target']['target'])
    scale = max(abs(target), 1.0)
    if result <= 0:
        raise StepFailure('MEL-X002', sid, 'the step produced a solid without volume')
    if op == 'boolean':
        kind = a['operation']['text']
        if strict:  # Reverie 0.10: every face has been probed, and the volume of tools that run through each other says nothing
            if kind != 'intersect' and abs(result - target) <= 1e-9 * scale:
                raise StepFailure('MEL-X002', sid, 'the cut takes nothing away' if kind == 'subtract' else 'the union adds nothing')
            return
        tool = volume(a['tool']['target'])
        slack = _slack(shapes[sid], shapes[a['target']['target']], shapes[a['tool']['target']]) * max(scale, abs(tool))
        if kind == 'union' and result < max(target, 0) - slack:
            raise StepFailure('MEL-X002', sid, 'union is smaller than its target')
        if kind == 'subtract' and result > target + slack:
            raise StepFailure('MEL-X002', sid, 'subtraction is larger than its target')
        if kind == 'intersect' and result > min(target, tool) + slack:
            raise StepFailure('MEL-X002', sid, 'intersection is larger than an operand')
        return
    if op == 'move':  # Reverie 0.10
        if abs(result - target) > _slack(shapes[sid]) * scale:
            raise StepFailure('MEL-X002', sid, 'the move changed the volume')
        return
    if abs(result - target) <= 1e-9 * scale:
        raise StepFailure('MEL-X002', sid, f'the kernel returned the body unchanged ({op} not applied)')
    if op == 'shell' and result >= target:
        raise StepFailure('MEL-X002', sid, 'the shell did not remove material')


def _import(sid: str, a: dict, units: dict, built: dict):
    """MEL 0.4 (U2): a copy of an imported part's output and its exports' selector signatures. The part keeps
    the position its own source gives it (0.4 has no placement), so the signatures hold unchanged."""
    h = a['content_sha256']['text']
    if h not in built:
        entry = units.get(h)
        if entry is None:
            raise StepFailure('MEL-X001', sid, f'the request does not hold the imported part sha256:{h[:12]}...')
        part_sigs: dict = {}
        part_shapes, _ = build(entry['ir'], units=units, built=built, signatures=part_sigs)
        out = part_shapes[entry['ir']['output']]
        sigs = {e['name']: part_sigs[e['step']][e['selector']] for e in entry['exports']
                if 'selector' in e and e['selector'] in part_sigs.get(e['step'], {})}
        built[h] = (out, sigs)
    shape, sigs = built[h]
    return _copy(shape), dict(sigs)


def _target(a, key, shapes):
    return shapes[a[key]['target']]


def _step(op, sid, a, shapes, sketches, signatures):
    P = O['BRepPrimAPI']
    if op == 'extrude':
        sk = sketches[a['profile']['target']]
        d = a['distance']['value']
        n = G.PLANE_FRAMES[sk['plane']][2]
        maker = P.BRepPrimAPI_MakePrism(face_of(sk, sid), vec(G.scale(n, d)))
        signatures[sid] = G.extrude_signatures(sk, d)
        return _done(maker, sid)
    if op == 'revolve':
        sk = sketches[a['profile']['target']]
        axis, angle = a['axis']['text'], a['angle']['value']
        ax = O['gp_Ax1'](O['gp_Pnt'](0, 0, 0), O['gp_Dir'](*G.AXIS_VECTORS[axis]))
        maker = P.BRepPrimAPI_MakeRevol(face_of(sk, sid), ax, math.radians(angle))
        signatures[sid] = G.revolve_signatures(sk, axis, angle)
        return _done(maker, sid)
    if op == 'boolean':
        A = O['BRepAlgoAPI']
        cls = {'union': A.BRepAlgoAPI_Fuse, 'subtract': A.BRepAlgoAPI_Cut,
               'intersect': A.BRepAlgoAPI_Common}[a['operation']['text']]
        maker = cls(_target(a, 'target', shapes), _target(a, 'tool', shapes))
        if not maker.IsDone():
            raise StepFailure('MEL-X002', sid, 'the boolean operation failed')
        _history('maker', maker)
        return _clean(maker.Shape())
    if op in ('fillet', 'chamfer'):
        target = _target(a, 'target', shapes)
        refs = [r['target'] for r in a['edges']['items']]
        edges = resolve(target, refs, signatures, sid, 'edge')
        F = O['BRepFilletAPI']
        if op == 'fillet':
            maker = F.BRepFilletAPI_MakeFillet(target)
            for e in edges:
                maker.Add(a['radius']['value'], e)
        else:
            maker = F.BRepFilletAPI_MakeChamfer(target)
            for e in edges:
                maker.Add(a['distance']['value'], e)
        return _done(maker, sid)
    if op == 'shell':
        target = _target(a, 'target', shapes)
        refs = [r['target'] for r in a['remove']['items']]
        faces = resolve(target, refs, signatures, sid, 'face')
        lst = O['TopTools_ListOfShape']()
        for f in faces:
            lst.Append(f)
        maker = O['BRepOffsetAPI'].BRepOffsetAPI_MakeThickSolid()
        maker.MakeThickSolidByJoin(target, lst, -a['thickness']['value'], 1e-6)
        return _done(maker, sid)
    if op == 'pattern':
        target = _target(a, 'target', shapes)
        count = int(a['count']['value'])
        builder, comp = O['BRep_Builder'](), O['TopoDS_Compound']()
        builder.MakeCompound(comp)
        for k in range(count):
            t = O['gp_Trsf']()
            if a['arrangement']['text'] == 'linear':
                d = G.AXIS_VECTORS[a['direction']['text']]
                t.SetTranslation(vec(G.scale(d, k * a['spacing']['value'])))
            else:
                ax = O['gp_Ax1'](O['gp_Pnt'](0, 0, 0), O['gp_Dir'](*G.AXIS_VECTORS[a['axis']['text']]))
                t.SetRotation(ax, math.radians(k * a['step']['value']))
            maker = O['BRepBuilderAPI'].BRepBuilderAPI_Transform(target, t, True)
            _history('copy', maker)
            builder.Add(comp, maker.Shape())
        return comp
    if op == 'sweep':
        profile = sketches[a['profile']['target']]
        path = sketches[a['path']['target']]
        maker = O['BRepOffsetAPI'].BRepOffsetAPI_MakePipe(wire_of(path, sid), face_of(profile, sid))
        signatures[sid] = G.sweep_signatures(profile, path)
        return _done(maker, sid)
    if op == 'loft':
        names = [r['target'] for r in a['profiles']['items']]
        if a['mode']['text'] == 'fair':
            return _fair_loft([sketches[n] for n in names], sid, signatures)
        maker = O['BRepOffsetAPI'].BRepOffsetAPI_ThruSections(True, a['mode']['text'] == 'ruled', 1e-6)
        for n in names:
            maker.AddWire(wire_of(sketches[n], sid))
        maker.CheckCompatibility(False)
        maker.Build()
        signatures[sid] = G.loft_signatures(sketches[names[0]], sketches[names[-1]])
        return _done(maker, sid)
    raise StepFailure('MEL-X001', sid, f'operation construct.{op} is not supported by occt')


def _place(turns: list, by) -> object:
    """The transform of a move: ``turns`` in order about the world axes, then ``by``."""
    t = O['gp_Trsf']()
    for axis, angle in turns:
        r = O['gp_Trsf']()
        r.SetRotation(O['gp_Ax1'](O['gp_Pnt'](0, 0, 0), O['gp_Dir'](*G.AXIS_VECTORS[axis])), math.radians(angle))
        t = r.Multiplied(t)
    way = O['gp_Trsf']()
    way.SetTranslation(vec(by))
    return way.Multiplied(t)


def _compound(shapes: list):
    builder, comp = O['BRep_Builder'](), O['TopoDS_Compound']()
    builder.MakeCompound(comp)
    for s in shapes:
        builder.Add(comp, s)
    return comp


PROBE = 2e-4  # mm to either side of a face at which a boolean's result is held against its operands
PROBES = 6  # places on a face that are tried before the face counts as wrong


MARGIN = 1e-5  # mm, a twentieth of PROBE


def _sure_boolean(kind: str, targets: list, tools: list, sid: str):
    """A boolean whose result has been held against its operands. The kernel can give a closed, valid and wrong body when it takes many tools that run
    through each other in one go, and it can miss that two bodies meet at all where an edge of one runs along a face of the other, as the foot of a thread
    does on its shank. So every face of the result is probed on both sides, and on a wrong face the kernel is asked again to take what lies within ``MARGIN``
    of each other as touching, then the tools are taken in rounds of tools that do not meet, then one after the other; the same when the body is not sound.
    A body that is still wrong is a kernel failure."""
    tries = [[tools]]
    if len(tools) > 1 and kind != 'intersect':
        rounds = _apart(tools)
        if 1 < len(rounds) < len(tools):
            tries.append(rounds)
        tries += [[[t] for t in tools], [[t] for t in reversed(tools)]]
    wrong = 'the boolean operation failed'
    skins = [_Skin(b) for b in targets], [_Skin(b) for b in tools]
    before = len(_HIST) if _HIST is not None else 0
    for plan, margin in ((p, m) for p in tries for m in (0.0, MARGIN)):
        if _HIST is not None:
            del _HIST[before:]  # what a turned down try did to the faces
        made = targets
        for some in plan:
            made = _boolean_once(kind, made, some, margin)
            if not made:
                break
        if made is None:
            continue
        shape = _compound(made) if len(made) != 1 else made[0]
        if not O['BRepCheck_Analyzer'](shape).IsValid():
            wrong = 'the boolean operation gave a body that is not sound'
            continue
        at = _wrong_face(kind, shape, targets, tools, skins) or _missed(kind, shape, targets, tools, skins)
        if at is None:
            return shape
        wrong = 'the boolean operation gave a wrong body near ({:.3f}, {:.3f}, {:.3f}) mm'.format(*at)
    raise StepFailure('MEL-X002', sid, wrong)


def _boolean_once(kind: str, targets: list, tools: list, margin: float = 0.0) -> list | None:
    A = O['BRepAlgoAPI']
    maker = {'union': A.BRepAlgoAPI_Fuse, 'subtract': A.BRepAlgoAPI_Cut, 'intersect': A.BRepAlgoAPI_Common}[kind]()
    for put, some in ((maker.SetArguments, targets), (maker.SetTools, tools)):
        lst = O['TopTools_ListOfShape']()
        for s in some:
            lst.Append(s)
        put(lst)
    if margin:
        maker.SetFuzzyValue(margin)
    maker.Build()
    if not maker.IsDone():
        return None
    _history('maker', maker)
    raw, mark = maker.Shape(), len(_HIST or ())
    twin = O['BRepBuilderAPI'].BRepBuilderAPI_Copy(raw)  # the clean-up changes the body that it is given
    _history('copy', twin)
    clean, sound = _clean(twin.Shape()), O['BRepCheck_Analyzer']
    if not sound(clean).IsValid() and sound(raw).IsValid():  # joining the faces that lie in one surface can spoil a sound body
        if _HIST is not None:
            del _HIST[mark:]
        clean = raw
    return solids(clean)


def _box_of(shape) -> tuple:
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, False)
    return box.Get()


def _apart(tools: list) -> list:
    """The tools in as few rounds as a first fit gives, so that no two boxes of one round meet."""
    rounds: list = []
    for t in tools:
        b = _box_of(t)
        for some in rounds:
            if all(b[0] > q[3] or q[0] > b[3] or b[1] > q[4] or q[1] > b[4] or b[2] > q[5] or q[2] > b[5] for _, q in some):
                some.append((t, b))
                break
        else:
            rounds.append([(t, b)])
    return [[t for t, _ in some] for some in rounds]


class _Skin:
    """Says on which sides of a point's plane a body lies. A mesh of the body tells what lies near the point and settles the points that are far from every face; where one
    face is near, its exact surface decides, and only where faces meet the kernel is asked, which is slow on free surfaces."""

    MESH = 0.02  # mm that the mesh may stand off the body
    NEAR = 0.06

    def __init__(self, body):
        self.body, self.box = body, _box_of(body)
        self.locator = self.kernel = None
        self.exact: dict = {}

    def _mesh(self):
        from OCP.Aspect import Aspect_TOD_ABSOLUTE
        from OCP.IVtkOCC import IVtkOCC_Shape, IVtkOCC_ShapeMesher
        from OCP.IVtkVTK import IVtkVTK_ShapeData
        from vtkmodules.util.numpy_support import vtk_to_numpy
        from vtkmodules.vtkCommonDataModel import vtkPolyData, vtkStaticCellLocator
        twin = O['BRepBuilderAPI'].BRepBuilderAPI_Copy(self.body, False, False).Shape()  # the mesh stays with the shape that it was made for
        shape, data = IVtkOCC_Shape(twin), IVtkVTK_ShapeData()
        look = shape.Attributes()
        look.SetTypeOfDeflection(Aspect_TOD_ABSOLUTE)
        look.SetMaximalChordialDeviation(self.MESH)
        look.SetDeviationAngle(0.4)
        IVtkOCC_ShapeMesher().Build(shape, data)
        made = data.getVtkPolyData()
        n = made.GetNumberOfPolys()
        self.of = vtk_to_numpy(made.GetCellData().GetArray('SUBSHAPE_IDS'))[-n:].copy()  # which face a triangle belongs to
        self.shape = shape
        self.skin = vtkPolyData()
        self.skin.SetPoints(made.GetPoints())
        self.skin.SetPolys(made.GetPolys())
        self.locator = vtkStaticCellLocator()
        self.locator.SetDataSet(self.skin)
        self.locator.BuildLocator()
        points, corners = vtk_to_numpy(made.GetPoints().GetData()), vtk_to_numpy(made.GetPolys().GetConnectivityArray()).reshape(-1, 3)
        self.tri = points[corners].astype(float)
        self.long = math.dist(self.box[:3], self.box[3:]) + 10.0

    def _parity(self, p) -> bool:
        """Inside or outside by the times that a line crosses the skin; two lines of three win."""
        from vtkmodules.vtkCommonCore import vtkIdList, vtkPoints
        said = []
        for way in ((0.5377, 0.4142, 0.7343), (-0.6271, 0.7071, -0.3266), (0.2357, -0.8819, 0.4082)):
            hits, cells = vtkPoints(), vtkIdList()
            self.locator.IntersectWithLine(p, tuple(x + self.long * w for x, w in zip(p, way)), 1e-6, hits, cells)  # with 0 the search misses some
            said.append(cells.GetNumberOfIds() % 2 == 1)
            if len(said) == 2 and said[0] == said[1]:
                return said[0]
        return sum(said) >= 2

    def _ask(self, p) -> bool | None:
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.gp import gp_Pnt
        from OCP.TopAbs import TopAbs_IN, TopAbs_ON
        if self.kernel is None:
            self.kernel = BRepClass3d_SolidClassifier(self.body)
        self.kernel.Perform(gp_Pnt(*p), 1e-7)
        state = self.kernel.State()
        return True if state == TopAbs_IN else None if state == TopAbs_ON else False

    def sides(self, p, n, probe: float, ask: bool = True) -> tuple:
        """Whether the points ``probe`` before and behind ``p`` along ``n`` lie inside: True, False, or None on a face; without ``ask`` None also where only the kernel could say."""
        b, far = self.box, 1e-3
        if not (b[0] - far <= p[0] <= b[3] + far and b[1] - far <= p[1] <= b[4] + far and b[2] - far <= p[2] <= b[5] + far):
            return False, False
        if self.locator is None:
            self._mesh()
        from vtkmodules.vtkCommonCore import vtkIdList
        near = vtkIdList()
        w = self.NEAR
        self.locator.FindCellsWithinBounds((p[0] - w, p[0] + w, p[1] - w, p[1] + w, p[2] - w, p[2] + w), near)
        cells = [near.GetId(k) for k in range(near.GetNumberOfIds())]
        faces = {int(k) for k in self.of[cells][_near_triangles(p, self.tri[cells], w)]}
        if not faces:
            inside = self._parity(p)
            return inside, inside
        if len(faces) == 1:
            found = self._beside_face(faces.pop(), p, n, probe)
            if found is not None:
                return found
        return (self._ask(_beside(p, n, -probe)), self._ask(_beside(p, n, probe))) if ask else (None, None)

    def _beside_face(self, k: int, p, n, probe: float) -> tuple | None:
        from OCP.BRepTopAdaptor import BRepTopAdaptor_FClass2d
        from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec
        from OCP.ShapeAnalysis import ShapeAnalysis_Surface
        from OCP.TopAbs import TopAbs_IN, TopAbs_REVERSED
        if k not in self.exact:
            face = O['TopoDS'].Face_s(self.shape.GetSubShape(k))
            surface = O['BRep_Tool'].Surface_s(face)
            self.exact[k] = surface, ShapeAnalysis_Surface(surface), BRepTopAdaptor_FClass2d(face, 1e-9), -1 if face.Orientation() == TopAbs_REVERSED else 1
        surface, foot, inside, sign = self.exact[k]
        uv = foot.ValueOfUV(gp_Pnt(*p), 1e-7)
        if inside.Perform(gp_Pnt2d(uv.X(), uv.Y())) != TopAbs_IN:
            return None
        q, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
        surface.D1(uv.X(), uv.Y(), q, du, dv)
        m = du.Crossed(dv)
        if m.Magnitude() < 1e-12:
            return None
        out = tuple(sign * x / m.Magnitude() for x in (m.X(), m.Y(), m.Z()))
        off = sum((x - y) * w for x, y, w in zip(p, (q.X(), q.Y(), q.Z()), out))
        with_it = sum(x * y for x, y in zip(n, out))
        if math.dist(p, (q.X(), q.Y(), q.Z())) > 2 * self.NEAR:  # the foot of another sheet of the same face
            return None
        one, two = off - probe * with_it, off + probe * with_it
        if min(abs(one), abs(two)) < 0.2 * probe:
            return None
        return one < 0, two < 0


def _near_triangles(p, tri, most: float):
    """Which triangles (n x 3 x 3) come within ``most`` of ``p``."""
    import numpy as np
    a, b, c, p = tri[:, 0], tri[:, 1], tri[:, 2], np.asarray(p, float)

    def dot(u, v):
        return np.einsum('ij,ij->i', u, v)
    best = np.full(len(tri), np.inf)
    for u, v in ((a, b), (b, c), (c, a)):  # to the edges
        w = v - u
        t = np.clip(dot(p - u, w) / np.maximum(dot(w, w), 1e-30), 0, 1)
        best = np.minimum(best, np.linalg.norm(u + t[:, None] * w - p, axis=1))
    n = np.cross(b - a, c - a)
    long = np.linalg.norm(n, axis=1)
    inside = long > 1e-15
    for u, v in ((a, b), (b, c), (c, a)):
        inside &= dot(np.cross(v - u, p - u), n) >= 0
    best = np.where(inside, np.minimum(best, np.abs(dot(p - a, n)) / np.maximum(long, 1e-30)), best)
    return best <= most


def _union(bodies: list, p, n, probe: float, ask: bool = True) -> list:
    """``_Skin.sides`` of several bodies together."""
    both: list = [False, False]
    for b in bodies:
        for k, inside in enumerate(b.sides(p, n, probe, ask)):
            if inside or (inside is None and both[k] is False):
                both[k] = inside
        if both == [True, True]:
            break
    return both


def _wants(kind: str, targets: list, tools: list):
    """What the operands say of the two sides of a point: True inside the result, False outside, None on a face."""
    def one(a, b):
        if (kind == 'union' and a) or (kind != 'union' and a is False):
            return kind == 'union'
        if a is None or b is None:
            return None
        return b if kind != 'subtract' else not b

    def want(p, n, probe=PROBE, ask=True):
        return tuple(one(a, b) for a, b in zip(_union(targets, p, n, probe, ask), _union(tools, p, n, probe, ask)))
    return want


def _beside(p, n, way: float) -> tuple:
    return tuple(x + way * w for x, w in zip(p, n))


def _wrong_face(kind: str, shape, targets: list, tools: list, skins=None):
    """A point on a face of ``shape`` that does not part inside from outside as the operands say, or None."""
    want = _wants(kind, *(skins or ([_Skin(b) for b in some] for some in (targets, tools))))
    for face in _faces(shape):
        bad, open_ = [], []
        for p, n in _places_on(face):
            before, behind = want(p, n, PROBE, False)
            if before and behind is False:
                break
            (bad if before is False or behind else open_).append((p, n))
        else:  # no place says that all is well: the kernel has to settle those that stayed open
            for p, n in open_:
                before, behind = want(p, n)
                if before is not False and behind is not True:
                    break
                bad.append((p, n))
            else:
                if bad:
                    return bad[0][0]
    return None


def _missed(kind: str, shape, targets: list, tools: list, skins=None):
    """A point beside a face of an operand where the result is not what the operands say, or None: this finds a tool that was left out as a
    whole, whose faces are not in the result."""
    want, have = _wants(kind, *(skins or ([_Skin(b) for b in some] for some in (targets, tools)))), [_Skin(b) for b in solids(shape)]
    for body in (*tools, *targets):
        for face in _faces(body):
            for p, n in _places_on(face, 2):
                for k in (0, 1):
                    if all((w := want(p, n, probe, False)[k]) is not None and _union(have, p, n, probe, False)[k] is (not w) for probe in (PROBE, PROBE / 2)):
                        return p
    return None


def _places_on(face, most: int = PROBES):
    """Up to ``most`` points inside a face with the direction that leads out of its body."""
    from OCP.BRepTopAdaptor import BRepTopAdaptor_FClass2d
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec
    from OCP.TopAbs import TopAbs_IN, TopAbs_REVERSED
    surface = O['BRepAdaptor_Surface'](face)
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    inside = BRepTopAdaptor_FClass2d(face, 1e-9)
    found = 0
    for k in range(1, 400):  # points of a Halton row, which fill the face evenly
        u, v = u0 + (u1 - u0) * _halton(k, 2), v0 + (v1 - v0) * _halton(k, 3)
        if inside.Perform(gp_Pnt2d(u, v)) != TopAbs_IN:
            continue
        p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
        surface.D1(u, v, p, du, dv)
        n = du.Crossed(dv)
        long = n.Magnitude()
        if long < 1e-12:
            continue
        sign = (-1 if face.Orientation() == TopAbs_REVERSED else 1) / long
        yield (p.X(), p.Y(), p.Z()), (n.X() * sign, n.Y() * sign, n.Z() * sign)
        found += 1
        if found == most:
            return


def _halton(k: int, base: int) -> float:
    f, r = 1.0, 0.0
    while k:
        f /= base
        r += f * (k % base)
        k //= base
    return r


def _step_v0_10(op, sid, a, shapes, sketches, signatures):
    """The steps that Reverie 0.10 added or changed (LANGUAGE-0.10.md sections 2 to 5)."""
    if op == 'boolean':
        return _sure_boolean(a['operation']['text'], solids(_target(a, 'target', shapes)), solids(_target(a, 'tool', shapes)), sid)
    if op == 'group':
        return _compound([s for r in a['solids']['items'] for s in solids(shapes[r['target']])])
    if op in ('pattern', 'move'):
        target = _target(a, 'target', shapes)
        if op == 'pattern':
            linear = a['arrangement']['text'] == 'linear'
            axis = G.AXIS_VECTORS[a['direction' if linear else 'axis']['text']]
            places = [_place([], G.scale(axis, k * a['spacing']['value'])) if linear else
                      _place([(a['axis']['text'], k * a['step']['value'])], (0.0, 0.0, 0.0)) for k in range(int(a['count']['value']))]
        else:
            turns = [(r['items'][0]['text'], r['items'][1]['value']) for r in a['turn']['items']]
            by = tuple(q['value'] for q in a['by']['items'])
            places = [_place(turns, by)]
            if a['target']['target'] in signatures:
                signatures[sid] = G.move_signatures(signatures[a['target']['target']], turns, by)
        made = []
        for t in places:
            maker = O['BRepBuilderAPI'].BRepBuilderAPI_Transform(target, t, True)
            _history('copy', maker)
            made.append(maker.Shape())
        return made[0] if op == 'move' else _compound([s for m in made for s in solids(m)])
    if op == 'coil':
        return _coil(sketches[a['profile']['target']], a, sid, signatures)
    if op == 'pipe':
        return _pipe(a, sid, signatures)
    raise StepFailure('MEL-X001', sid, f'operation construct.{op} is not supported by occt')


def _coil(sketch: dict, a: dict, sid: str, signatures: dict):
    """A profile that goes along a helix, one edge of it for each turn. The binormal stays the axis, so the profile stays in the half
    plane that holds the axis: a screw motion."""
    from OCP.BRepLib import BRepLib
    from OCP.Geom import Geom_CylindricalSurface
    from OCP.Geom2d import Geom2d_Line
    from OCP.gp import gp_Ax3, gp_Dir2d, gp_Pnt2d
    from OCP.TopExp import TopExp
    axis, pitch, turns = a['axis']['text'], a['pitch']['value'], a['turns']['value']
    along = G.AXIS_VECTORS[axis]
    points = [p for s in sketch['segments'] for p in ([(s['center'][0] + s['radius'], s['center'][1]), (s['center'][0] - s['radius'], s['center'][1])]
                                                      if s['kind'] == 'circle' else s.get('points', [s['start'], s['end']]))]
    far = max((G.world(sketch, p) for p in points), key=lambda p: sum((x * (1 - abs(k))) ** 2 for x, k in zip(p, along)))
    out = tuple(x * (1 - abs(k)) for x, k in zip(far, along))  # from the axis to the profile
    radius = math.hypot(*out)
    surface = Geom_CylindricalSurface(gp_Ax3(pnt(tuple(x * abs(k) for x, k in zip(far, along))), O['gp_Dir'](*along), O['gp_Dir'](*out)), radius)
    step, one = (math.tau if a['hand']['text'] == 'right' else -math.tau), math.hypot(math.tau, pitch)
    line = Geom2d_Line(gp_Pnt2d(0, 0), gp_Dir2d(step, pitch))
    maker, first = O['BRepBuilderAPI'].BRepBuilderAPI_MakeWire(), None
    for k in range(math.ceil(turns)):
        edge = O['BRepBuilderAPI'].BRepBuilderAPI_MakeEdge(line, surface, k * one, min(k + 1, turns) * one).Edge()
        BRepLib.BuildCurves3d_s(edge)
        maker.Add(edge)
        first = first or edge
    pipe = O['BRepOffsetAPI'].BRepOffsetAPI_MakePipeShell(maker.Wire())
    pipe.SetMode(O['gp_Dir'](*along))
    pipe.SetTolerance(1e-5, 1e-5, 1e-3)
    # The profile belongs to the start of the way. Left alone the kernel takes the place that is nearest, which may be turns away.
    pipe.Add(wire_of(sketch, sid), TopExp.FirstVertex_s(first), False, False)
    signatures[sid] = G.coil_signatures(sketch, axis, pitch, turns, a['hand']['text'])
    try:
        pipe.Build()
        done = pipe.IsDone() and pipe.MakeSolid()
    except Exception:
        done = False
    if not done:
        raise StepFailure('MEL-X002', sid, 'the kernel could not build this step')
    return _outward(pipe.Shape())


def _outward(shape):
    """The solid of a shape, the right way out."""
    from OCP.BRepLib import BRepLib
    solid = O['TopoDS'].Solid_s(solids(shape)[0])
    BRepLib.OrientClosedSolid_s(solid)
    return solid


def _pipe_points(a: dict) -> list:
    return [tuple(q['value'] for q in p['items']) for p in a['points']['items']]


def _pipe(a: dict, sid: str, signatures: dict):
    BB = O['BRepBuilderAPI']
    points = _pipe_points(a)
    way, _ = G.pipe_way(points, a['bend']['value'])
    maker = BB.BRepBuilderAPI_MakeWire()
    for piece in way:
        curve = O['GC_MakeSegment'](pnt(piece[1]), pnt(piece[2])).Value() if piece[0] == 'line' else \
            O['GC_MakeArcOfCircle'](pnt(piece[1]), pnt(piece[2]), pnt(piece[3])).Value()
        maker.Add(BB.BRepBuilderAPI_MakeEdge(curve).Edge())
    if not maker.IsDone():
        raise StepFailure('MEL-X002', sid, 'the way of the pipe does not hang together')
    spine = maker.Wire()
    ax = O['gp_Ax2'](pnt(points[0]), O['gp_Dir'](*(y - x for x, y in zip(points[0], points[1]))))

    def ring(radius: float):
        return BB.BRepBuilderAPI_MakeWire(BB.BRepBuilderAPI_MakeEdge(O['gp_Circ'](ax, radius)).Edge()).Wire()
    face = BB.BRepBuilderAPI_MakeFace(ring(a['radius']['value']), True)
    if a['hole']['value'] > 0:
        face.Add(O['TopoDS'].Wire_s(ring(a['hole']['value']).Reversed()))
    signatures[sid] = G.pipe_signatures(points)
    return _done(O['BRepOffsetAPI'].BRepOffsetAPI_MakePipe(spine, face.Face()), sid)


def _closed_form(op: str, sid: str, a: dict, sketches: dict) -> tuple[float, float]:
    """(the volume that a coil or a pipe has by its definition, how far the kernel may be off, as a part of it)."""
    if op == 'pipe':
        return math.pi * (a['radius']['value'] ** 2 - a['hole']['value'] ** 2) * G.pipe_way(_pipe_points(a), a['bend']['value'])[1], 1e-6
    props = O['GProp_GProps']()
    O['BRepGProp'].SurfaceProperties_s(face_of(sketches[a['profile']['target']], sid), props, 1e-9)
    c = props.CentreOfMass()
    along = G.AXIS_VECTORS[a['axis']['text']]
    away = math.hypot(*(x * (1 - abs(k)) for x, k in zip((c.X(), c.Y(), c.Z()), along)))
    return props.Mass() * math.tau * away * a['turns']['value'], 1e-3


def _fair_loft(outlines: list, sid: str, signatures: dict):
    """A smooth loft that is held between its outlines (``smooth.fair``). The one step that needs numpy and scipy."""
    from smooth.fair import loft
    u, v, n = G.PLANE_FRAMES[outlines[0]['plane']]
    try:
        made = loft([s['segments'] for s in outlines], [s['offset'] for s in outlines],
                    lambda place, p: tuple(place * n[i] + p[0] * u[i] + p[1] * v[i] for i in range(3)))
    except Exception:
        raise StepFailure('MEL-X002', sid, 'the kernel could not build this step') from None
    if not O['BRepCheck_Analyzer'](made).IsValid():
        raise StepFailure('MEL-X002', sid, 'the outlines of this loft cross themselves on the way')
    signatures[sid] = G.loft_signatures(outlines[0], outlines[-1])
    return made


def _done(maker, sid):
    try:
        maker.Build()
    except Exception:
        raise StepFailure('MEL-X002', sid, 'the kernel could not build this step') from None
    if not maker.IsDone():
        raise StepFailure('MEL-X002', sid, 'the kernel could not build this step')
    _history('maker', maker)
    return maker.Shape()


def _clean(shape):
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
    unify = ShapeUpgrade_UnifySameDomain(shape, True, True, True)
    unify.Build()
    _history('unify', unify.History())
    return unify.Shape()


# ---------------------------------------------------------------- face origins (MEL roadmap M5)
# Each face of a step's solid gets the step that made it: a face that comes from an input face (kept, or changed
# by the step's maker or by the same-domain clean-up) keeps that face's origin; any other face was made by this
# step. Read from the kernel's history objects, recorded while the step is built; nothing here changes a shape.

_HIST: list | None = None


def _history(kind: str, obj) -> None:
    if _HIST is not None:
        _HIST.append((kind, obj))


def _faces(shape) -> list:
    return [O['TopoDS'].Face_s(f) for f in explore(shape, O['TopAbs_FACE'])]


def _images(face, hist: list) -> list:
    current = [face]
    for kind, h in hist:
        following = []
        for f in current:
            if (h.IsRemoved(f) if kind == 'unify' else h.IsDeleted(f)):
                continue
            mods = list(h.Modified(f))
            following.extend(mods if mods else [f])
        current = following
    return current


def _carry(op: str, sid: str, a: dict, result, hist: list, origins: dict) -> None:
    """origins[sid] = [(face, origin step ids)]: a face merged from several input faces (a union of coplanar faces,
    cleaned up into one) keeps every origin, in build order."""
    faces = _faces(result)
    got: list = [[] for _ in faces]

    def assign(image, steps):
        for i, f in enumerate(faces):
            if f.IsSame(image):
                got[i].extend(o for o in steps if o not in got[i])
                return
    inputs = {'boolean': ('target', 'tool'), 'fillet': ('target',), 'chamfer': ('target',), 'shell': ('target',),
              'pattern': ('target',), 'move': ('target',)}.get(op, ())
    if op == 'group':  # Reverie 0.10: the faces of its members themselves
        for r in a['solids']['items']:
            for f, steps in origins.get(r['target'], []):
                assign(f, steps)
    for key in inputs:
        source = origins.get(a[key]['target'], [])
        if op in ('pattern', 'move'):  # each copy: the transform's own history
            for _, h in hist:
                for f, steps in source:
                    for g in list(h.Modified(f)) or [f]:
                        assign(g, steps)
            continue
        for f, steps in source:
            for g in _images(f, hist):
                assign(g, steps)
    origins[sid] = [(f, tuple(got[i]) or (sid,)) for i, f in enumerate(faces)]


def face_map(ir: dict, origins: dict) -> list:
    """``mirum_face_map_v0_1`` rows for the output solid: face index (explorer order), the steps it comes from (one,
    or several for faces merged in a union) and their source spans."""
    spans = {s['id']: s.get('span') for s in ir['construction']['steps']}
    return [{'face': i, 'steps': list(steps), 'spans': [spans.get(o) for o in steps]}
            for i, (_, steps) in enumerate(origins.get(ir['output'], []))]


# ---------------------------------------------------------------- measurement

def measure(shape) -> dict:
    props = volume_properties(shape)
    c = props.CentreOfMass()
    box = O['Bnd_Box']()
    O['BRepBndLib'].AddOptimal_s(shape, box, False, False)
    xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
    return {'volume': props.Mass(), 'centroid': [c.X(), c.Y(), c.Z()],
            'bbox': [xmin, ymin, zmin, xmax, ymax, zmax],
            'solids': len(solids(shape)), 'valid': bool(O['BRepCheck_Analyzer'](shape).IsValid())}


# A fresh process writes its one product as "Open CASCADE STEP translator <version> 1"; OCCT numbers every
# later transfer in the same process (2, 3, ...). A warm worker renames its product back to 1 so its STEP bytes
# equal a fresh process's (MEL speed S1). In a fresh process the rename changes nothing.
_PRODUCT_COUNTER = re.compile(r'^(Open CASCADE STEP translator .*) \d+$')
# MIRUM_STEP_REPRODUCIBLE=1 (off by default): a fixed FILE_NAME time stamp, so two builds of one program
# write the same bytes. Off, OCCT writes the wall-clock second, exactly as before.
FIXED_TIME_STAMP = '1970-01-01T00:00:00'


def write_step(shape, path: Path, *, reproducible: bool = False) -> None:
    writer = O['STEPControl_Writer']()
    writer.Transfer(shape, O['STEPControl_AsIs'])
    model = writer.Model()
    for k in range(1, model.NbEntities() + 1):
        entity = model.Value(k)
        if entity.DynamicType().Name() == 'StepBasic_Product':
            for get, put in ((entity.Name, entity.SetName), (entity.Id, entity.SetId)):
                found = _PRODUCT_COUNTER.match(get().ToCString())
                if found:
                    put(O['TCollection_HAsciiString'](found.group(1) + ' 1'))
    if reproducible:
        O['APIHeaderSection_MakeHeader'](model).SetTimeStamp(O['TCollection_HAsciiString'](FIXED_TIME_STAMP))
    if writer.Write(str(path)) != O['IFSelect_RetDone']:
        raise StepFailure('MEL-X002', 'export', 'STEP export failed')


def reread(path: Path) -> dict:
    reader = O['STEPControl_Reader']()
    if reader.ReadFile(str(path)) != O['IFSelect_RetDone']:
        return {'ok': False, 'solids': 0, 'valid': False}
    reader.TransferRoots()
    shape = reader.OneShape()
    out = measure(shape)
    out['ok'] = True
    return out


SUBJECT_MEASURES = ('volume_le', 'volume_ge', 'extent_x_le', 'extent_y_le', 'extent_z_le')


def predicates(ir: dict, shapes: dict, measured: dict, verdicts: 'VerdictCache | None' = None,
               geometry: dict | None = None) -> list[dict]:
    out = []
    for p in ir['check_plan']['predicates']:
        result = {'id': p['id'], 'kind': p['kind']}
        if verdicts is not None:
            result['source'] = 'fresh'
        if p['evaluation'] != 'measured':
            result['state'] = 'not_evaluated'
        elif p['kind'] == 'clearance_ge' and verdicts is not None:
            hashes = [(geometry or {}).get(s) or geometry_sha256(shapes[s]) for s in p['subjects']]
            key = verdict_key(p, hashes, verdicts.version)
            result.update(geometry_sha256=hashes, key=key, measure_version=verdicts.version)
            entry = verdicts.get(key)
            if entry is not None:
                result.update(value=entry['value'], limit=p['limit']['value'], state=entry['state'],
                              source='cache:' + key)
                verdicts.carried.append(p['id'])
            else:
                a, b = (shapes[s] for s in p['subjects'])
                d = _dist(a, b)
                state = 'passed' if d >= p['limit']['value'] else 'failed'
                result.update(value=d, limit=p['limit']['value'], state=state)
                verdicts.put(key, d, state)
                verdicts.measured.append(p['id'])
        elif p['kind'] == 'mass_le':
            density = p['inputs']['density']['value']
            mass = measured['volume'] * density
            result.update(value=mass, limit=p['limit']['value'], state='passed' if mass <= p['limit']['value']
                          else 'failed')
        elif p['kind'] == 'envelope_le':
            b = measured['bbox']
            extents = [b[3] - b[0], b[4] - b[1], b[5] - b[2]]
            limits = [q['value'] for q in p['limit']['items']]
            result.update(value=extents, limit=limits,
                          state='passed' if all(e <= l for e, l in zip(extents, limits)) else 'failed')
        elif p['kind'] in SUBJECT_MEASURES:  # MEL 0.4 (R3): a component's measured ensures, on its own step
            m = measure(shapes[p['subjects'][0]])
            if p['kind'].startswith('volume'):
                v = m['volume']
            else:
                axis = 'xyz'.index(p['kind'][7])
                v = m['bbox'][axis + 3] - m['bbox'][axis]
            limit = p['limit']['value']
            ok = v <= limit if p['comparison'] == 'le' else v >= limit
            result.update(value=v, limit=limit, state='passed' if ok else 'failed')
        else:  # clearance_ge
            a, b = (shapes[s] for s in p['subjects'])
            d = _dist(a, b)
            result.update(value=d, limit=p['limit']['value'], state='passed' if d >= p['limit']['value']
                          else 'failed')
        out.append(result)
    return out


def run_request(request: dict) -> dict:
    """One build request -> one result dict (the same dict for a one-shot and a warm worker)."""
    import os
    timing: list = []
    sys.stdout.flush()
    saved = os.dup(1)
    os.dup2(2, 1)
    ir, out_dir = request['ir'], Path(request['out_dir'])
    try:
        t0 = time.perf_counter_ns()
        step_times: list = []
        cache = None
        if isinstance(request.get('step_hashes'), dict) and isinstance(request.get('env_key'), str):
            cache = StepCache(request['step_hashes'], request['env_key'])
        geometry = None
        if request.get('verdict_cache') is True:
            geometry = {s: None for p in ir['check_plan']['predicates']
                        if p['kind'] == 'clearance_ge' and p['evaluation'] == 'measured' for s in p['subjects']}
        built: dict = {}
        origins = {} if request.get('face_map') is True and cache is None else None
        shapes, _ = build(ir, step_times, cache, geometry, units=request.get('units'), built=built, origins=origins)
        timing.append(['build', time.perf_counter_ns() - t0])
        timing.extend(step_times)
        output = shapes[ir['output']]
        t0 = time.perf_counter_ns()
        measured = measure(output)
        timing.append(['measure', time.perf_counter_ns() - t0])
        step_path = out_dir / 'model.step'
        t0 = time.perf_counter_ns()
        write_step(output, step_path, reproducible=request.get('reproducible_step') is True)
        data = step_path.read_bytes()
        timing.append(['write_step', time.perf_counter_ns() - t0])
        t0 = time.perf_counter_ns()
        reread_result = reread(step_path)
        timing.append(['reread', time.perf_counter_ns() - t0])
        t0 = time.perf_counter_ns()
        vcache = None
        if request.get('verdict_cache') is True:
            version = measure_version()
            override = request.get('measure_version_override')
            if isinstance(override, str) and os.environ.get('MIRUM_CONSTRUCT_CACHE_TEST_HOOKS') == '1':
                version = override  # test hook: the measure worker's version changed
            vcache = VerdictCache(version)
        verdicts = predicates(ir, shapes, measured, vcache, geometry)
        timing.append(['predicates', time.perf_counter_ns() - t0])
        result = {'ok': True, 'measured': measured, 'reread': reread_result,
                  'step_sha256': hashlib.sha256(data).hexdigest(), 'step_bytes': len(data),
                  'predicates': verdicts}
        if origins is not None:  # MEL roadmap M5
            result['face_map'] = {'schema': 'mirum_face_map_v0_1', 'faces': face_map(ir, origins)}
        if built:  # MEL 0.4 (U2): each imported part, built once per content hash in this request
            result['parts_built'] = sorted(built)
        if cache is not None:
            result['cache'] = cache.report()
        if vcache is not None:
            result['verdict_cache'] = vcache.report()
            result['measurement_source'] = 'fresh'  # the delivered output is always measured (S3.4)
    except StepFailure as exc:
        result = {'ok': False, 'error': {'code': exc.code, 'step': exc.step, 'message': exc.message}}
    sys.stdout.flush()
    os.dup2(saved, 1)
    os.close(saved)
    result['timing'] = timing
    return result


def _load_occ() -> int:
    global O
    t0 = time.perf_counter_ns()
    if O is None:
        O = _occ()
    return time.perf_counter_ns() - t0


def main() -> int:
    request = json.loads(sys.stdin.read())
    import_ns = _load_occ()
    result = run_request(request)
    result['timing'].insert(0, ['import_ocp', import_ns])
    print(json.dumps(result, allow_nan=False))
    return 0


def serve() -> int:
    """Warm worker (MEL speed S1, setting off by default): OCP is imported once, then one JSON request per
    stdin line gets one JSON result per stdout line. The first result after start carries the import time.
    A line that is not a request ends the loop; so does end of input."""
    import_ns = _load_occ()
    first = True
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                return 2
        except ValueError:
            return 2
        control = request.get('control')
        if control is not None:
            if control == 'environment':
                result = {'ok': True, 'environment': environment()}
            elif control == 'cache_clear':
                _CACHE.clear()
                _VERDICTS.clear()
                result = {'ok': True}
            elif control == 'cache_tamper':
                result = _tamper(request)
            else:
                return 2
            sys.stdout.write(json.dumps(result, allow_nan=False) + '\n')
            sys.stdout.flush()
            continue
        if 'ir' not in request:
            return 2
        result = run_request(request)
        if first:
            result['timing'].insert(0, ['import_ocp', import_ns])
            first = False
        sys.stdout.write(json.dumps(result, allow_nan=False) + '\n')
        sys.stdout.flush()
    return 0


if __name__ == '__main__':
    sys.exit(serve() if sys.argv[1:] == ['--serve'] else main())
