"""MEL 0.5, phase R4 (typed faces and edges): build and freeze the corpus, run the gate, write evidence.

    PYTHONPATH=.:backend python scripts/mel_r4.py freeze                          # once, before any scored run
    PYTHONPATH=.:backend python scripts/mel_r4.py all --out R4-gate.json          # pure: no CAD needed
    PYTHONPATH=.:backend python scripts/mel_r4.py measured --out R4-measured.json # gate image: OCCT

Corpus (frozen in backend/tests/fixtures/r4/corpus.json, SHA-256 pinned in FROZEN_CORPUS_SHA256): positive 0.5
programs covering every step kind that makes selectors (extrude in every plane, with lines, arcs that meet at a
corner or tangentially and circles; revolve with every face kind, quarter and other angles; sweep; loft) plus
kind-checked fields that pass and parts that export faces and edges; and at least 20 seeded wrong-kind requests,
each a program 0.4 accepts and sends to the kernel, with the code, line and column 0.5 must refuse it at.
Items:
 1. (pure) Every positive compiles in 0.5 with the same IR as in 0.4 apart from the two version fields, and the
    rechecker agrees with its IR and certificate (kind obligations included).
 2. (pure) Every seeded request compiles in 0.4 and is refused in 0.5 with MEL-C033 at its span; the rechecker
    refuses it with the same code and span.
 3. (measured) Every selector of every kind-bearing step in the positives gets the kind that a check on the built
    B-rep confirms; every exact plane holds; 0 mismatches.
 4. (measured) The seeded requests built as 0.4: what the kernel does with each (recorded).
 5. (measured) The frozen M3 corpus: MEL-X002 failures built as 0.4, then as 0.5 (C033 refusals and X002). It
    passes when 0.5 has no more X002 failures than 0.4; the guarantees plan asks that the share fall, which needs
    failures to remove, so the count before and after is recorded with the call in R4.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import random
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / 'backend/tests/fixtures/r4/corpus.json'
M3 = ROOT / 'backend/tests/fixtures/m3/corpus.json'
FROZEN_CORPUS_SHA256 = '5cf90a262109a0f51b6037caee3a901d8be7df5dd2376c6443c88fe165cbfc8c'  # written by `freeze`, before the first scored run
SEED = 20261222
MARK = re.compile(r'«(.*?)»')


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------- corpus

def _q(x) -> str:
    return f'{x} mm'


def rect(w, h, u0=0, v0=0) -> str:
    return (f'[["start", {_q(u0)}, {_q(v0)}], ["line", "du", {_q(w)}, "horizontal"], ["line", "vertical", "dv", '
            f'{_q(h)}], ["line", "horizontal", "u", {_q(u0)}], ["close"]]')


def trapezoid(w, h, a) -> str:
    return (f'[["start", 0 mm, 0 mm], ["line", "u", {_q(w)}, "horizontal"], ["line", "u", {_q(w - a)}, "v", {_q(h)}], '
            f'["line", "u", {_q(a)}, "horizontal"], ["close"]]')


def corner_arc(w, h, b) -> str:
    """A line, then an arc bulging out by b that meets both neighbours at a corner."""
    return (f'[["start", 0 mm, 0 mm], ["line", "u", {_q(w)}, "horizontal"], ["arc", "via", {_q(b)}, {_q(h / 2)}, '
            f'"u", {_q(w)}, "v", {_q(h)}], ["line", "u", 0 mm, "horizontal"], ["close"]]')


def slot(w, r) -> str:
    """A line, a half circle tangent to it and to the next line, then a line and the closing line."""
    return (f'[["start", 0 mm, 0 mm], ["line", "u", {_q(w)}, "horizontal"], ["arc", "via", {_q(r)}, {_q(r)}, '
            f'"u", {_q(w)}, "v", {_q(2 * r)}], ["line", "u", 0 mm, "horizontal"], ["close"]]')


def stadium(w, r) -> str:
    """Two lines and two half circles, every joint tangent."""
    return (f'[["start", 0 mm, 0 mm], ["line", "u", {_q(w)}, "horizontal"], ["arc", "via", {_q(r)}, {_q(r)}, '
            f'"u", {_q(w)}, "v", {_q(2 * r)}], ["line", "u", 0 mm, "horizontal"], ["arc", "via", {_q(-r)}, '
            f'{_q(-r)}, "u", 0 mm, "v", 0 mm], ["close"]]')


def circle(r, u=0, v=0) -> str:
    return f'[["circle", {_q(u)}, {_q(v)}, {_q(r)}]]'


def lathe(base, height, y0=0) -> str:
    """A revolve profile in the plane's (u, v) with the axis along v: across (planar), up (cylindrical), in
    (conical), an arc round a centre off the axis (toroidal), an arc round a centre on it (spherical), then down
    the axis (no face). The arcs' points lie on radius-5 circles at exact coordinates (3-4-5 and 7-24-25)."""
    del y0
    return (f'[["start", 0 mm, 0 mm], ["line", "u", {_q(base)}, "horizontal"], ["line", "vertical", "dv", '
            f'{_q(height)}], ["line", "u", 8 mm, "dv", 3 mm], ["arc", "via", -1 mm, 3 mm, "du", -5 mm, "dv", 5 mm], '
            f'["arc", "via", -1.6 mm, 0.8 mm, "u", 0 mm, "dv", 1 mm], ["close"]]')


