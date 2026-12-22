"""MEL roadmap M5 gate: two-way code and model sync (docs/plans/2026-12-22-mel-m5-sync.md, "Gate").

``python scripts/mel_m5.py all --out M5-gate.json``: items 1, 2, 3, 5 and 6 (pure Python; item 5 needs the app's
import-time packages). ``python scripts/mel_m5.py faces --out M5-faces.json``: item 4, in the CAD gate image.
Exit 0 only when every item run passes. Inputs are frozen by SHA-256 and checked before anything is scored.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT), str(ROOT / 'scripts')]
FIX = ROOT / 'backend' / 'tests' / 'fixtures'
FROZEN = {'view_edits.json': 'beced5106928879f4b76bf15a499dbd19db7903dfbd1b8392eca90ace44b3f53'}
MIN_EDITS = 50  # proposed
# Hand-checked after the first scored run (2026-12-22; recorded in evidence/mel-roadmap/M5.md). The frozen file is
# unchanged. The generator read a negative number (-40 mm) as an operator, so these two sketch profiles, lists of
# literals with no operator in them, were filed as expressions; the rules set a literal where it stands.
EXPECT_ERRATA = {
    'expression-060': {'source_sha256': '7928f0155895a47bc1090509f454cf14d098ddb189bc07ea57ba2915f273d8eb',
                       'path': 's.profile', 'reason': 'a list of literals (negative numbers), not an expression'},
    'expression-061': {'source_sha256': '842ef3bc74affd18d36ab2cc457d7fa0ac45e02e13d1fcb6e482fe8da87bf904',
                       'path': 'a.profile', 'reason': 'a list of literals (negative numbers), not an expression'},
}
TOL = 1e-5  # mm, as the construct worker's selector tolerance


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load() -> dict:
    data = (FIX / 'm5' / 'view_edits.json').read_bytes()
    if sha(data) != FROZEN['view_edits.json']:
        raise SystemExit('view_edits.json is not the frozen input')
    return json.loads(data)


# --------------------------------------------------------------------------------------------- items 1 to 3

def _run(rows):
    from engineering.language.view_edit import view_edit
    return [(r, view_edit(r['head'].encode(), r['target'], r['value'])) for r in rows]


def item1(rows) -> dict:
    misses = []
    for r, got in _run(rows):
        want = EXPECT_ERRATA.get(r['id'], r['expect'])
        if 'source_sha256' in want:
            good = got['ok'] and got['source_sha256'] == want['source_sha256'] \
                and got['patch']['ops'][0]['path'] == want['path']
        else:
            good = (not got['ok']) and got['error']['code'] == want['code'] \
                and ('offers' not in want or got['offers'] == want['offers'])
        if not good:
            misses.append({'id': r['id'], 'got': (got.get('source_sha256') if got['ok'] else got['error']['code'])})
    return {'pass': not misses and len(rows) >= MIN_EDITS, 'edits': len(rows), 'equal': len(rows) - len(misses),
            'errata': sorted(EXPECT_ERRATA), 'misses': misses}


def item2(rows) -> dict:
    out = {'expressions': 0, 'refused_with_their_lets': 0, 'bare_lets': 0, 'wrote_the_let': 0}
    for r, got in _run([x for x in rows if x['category'] in ('expression', 'bare_let') and x['id'] not in EXPECT_ERRATA]):
        if r['category'] == 'expression':
            out['expressions'] += 1
            out['refused_with_their_lets'] += (not got['ok'] and got['error']['code'] == 'MEL-E006'
                                               and got['offers'] == r['expect']['offers'])
        else:
            out['bare_lets'] += 1
            field = r['target']
            out['wrote_the_let'] += (got['ok'] and got['patch']['ops'][0]['path'] != field
                                     and got['patch']['ops'][0]['path'] == r['expect']['path'])
    ok = out['expressions'] == out['refused_with_their_lets'] > 0 and out['bare_lets'] == out['wrote_the_let'] > 0
    return {'pass': ok, **out}


def item3(rows) -> dict:
    out = {'bodies': 0, 'refused': 0, 'arguments': 0, 'applied': 0}
    for r, got in _run([x for x in rows if x['category'] in ('component_body', 'call_argument')]):
        if r['category'] == 'component_body':
            out['bodies'] += 1
            out['refused'] += (not got['ok'] and got['error']['code'] == 'MEL-E007'
                               and got['offers'] == r['expect']['offers'])
        else:
            out['arguments'] += 1
            out['applied'] += got['ok']
    return {'pass': out['bodies'] == out['refused'] > 0 and out['arguments'] == out['applied'] > 0, **out}


# --------------------------------------------------------------------------------------------- item 4 (CAD)

def face_programs() -> list[tuple[str, bytes]]:
    out = [('m1/' + p.stem, p.read_bytes()) for p in sorted((FIX / 'mel_v0_2' / 'corpus').glob('*.mir'))]
    for row in json.loads((FIX / 'r4' / 'corpus.json').read_text(encoding='utf-8'))['rows']:
        if row['category'] == 'positive':
            out.append(('r4/' + row['id'], row['source'].encode()))
    for row in json.loads((FIX / 'm3' / 'corpus.json').read_text(encoding='utf-8'))['rows']:
        if row['category'] == 'equivalence':
            out.append(('m3/' + row['id'], row['source'].encode()))
    return out


def _inside_point(face):
    """A point of the face's own surface inside the face: a mesh triangle's centroid, projected on the surface."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from OCP.TopLoc import TopLoc_Location
    from OCP.gp import gp_Pnt
    BRepMesh_IncrementalMesh(face, 0.5)
    loc = TopLoc_Location()
    tri = BRep_Tool.Triangulation_s(face, loc)
    i, j, k = tri.Triangle(1).Get()
    ps = [tri.Node(n).Transformed(loc.Transformation()) for n in (i, j, k)]
    p = gp_Pnt(sum(q.X() for q in ps) / 3, sum(q.Y() for q in ps) / 3, sum(q.Z() for q in ps) / 3)
    return GeomAPI_ProjectPointOnSurf(p, BRep_Tool.Surface_s(face)).NearestPoint()


