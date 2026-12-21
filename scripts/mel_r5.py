"""MEL R5 for 0.2 designs: design certificate and independent rechecker. Freeze inputs, run the gate, write evidence.

    PYTHONPATH=.:backend python scripts/mel_r5.py freeze               # once, before any scored run
    PYTHONPATH=.:backend python scripts/mel_r5.py all --out R5.json    # builds need OCP (CAD gate image)
    PYTHONPATH=.:backend python scripts/mel_r5.py agreement --no-build # compile-only agreement

Gate (docs/plans/2026-12-21-mel-r5.md section 5): independence of the rechecker, agreement with the compiler on
every program, a mutation run over the frozen seeded compiler faults, the level never above the rechecker's, and
every predicate that is not evaluated listed in the certificate's assumptions.
"""
from __future__ import annotations

import argparse
import ast
import base64
import hashlib
import importlib.util
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend'
CORPUS = BACKEND / 'tests/fixtures/mel_v0_2/corpus'
STEPS = BACKEND / 'tests/fixtures/mel_v0_2/steps'
R5 = BACKEND / 'tests/fixtures/r5'
REQUIREMENTS = R5 / 'requirements'
MUTANTS = R5 / 'mutants.json'
MANIFEST = R5 / 'manifest.json'
CORPUS_MANIFEST_SHA256 = 'c661d5eb9e6cc0442010beb678d0cfa4a20fa10ad26f460b637c25ffeb2daff4'
# SHA-256 of backend/tests/fixtures/r5/manifest.json (the requirement corpus and the mutant set), recorded before
# the first scored run. Every scored run refuses to start if it changed.
FROZEN_MANIFEST_SHA256 = '326baf66f831dee69e0804c55213030fb620f940f697dedf9260215787ddae60'
MIN_EXERCISED_MUTANTS = 50
STDLIB_ONLY = {'__future__', 'decimal', 'fractions', 'hashlib', 'json', 'math', 're', 'unicodedata'}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- inputs

def _manifest() -> dict:
    return {'schema': 'mirum_r5_manifest_v0_1',
            'requirements': {p.name: _sha(p.read_bytes()) for p in sorted(REQUIREMENTS.glob('*.mir'))},
            'mutants_sha256': _sha(MUTANTS.read_bytes())}


def freeze() -> int:
    data = json.dumps(_manifest(), indent=1, sort_keys=True) + '\n'
    MANIFEST.write_text(data, encoding='utf-8', newline='\n')
    print(f'manifest {MANIFEST.relative_to(ROOT)} sha256 {_sha(data.encode())}')
    return 0


def check_frozen() -> dict:
    data = MANIFEST.read_bytes()
    if FROZEN_MANIFEST_SHA256 is None or _sha(data) != FROZEN_MANIFEST_SHA256:
        raise SystemExit('the R5 manifest is not frozen or changed; refusing to score')
    if json.loads(data) != _manifest():
        raise SystemExit('a requirement file or the mutant set changed since freezing; refusing to score')
    corpus = '\n'.join(f'{p.name} {_sha(p.read_bytes())}' for p in sorted(CORPUS.glob('*.mir')))
    return {'manifest_sha256': FROZEN_MANIFEST_SHA256, 'mutants_sha256': _sha(MUTANTS.read_bytes()),
            'corpus_files_sha256': _sha(corpus.encode()), 'steps_expected_sha256':
            _sha((STEPS / 'expected.json').read_bytes())}


def programs() -> list[tuple[str, str, Path]]:
    """(set, name, path) of every program the gate covers, in a fixed order."""
    out = [('corpus', p.name, p) for p in sorted(CORPUS.glob('*.mir'))]
    out += [('steps', str(p.relative_to(STEPS)), p) for p in sorted(STEPS.rglob('*.mir'))]
    out += [('requirements', p.name, p) for p in sorted(REQUIREMENTS.glob('*.mir'))]
    return out


def environment() -> dict:
    return {'os': platform.system(), 'machine': platform.machine(), 'python': sys.version.split()[0],
            'cpu_count': os.cpu_count(), 'image': os.environ.get('MIRUM_IMAGE_DIGEST'),
            'ci': os.environ.get('CI') == 'true'}


# ---------------------------------------------------------------- compiling (also used inside a mutant process)