def _design(name: str, body: str, version: str = '0.5') -> str:
    return f'language mirum "{version}";\ndesign {name} {{\n{body}}}\n'


def _sk(name, plane, offset, profile) -> str:
    return f'  sketch {name} {{ plane = "{plane}"; offset = {_q(offset)}; profile = {profile}; }}\n'


def positives(rng: random.Random) -> list[dict]:
    rows = []

    def add(body, note):
        rows.append({'id': f'r4-p{len(rows) + 1:03d}', 'category': 'positive', 'note': note,
                     'source': _design(f'r4_p{len(rows) + 1:03d}', body)})

    planes = ('XY', 'YZ', 'XZ')
    for plane in planes:
        for shape in ('rect', 'trapezoid', 'corner_arc', 'slot', 'stadium', 'circle'):
            w, h = rng.choice((20, 30, 40)), rng.choice((10, 16, 24))
            off, d = rng.choice((0, 5, -7.5)), rng.choice((4, 6.25, 12))
            prof = {'rect': rect(w, h), 'trapezoid': trapezoid(w, h, 4), 'corner_arc': corner_arc(w, h, 3),
                    'slot': slot(w, 5), 'stadium': stadium(w, 5), 'circle': circle(h / 2)}[shape]
            body = _sk('s', plane, off, prof) + f'  extrude e {{ profile = s; distance = {_q(d)}; }}\n'
            if shape == 'rect':
                body += '  shell h { target = e; remove = [e.end_cap, e.side_1]; thickness = 0.5 mm; }\n'
            elif shape == 'trapezoid':
                body += '  fillet f { target = e; edges = [e.side_edges, e.end_edges]; radius = 1 mm; }\n'
            elif shape == 'corner_arc':
                body += '  chamfer f { target = e; edges = [e.side_edge_2, e.side_edge_3]; distance = 0.5 mm; }\n'
            elif shape in ('slot', 'stadium'):
                body += '  fillet f { target = e; edges = e.end_edges; radius = 0.5 mm; }\n'
            add(body, f'extrude {shape} on {plane}')
    for plane, axis in (('XZ', 'Z'), ('XY', 'Y'), ('YZ', 'Z'), ('XY', 'X'), ('XZ', 'X'), ('YZ', 'Y')):
        for angle in (360, 90, 135):
            base, height = rng.choice((12, 15)), rng.choice((6, 10))
            u_axis = {'XY': 'X', 'YZ': 'Y', 'XZ': 'X'}[plane]
            prof = lathe(base, height)
            if axis == u_axis:  # the axis is the sketch's u: swap the profile's coordinates
                prof = _swap_uv(prof)
            body = _sk('s', plane, 0, prof) + f'  revolve r {{ profile = s; axis = "{axis}"; angle = {angle} deg; }}\n'
            if angle != 360:
                body += '  shell h { target = r; remove = [r.start_cap, r.side_1]; thickness = 0.5 mm; }\n'
            add(body, f'revolve lathe on {plane} about {axis}, {angle} deg')
    for angle in (360, 180):
        add(_sk('s', 'XZ', 0, circle(3, 10, 0)) + f'  revolve r {{ profile = s; axis = "Z"; angle = {angle} deg; }}\n',
            f'revolve circle into a torus, {angle} deg')
    add(_sk('p', 'XY', 0, circle(3)) + _sk('t', 'XZ', 0, '[["start", 0 mm, 0 mm], ["line", "v", 30 mm, "vertical"]]')
        + '  sweep w { profile = p; path = t; }\n  shell h { target = w; remove = w.end_cap; thickness = 0.5 mm; }\n',
        'sweep a circle along a line')
    add(_sk('p', 'XY', 0, rect(8, 6, -4, -3)) + _sk('t', 'XZ', 0, '[["start", 0 mm, 0 mm], ["line", "v", 20 mm, '
                                                     '"vertical"], ["arc", "via", 3 mm, 7 mm, "du", 10 mm, "dv", 10 mm]]')
        + '  sweep w { profile = p; path = t; }\n', 'sweep a rectangle along a line and an arc')
    add(_sk('a', 'XY', 0, rect(20, 10)) + _sk('b', 'XY', 15, rect(20, 10)) + _sk('c', 'XY', 30, rect(20, 10))
        + '  loft l { profiles = [a, b, c]; mode = "ruled"; }\n'
        '  shell h { target = l; remove = [l.start_cap, l.end_cap]; thickness = 0.5 mm; }\n', 'ruled loft of rectangles')
    add(_sk('a', 'YZ', -5, circle(6)) + _sk('b', 'YZ', 10, circle(4)) + '  loft l { profiles = [a, b]; mode = "smooth"; }\n',
        'smooth loft of circles')
    rows.extend(_parts(len(rows)))
    return rows