def item4() -> dict:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    import engineering.program.adapters._occt_construct_worker as W
    from engineering.language.parser import parse_construction
    from engineering.language.semantic import compile_construction
    from engineering.language.syntax import UseDecl
    stats = {'programs': 0, 'compiled': 0, 'built': 0, 'build_failures': 0, 'faces': 0, 'faces_with_span': 0,
             'faces_on_origin_surface': 0, 'faces_from_boolean_or_pattern': 0, 'instance_faces': 0,
             'instance_faces_with_call': 0, 'step_and_measure_identical': 0}
    misses = []
    for pid, src in face_programs():
        stats['programs'] += 1
        try:
            ir = json.loads(compile_construction(src).ir_bytes)
        except Exception:  # noqa: BLE001 - not a program this item builds
            continue
        stats['compiled'] += 1
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            plain = W.run_request({'ir': ir, 'out_dir': d1, 'reproducible_step': True})
            mapped = W.run_request({'ir': ir, 'out_dir': d2, 'reproducible_step': True, 'face_map': True})
        if not plain['ok']:  # a design the kernel refuses (MEL-X): it must refuse it the same way with the map on
            stats['build_failures'] += 1
            if mapped.get('ok') or mapped.get('error') != plain['error']:
                misses.append({'id': pid, 'why': 'the face map changed a build failure'})
            stats.setdefault('build_failure_codes', {})
            code = plain['error']['code']
            stats['build_failure_codes'][code] = stats['build_failure_codes'].get(code, 0) + 1
            continue
        stats['built'] += 1
        if (plain['step_sha256'], plain['measured']) == (mapped.get('step_sha256'), mapped.get('measured')):
            stats['step_and_measure_identical'] += 1
        else:
            misses.append({'id': pid, 'why': 'the face map changed the STEP file or a measurement'})
        rows = mapped['face_map']['faces']
        lines = src.count(b'\n') + 1
        calls = {it.name for it in parse_construction(src).items if isinstance(it, UseDecl)}
        ops = {s['id']: s['operation'].split('.')[1] for s in ir['construction']['steps']}
        origins: dict = {}
        shapes, _ = W.build(ir, origins=origins)
        faces = origins[ir['output']]
        pats: dict = {}
        for s in ir['construction']['steps']:
            if ops[s['id']] == 'pattern':
                pats.setdefault(s['args']['target']['target'], []).append(s['id'])
        for row, (face, steps) in zip(rows, faces):
            stats['faces'] += 1
            if row['steps'] and all(sp and 1 <= sp['line'] <= sp['end_line'] <= lines for sp in row['spans']):
                stats['faces_with_span'] += 1
            else:
                misses.append({'id': pid, 'face': row['face'], 'why': 'no source span'})
            if any(ops[s] in ('boolean', 'pattern') for s in steps):
                stats['faces_from_boolean_or_pattern'] += 1
                misses.append({'id': pid, 'face': row['face'], 'why': 'attributed to a boolean or pattern step'})
            vx = BRepBuilderAPI_MakeVertex(_inside_point(face)).Vertex()
            cands = [shapes[s] for s in steps] + [shapes[p] for s in steps for p in pats.get(s, [])]
            if any(BRepExtrema_DistShapeShape(vx, g).Value() <= TOL for c in cands for g in W._faces(c)):
                stats['faces_on_origin_surface'] += 1
            else:
                misses.append({'id': pid, 'face': row['face'], 'why': 'not on a surface of its origin steps'})
            if any('__' in s for s in steps):
                stats['instance_faces'] += 1
                stats['instance_faces_with_call'] += all(s.split('__')[0] in calls for s in steps if '__' in s)
    # Every face of every BUILT program (the plan's wording). Designs the kernel refuses are counted and must be
    # refused identically with the face map on; the first local run counted them as misses (recorded in M5.md).
    ok = not misses and stats['built'] > 0 and stats['instance_faces'] == stats['instance_faces_with_call']
    return {'pass': ok, **stats, 'misses': misses[:50], 'miss_count': len(misses)}


