"""MEL speed plan, phase S1 (fast first answer): freeze the inputs, measure, and write the evidence.

    PYTHONPATH=.:backend python scripts/mel_speed_s1.py freeze             # once, before any scored run
    PYTHONPATH=.:backend python scripts/mel_speed_s1.py frontend [--out F]
    PYTHONPATH=.:backend python scripts/mel_speed_s1.py stages [--out F]   # needs OCP (CAD gate image)
    PYTHONPATH=.:backend python scripts/mel_speed_s1.py memory [--out F]   # needs OCP, Linux /proc
    PYTHONPATH=.:backend python scripts/mel_speed_s1.py all --out F

Every scored run first checks the frozen input manifest against FROZEN_MANIFEST_SHA256 and refuses to run if
anything changed. Timings are wall-clock nanoseconds (time.perf_counter_ns). Stage and memory runs set
MIRUM_STEP_REPRODUCIBLE=1 so cold and warm STEP bytes can be compared byte for byte.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / 'backend/tests/fixtures/mel_v0_2/corpus'
FIXTURES = ROOT / 'backend/tests/fixtures/mel_v0_2/steps'
FROZEN = ROOT / 'backend/tests/fixtures/mel_speed/s1'
CORPUS_MANIFEST_SHA256 = 'c661d5eb9e6cc0442010beb678d0cfa4a20fa10ad26f460b637c25ffeb2daff4'
# SHA-256 of backend/tests/fixtures/mel_speed/s1/manifest.json, recorded before the first scored run.
FROZEN_MANIFEST_SHA256 = '03e07d33c32d5c57842292dac8d702abb0ca3b986c36b2739a51b40b77d7eeca'

# (proposed) targets from the task; actuals are reported either way.
FRONTEND_P95_MS = 5.0
# The task proposed 150 ms. The owner's decision of 2026-12-20 (S1 PR #201) set 200 ms for files under 64 KiB on
# Linux and Windows after the measured 168.9 ms (gate image) and 191.1 ms (Windows CI); MEL 0.3 owns the lexer and
# lowering and is asked to bring the large-file path back toward 150 ms.
LARGEST_P95_MS_PROPOSED = 150.0
LARGEST_P95_MS = 200.0
WARM_SPEEDUP_MIN = 0.30
MEMORY_GROWTH_MAX = 0.10


# ---------------------------------------------------------------- frozen inputs

def _largest_source(blocks: int, comment_bytes: int) -> bytes:
    """A construction design of ``blocks`` overlapping boxes joined by a chain of unions, one comment line per
    box. Deterministic; the generator parameters are recorded in the manifest."""
    out = ['language mirum "0.2";', 'design largest {']
    for i in range(1, blocks + 1):
        u = (i - 1) * 10
        note = f'  // box {i} of {blocks}: 15 mm x 20 mm x 10 mm at u = {u} mm, unioned into the chain. '
        note = (note + 'x' * comment_bytes)[:max(len(note), comment_bytes)].rstrip()
        out += [note, f'  sketch s{i} {{', '    plane = "XY";', '    offset = 0 mm;', '    profile = [',
                f'      ["start", {u} mm, 0 mm],', '      ["line", "du", 15 mm, "horizontal"],',
                '      ["line", "vertical", "dv", 20 mm],', f'      ["line", "horizontal", "u", {u} mm],',
                '      ["close"]', '    ];', '  }', f'  extrude e{i} {{', f'    profile = s{i};',
                '    distance = 10 mm;', '  }']
        if i > 1:
            prev = 'e1' if i == 2 else f'b{i - 1}'
            out += [f'  boolean b{i} {{', '    operation = "union";', f'    target = {prev};',
                    f'    tool = e{i};', '  }']
    out.append('}')
    return ('\n'.join(out) + '\n').encode('utf-8')


def freeze(_args) -> int:
    """Write the S1 input set once: the largest file under 64 KiB the 0.2 front end accepts (most boxes that
    fit the 10,000-token cap, then comments up to 64,000 bytes) and the manifest of every scored input."""
    from engineering.language.diagnostics import MelError
    from engineering.language.lexer import tokenize_v0_2
    from engineering.language.semantic import compile_construction
    if (FROZEN / 'manifest.json').exists():
        print('already frozen; never regenerate a frozen input set')
        return 2
    blocks = 0
    for n in range(2, 1000):
        try:
            compile_construction(_largest_source(n, 0))
        except MelError:
            break
        blocks = n
    comment = 0
    while len(_largest_source(blocks, comment + 1)) <= 64000:
        comment += 1
    data = _largest_source(blocks, comment)
    compile_construction(data)
    tokens, comments = tokenize_v0_2(data)
    FROZEN.mkdir(parents=True, exist_ok=True)
    (FROZEN / 'largest.mir').write_bytes(data)
    corpus = json.loads((CORPUS / 'manifest.json').read_bytes())
    manifest = {
        'plan': 'MEL speed S1', 'frozen': '2026-12-20',
        'corpus': {'manifest': 'backend/tests/fixtures/mel_v0_2/corpus/manifest.json',
                   'manifest_sha256': CORPUS_MANIFEST_SHA256, 'programs': len(corpus['programs'])},
        'largest': {'file': 'largest.mir', 'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data),
                    'tokens': len(tokens), 'comments': len(comments), 'boxes': blocks, 'comment_bytes': comment,
                    'rule': 'most boxes under the 10,000-token cap, then one comment per box up to 64,000 bytes'},
        'negatives': {'dir': 'backend/tests/fixtures/mel_v0_2/steps',
                      'expected_sha256': hashlib.sha256((FIXTURES / 'expected.json').read_bytes()).hexdigest()},
        'frontend': {'warmup_compiles_per_program': 1, 'repeats_per_program': 20, 'largest_repeats': 50,
                     'statistic': 'p95 over all timed compiles (nearest-rank)'},
        'stages': {'order': 'corpus manifest order', 'cold': 'one fresh worker process per build',
                   'warm': 'one warm worker for all 154 builds; its first build includes the OCP import',
                   'serial': True, 'reproducible_step': True},
        'memory': {'builds': 100, 'sequence': 'the first 100 corpus programs in manifest order',
                   'baseline': 'worker RSS after build 1', 'final': 'worker RSS after build 100',
                   'kill_test': 'SIGKILL the worker, then rebuild program 1 and compare with its cold build'},
    }
    text = json.dumps(manifest, indent=1, sort_keys=True) + '\n'
    (FROZEN / 'manifest.json').write_text(text, encoding='utf-8')
    print('frozen manifest sha256', hashlib.sha256(text.encode('utf-8')).hexdigest())
    return 0


def _frozen() -> dict:
    data = (FROZEN / 'manifest.json').read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != FROZEN_MANIFEST_SHA256:
        raise SystemExit(f'frozen manifest {digest} != {FROZEN_MANIFEST_SHA256}; refusing to run')
    manifest = json.loads(data)
    if hashlib.sha256((CORPUS / 'manifest.json').read_bytes()).hexdigest() != CORPUS_MANIFEST_SHA256:
        raise SystemExit('corpus manifest changed; refusing to run')
    for e in json.loads((CORPUS / 'manifest.json').read_bytes())['programs']:
        if hashlib.sha256((CORPUS / e['file']).read_bytes()).hexdigest() != e['source_sha256']:
            raise SystemExit(f'{e["file"]} changed after freezing; refusing to run')
    if hashlib.sha256((FROZEN / 'largest.mir').read_bytes()).hexdigest() != manifest['largest']['sha256']:
        raise SystemExit('largest.mir changed after freezing; refusing to run')
    return manifest


def _corpus() -> list:
    return json.loads((CORPUS / 'manifest.json').read_bytes())['programs']


def p95(values) -> float:
    """Nearest-rank 95th percentile."""
    ordered = sorted(values)
    return ordered[max(0, -(-95 * len(ordered) // 100) - 1)]


def environment() -> dict:
    return {'python': sys.version.split()[0], 'platform': platform.platform(), 'machine': platform.machine(),
            'cpu_count': os.cpu_count(), 'image': os.environ.get('MIRUM_IMAGE_DIGEST'),
            'ci': os.environ.get('GITHUB_ACTIONS') == 'true', 'runner_os': os.environ.get('RUNNER_OS')}


# ---------------------------------------------------------------- front end

def frontend(_args=None) -> dict:
    from engineering.program.timing import frontend_timing
    manifest = _frozen()
    cfg = manifest['frontend']
    rows, samples = [], []
    for e in _corpus():
        data = (CORPUS / e['file']).read_bytes()
        frontend_timing(data)  # warm-up compile (imports, caches)
        runs = [frontend_timing(data)[1] for _ in range(cfg['repeats_per_program'])]
        totals = [sum(ns for _, ns in r.stages) for r in runs]
        samples += totals
        rows.append({'file': e['file'], 'bytes': len(data), 'p95_ms': p95(totals) / 1e6,
                     'median_ms': statistics.median(totals) / 1e6,
                     'median_stage_ms': {s: statistics.median(r.stage_ns(s) for r in runs) / 1e6
                                         for s in ('lex', 'parse', 'lower')}})
    largest = (FROZEN / 'largest.mir').read_bytes()
    frontend_timing(largest)
    big = [frontend_timing(largest)[1] for _ in range(cfg['largest_repeats'])]
    big_totals = [sum(ns for _, ns in r.stages) for r in big]
    result = {
        'corpus_p95_ms': p95(samples) / 1e6, 'corpus_median_ms': statistics.median(samples) / 1e6,
        'corpus_samples': len(samples), 'largest_p95_ms': p95(big_totals) / 1e6,
        'largest_median_ms': statistics.median(big_totals) / 1e6, 'largest_bytes': len(largest),
        'largest_median_stage_ms': {s: statistics.median(r.stage_ns(s) for r in big) / 1e6
                                    for s in ('lex', 'parse', 'lower')},
        'targets_ms': {'corpus_p95': FRONTEND_P95_MS, 'largest_p95': LARGEST_P95_MS},
        'environment': environment(), 'rows': rows,
    }
    result['passed'] = result['corpus_p95_ms'] <= FRONTEND_P95_MS and result['largest_p95_ms'] <= LARGEST_P95_MS
    return result


# ---------------------------------------------------------------- stages, cold and warm

def _build_row(entry: dict, adapter, work: Path) -> dict:
    from engineering.program.adapters.occt import construct_supports
    from engineering.program.timing import frontend_timing
    data = (CORPUS / entry['file']).read_bytes()
    compiled, fe = frontend_timing(data)
    t0 = time.perf_counter_ns()
    support = construct_supports(compiled.ir, 'occt')
    supports_ns = time.perf_counter_ns() - t0
    assert support.supported, entry['file']
    out = Path(tempfile.mkdtemp(prefix='s1-', dir=work))
    t0 = time.perf_counter_ns()
    result = adapter.build_sync(compiled.ir, out)
    build_wall = time.perf_counter_ns() - t0
    stages = [[s, ns] for s, ns in fe.stages] + [['supports', supports_ns]] + [list(x) for x in result.timing]
    row = {'ok': result.ok, 'stages': stages,
           'total_ns': sum(ns for _, ns in fe.stages) + supports_ns + build_wall}
    if result.ok:
        row.update(step_sha256=result.step_sha256, measured=result.measured, reread=result.reread,
                   predicates=list(result.predicates))
    else:
        row['diagnostics'] = [d.code for d in result.diagnostics]
    return row


def stages(_args=None) -> dict:
    os.environ['MIRUM_STEP_REPRODUCIBLE'] = '1'
    from engineering.program.adapters.occt import OcctConstructAdapter, WarmConstructWorker
    _frozen()
    work = Path(tempfile.mkdtemp(prefix='mel-speed-s1-'))
    programs = _corpus()
    cold = [_build_row(e, OcctConstructAdapter(timeout_s=120), work) for e in programs]
    worker = WarmConstructWorker(timeout_s=120, cwd=str(work))
    try:
        warm = [_build_row(e, OcctConstructAdapter(timeout_s=120, worker=worker), work) for e in programs]
    finally:
        worker.close()
    rows, identical = [], 0
    for e, c, w in zip(programs, cold, warm):
        same = (c['ok'] and w['ok'] and c['step_sha256'] == w['step_sha256'] and c['measured'] == w['measured']
                and c['reread'] == w['reread'] and c['predicates'] == w['predicates'])
        identical += same
        rows.append({'file': e['file'], 'cold': c, 'warm': w, 'identical': same})
    cold_total = sum(r['cold']['total_ns'] for r in rows)
    warm_total = sum(r['warm']['total_ns'] for r in rows)
    result = {'programs': len(rows), 'cold_ok': sum(r['cold']['ok'] for r in rows),
              'warm_ok': sum(r['warm']['ok'] for r in rows), 'identical': identical,
              'cold_total_s': cold_total / 1e9, 'warm_total_s': warm_total / 1e9,
              'warm_saving': 1 - warm_total / cold_total, 'target_saving': WARM_SPEEDUP_MIN,
              'environment': environment(), 'rows': rows}
    result['passed'] = (result['cold_ok'] == result['warm_ok'] == identical == len(rows)
                        and result['warm_saving'] >= WARM_SPEEDUP_MIN)
    return result


# ---------------------------------------------------------------- memory and restart

def memory(_args=None) -> dict:
    os.environ['MIRUM_STEP_REPRODUCIBLE'] = '1'
    import signal
    from engineering.language.semantic import compile_construction
    from engineering.program.adapters.occt import OcctConstructAdapter, WarmConstructWorker
    manifest = _frozen()
    n = manifest['memory']['builds']
    programs = _corpus()[:n]
    work = Path(tempfile.mkdtemp(prefix='mel-speed-s1-mem-'))
    worker = WarmConstructWorker(timeout_s=120, cwd=str(work))
    adapter = OcctConstructAdapter(timeout_s=120, worker=worker)
    rss, failures = [], []
    try:
        for e in programs:
            ir = compile_construction((CORPUS / e['file']).read_bytes()).ir
            r = adapter.build_sync(ir, Path(tempfile.mkdtemp(dir=work)))
            if not r.ok:
                failures.append(e['file'])
            rss.append(worker.rss_kb())
        pid_before = worker.pid
        os.killpg(pid_before, signal.SIGKILL)
        time.sleep(0.2)
        first = compile_construction((CORPUS / programs[0]['file']).read_bytes()).ir
        after = adapter.build_sync(first, Path(tempfile.mkdtemp(dir=work)))
        pid_after, restarts = worker.pid, worker.restarts
    finally:
        worker.close()
    cold = OcctConstructAdapter(timeout_s=120).build_sync(first, Path(tempfile.mkdtemp(dir=work)))
    growth = (rss[-1] - rss[0]) / rss[0]
    restart_ok = (after.ok and pid_after not in (None, pid_before) and restarts == 1
                  and after.step_sha256 == cold.step_sha256 and after.measured == cold.measured)
    result = {'builds': n, 'failures': failures, 'rss_kb': rss, 'baseline_kb': rss[0], 'final_kb': rss[-1],
              'peak_kb': max(rss), 'growth': growth, 'target_growth': MEMORY_GROWTH_MAX,
              'restart': {'killed_pid': pid_before, 'new_pid': pid_after, 'restarts': restarts,
                          'rebuild_ok': after.ok, 'identical_to_cold': after.step_sha256 == cold.step_sha256},
              'environment': environment()}
    result['passed'] = not failures and growth < MEMORY_GROWTH_MAX and restart_ok
    return result


def _emit(payload: dict, out: str | None) -> None:
    text = json.dumps(payload, indent=1, sort_keys=True) + '\n'
    if out:
        Path(out).write_text(text, encoding='utf-8')
    def brief(d):
        return {k: (brief(v) if isinstance(v, dict) else v) for k, v in d.items() if k not in ('rows', 'rss_kb')}
    print(json.dumps(brief(payload), sort_keys=True))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('freeze', 'frontend', 'stages', 'memory', 'all'))
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        return freeze(args)
    if args.command == 'all':
        payload = {'frontend': frontend(), 'stages': stages(), 'memory': memory()}
    else:
        payload = {'frontend': frontend, 'stages': stages, 'memory': memory}[args.command]()
    _emit(payload, args.out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