def _swap_uv(profile: str) -> str:
    """The same profile with u and v exchanged (so the axis runs along u)."""
    out = []
    for token in re.split(r'(\[|\]|, )', profile):
        out.append({'"u"': '"v"', '"v"': '"u"', '"du"': '"dv"', '"dv"': '"du"', '"horizontal"': '"vertical"',
                    '"vertical"': '"horizontal"'}.get(token, token))
    text = ''.join(out)
    # coordinate pairs after "start" and "via" are (u, v): swap them
    text = re.sub(r'\["start", ([^,\]]+), ([^,\]]+)\]', r'["start", \2, \1]', text)
    return re.sub(r'"via", ([^,\]]+), ([^,\]]+)', r'"via", \2, \1', text)


def _parts(start: int) -> list[dict]:
    rows = []
    srcs = [
        ('part bolt_head\n  export top = e.end_cap;\n  export base = e.start_cap;\n  export flank = e.side_1;\n'
         '  export ring = e.side_edges;\n{\n' + _sk('s', 'XY', 2, rect(12, 12, -6, -6))
         + '  extrude e { profile = s; distance = 5 mm; }\n}\n', 'part exporting caps, a side and an edge set'),
        ('part shaft\n  export end = r.end_cap;\n  export skin = r.side_2;\n{\n'
         + _sk('s', 'XZ', 0, '[["start", 0 mm, 0 mm], ["line", "u", 4 mm, "horizontal"], ["line", "vertical", '
                             '"dv", 20 mm], ["line", "u", 0 mm, "horizontal"], ["close"]]')
         + '  revolve r { profile = s; axis = "Z"; angle = 270 deg; }\n}\n', 'part exporting revolve faces'),
        ('part tube\n  export rim = l.end_cap;\n{\n' + _sk('a', 'XY', 0, circle(5)) + _sk('b', 'XY', 12, circle(5))
         + '  loft l { profiles = [a, b]; mode = "ruled"; }\n}\n', 'part exporting a loft cap'),
    ]
    for k, (text, note) in enumerate(srcs, start=start + 1):
        rows.append({'id': f'r4-p{k:03d}', 'category': 'positive', 'note': note,
                     'source': 'language mirum "0.5";\n' + text})
    return rows