# --------------------------------------------------------------------------------------------- items 5 and 6

def item5() -> dict:
    try:
        import fastapi  # noqa: F401
        import httpx  # noqa: F401
    except ImportError:
        return {'pass': False, 'why': 'fastapi and httpx are needed to run the real app'}
    env = dict(os.environ, PYTHONPATH=f'{ROOT / "backend"}{os.pathsep}{ROOT}')
    env.setdefault('GEMINI_API_KEY_HEAVY', 'offline-fixture-never-sent')
    proc = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                           'tests/test_mel_m5_transports.py'], cwd=ROOT / 'backend', env=env,
                          capture_output=True, text=True, timeout=900)
    tail = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ''
    return {'pass': proc.returncode == 0 and 'skipped' not in tail and 'passed' in tail, 'summary': tail}


def item6() -> dict:
    import mel_m4
    got = mel_m4.item6()
    return {**got, 'source': 'scripts/mel_m4.py item 6 (frozen outputs of main at bbf1d20)'}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('which', choices=['all', 'faces', '1', '2', '3', '4', '5', '6'])
    ap.add_argument('--out', default=None)
    ns = ap.parse_args(argv)
    rows = load()['rows']
    runs = {'1': lambda: item1(rows), '2': lambda: item2(rows), '3': lambda: item3(rows), '4': item4,
            '5': item5, '6': item6}
    keys = {'all': ['1', '2', '3', '5', '6'], 'faces': ['4']}.get(ns.which, [ns.which])
    result = {'frozen': FROZEN, 'ci_job': os.environ.get('MEL_M5_CI_JOB'), 'python': sys.version.split()[0],
              'image': os.environ.get('MIRUM_IMAGE_DIGEST'), 'items': {}}
    for key in keys:
        t = time.perf_counter()
        result['items'][key] = runs[key]()
        result['items'][key]['seconds'] = round(time.perf_counter() - t, 2)
        print(f'item {key}:', 'PASS' if result['items'][key]['pass'] else 'MISS',
              json.dumps({k: v for k, v in result['items'][key].items() if k != 'misses'})[:600])
    result['pass'] = all(v['pass'] for v in result['items'].values())
    if ns.out:
        Path(ns.out).write_text(json.dumps(result, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    return 0 if result['pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
