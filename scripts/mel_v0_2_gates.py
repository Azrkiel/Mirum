"""Run the MEL 0.2 M1 gates and write their evidence (docs/plans/.../evidence/mel-0.2/).

    PYTHONPATH=.:backend python scripts/mel_v0_2_gates.py geometry [--freecad-python PATH] [--jobs N]
    PYTHONPATH=.:backend python scripts/mel_v0_2_gates.py replay | fixtures | formatter | fuzz | unsupported

Each gate prints a one-line summary and writes <gate>.json (machine-readable) next to the Markdown evidence.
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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / 'docs/plans/checked-engineering-v1/phase-3-framework-language/evidence/mel-0.2'
FIXTURES = ROOT / 'backend/tests/fixtures/mel_v0_2'
CORPUS = FIXTURES / 'corpus'
CORPUS_MANIFEST_SHA256 = 'c661d5eb9e6cc0442010beb678d0cfa4a20fa10ad26f460b637c25ffeb2daff4'


def _write(name: str, payload: dict) -> None:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / f'{name}.json').write_text(json.dumps(payload, indent=1, sort_keys=True) + '\n', encoding='utf-8')


# ---------------------------------------------------------------- G2 / G3 geometry

def _build_one(entry: dict, work: Path) -> dict:
    from engineering.language.semantic import compile_construction
    from engineering.program.adapters.occt import OcctConstructAdapter
    source = (CORPUS / entry['file']).read_bytes()
    compiled = compile_construction(source)
    out = work / entry['file'].removesuffix('.mir')
    result = OcctConstructAdapter(timeout_s=120).build_sync(compiled.ir, out)
    row = {'file': entry['file'], 'ok': result.ok}
    if not result.ok:
        row['diagnostics'] = [d.code + ': ' + d.message for d in result.diagnostics]
        return row
    m, r = result.measured, result.reread
    expected_v = entry['volume_mm3']
    row['volume'] = m['volume']
    row['volume_rel_error'] = abs(m['volume'] - expected_v) / abs(expected_v)
    row['reread_volume_rel_error'] = abs(r['volume'] - expected_v) / abs(expected_v)
    row['centroid_error_mm'] = max(abs(a - b) for a, b in zip(m['centroid'], entry['centroid_mm']))
    row['reread_centroid_error_mm'] = max(abs(a - b) for a, b in zip(r['centroid'], entry['centroid_mm']))
    if entry['bbox_mm'] is not None:
        row['bbox_error_mm'] = max(abs(a - b) for a, b in zip(m['bbox'], entry['bbox_mm']))
    row['occt_reread'] = {'solids': r['solids'], 'valid': r['valid']}
    row['step_path'] = str(result.step_path)
    row['step_sha256'] = result.step_sha256
    return row


def gate_geometry(args) -> int:
    manifest_bytes = (CORPUS / 'manifest.json').read_bytes()
    digest = hashlib.sha256(manifest_bytes).hexdigest()
    if digest != CORPUS_MANIFEST_SHA256:
        print(f'corpus manifest hash {digest} != frozen {CORPUS_MANIFEST_SHA256}; refusing to run')
        return 2
    manifest = json.loads(manifest_bytes)
    for e in manifest['programs']:
        if hashlib.sha256((CORPUS / e['file']).read_bytes()).hexdigest() != e['source_sha256']:
            print(f'{e["file"]} changed after freezing; refusing to run')
            return 2
    tol_v, tol_p = manifest['tolerances']['volume_relative'], manifest['tolerances']['position_mm']
    work = Path(tempfile.mkdtemp(prefix='mel02-geometry-'))
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = list(pool.map(lambda e: _build_one(e, work), manifest['programs']))
    fc = {}
    if args.freecad_python:
        paths = [r['step_path'] for r in rows if r.get('ok')]
        env = dict(os.environ)
        if args.freecad_lib:
            env['PYTHONPATH'] = args.freecad_lib
        proc = subprocess.run([args.freecad_python, str(ROOT / 'scripts/freecad_reread.py'), *paths],
                              capture_output=True, text=True, env=env, timeout=1800)
        for line in proc.stdout.splitlines():
            if line.startswith('FCJSON '):
                item = json.loads(line[7:])
                fc[item['path']] = item
    failures = []
    for r in rows:
        problems = []
        if not r.get('ok'):
            problems.append('build failed: ' + '; '.join(r.get('diagnostics', [])))
        else:
            if r['volume_rel_error'] > tol_v:
                problems.append(f'volume rel error {r["volume_rel_error"]:.3e}')
            if r['reread_volume_rel_error'] > tol_v:
                problems.append(f'reread volume rel error {r["reread_volume_rel_error"]:.3e}')
            if r['centroid_error_mm'] > tol_p:
                problems.append(f'centroid error {r["centroid_error_mm"]:.3e} mm')
            if r['reread_centroid_error_mm'] > tol_p:
                problems.append(f'reread centroid error {r["reread_centroid_error_mm"]:.3e} mm')
            if r.get('bbox_error_mm', 0) > tol_p:
                problems.append(f'bbox error {r["bbox_error_mm"]:.3e} mm')
            if r['occt_reread'] != {'solids': 1, 'valid': True}:
                problems.append(f'OCCT reread {r["occt_reread"]}')
            if args.freecad_python:
                f = fc.get(r['step_path'])
                r['freecad_reread'] = None if f is None else {'solids': f['solids'], 'valid': f['valid']}
                if f is None or f['solids'] != 1 or not f['valid']:
                    problems.append(f'FreeCAD reread {r["freecad_reread"]}')
        r['problems'] = problems
        r.pop('step_path', None)
        if problems:
            failures.append(r['file'])
    elapsed = time.monotonic() - started
    ok_rows = [r for r in rows if r.get('ok')]
    summary = {
        'gate': 'G2+G3', 'programs': len(rows), 'built': len(ok_rows), 'failures': failures,
        'max_volume_rel_error': max((r['volume_rel_error'] for r in ok_rows), default=None),
        'max_reread_volume_rel_error': max((r['reread_volume_rel_error'] for r in ok_rows), default=None),
        'max_centroid_error_mm': max((r['centroid_error_mm'] for r in ok_rows), default=None),
        'max_reread_centroid_error_mm': max((r['reread_centroid_error_mm'] for r in ok_rows), default=None),
        'max_bbox_error_mm': max((r.get('bbox_error_mm', 0.0) for r in ok_rows), default=None),
        'occt_reread_one_valid_solid': sum(r['occt_reread'] == {'solids': 1, 'valid': True} for r in ok_rows),
        'freecad_reread_one_valid_solid': (sum(r.get('freecad_reread') == {'solids': 1, 'valid': True}
                                               for r in ok_rows) if args.freecad_python else None),
        'corpus_manifest_sha256': digest, 'elapsed_s': round(elapsed, 1), 'rows': rows,
    }
    _write('G2-G3-geometry', summary)
    print(json.dumps({k: v for k, v in summary.items() if k != 'rows'}, indent=1))
    return 0 if not failures else 1


# ---------------------------------------------------------------- G5 fixtures

def _diag(source: bytes):
    from engineering.language.diagnostics import MelError
    from engineering.language.semantic import compile_construction
    try:
        return compile_construction(source), None
    except MelError as exc:
        return None, exc.diagnostic


def gate_fixtures(args) -> int:
    from engineering.program.adapters.occt import OcctConstructAdapter
    root = FIXTURES / 'steps'
    expected = json.loads((root / 'expected.json').read_text(encoding='utf-8'))
    failures, counts = [], {}
    work = Path(tempfile.mkdtemp(prefix='mel02-fixtures-'))

    def one(item):
        name, exp = item
        compiled, d = _diag((root / name).read_bytes())
        got = {'ok': True} if d is None else {'ok': False, 'code': d.code, 'line': d.span.start.line,
                                              'column': d.span.start.column}
        row = {'file': name, 'expected': exp, 'got': got, 'match': got == exp}
        if compiled is not None and exp.get('ok') and args.build:
            r = OcctConstructAdapter(timeout_s=120).build_sync(compiled.ir, work / name.replace('/', '_'))
            row['built_one_valid_solid'] = bool(r.ok)
            if not r.ok:
                row['build_diagnostics'] = [x.code + ': ' + x.message for x in r.diagnostics]
        return row
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = list(pool.map(one, sorted(expected.items())))
    for row in rows:
        kind = row['file'].split('/')[0]
        c = counts.setdefault(kind, {'positive': 0, 'negative': 0})
        c['positive' if row['expected'].get('ok') else 'negative'] += 1
        if not row['match'] or row.get('built_one_valid_solid') is False:
            failures.append(row['file'])
    short = [k for k, c in counts.items() if c['positive'] < 10 or c['negative'] < 10]
    summary = {'gate': 'G5', 'fixtures': len(rows), 'counts': counts, 'kinds_below_10': short,
               'failures': failures, 'positives_built': sum(1 for r in rows if r.get('built_one_valid_solid')),
               'rows': rows}
    _write('G5-fixtures', summary)
    print(json.dumps({k: v for k, v in summary.items() if k != 'rows'}, indent=1))
    for row in rows:
        if row['file'] in failures:
            print(json.dumps(row))
    return 0 if not failures and not short else 1


# ---------------------------------------------------------------- G6 formatter

def _comments(text: str) -> list[str]:
    from engineering.language.lexer import tokenize_v0_2
    return [c.text for c in tokenize_v0_2(text)[1]]


def _with_comments(text: str, rng) -> str:
    out = []
    for k, line in enumerate(text.split('\n')):
        if line.strip() and rng.random() < 0.3:
            out.append(' ' * (len(line) - len(line.lstrip())) + f'// own-line note {k}')
        if line.strip() and rng.random() < 0.3:
            line = line + f' // trailing note {k}'
        out.append(line)
    return '\n'.join(out)


def _sources_v0_2():
    for p in sorted(CORPUS.glob('*.mir')):
        yield p.relative_to(FIXTURES).as_posix(), p.read_text(encoding='utf-8')
    for p in sorted((FIXTURES / 'steps').rglob('*.mir')):
        yield p.relative_to(FIXTURES).as_posix(), p.read_text(encoding='utf-8')


def gate_formatter(args) -> int:
    import random
    from engineering.language.diagnostics import MelError
    from engineering.language.formatter import format_source
    from engineering.language.parser import parse_v0_2
    rng = random.Random(20261220)
    checked, failures = 0, []
    sources = list(_sources_v0_2())
    sources += [(name + '#commented', _with_comments(text, rng)) for name, text in sources]
    for name, text in sources:
        try:
            tree = parse_v0_2(text)
        except MelError:
            continue  # a source that does not parse has nothing to format
        once = format_source(text)
        twice = format_source(once)
        problems = []
        if once != twice:
            problems.append('not idempotent')
        if parse_v0_2(once) != tree:
            problems.append('tree changed')
        if _comments(once) != _comments(text):
            problems.append('comments changed')
        checked += 1
        if problems:
            failures.append({'source': name, 'problems': problems})
    summary = {'gate': 'G6', 'sources_formatted': checked,
               'with_injected_comments': sum(1 for n, _ in sources if n.endswith('#commented')),
               'comments_checked': sum(len(_comments(t)) for n, t in sources if n.endswith('#commented')),
               'failures': failures}
    _write('G6-formatter', summary)
    print(json.dumps(summary, indent=1)[:2000])
    return 0 if not failures else 1


# ---------------------------------------------------------------- G7 fuzz

_ALPHABET = list('abcdefghijklmnopqrstuvwxyz_0123456789{}[]=;,.-+"\\/ \t\n') + [
    '\u00e9', '\u202e', '\x00', '\r', '\u2028', '|>', '%', '(', ')', '*', '#', 'let ', 'name ', 'require ',
    'sketch ', 'extrude ', '1e309', '9' * 40, '-0', '0.0000001 mm', ' deg', ' rad', ' kg']


def _mutate(text: str, rng) -> str:
    import re
    for _ in range(rng.randint(1, 4)):
        op = rng.randrange(7)
        n = len(text)
        i = rng.randrange(n + 1)
        if op == 0 and n:
            text = text[:i] + text[i + rng.randint(1, 12):]
        elif op == 1:
            text = text[:i] + rng.choice(_ALPHABET) + text[i:]
        elif op == 2:
            lines = text.split('\n')
            k = rng.randrange(len(lines))
            lines.insert(k, lines[k])
            text = '\n'.join(lines)
        elif op == 3:
            lines = text.split('\n')
            del lines[rng.randrange(len(lines))]
            text = '\n'.join(lines)
        elif op == 4:
            text = text[:i]
        elif op == 5:
            nums = list(re.finditer(r'-?\d+(\.\d+)?', text))
            if nums:
                m = rng.choice(nums)
                text = text[:m.start()] + rng.choice(['0', '-1', '1e300', '0.5', '256', '257', '2.5', '99999999',
                                                      '360', '361', '-0.0001']) + text[m.end():]
        else:
            words = text.split(' ')
            if len(words) > 2:
                a, b = rng.randrange(len(words)), rng.randrange(len(words))
                words[a], words[b] = words[b], words[a]
                text = ' '.join(words)
    return text


def gate_fuzz(args) -> int:
    import random
    import traceback
    from engineering.language.diagnostics import MelError
    from engineering.language.formatter import format_source
    from engineering.language.semantic import compile_construction, compile_source
    rng = random.Random(args.seed)
    seeds = [t for _, t in _sources_v0_2()]
    crashes, slow, max_s, accepted, codes = [], [], 0.0, 0, {}
    for k in range(args.count):
        text = _mutate(rng.choice(seeds), rng)
        data = text.encode('utf-8', 'surrogatepass')
        for fn in (compile_construction, compile_source, format_source):
            t0 = time.perf_counter()
            try:
                fn(data)
                if fn is compile_construction:
                    accepted += 1
            except MelError as exc:
                if fn is compile_construction:
                    codes[exc.diagnostic.code] = codes.get(exc.diagnostic.code, 0) + 1
            except Exception as exc:  # any other exception is a crash
                crashes.append({'case': k, 'function': fn.__name__, 'error': f'{type(exc).__name__}: {exc}'[:300],
                                'source': text[:2000], 'trace': traceback.format_exc()[-1500:]})
            dt = time.perf_counter() - t0
            max_s = max(max_s, dt)
            if dt > 2.0:
                slow.append({'case': k, 'function': fn.__name__, 'seconds': dt})
    summary = {'gate': 'G7', 'sources': args.count, 'seed': args.seed, 'compiles_per_source': 3,
               'crashes': crashes[:20], 'crash_count': len(crashes), 'over_deadline': slow[:20],
               'max_seconds': round(max_s, 4), 'accepted_construction_designs': accepted,
               'diagnostic_codes': dict(sorted(codes.items()))}
    _write('G7-fuzz', summary)
    print(json.dumps({k: v for k, v in summary.items() if k != 'crashes'}, indent=1)[:3000])
    if crashes:
        print(json.dumps(crashes[:3], indent=1)[:4000])
    return 0 if not crashes and not slow else 1


# ---------------------------------------------------------------- G8 unsupported requests

GOOD = """language mirum "0.2";
design part {
  sketch s {
    plane = "XY";
    offset = 0 mm;
    profile = [["start", 0 mm, 0 mm], ["line", "du", 40 mm, "horizontal"], ["line", "vertical", "dv", 20 mm], ["line", "horizontal", "u", 0 mm], ["close"]];
  }
  extrude block {
    profile = s;
    distance = 10 mm;
  }
}
"""


def _unsupported_cases():
    block = GOOD[:GOOD.rindex('}')]
    cut = ('  sketch c {\n    plane = "XY";\n    offset = 0 mm;\n    profile = [["start", -5 mm, -5 mm], '
           '["line", "du", 15 mm, "horizontal"], ["line", "vertical", "dv", 15 mm], ["line", "horizontal", "u", '
           '-5 mm], ["close"]];\n  }\n  extrude corner {\n    profile = c;\n    distance = 10 mm;\n  }\n'
           '  boolean notched {\n    operation = "subtract";\n    target = block;\n    tool = corner;\n  }\n')
    far = ('  sketch f {\n    plane = "XY";\n    offset = 0 mm;\n    profile = [["circle", 100 mm, 100 mm, 5 mm]];\n'
           '  }\n  extrude away {\n    profile = f;\n    distance = 10 mm;\n  }\n')
    return [
        ('construction design sent to the capability interface', 'capability', GOOD, 'MEL-X001'),
        ('backend mirum-native', 'mirum-native', GOOD, 'MEL-X001'),
        ('backend picogk', 'picogk', GOOD, 'MEL-X001'),
        ('fillet radius larger than the body', 'occt',
         block + '  fillet r {\n    target = block;\n    edges = block.side_edges;\n    radius = 30 mm;\n  }\n}\n',
         'MEL-X002'),
        ('selector removed by an earlier step', 'occt',
         block + cut + '  fillet r {\n    target = notched;\n    edges = block.side_edge_1;\n    radius = 1 mm;\n  }\n}\n',
         'MEL-X003'),
        ('union of disjoint solids', 'occt',
         block + far + '  boolean both {\n    operation = "union";\n    target = block;\n    tool = away;\n  }\n}\n',
         'MEL-X004'),
        ('shell thicker than the body', 'occt',
         block + '  shell h {\n    target = block;\n    remove = block.end_cap;\n    thickness = 12 mm;\n  }\n}\n',
         'MEL-X002'),
        ('unknown step kind (thread)', 'occt', block + '  thread t {\n    target = block;\n  }\n}\n', 'MEL-C002'),
        ('trigonometry (rad)', 'occt',
         block + '  revolve r {\n    profile = s;\n    axis = "X";\n    angle = 1 rad;\n  }\n}\n', 'MEL-C011'),
        ('pipeline operator', 'occt', block.replace('distance = 10 mm;', 'distance = 10 mm |> double;') + '}\n',
         'MEL-L005'),
        ('loop', 'occt', block + '  for i in [1, 2] {\n  }\n}\n', 'MEL-P004'),
        ('file import', 'occt', GOOD.replace('design part {', 'import "other.mir";\ndesign part {'), 'MEL-P004'),
        ('mutable reassignment', 'occt',
         GOOD.replace('  extrude block', '  let h = 1 mm;\n  let h = 2 mm;\n  extrude block'), 'MEL-C005'),
        ('version 0.9', 'occt', GOOD.replace('"0.2"', '"0.9"'), 'MEL-P003'),
    ]


def gate_unsupported(args) -> int:
    from engineering.language.diagnostics import MelError
    from engineering.language.semantic import compile_source
    from engineering.program.construct_session import ConstructSession
    rows, failures = [], []
    for title, backend, source, code in _unsupported_cases():
        if backend == 'capability':
            try:
                compile_source(source)
                got, span = None, None
            except MelError as exc:
                got, span = exc.diagnostic.code, {'line': exc.diagnostic.span.start.line,
                                                  'column': exc.diagnostic.span.start.column}
            kept = None
        else:
            session = ConstructSession(backend='occt')
            first = session.propose(GOOD)
            assert first.accepted, first.diagnostic
            before = session.current
            session.backend = backend
            result = session.propose(source)
            got = result.diagnostic['code'] if result.diagnostic else None
            span = result.diagnostic.get('span') if result.diagnostic else None
            kept = ((not result.accepted) and session.current is before and result.revision is before
                    and len(session.revisions) == 1)
        ok = got == code and span is not None and span.get('line', 0) >= 1 and kept in (None, True)
        rows.append({'case': title, 'backend': backend, 'expected': code, 'got': got, 'span': span,
                     'last_accepted_revision_kept': kept, 'ok': ok})
        if not ok:
            failures.append(title)
    summary = {'gate': 'G8', 'cases': len(rows), 'failures': failures, 'rows': rows}
    _write('G8-unsupported', summary)
    print(json.dumps(summary, indent=1)[:5000])
    return 0 if not failures else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='gate', required=True)
    g = sub.add_parser('geometry')
    g.add_argument('--freecad-python')
    g.add_argument('--freecad-lib')
    g.add_argument('--jobs', type=int, default=4)
    f = sub.add_parser('fixtures')
    f.add_argument('--jobs', type=int, default=4)
    f.add_argument('--no-build', dest='build', action='store_false')
    sub.add_parser('formatter')
    z = sub.add_parser('fuzz')
    z.add_argument('--count', type=int, default=10000)
    z.add_argument('--seed', type=int, default=20261220)
    sub.add_parser('unsupported')
    args = parser.parse_args()
    return {'geometry': gate_geometry, 'fixtures': gate_fixtures, 'formatter': gate_formatter, 'fuzz': gate_fuzz,
            'unsupported': gate_unsupported}[args.gate](args)


if __name__ == '__main__':
    sys.exit(main())