def negatives() -> list[dict]:
    """Seeded wrong-kind requests. «...» marks the selector the 0.5 compiler must refuse; markers are removed."""
    ex = lambda prof, plane='XY': _sk('s', plane, 0, prof) + '  extrude e { profile = s; distance = 6 mm; }\n'  # noqa
    rv = lambda angle=90: _sk('s', 'XZ', 0, lathe(12, 8)) + f'  revolve r {{ profile = s; axis = "Z"; angle = {angle} deg; }}\n'  # noqa
    sh = lambda target, sel: f'  shell h {{ target = {target}; remove = {sel}; thickness = 0.5 mm; }}\n'  # noqa
    fl = lambda target, sel, kind='fillet', size='radius': f'  {kind} f {{ target = {target}; edges = {sel}; {size} = 0.5 mm; }}\n'  # noqa
    cases = [
        (ex(corner_arc(30, 16, 3)) + sh('e', '«e.side_2»'), 'shell removes an extruded arc side (cylindrical)'),
        (ex(corner_arc(30, 16, 3), 'YZ') + sh('e', '«e.side_2»'), 'the same on YZ'),
        (ex(slot(30, 5), 'XZ') + sh('e', '«e.side_2»'), 'shell removes a slot end (cylindrical)'),
        (ex(circle(8)) + sh('e', '«e.side_1»'), 'shell removes a cylinder wall'),
        (ex(stadium(20, 4)) + sh('e', '[e.end_cap, «e.side_4»]'), 'second of two faces is cylindrical'),
        (rv() + sh('r', '«r.side_2»'), 'shell removes a revolved cylinder'),
        (rv() + sh('r', '«r.side_3»'), 'shell removes a revolved cone'),
        (rv() + sh('r', '«r.side_5»'), 'shell removes a revolved sphere'),
        (rv() + sh('r', '«r.side_4»'), 'shell removes a revolved torus'),
        (rv() + sh('r', '«r.side_6»'), 'shell removes the face of a segment on the axis (none)'),
        (rv(180) + sh('r', '[r.start_cap, «r.side_6»]'), 'cap then the on-axis segment'),
        (_sk('s', 'XZ', 0, circle(3, 10, 0)) + '  revolve r { profile = s; axis = "Z"; angle = 180 deg; }\n'
         + sh('r', '«r.side_1»'), 'shell removes a torus made from a circle'),
        (ex(slot(30, 5)) + fl('e', '«e.side_edge_2»'), 'fillet where a line meets an arc tangentially'),
        (ex(slot(30, 5)) + fl('e', '«e.side_edge_3»'), 'fillet where an arc meets a line tangentially'),
        (ex(slot(30, 5)) + fl('e', '«e.side_edges»'), 'fillet of every side edge of a slot'),
        (ex(stadium(20, 4)) + fl('e', '«e.side_edge_1»', 'chamfer', 'distance'), 'chamfer a tangent joint'),
        (ex(stadium(20, 4)) + fl('e', '[e.end_edges, «e.side_edges»]', 'chamfer', 'distance'),
         'chamfer every side edge of a stadium'),
        (ex(slot(30, 5), 'YZ') + fl('e', '[e.side_edge_1, «e.side_edge_2»]'), 'one corner edge, one tangent edge'),
        (ex(slot(30, 5)) + '  name n = e.side_edge_2;\n' + fl('e', '«n»'), 'a tangent edge through a name'),
        (ex(corner_arc(30, 16, 3)) + '  copy c { source = e; }\n' + sh('c', '«c.side_2»') + '  boolean u { operation = "union"; '
         'target = e; tool = h; }\n', 'a cylindrical side through a copy'),
        (ex(circle(8), 'XZ') + fl('e', 'e.end_edges') + sh('f', '«e.side_1»'), 'shell after a fillet, cylinder wall'),
        (rv(360) + sh('r', '«r.side_3»'), 'full-turn revolve, cone'),
    ]
    rows = []
    for k, (body, note) in enumerate(cases, start=1):
        text = _design(f'r4_n{k:03d}', body)
        m = MARK.search(text)
        before = text[:m.start()]
        line = before.count('\n') + 1
        col = m.start() - (before.rfind('\n') + 1) + 1
        rows.append({'id': f'r4-n{k:03d}', 'category': 'negative', 'note': note, 'source': MARK.sub(r'\1', text),
                     'expect': {'code': 'MEL-C033', 'line': line, 'column': col}})
    # a component whose body asks for a wrong kind: refused at the selector inside the component
    comp = ('language mirum "0.5";\ncomponent hollow(r: length) {\n' + _sk('s', 'XY', 0, '[["circle", 0 mm, 0 mm, r]]')
            + '  extrude e { profile = s; distance = 5 mm; }\n'
            '  shell h { target = e; remove = «e.side_1»; thickness = 0.5 mm; }\n}\n'
            'design r4_n_comp {\n  use hollow a { r = 6 mm; }\n}\n')
    m = MARK.search(comp)
    before = comp[:m.start()]
    rows.append({'id': f'r4-n{len(rows) + 1:03d}', 'category': 'negative', 'note': 'inside a component body',
                 'source': MARK.sub(r'\1', comp), 'expect': {'code': 'MEL-C033', 'line': before.count('\n') + 1,
                                                             'column': m.start() - (before.rfind('\n') + 1) + 1}})
    part = ('language mirum "0.5";\npart axle\n  export core = «r.side_6»;\n{\n' + rv() + '}\n')
    m = MARK.search(part)
    before = part[:m.start()]
    rows.append({'id': f'r4-n{len(rows) + 1:03d}', 'category': 'negative', 'note': 'a part exports a face that is not '
                 'there', 'source': MARK.sub(r'\1', part),
                 'expect': {'code': 'MEL-C033', 'line': before.count('\n') + 1,
                            'column': m.start() - (before.rfind('\n') + 1) + 1}})
    return rows