def compile_all() -> dict:
    """name -> compiler output: decision, code, canonical IR (base64) and the certificate without a build."""
    from engineering.language import semantic
    from engineering.language.diagnostics import MelError
    from engineering.program.certificate import certificate
    from engineering.program.source_map import source_map
    out = {}
    for group, name, path in programs():
        src = path.read_bytes()
        key = f'{group}/{name}'
        try:
            smap = source_map(src)
        except MelError as exc:
            out[key] = {'parse': exc.diagnostic.code}
            continue
        try:
            c = semantic.compile_construction(src)
        except MelError as exc:
            out[key] = {'decision': 'refused', 'code': exc.diagnostic.code}
            continue
        except Exception as exc:  # a seeded fault may crash the compiler; that is a refusal too
            out[key] = {'decision': 'refused', 'code': f'crash:{type(exc).__name__}'}
            continue
        try:
            cert = certificate(c, smap)
        except Exception as exc:
            cert = {'crash': type(exc).__name__}
        out[key] = {'decision': 'accepted', 'ir': base64.b64encode(c.ir_bytes).decode(), 'certificate': cert}
    return out


def _load_mutant(mutant: dict) -> None:
    """Install the faulty compiler module in this process (the solver first, then a fresh lowering)."""
    def install(path: Path, name: str, text: str):
        spec = importlib.util.spec_from_loader(name, loader=None, origin=str(path))
        module = importlib.util.module_from_spec(spec)
        module.__file__ = str(path)
        module.__package__ = name.rsplit('.', 1)[0]
        sys.modules[name] = module
        exec(compile(text, str(path), 'exec'), module.__dict__)
    path = ROOT / mutant['file']
    text = path.read_text(encoding='utf-8')
    assert text.count(mutant['find']) == 1, mutant['id']
    text = text.replace(mutant['find'], mutant['replace'])
    import engineering.language  # noqa: F401 - the package must exist before its submodules
    if path.name == 'sketch_solver.py':
        install(path, 'engineering.language.sketch_solver', text)
        lower = BACKEND / 'engineering/language/lower_construct.py'
        install(lower, 'engineering.language.lower_construct', lower.read_text(encoding='utf-8'))
    else:
        install(path, 'engineering.language.lower_construct', text)


# ---------------------------------------------------------------- gate items