def build_corpus() -> dict:
    rng = random.Random(SEED)
    rows = positives(rng) + negatives()
    return {'plan': 'docs/plans/2026-12-22-mel-0.5-assemblies.md', 'seed': SEED, 'frozen': '2026-12-22',
            'count': len(rows), 'counts': {c: sum(r['category'] == c for r in rows) for c in ('positive', 'negative')},
            'rows': rows}


def load_corpus() -> dict:
    data = FROZEN.read_bytes()
    if FROZEN_CORPUS_SHA256 and sha(data) != FROZEN_CORPUS_SHA256:
        raise SystemExit(f'{FROZEN} changed after it was frozen (sha256 {sha(data)})')
    return json.loads(data)


def freeze(_args=None) -> int:
    FROZEN.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(build_corpus(), indent=1, sort_keys=True) + '\n').encode()
    FROZEN.write_bytes(data)
    print(sha(data))
    return 0


# ---------------------------------------------------------------- pure gate

def _as(source: str, version: str) -> bytes:
    return source.replace('language mirum "0.5";', f'language mirum "{version}";', 1).encode()


def _compile(src: bytes):
    from engineering.language.diagnostics import MelError
    from engineering.language.semantic import compile_construction
    try:
        return compile_construction(src), None
    except MelError as exc:
        return None, exc.diagnostic


def _span_of(diag) -> tuple:
    return diag.span.start.line, diag.span.start.column


def pure_gate(corpus: dict) -> dict:
    import mirum_recheck
    from engineering.program.certificate import certificate
    from engineering.program.source_map import source_map
    pos, neg = [], []
    for row in corpus['rows']:
        src5 = row['source'].encode()
        c5, d5 = _compile(src5)
        c4, d4 = _compile(_as(row['source'], '0.4'))
        smap = source_map(src5)
        if row['category'] == 'positive':
            same_ir = False
            if c5 is not None and c4 is not None:
                a, b = json.loads(c5.ir_bytes), json.loads(c4.ir_bytes)
                for rec in (a, b):
                    rec.pop('language_version'), rec.pop('compiler_version')
                    rec['provenance'].pop('source_sha256')
                same_ir = a == b
            agree = False
            kinds = 0
            if c5 is not None:
                cert = certificate(c5, smap)
                kinds = sum(o['unit'] == 'kind' for o in cert['obligations'])
                agree = mirum_recheck.recheck(smap, ir_bytes=c5.ir_bytes, certificate=cert, source=src5)['agree']
            pos.append({'id': row['id'], 'compiles': c5 is not None, 'error': None if d5 is None else d5.code,
                        'ir_same_as_0_4': same_ir, 'kind_obligations': kinds, 'recheck_agrees': agree,
                        'ok': c5 is not None and same_ir and agree})
            continue
        exp = row['expect']
        mine = mirum_recheck.derive_program(smap).get('refused') or {}
        got = None if d5 is None else {'code': d5.code, 'line': _span_of(d5)[0], 'column': _span_of(d5)[1]}
        rspan = mine.get('span') or {}
        ok = (c4 is not None and got == exp and mine.get('code') == exp['code']
              and (rspan.get('line'), rspan.get('column')) == (exp['line'], exp['column']))
        neg.append({'id': row['id'], 'note': row['note'], 'accepted_by_0_4': c4 is not None, 'refused_by_0_5': got,
                    'expected': exp, 'recheck': {'code': mine.get('code'), 'line': rspan.get('line'),
                                                 'column': rspan.get('column')},
                    'message': None if d5 is None else d5.message, 'ok': ok})
    return {'positives': pos, 'negatives': neg,
            'item1': {'pass': all(p['ok'] for p in pos), 'count': len(pos),
                      'kind_obligations': sum(p['kind_obligations'] for p in pos)},
            'item2': {'pass': len(neg) >= 20 and all(n['ok'] for n in neg), 'count': len(neg)}}


# ---------------------------------------------------------------- measured gate (OCCT)

SURFACE = {'GeomAbs_Plane': 'planar', 'GeomAbs_Cylinder': 'cylindrical', 'GeomAbs_Cone': 'conical',
           'GeomAbs_Sphere': 'spherical', 'GeomAbs_Torus': 'toroidal'}
TOL = 1e-7


def _surface_kind(face, W):
    from OCP.GeomAbs import GeomAbs_Circle
    ad = W.O['BRepAdaptor_Surface'](face)
    name = str(ad.GetType()).split('.')[-1]
    if name in SURFACE:
        return SURFACE[name]
    if name == 'GeomAbs_SurfaceOfRevolution':  # a revolved circle: a torus, or a sphere when centred on the axis
        basis = ad.BasisCurve()
        if basis.GetType() != GeomAbs_Circle:
            return 'revolution of ' + str(basis.GetType()).split('.')[-1]
        c = basis.Circle().Location()
        ax = ad.AxeOfRevolution()
        p, d = ax.Location(), ax.Direction()
        v = (c.X() - p.X(), c.Y() - p.Y(), c.Z() - p.Z())
        along = v[0] * d.X() + v[1] * d.Y() + v[2] * d.Z()
        off = math.sqrt(max(0.0, sum(x * x for x in v) - along * along))
        return 'spherical' if off <= TOL else 'toroidal'
    return name


def _curve_kind(edge, W):
    name = str(W.O['BRepAdaptor_Curve'](edge).GetType()).split('.')[-1]
    return {'GeomAbs_Line': 'line', 'GeomAbs_Circle': 'circular'}.get(name, name)


def _normal_at(face, point):
    from OCP.BRep import BRep_Tool
    from OCP.BRepLProp import BRepLProp_SLProps
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from OCP.TopAbs import TopAbs_REVERSED
    proj = GeomAPI_ProjectPointOnSurf(point, BRep_Tool.Surface_s(face))
    u, v = proj.LowerDistanceParameters()
    props = BRepLProp_SLProps(BRepAdaptor_Surface(face), u, v, 1, 1e-9)
    n = props.Normal()
    s = -1 if face.Orientation() == TopAbs_REVERSED else 1
    return (s * n.X(), s * n.Y(), s * n.Z())


def _is_corner(edge, shape, W) -> bool:
    """Whether the two faces that share ``edge`` meet at an angle there (their normals at its middle differ)."""
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    from OCP.TopoDS import TopoDS
    amap = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, amap)
    faces = [TopoDS.Face_s(f) for f in amap.FindFromKey(edge)]
    curve = W.O['BRepAdaptor_Curve'](edge)
    mid = curve.Value((curve.FirstParameter() + curve.LastParameter()) / 2)
    n1, n2 = _normal_at(faces[0], mid), _normal_at(faces[1], mid)
    cross = (n1[1] * n2[2] - n1[2] * n2[1], n1[2] * n2[0] - n1[0] * n2[2], n1[0] * n2[1] - n1[1] * n2[0])
    return math.sqrt(sum(x * x for x in cross)) > 1e-6


def _faces(shape, W):
    from OCP.TopoDS import TopoDS
    return [TopoDS.Face_s(f) for f in W.explore(shape, W.O['TopAbs_FACE'])]


def _face_by_signature(step, sel, shape, sigs, W) -> list:
    found = []
    for sig in sigs.get(step, {}).get(sel, []):
        found += W.match(shape, sig)
    return W._unique(found)