def independence() -> dict:
    """Item 1: the rechecker imports only the standard library, in a fresh process and by source scan."""
    pkg = BACKEND / 'mirum_recheck'
    imports = set()
    for f in sorted(pkg.glob('*.py')):
        for node in ast.walk(ast.parse(f.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                imports |= {a.name.split('.')[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                imports.add(node.module.split('.')[0])
    probe = ('import sys, json; before = set(sys.modules); import mirum_recheck; '
             'new = sorted(m for m in set(sys.modules) - before); print(json.dumps(new))')
    env = {**os.environ, 'PYTHONPATH': str(BACKEND)}
    loaded = json.loads(subprocess.run([sys.executable, '-I', '-c', f'import sys; sys.path.insert(0, {str(BACKEND)!r}); '
                                        + probe], capture_output=True, text=True, check=True, env=env).stdout)
    foreign = sorted(m for m in loaded if m.split('.')[0] in ('engineering', 'pydantic', 'OCP')
                     or (m.split('.')[0] not in sys.stdlib_module_names and not m.startswith('mirum_recheck')))
    bad_imports = sorted(imports - STDLIB_ONLY)
    return {'modules': sorted(p.name for p in pkg.glob('*.py')), 'top_level_imports': sorted(imports),
            'non_stdlib_imports': bad_imports, 'modules_loaded': loaded, 'foreign_modules_loaded': foreign,
            'passed': not bad_imports and not foreign}


def _measurement(build) -> dict:
    if not build.ok:
        return {'ok': False, 'error': {'code': build.diagnostics[0].code if build.diagnostics else None}}
    return {'ok': True, 'measured': dict(build.measured), 'reread': dict(build.reread),
            'predicates': [dict(p) for p in build.predicates], 'step_sha256': build.step_sha256}


def agreement(build: bool) -> dict:
    """Item 2 (and 4, 5 on the same rows): compiler and rechecker agree on every program."""
    import mirum_recheck
    from engineering.language import semantic
    from engineering.language.diagnostics import MelError
    from engineering.program.certificate import certificate
    from engineering.program.source_map import source_map
    adapter = worker = env = None
    work = Path(tempfile.mkdtemp(prefix='mel-r5-'))
    if build:
        from engineering.program.adapters.occt import OcctConstructAdapter, WarmConstructWorker
        worker = WarmConstructWorker(timeout_s=120, cwd=str(work))
        adapter = OcctConstructAdapter(timeout_s=120, worker=worker)
        found = worker.build_environment()
        env = found.as_dict() if found is not None else None
    rows = []
    try:
        for group, name, path in programs():
            src = path.read_bytes()
            row = {'set': group, 'program': name, 'source_sha256': _sha(src)}
            try:
                smap = source_map(src)
            except MelError as exc:
                row.update(decision='parse_refused', compiler_code=exc.diagnostic.code, agree=True)
                rows.append(row)
                continue
            try:
                c = semantic.compile_construction(src)
            except MelError as exc:
                d = exc.diagnostic
                r = mirum_recheck.recheck(smap, ir_bytes=None, compiler_code=d.code, source=src)
                cspan = {'line': d.span.start.line, 'column': d.span.start.column}
                rspan = r['decision'].get('rechecker_span') or {}
                row.update(decision='refused', compiler_code=d.code, rechecker_code=r['decision'].get('rechecker_code'),
                           same_code=r['decision'].get('rechecker_code') == d.code,
                           same_span=cspan == {k: rspan.get(k) for k in ('line', 'column')},
                           agree=r['agree'], differences=r['differences'])
                rows.append(row)
                continue
            measurement = None
            if build:
                out = Path(tempfile.mkdtemp(dir=work))
                measurement = _measurement(adapter.build_sync(c.ir, out))
            cert = certificate(c, smap, measurement=measurement, environment=env)
            r = mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=cert, measurement=measurement, source=src)
            not_eval = [p['id'] for p in cert['predicates'] if p['state'] == 'not_evaluated']
            row.update(decision='accepted', ir_sha256=c.ir_sha256, rechecker_ir_sha256=r.get('ir_sha256'),
                       agree=r['agree'], differences=r['differences'], built=measurement is not None and
                       measurement.get('ok') is True, obligations=len(cert['obligations']),
                       verdicts={p['id']: p['state'] for p in cert['predicates']},
                       level_certificate=cert['level']['reported'], level_rechecker=r['level']['rechecker']['reported'],
                       level_reported=r['level']['reported'],
                       not_evaluated_listed=sorted(not_eval) == sorted(cert['assumptions']['not_evaluated']))
            rows.append(row)
    finally:
        if worker is not None:
            worker.close()
    accepted = [r for r in rows if r['decision'] == 'accepted']
    refused = [r for r in rows if r['decision'] == 'refused']
    summary = {
        'programs': len(rows), 'accepted': len(accepted), 'refused': len(refused),
        'parse_refused': sum(r['decision'] == 'parse_refused' for r in rows),
        'agree': sum(r['agree'] for r in rows), 'built': sum(r.get('built', False) for r in accepted),
        'ir_identical': sum(r['ir_sha256'] == r['rechecker_ir_sha256'] for r in accepted),
        'refusal_same_code': sum(r['same_code'] for r in refused), 'refusal_same_span': sum(r['same_span'] for r in refused),
        'verdicts': sum(len(r['verdicts']) for r in accepted),
        'level_never_above_rechecker': all(_rank(r['level_reported']) <= _rank(r['level_rechecker']) for r in accepted),
        'not_evaluated_listed': all(r['not_evaluated_listed'] for r in accepted),
    }
    summary['passed'] = summary['agree'] == len(rows) and summary['level_never_above_rechecker'] and \
        summary['not_evaluated_listed'] and (not build or summary['built'] == len(accepted))
    return {'summary': summary, 'rows': rows}


def _rank(level) -> int:
    return -1 if level is None else int(level[1])


def level_test(build_rows: list[dict] | None = None) -> dict:
    """Item 4, seeded: a certificate that claims a higher level than the rechecker finds is reported no higher
    than the rechecker's level. Uses compile-only certificates (no build: the rechecker finds no level) and, when
    builds ran, raises each built certificate below L2 to L2."""
    import mirum_recheck
    from engineering.language import semantic
    from engineering.program.certificate import certificate
    from engineering.program.source_map import source_map
    rows = []
    for group, name, path in programs():
        if group != 'requirements' or not name.startswith('pos_'):
            continue
        src = path.read_bytes()
        c = semantic.compile_construction(src)
        smap = source_map(src)
        cert = certificate(c, smap)
        cert['level'] = {'reported': 'L2', 'blocked_by': None, 'gates': False}  # the seeded claim
        r = mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=cert, source=src)
        rows.append({'program': name, 'claimed': 'L2', 'rechecker': r['level']['rechecker']['reported'],
                     'reported': r['level']['reported'], 'agree': r['agree'],
                     'ok': _rank(r['level']['reported']) <= _rank(r['level']['rechecker']['reported']) and not r['agree']})
    return {'cases': len(rows), 'passed': bool(rows) and all(r['ok'] for r in rows), 'rows': rows}


def mutation_run() -> dict:
    """Item 3: every seeded fault that changes the compiler's output on some program is caught on each such
    program. Each fault runs in its own process; the rechecker runs here, unmutated."""
    import mirum_recheck
    from engineering.language.diagnostics import MelError
    from engineering.program.source_map import source_map
    mutants = json.loads(MUTANTS.read_text(encoding='utf-8'))['mutants']
    baseline = compile_all()
    smaps, sources = {}, {}
    for group, name, path in programs():
        key = f'{group}/{name}'
        sources[key] = path.read_bytes()
        try:
            smaps[key] = source_map(sources[key])
        except MelError:
            pass
    rows = []
    for m in mutants:
        t0 = time.perf_counter()
        proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), '_mutant', m['id']], capture_output=True,
                              text=True, env={**os.environ, 'PYTHONPATH': f'{ROOT}{os.pathsep}{BACKEND}'})
        if proc.returncode != 0:
            rows.append({'id': m['id'], 'area': m['area'], 'status': 'broken', 'stderr': proc.stderr[-2000:]})
            continue
        outputs = json.loads(proc.stdout)
        changed, missed, code_only = [], [], []
        for key, base in baseline.items():
            mine = outputs[key]
            if mine == base or 'parse' in base:
                continue
            if mine.get('decision') == base.get('decision') == 'refused':
                code_only.append(key)
                continue
            changed.append(key)
            ir = base64.b64decode(mine['ir']) if mine.get('decision') == 'accepted' else None
            cert = mine.get('certificate') if ir is not None and 'crash' not in mine.get('certificate', {}) else None
            r = mirum_recheck.recheck(smaps[key], ir_bytes=ir, compiler_code=mine.get('code'), certificate=cert,
                                      source=sources[key])
            if r['agree']:
                missed.append(key)
        status = 'not_exercised' if not changed else ('caught' if not missed else 'missed')
        rows.append({'id': m['id'], 'area': m['area'], 'status': status, 'programs_changed': len(changed),
                     'caught_on': len(changed) - len(missed), 'missed_on': missed[:20],
                     'refusal_code_only': len(code_only), 'seconds': round(time.perf_counter() - t0, 2)})
    exercised = [r for r in rows if r['status'] in ('caught', 'missed')]
    summary = {'mutants': len(rows), 'exercised': len(exercised),
               'caught': sum(r['status'] == 'caught' for r in rows),
               'missed': sum(r['status'] == 'missed' for r in rows),
               'not_exercised': [r['id'] for r in rows if r['status'] == 'not_exercised'],
               'broken': [r['id'] for r in rows if r['status'] == 'broken']}
    summary['passed'] = summary['missed'] == 0 and not summary['broken'] and \
        summary['exercised'] >= MIN_EXERCISED_MUTANTS
    return {'summary': summary, 'rows': rows}