def _resolve(step, sel, sym, shape, sigs, W) -> tuple[list, str]:
    """The B-rep faces or edges a selector names, found without the selector's own kind. Faces: by the 0.4
    selector signature; when that finds nothing, by the faces through the signature's point (recorded as a 0.4
    signature that does not resolve). Edges: the edge shared by the two faces the edge lies between (start_edge_k:
    start_cap and side_k; end_edge_k: end_cap and side_k; side_edge_k: side_(k-1) and side_k)."""
    if 'edge' not in sel:
        found = _face_by_signature(step, sel, shape, sigs, W)
        if found:
            return found, 'signature'
        points = [sig[1] for sig in sigs.get(step, {}).get(sel, []) if sig[0] in ('plane', 'face_point')]
        hits = []
        for p in points:
            hits += W.match(shape, ('face_point', p))
        return W._unique(hits), 'point (the 0.4 signature found no face)'
    group, k = sel.rsplit('_', 1)
    k = int(k)
    count = sum(1 for name in sym.kinds if name.startswith('side_') and not name.startswith('side_edge')
                and name != 'side_edges')
    pair = {'start_edge': ('start_cap', f'side_{k}'), 'end_edge': ('end_cap', f'side_{k}'),
            'side_edge': (f'side_{(k - 2) % count + 1}', f'side_{k}')}[group]
    a, b = (_face_by_signature(step, x, shape, sigs, W) for x in pair)
    return _shared_edges(a, b, W), 'shared edge of ' + ' and '.join(pair)


def _shared_edges(faces_a, faces_b, W) -> list:
    from OCP.TopoDS import TopoDS
    edges_b = [TopoDS.Edge_s(e) for f in faces_b for e in W.explore(f, W.O['TopAbs_EDGE'])]
    out = [TopoDS.Edge_s(e) for f in faces_a for e in W.explore(f, W.O['TopAbs_EDGE'])
           if any(TopoDS.Edge_s(e).IsSame(x) for x in edges_b)]
    return W._unique(out)


def _check_step(step: str, sym, shape, sigs: dict, W) -> list[dict]:
    """One row per selector: the compiler's kind and what the B-rep shows."""
    from fractions import Fraction
    rows = []
    for sel, rec in sym.kinds.items():
        if 'members' in rec:
            continue  # each member is checked as its own selector
        found, how = _resolve(step, sel, sym, shape, sigs, W)
        row = {'step': step, 'selector': sel, 'kind': rec['kind'], 'resolved_by': how}
        if rec['kind'] == 'none':
            # no face: the solid has exactly one face per other side and cap
            want = sum(1 for k, r in sym.kinds.items() if 'members' not in r and k.startswith(('side_', 'start_cap',
                                                                                           'end_cap'))
                       and r['kind'] != 'none')
            got = len(_faces(shape, W))
            row.update(brep=f'{got} faces for {want} non-empty sides and caps', ok=got == want)
        elif rec['kind'] in ('line', 'circular'):
            kinds = sorted({_curve_kind(e, W) for e in found})
            row['brep'] = kinds
            ok = bool(found) and kinds == [rec['kind']]
            if sel.startswith('side_edge_'):
                corner = all(_is_corner(e, shape, W) for e in found)
                row['brep_corner'] = corner
                ok = ok and corner == rec['corner']
            row['ok'] = ok
        else:
            kinds = sorted({_surface_kind(f, W) for f in found})
            row['brep'] = kinds
            ok = bool(found) and kinds == [rec['kind']]
            if rec.get('plane') is not None and ok:
                point, normal = [float(Fraction(c)) for c in rec['plane'][0]], [float(Fraction(c)) for c in
                                                                                 rec['plane'][1]]
                plane_ok = True
                for f in found:
                    n, loc = W._face_normal(f)
                    off = sum((point[i] - loc[i]) * n[i] for i in range(3))
                    plane_ok = plane_ok and abs(off) <= 1e-7 and W._parallel(n, normal, True)
                row['plane'] = plane_ok
                ok = plane_ok
            row['ok'] = ok
        rows.append(row)
    return rows


def _symbols(src: bytes):
    """The compiler's symbols (kinds included) for a 0.5 source, by running its lowering directly."""
    from engineering.language import lower_construct as L
    from engineering.language.parser import parse_v0_5
    seen = {}
    original = L._Compiler.run

    def run(self):
        out = original(self)
        seen.update(self.symbols)
        return out
    L._Compiler.run = run
    try:
        from engineering.language.semantic import compile_construction
        compiled = compile_construction(src)
    finally:
        L._Compiler.run = original
    del parse_v0_5
    return compiled, seen


def _build(ir: dict, W):
    sigs: dict = {}
    try:
        shapes, _ = W.build(ir, signatures=sigs)
        return shapes, sigs, None
    except W.StepFailure as exc:
        return None, sigs, {'code': exc.code, 'step': exc.step, 'message': str(exc)[:200]}


def measured(corpus: dict) -> dict:
    from engineering.program.adapters import _occt_construct_worker as W
    rows, built = [], 0
    t0 = time.perf_counter()
    for row in corpus['rows']:
        if row['category'] != 'positive':
            continue
        src = row['source'].encode()
        compiled, syms = _symbols(src)
        ir = json.loads(compiled.ir_bytes)
        shapes, sigs, err = _build(ir, W)
        if err is not None:
            rows.append({'id': row['id'], 'built': False, 'error': err})
            continue
        built += 1
        for step, sym in syms.items():
            if sym.kind == 'step' and sym.kinds and sym.alias_of is None and step in shapes:
                for r in _check_step(step, sym, shapes[step], sigs, W):
                    rows.append({'id': row['id'], **r})
    checks = [r for r in rows if 'selector' in r]
    failed = [r for r in rows if not r.get('ok', False)]
    kernel = []
    for row in corpus['rows']:
        if row['category'] != 'negative' or not row['source'].split('\n', 2)[1].startswith('design'):
            continue
        c4, d4 = _compile(_as(row['source'], '0.4'))
        if c4 is None:
            kernel.append({'id': row['id'], 'outcome': 'not compiled in 0.4: ' + d4.code})
            continue
        _, _, err = _build(json.loads(c4.ir_bytes), W)
        kernel.append({'id': row['id'], 'note': row['note'], 'outcome': 'built' if err is None else err['code'],
                       'error': err})
    m3 = m3_x002(W)
    return {'item3': {'pass': bool(checks) and not failed, 'programs_built': built, 'selectors_checked': len(checks),
                      'mismatches': failed},
            'item4': {'pass': bool(kernel) and all(not k['outcome'].startswith('not compiled') for k in kernel),
                      'requests': kernel, 'by_outcome': _count(k['outcome'] for k in kernel)},
            'item5': {'pass': m3['x002_as_0_5'] <= m3['x002_as_0_4'], **m3},
            'rows': rows, 'seconds': round(time.perf_counter() - t0, 1)}


def _count(values) -> dict:
    out: dict = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return dict(sorted(out.items()))


def m3_x002(W) -> dict:
    """The frozen M3 corpus's accepted programs built as 0.4, then compiled and built as 0.5."""
    m3 = json.loads(M3.read_bytes())
    before, after, refused, programs = 0, 0, 0, 0
    detail = []
    for row in m3['rows']:
        if not row.get('source') or row.get('expect'):
            continue
        c4, _ = _compile(row['source'].encode())
        if c4 is None:
            continue
        programs += 1
        _, _, e4 = _build(json.loads(c4.ir_bytes), W)
        c5, d5 = _compile(row['source'].replace('language mirum "0.4";', 'language mirum "0.5";', 1).encode())
        if c5 is None:
            refused += d5.code == 'MEL-C033'
            e5 = {'code': d5.code}
        else:
            _, _, e5 = _build(json.loads(c5.ir_bytes), W)
        before += e4 is not None and e4['code'] == 'MEL-X002'
        after += e5 is not None and e5['code'] == 'MEL-X002'
        if e4 is not None or e5 is not None:
            detail.append({'id': row['id'], '0.4': e4, '0.5': e5})
    return {'programs': programs, 'x002_as_0_4': before, 'x002_as_0_5': after, 'c033_as_0_5': refused,
            'failures': detail}


# ---------------------------------------------------------------- main

def environment() -> dict:
    return {'python': platform.python_version(), 'platform': platform.platform(), 'cpus': os.cpu_count()}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('freeze', 'all', 'measured'))
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        return freeze()
    corpus = load_corpus()
    result = pure_gate(corpus) if args.command == 'all' else measured(corpus)
    result.update(environment=environment(), frozen={'corpus.json': FROZEN_CORPUS_SHA256})
    text = json.dumps(result, indent=1, sort_keys=True, default=str)
    if args.out:
        Path(args.out).write_text(text + '\n')
    items = {k: v.get('pass') for k, v in result.items() if k.startswith('item') and 'pass' in v}
    print(json.dumps(items), file=sys.stderr)
    return 0 if all(items.values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())