def _mutant_main(mid: str) -> int:
    sys.path[:0] = [str(ROOT), str(BACKEND)]
    mutant = next(m for m in json.loads(MUTANTS.read_text(encoding='utf-8'))['mutants'] if m['id'] == mid)
    _load_mutant(mutant)
    print(json.dumps(compile_all(), sort_keys=True))
    return 0


def run_all(out: Path, build: bool) -> int:
    frozen = check_frozen()
    os.environ['MIRUM_STEP_REPRODUCIBLE'] = '1'
    t0 = time.perf_counter()
    result = {'plan': 'MEL R5 for 0.2 designs (docs/plans/2026-12-21-mel-r5.md)', 'frozen': frozen,
              'environment': environment(), 'command': ' '.join(sys.argv)}
    result['independence'] = independence()
    result['agreement'] = agreement(build)
    result['level'] = level_test()
    result['mutation'] = mutation_run()
    result['seconds'] = round(time.perf_counter() - t0, 1)
    items = {'1_independence': result['independence']['passed'], '2_agreement': result['agreement']['summary']['passed'],
             '3_mutation': result['mutation']['summary']['passed'], '4_level': result['level']['passed']
             and result['agreement']['summary']['level_never_above_rechecker'],
             '5_not_evaluated_listed': result['agreement']['summary']['not_evaluated_listed']}
    result['checklist'] = items
    result['passed'] = all(items.values())
    out.write_text(json.dumps(result, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    print(json.dumps({'checklist': items, 'agreement': result['agreement']['summary'],
                      'mutation': result['mutation']['summary'], 'level': {k: result['level'][k] for k in
                                                                          ('cases', 'passed')}}, indent=1))
    return 0 if result['passed'] else 1


def main(argv=None) -> int:
    if len(sys.argv) == 3 and sys.argv[1] == '_mutant':
        return _mutant_main(sys.argv[2])
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('freeze')
    a = sub.add_parser('all')
    a.add_argument('--out', type=Path, required=True)
    a.add_argument('--no-build', action='store_true')
    g = sub.add_parser('agreement')
    g.add_argument('--no-build', action='store_true')
    sub.add_parser('independence')
    args = p.parse_args(argv)
    if args.cmd == 'freeze':
        return freeze()
    if args.cmd == 'all':
        return run_all(args.out, not args.no_build)
    if args.cmd == 'agreement':
        print(json.dumps(agreement(not args.no_build)['summary'], indent=1))
        return 0
    print(json.dumps(independence(), indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
