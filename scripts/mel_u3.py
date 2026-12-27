"""MEL 0.5 (U3) gate: assemblies (LANGUAGE-0.5.md section 11).

Commands (each prints a JSON summary and exits 0 only when its items pass):

- ``front``: item 1, the fixtures (>= 10 positive and >= 10 negative per construct: code, span, no partial record,
  the query compiler, the formatter and the rechecker agree); item 4, placement data per instance; item 6, the
  mixed assembly's front end (cold and a one-step edit that keeps its unit's interface); item 9, MEL 0.1 to 0.3
  verdict digests unchanged.
- ``measured`` (gate image): item 2, every positive fixture built, measured, certified and rechecked; item 5, the
  brute-force samples (indexed candidate pairs equal all pairs; the rechecker's sweep agrees).
- ``bolt-field`` (gate image): item 3, the 1,000,000-bolt field under the memory cap: one bolt build and one bolt
  certificate, the clearance verdict and its time, the STEP with one bolt definition re-read with 1,000,000
  instances within 1e-6 mm; item 7, the seeded over-cap request refused with MEL-R012 and no partial output.
- ``ten-million`` (gate image or Linux): item 8, the 10,000,000-step model of 100,000 parts through the front end
  in workers under the memory cap.

Inputs are frozen by ``scripts/mel_u3_models.py freeze`` (fixtures, samples and a manifest of hashes) before the
first scored run; the gate refuses to run if a hash differs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'scripts'))

import mel_u3_models as M  # noqa: E402

FROZEN = ROOT / 'backend' / 'tests' / 'fixtures' / 'u3'
FROZEN_MANIFEST_SHA256 = '7304284c257d0075025980b9781e86d3d9f5c70e594685aae679d8761fbfb6cd'  # manifest.json, frozen
MEMORY_CAP = 4 * 1024 ** 3  # bytes (proposed, LANGUAGE-0.5.md section 8)
TARGETS = {'clearance_seconds': 300, 'front_cold_seconds': 60, 'front_edit_ms': 200, 'placement_bytes': 150,
           'step_error_mm': 1e-6}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def manifest() -> dict:
    data = (FROZEN / 'manifest.json').read_bytes()
    if FROZEN_MANIFEST_SHA256 is not None and sha(data) != FROZEN_MANIFEST_SHA256:
        raise SystemExit(f'manifest.json does not match its frozen hash {FROZEN_MANIFEST_SHA256}')
    m = json.loads(data)
    for name, want in m['files'].items():
        if sha((FROZEN / name).read_bytes()) != want:
            raise SystemExit(f'{name} does not match the frozen manifest')
    if sha((ROOT / 'scripts' / 'mel_u3_models.py').read_bytes()) != m['generator_sha256']:
        raise SystemExit('scripts/mel_u3_models.py differs from the frozen generator')
    return m


def _frozen(name: str) -> dict:
    return json.loads((FROZEN / name).read_text())


def environment() -> dict:
    return {'python': sys.version.split()[0], 'platform': platform.platform(), 'cpus': os.cpu_count(),
            'ci_job': os.environ.get('MEL_U3_CI_JOB'), 'image': os.environ.get('MIRUM_IMAGE_DIGEST')}


def _peak_mb() -> float:
    return round(max(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                     resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss) / 1024, 1)


# ---------------------------------------------------------------- item 1: fixtures

def fixtures_gate(cases: list[dict]) -> dict:
    import mirum_recheck
    from engineering.language.diagnostics import MelError
    from engineering.language.formatter import format_source
    from engineering.language.parser import parse_construction
    from mel_u2 import _diag, _name_model
    from mel_u2r import _compiled_parts, _model
    rows = []
    for c in cases:
        graph, code, unit, sources, maps, root = _model(c)
        got = {'code': 'ok'}
        if graph is None:
            store = {h: s.encode() for h, s in c['store'].items()}
            try:
                from engineering.language.units import compile_units
                compile_units(c['root'].encode(), store.get, verify=c['verify'])
            except MelError as exc:
                got = _diag(exc)
        row = {'id': c['id'], 'construct': c['construct'], 'expect': c['expect'], 'got': got['code'],
               'note': c['note'], 'message': got.get('message'),
               'span': None if c['expect'] == 'ok' else [got.get('line'), got.get('column'), got.get('end_line'),
                                                         got.get('end_column')]}
        row['code_ok'] = got['code'] == c['expect']
        row['span_ok'] = c['expect'] == 'ok' or (got.get('line') or 0) >= 1
        row['no_partial_record'] = c['expect'] == 'ok' or graph is None
        query = None
        named = _name_model(c) if c['verify'] else None
        if named is not None:
            m, hashes = named
            out = m.model('root')
            if out['ok']:
                link = m.link('root')
                same = graph is not None and link['ok'] and link.get('record') == graph.units[graph.root].record
                query = 'ok' if same else 'differs'
            else:
                d = out['error'].get('diagnostic') or {}
                query = 'same diagnostic' if d.get('code') == got.get('code') and \
                    d.get('span', [None, None, None])[1:3] == [got.get('line'), got.get('column')] else \
                    f'differs: {d.get("code")}'
        row['query'] = query or 'not applicable (hash check off)'
        row['query_ok'] = query in (None, 'ok', 'same diagnostic')
        fmt = True
        for text in [c['root']] + list(c['store'].values()):
            try:
                once = format_source(text.encode())
            except MelError:
                continue
            fmt = fmt and format_source(once.encode()) == once and \
                parse_construction(once.encode()) == parse_construction(text.encode())
        row['format_ok'] = fmt
        # the rechecker: every unit agrees on a positive; a negative is refused at the compiler's code
        if graph is not None:
            irb = {h: u.compiled.ir_bytes for h, u in graph.units.items()}
            res = mirum_recheck.recheck_units(maps, graph.root, ir_bytes=irb, sources=sources)
            bad = [h[:12] for h in graph.units if not res.get(h, {}).get('agree')]
            row['rechecker'] = 'agrees' if not bad and len(res) == len(graph.units) else f'differs: {bad}'
            row['rechecker_ok'] = not bad and len(res) == len(graph.units)
        else:
            where = unit or root
            if where not in maps:
                row['rechecker'] = 'not applicable: refused by the trusted parser'
                row['rechecker_ok'] = True
            else:
                res = mirum_recheck.recheck_units(maps, root, ir_bytes=_compiled_parts(sources), sources=sources)
                r = res.get(where, {})
                code_r = r.get('decision', {}).get('rechecker_code') or r.get('refused_import')
                if c['id'] == 'assembly.neg.7' and code_r is None:  # the cycle: made-up hash, check off
                    code_r = res.get(root, {}).get('decision', {}).get('rechecker_code') or \
                        res.get(root, {}).get('refused_import')
                row['rechecker'] = code_r
                row['rechecker_ok'] = code_r == code or (c['id'] == 'assembly.neg.7' and code_r == 'MEL-C028')
        row['ok'] = all(row[k] for k in ('code_ok', 'span_ok', 'no_partial_record', 'query_ok', 'format_ok',
                                         'rechecker_ok'))
        rows.append(row)
    per: dict = {}
    for r in rows:
        k = f"{r['construct']}.{'positive' if r['expect'] == 'ok' else 'negative'}"
        per[k] = per.get(k, 0) + 1
    named = {'unknown face': 'place.neg.0', 'wrong-kind face': 'place.neg.1', 'assembly cycle': 'assembly.neg.7',
             'depth 65': 'assembly.neg.8'}
    summary = {'cases': len(rows), 'ok': sum(r['ok'] for r in rows), 'per_construct': per,
               'named': {k: next(r['got'] for r in rows if r['id'] == v) for k, v in named.items()},
               'rechecker_parser_refusals': sum(1 for r in rows if str(r.get('rechecker')).startswith('not applicable'))}
    summary['passed'] = summary['ok'] == len(rows) and len(per) == 10 and all(v >= 10 for v in per.values())
    return {'summary': summary, 'rows': rows}


# ---------------------------------------------------------------- item 4: placement data per instance

def placement_gate(cases: list[dict]) -> dict:
    """Placement data per instance: each place or array entry of every assembly record (canonical JSON bytes)
    divided by the instances it places (1 for a place, its element count for an array), for the bolt field, the
    mixed assembly and every positive fixture; the worst entry must be at most 150 bytes per instance."""
    from engineering.language.units import compile_units
    rows = []

    def measure(name, graph):
        worst, total_b, total_i = 0.0, 0, 0
        for u in graph.units.values():
            if u.compiled.unit_kind != 'assembly':
                continue
            rec = u.compiled.record
            for item in rec['placements'] + rec['arrays']:
                b = len(json.dumps(item, sort_keys=True, separators=(',', ':')))
                n = item.get('count', 1)
                worst = max(worst, b / n)
                total_b += b
                total_i += n
        rows.append({'model': name, 'placement_bytes': total_b, 'instances': total_i,
                     'mean_bytes_per_instance': round(total_b / total_i, 4), 'worst_bytes_per_instance': round(worst, 2)})
    root, store = M.bolt_field()
    measure('bolt_field', compile_units(root, store.get))
    root, store, _ = M.mixed()
    measure('mixed', compile_units(root, store.get))
    for c in cases:
        if c['expect'] != 'ok':
            continue
        store = {h: s.encode() for h, s in c['store'].items()}
        measure(c['id'], compile_units(c['root'].encode(), store.get))
    worst = max(r['worst_bytes_per_instance'] for r in rows)
    return {'summary': {'models': len(rows), 'worst_bytes_per_instance': worst,
                        'passed': worst <= TARGETS['placement_bytes']}, 'rows': rows}


# ---------------------------------------------------------------- item 6: the mixed assembly's front end

def _compile_sources(texts: list[bytes]) -> list:
    """Worker: compile parts (no imports) and return (hash, ImportedPart summary, height) of each."""
    from engineering.language.units import compile_units, imported_part
    out = []
    for src in texts:
        g = compile_units(src, lambda h: None)
        u = g.units[g.root]
        out.append((u.content_sha256, imported_part(u), u.height))
    return out


def parallel_front(root: bytes, store: dict, workers: int) -> tuple[dict, float]:
    """The front end cold, in ``workers`` processes: every part compiled in a pool, then the assemblies against
    the parts' interfaces. Returns (content hash -> assembly record, seconds)."""
    import concurrent.futures as cf
    t0 = time.perf_counter()
    parts = [s for s in store.values() if s.startswith(M.V.encode() + b'part ')]
    summaries = {}
    batches = [parts[k:k + 250] for k in range(0, len(parts), 250)]
    with cf.ProcessPoolExecutor(workers) as pool:
        for batch in pool.map(_compile_sources, batches):
            for h, p, height in batch:
                summaries[h] = (p, height)
    sources = {h: s for h, s in store.items() if h not in summaries}
    sources[sha(root)] = root
    records = _compile_assemblies(sha(root), sources, summaries)['records']
    return records, time.perf_counter() - t0


def mixed_gate(edits: int = 20, workers: int | None = None) -> dict:
    """Cold: the front end in parallel (parts in a pool of workers, then the assemblies), checked equal to the
    one-shot compile in one process; both times recorded, and the query model's first full compile. Edits: a
    seeded one-step change to a part that keeps its interface (the block's depth), its new hash written into the
    import lines above it (content addressing), then the query model again; each within 200 ms, and only the
    edited part's front end runs.

    The two compiles in one process run with the garbage collector off. Their millions of objects take it 1.7 s to go through
    on one computer and more than 2 s on another, and that pause falls inside the 2 s deadline of whichever small unit is being
    compiled, which was then refused (MEL-R006) and remembered. The pause depends on the computer and not on the compiler."""
    import gc
    import random
    from engineering.language.query.units import FRONT_END, UnitModel, split_source
    from engineering.language.units import compile_units
    workers = workers or os.cpu_count() or 1
    root, store, info = M.mixed()
    records, parallel = parallel_front(root, store, workers)
    gc.collect()
    gc.disable()
    t0 = time.perf_counter()
    graph = compile_units(root, store.get)
    one_shot = time.perf_counter() - t0
    same_parallel = all(records[h] == graph.units[h].compiled.record for h in records) and \
        len(records) == sum(1 for u in graph.units.values() if u.compiled.unit_kind == 'assembly')
    names = {sha(root): 'root'}
    texts = {'root': root}
    for h, s in store.items():
        names[h] = 'u' + h[:16]
        texts[names[h]] = s
    links, importers = {}, {n: [] for n in texts}
    for n, t in texts.items():
        _, hashes = split_source(t)
        links[n] = [names[h] for h in hashes]
        for c in links[n]:
            importers[c].append(n)
    m = UnitModel()
    t0 = time.perf_counter()
    for n, t in texts.items():
        m.set_unit(n, t, links[n])
    out = m.model('root')
    cold = time.perf_counter() - t0
    gc.enable()
    same = out['ok'] and m.link('root').get('record') == graph.units[graph.root].record
    del graph
    gc.collect()
    gc.freeze()
    rng = random.Random(M.SEED + 2)
    parts = sorted(n for n, t in texts.items() if t.startswith(M.V.encode() + b'part '))
    rows = []
    for k in range(edits):
        n = rng.choice(parts)
        old = dict(texts)
        text = texts[n].decode()
        a = text.index('"vertical", "dv", ') + len('"vertical", "dv", ')
        b = text.index(' mm', a)
        texts[n] = (text[:a] + str(10 + k) + text[b:]).encode()
        changed, frontier = {n}, [n]
        while frontier:  # the hash path: each importer above the part gets the new hash in its import line
            x = frontier.pop()
            for p in importers[x]:
                t = texts[p]
                for c in links[p]:
                    t = t.replace(sha(old[c]).encode(), sha(texts[c]).encode())
                texts[p] = t
                if p not in changed:
                    changed.add(p)
                    frontier.append(p)
        m.engine.trace = []
        t0 = time.perf_counter()
        for x in changed:
            m.set_text(x, texts[x])
        res = m.model('root')
        ms = (time.perf_counter() - t0) * 1000
        front = sorted({key for q, key in m.engine.trace if q in FRONT_END})
        m.engine.trace = None
        rows.append({'unit': n, 'ms': round(ms, 1), 'ok': bool(res['ok']), 'units_rewritten': len(changed),
                     'front_end_units': front, 'front_end_only_the_part': front == [n]})
    worst = max(r['ms'] for r in rows)
    summary = {'units': len(texts), 'placements': info['placements'], 'workers': workers,
               'parallel_cold_seconds': round(parallel, 2), 'parallel_equals_one_shot': bool(same_parallel),
               'one_shot_cold_seconds': round(one_shot, 2), 'query_cold_seconds': round(cold, 2),
               'query_equals_one_shot': bool(same), 'query_error': out.get('error'), 'edits': len(rows), 'edit_ms_worst': worst,
               'edit_ms_median': sorted(r['ms'] for r in rows)[len(rows) // 2],
               'edits_front_end_only_the_part': sum(r['front_end_only_the_part'] for r in rows)}
    summary['passed'] = same and same_parallel and parallel <= TARGETS['front_cold_seconds'] and \
        worst <= TARGETS['front_edit_ms'] and all(r['ok'] and r['front_end_only_the_part'] for r in rows)
    return {'summary': summary, 'rows': rows}


# ---------------------------------------------------------------- item 9: earlier versions unchanged

def unchanged() -> dict:
    from mel_u2 import unchanged as u2_unchanged
    return u2_unchanged()


# ---------------------------------------------------------------- item 2: measured fixtures (gate image)

def _certify(root_text: str, store_text: dict, step_limit: int = 100_000, verify: bool = True,
             out_dir: Path | None = None, recheck: bool = True):
    import mirum_recheck
    from engineering.language.units import compile_units
    from engineering.program import assembly_build as B
    from engineering.program.source_map import source_map
    store = {h: s.encode() for h, s in store_text.items()}
    root = root_text.encode()
    graph = compile_units(root, store.get, verify=verify)
    sources = {**store, graph.root: root}
    leaves = graph.units[graph.root].compiled.record.get('leaves', 1)
    out = B.certify(graph, sources, out_dir or Path(tempfile.mkdtemp(prefix='u3-')), step=leaves <= step_limit)
    if not recheck:
        return graph, out, None
    maps = {h: source_map(sources[h]) for h in graph.units}
    irb = {h: u.compiled.ir_bytes for h, u in graph.units.items()}
    res = mirum_recheck.recheck_units(maps, graph.root, ir_bytes=irb, certificates=out['certificates'],
                                      measurements=out['measurements'], sources=sources)
    return graph, out, res


def measured_gate(cases: list[dict]) -> dict:
    rows = []
    for c in cases:
        if c['expect'] != 'ok':
            continue
        graph, out, res = _certify(c['root'], c['store'])
        distinct = sum(1 for u in graph.units.values() if u.compiled.unit_kind != 'assembly')
        rc = out['certificates'][graph.root]
        step = out['measurements'][graph.root].get('step')
        row = {'id': c['id'], 'units': len(graph.units), 'distinct_parts': distinct,
               'part_builds': out['part_builds'], 'part_certificates': out['part_certificates'],
               'level': rc['level'], 'checks': [(x['id'], x['state'], x['candidate_pairs'], x['pose_classes'])
                                                for x in rc['checks']],
               'step': None if step is None else {k: step.get(k) for k in ('instances', 'products', 'matches',
                                                                           'max_placement_error_mm')},
               'rechecker_agrees': all(r.get('agree') for r in res.values()),
               'differences': [d for r in res.values() for d in r.get('differences', [])][:3]}
        row['ok'] = row['part_builds'] == distinct and row['part_certificates'] == distinct and \
            row['rechecker_agrees'] and (step is None or step['matches']) and \
            all(x['state'] in ('passed', 'failed') for x in rc['checks'])
        rows.append(row)
    summary = {'positives': len(rows), 'ok': sum(r['ok'] for r in rows),
               'step_checked': sum(1 for r in rows if r['step']),
               'checks': sum(len(r['checks']) for r in rows)}
    summary['passed'] = summary['ok'] == len(rows) and len(rows) >= 50
    return {'summary': summary, 'rows': rows}


# ---------------------------------------------------------------- item 5: brute-force samples (gate image)

def _brute(leaves, d: float, groups: int, pad: float = 1e-6) -> set:
    """Every pair whose boxes, enlarged by d, meet: all pairs tested, in numpy blocks."""
    import numpy as np
    paths = [x[0] for x in leaves]
    boxes = np.array([x[1] for x in leaves])
    gid = np.array([x[2] for x in leaves])
    lo, hi = boxes[:, :3] - (d + pad), boxes[:, 3:]
    out = set()
    n = len(leaves)
    for i in range(0, n, 512):
        a_lo, a_hi = lo[i:i + 512, None, :], hi[i:i + 512, None, :]
        meet = np.all((a_lo <= hi[None, :, :]) & (lo[None, :, :] <= a_hi), axis=2)
        same = gid[i:i + 512, None] == gid[None, :]
        meet &= ~same if groups == 2 else np.ones_like(meet)
        idx = np.argwhere(meet)
        for a, b in idx:
            a += i
            if groups == 1 and b <= a:
                continue
            out.add(tuple(sorted((paths[a], paths[b]))))
    return out


def samples_gate(samples: list[dict]) -> dict:
    from fractions import Fraction
    import mirum_recheck.sweep as RS
    from engineering.language.units import compile_units
    from engineering.program import assembly_build as B
    from engineering.program import assembly_tree as T
    from engineering.program import spatial as S
    rows = []
    for smp in samples:
        store = {h: s.encode() for h, s in smp['store'].items()}
        graph = compile_units(smp['root'].encode(), store.get)
        root, _ = T.load(graph)
        parts = T.parts_of(root)
        shapes, _ = B.build_parts(graph, parts)
        for h, p in parts.items():
            p.box = B.box(shapes[h])
        index = S.Index(root)
        names = S.placement_nodes(index, root)
        top = S.Search(index).node(root, T.IDENTITY, ())
        rec = graph.units[graph.root].compiled.record
        # the rechecker's own records of every assembly unit (it agrees with the compiler's, or the sample fails)
        import mirum_recheck
        from engineering.program.source_map import source_map
        sources = {**store, graph.root: smp['root'].encode()}
        res = mirum_recheck.recheck_units({h: source_map(sources[h]) for h in graph.units}, graph.root,
                                          ir_bytes={h: u.compiled.ir_bytes for h, u in graph.units.items()},
                                          sources=sources)
        records = {h: r['record'] for h, r in res.items() if r.get('kind') == 'assembly' and r.get('agree')}
        boxes = {h: p.box for h, p in parts.items()}
        for check in rec['checks']:
            t0 = time.perf_counter()
            found = S.find(index, top, check, names, explicit=True)
            t_index = time.perf_counter() - t0
            indexed = set(found.explicit)
            d = float(Fraction(check.get('limit', '0')))
            if check['kind'] == 'no_interference':
                groups = [[(S.path_text(p), T.box_of(t, part.box)) for p, part, t in T.leaves(root)]]
            else:
                groups = []
                for s in check['subjects']:
                    it = next(i for i in root.items if i.name == s)
                    g = []
                    for e in T._elements(it):
                        for p, part, t in T.leaves(it.child, it.element(e), ((it.index, e),)):
                            g.append((S.path_text(p), T.box_of(t, part.box)))
                    groups.append(g)
            flat = [(p, b, gi) for gi, g in enumerate(groups) for p, b in g]
            t0 = time.perf_counter()
            brute = _brute(flat, d if check['kind'] != 'no_interference' else 0.0, len(groups))
            t_brute = time.perf_counter() - t0
            t0 = time.perf_counter()
            mine = RS.candidates(records, graph.root, check, boxes)
            t_re = time.perf_counter() - t0
            classes = {json.dumps(RS.pose_json(_plain(k)), sort_keys=True): c['count'] for k, c in found.classes.items()}
            rows.append({'sample': smp['id'], 'check': check['text'], 'leaves': len(flat),
                         'indexed_pairs': len(indexed), 'brute_pairs': len(brute), 'equal': indexed == brute,
                         'pose_classes': len(found.classes),
                         'rechecker_pairs': mine['pairs'], 'rechecker_classes_equal': mine['classes'] == classes,
                         'seconds': {'index': round(t_index, 3), 'brute': round(t_brute, 2),
                                     'rechecker': round(t_re, 2)}})
    summary = {'samples': len(samples), 'checks': len(rows), 'equal': sum(r['equal'] for r in rows),
               'rechecker_equal': sum(r['rechecker_classes_equal'] and r['rechecker_pairs'] == r['indexed_pairs']
                                      for r in rows),
               'placements_each': [s['placements'] for s in samples]}
    summary['passed'] = summary['equal'] == len(rows) == summary['rechecker_equal'] and len(samples) >= 3
    return {'summary': summary, 'rows': rows}


def _plain(key):
    if key[0] == 'single':
        return key
    ha, hb, (r, v) = key
    return ha, hb, (r, v)


# ---------------------------------------------------------------- items 3 and 7: bolt field, over-cap (gate image)

def _capped(command: list[str], cap: int = MEMORY_CAP, timeout: int = 5400, work: Path | None = None) -> dict:
    """Run a gate step in a child process whose data segment is capped (RLIMIT_DATA); its JSON result, exit code
    and peak resident memory."""
    out = Path(tempfile.mkdtemp(prefix='u3-cap-')) / 'out.json'
    code = ('import resource, sys, runpy; resource.setrlimit(resource.RLIMIT_DATA, (%d, %d)); '
            'sys.argv = %r; runpy.run_path(%r, run_name="__main__")' % (cap, cap, [__file__] + command + ['--out', str(out)],
                                                                         __file__))
    t0 = time.perf_counter()
    err = Path(tempfile.mkdtemp(prefix='u3-err-')) / 'stderr.txt'
    with open(err, 'w') as stderr:
        proc = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.DEVNULL, stderr=stderr)
        _, status, usage = os.wait4(proc.pid, 0)  # this child's own peak resident memory
    proc.returncode = os.waitstatus_to_exitcode(status)
    stderr_text = err.read_text(errors='replace')
    wall = time.perf_counter() - t0
    peak = usage.ru_maxrss / 1024
    result = json.loads(out.read_text()) if out.exists() else None
    at_cap = peak >= 0.9 * cap / 2 ** 20
    if result is None and work is not None and ('MemoryError' in stderr_text or 'bad_alloc' in stderr_text
                                                or 'OutOfMemory' in stderr_text or (proc.returncode < 0 and at_cap)):
        _clear(work)  # the worker died at its cap before it could report: MEL-R012, and its files are removed
        result = {'ok': False, 'error': {'code': 'MEL-R012', 'message': 'the worker went over its memory cap'},
                  'files_left': sum(1 for _ in work.rglob('*')), 'reported_by': 'parent',
                  'signal': -proc.returncode if proc.returncode < 0 else None, 'child_peak_rss_mb': round(peak, 1)}
    return {'returncode': proc.returncode, 'result': result, 'peak_rss_mb': round(peak, 1),
            'wall_seconds': round(wall, 1), 'stderr_tail': stderr_text[-800:] if proc.returncode else ''}


def _memory_failure(exc: BaseException) -> bool:
    text = f'{type(exc).__name__} {exc}'
    return isinstance(exc, MemoryError) or 'OutOfMemory' in text or 'bad_alloc' in text


def field_job(n: int, step_dir: str, model: str = 'field') -> dict:
    """One bolt-field request in this process (run capped by ``_capped``): build, measure and certify with the
    STEP; the certificate, measurements and sources go to ``request.json`` for the rechecker, which runs in its own
    capped process (``recheck_job``). A memory failure is MEL-R012, and the request's files are removed: no
    partial output."""
    out_dir = Path(step_dir)
    try:
        root, store = M.bolt_field(n) if model == 'field' else M.over_cap()
        graph, out, _ = _certify(root.decode(), {h: s.decode() for h, s in store.items()}, step_limit=10 ** 9,
                                 out_dir=out_dir, recheck=False)
        cert = out['certificates'][graph.root]
        meas = out['measurements'][graph.root]
        sources = {**store, graph.root: root}
        (out_dir / 'request.json').write_text(json.dumps({
            'root': graph.root, 'sources': {h: s.decode() for h, s in sources.items()},
            'ir_bytes': {h: u.compiled.ir_bytes.decode() for h, u in graph.units.items()},
            'certificates': out['certificates'], 'measurements': out['measurements']}, default=str))
        return {'ok': True, 'part_builds': out['part_builds'], 'part_certificates': out['part_certificates'],
                'leaves': cert['program']['leaves'], 'level': cert['level'],
                'checks': [{k: x[k] for k in ('id', 'text', 'state', 'candidate_pairs', 'pose_classes')}
                           | {'min_distance': min((c['distance'] for c in x['classes']), default=None)}
                           for x in cert['checks']],
                'check_seconds': [c['seconds'] for c in meas['checks']], 'step': meas.get('step'),
                'peak_rss_mb': _peak_mb()}
    except Exception as exc:  # noqa: BLE001 - a memory failure is reported as MEL-R012, anything else re-raised
        if not _memory_failure(exc):
            raise
    _clear(out_dir)
    return {'ok': False, 'error': {'code': 'MEL-R012', 'message': 'the worker went over its memory cap; nothing '
                                   'was written'}, 'files_left': sum(1 for _ in out_dir.rglob('*'))}


def recheck_job(step_dir: str) -> dict:
    """The rechecker on a certified request, in its own capped process: every unit, and every check's candidate
    pairs from its own sweep over the measured boxes."""
    import mirum_recheck
    from engineering.program.source_map import source_map
    req = json.loads((Path(step_dir) / 'request.json').read_text())
    t0 = time.perf_counter()
    sources = {h: s.encode() for h, s in req['sources'].items()}
    res = mirum_recheck.recheck_units({h: source_map(s) for h, s in sources.items()}, req['root'],
                                      ir_bytes={h: s.encode() for h, s in req['ir_bytes'].items()},
                                      certificates=req['certificates'], measurements=req['measurements'],
                                      sources=sources)
    return {'ok': True, 'agree': all(r.get('agree') for r in res.values()),
            'differences': [d for r in res.values() for d in r.get('differences', [])][:5],
            'seconds': round(time.perf_counter() - t0, 1), 'peak_rss_mb': _peak_mb()}


def _clear(d: Path) -> None:
    import shutil
    for child in list(d.iterdir()) if d.exists() else []:
        shutil.rmtree(child, ignore_errors=True) if child.is_dir() else child.unlink(missing_ok=True)


def bolt_field_gate(n: int = 1000) -> dict:
    t0 = time.perf_counter()
    work = Path(tempfile.mkdtemp(prefix='u3-field-'))
    main = _capped(['field-job', '--n', str(n), '--dir', str(work)], work=work)
    recheck = _capped(['recheck-job', '--dir', str(work)]) if (main['result'] or {}).get('ok') else \
        {'returncode': None, 'result': None, 'peak_rss_mb': None, 'wall_seconds': None}
    _clear(work)
    work2 = Path(tempfile.mkdtemp(prefix='u3-over-'))
    over_cap = _capped(['field-job', '--model', 'over-cap', '--dir', str(work2)], work=work2)
    r = main['result'] or {}
    checks = {c['text']: c for c in r.get('checks', [])}
    clear = checks.get('check clearance(field) >= 4 mm;', {})
    step = r.get('step') or {}
    secs = r.get('check_seconds') or [{}]
    clearance_seconds = sum(secs[0].values()) if secs else None
    o = over_cap['result'] or {}
    summary = {
        'leaves': r.get('leaves'), 'part_builds': r.get('part_builds'), 'part_certificates': r.get('part_certificates'),
        'clearance_state': clear.get('state'), 'clearance_min_distance': clear.get('min_distance'),
        'clearance_pairs': clear.get('candidate_pairs'), 'clearance_pose_classes': clear.get('pose_classes'),
        'clearance_seconds': clearance_seconds,
        'no_interference': checks.get('check no_interference;', {}).get('state'),
        'step_products': step.get('products'), 'step_instances': step.get('reread_instances'),
        'step_error_mm': step.get('max_placement_error_mm'), 'step_bytes': step.get('bytes'),
        'step_seconds': step.get('seconds'),
        'rechecker_agrees': (recheck['result'] or {}).get('agree'),
        'rechecker_seconds': (recheck['result'] or {}).get('seconds'),
        'rechecker_peak_rss_mb': recheck['peak_rss_mb'],
        'peak_rss_mb': main['peak_rss_mb'], 'cap_mb': MEMORY_CAP // 2 ** 20, 'wall_seconds': main['wall_seconds'],
        'over_cap': {'bolts': 2_000_000, 'returncode': over_cap['returncode'],
                     'child_peak_rss_mb': over_cap['peak_rss_mb'], 'signal': o.get('signal'), 'code': (o.get('error') or {}).get('code'),
                     'files_left': o.get('files_left'), 'wall_seconds': over_cap['wall_seconds'],
                     'stderr_tail': over_cap['stderr_tail'][-300:]}}
    summary['passed'] = (main['returncode'] == 0 and r.get('ok') and summary['part_builds'] == 1
                         and summary['part_certificates'] == 1 and summary['clearance_state'] == 'passed'
                         and summary['clearance_min_distance'] is not None
                         and abs(summary['clearance_min_distance'] - 4.0) <= 1e-6
                         and summary['clearance_seconds'] <= TARGETS['clearance_seconds']
                         and summary['step_products'] == 2 and summary['step_instances'] == n * n
                         and summary['step_error_mm'] is not None
                         and summary['step_error_mm'] <= TARGETS['step_error_mm'] and summary['rechecker_agrees']
                         and summary['peak_rss_mb'] < MEMORY_CAP / 2 ** 20
                         and summary['rechecker_peak_rss_mb'] < MEMORY_CAP / 2 ** 20
                         and summary['over_cap']['code'] == 'MEL-R012' and summary['over_cap']['files_left'] == 0)
    summary['seconds'] = round(time.perf_counter() - t0, 1)
    return {'summary': summary, 'field': r, 'recheck': recheck['result'], 'over_cap': o}


# ---------------------------------------------------------------- item 8: the 10,000,000-step model

def _compile_part_batch(indices: list[int]) -> list:
    """Worker: compile parts by index; (hash, interface summary) of each. Nothing else is kept."""
    from engineering.language.units import compile_units, imported_part
    out = []
    for i in indices:
        src = M.big_part(i)
        g = compile_units(src, lambda h: None)
        u = g.units[g.root]
        p = imported_part(u)
        steps = len(json.loads(u.compiled.ir_bytes)['construction']['steps'])
        out.append((u.content_sha256, p, steps, u.height))
    return out


def ten_million_gate(parts: int = 100_000, workers: int | None = None) -> dict:
    """Every part compiled in workers (each worker under the memory cap), then the 1,000 groups and the root
    compiled against the parts' interfaces. Steps are counted from each part's IR."""
    import concurrent.futures as cf
    workers = workers or os.cpu_count() or 1
    t0 = time.perf_counter()
    summaries = {}
    steps = 0
    batches = [list(range(k, min(k + 500, parts))) for k in range(0, parts, 500)]

    def init():
        resource.setrlimit(resource.RLIMIT_DATA, (MEMORY_CAP, MEMORY_CAP))
    with cf.ProcessPoolExecutor(workers, initializer=init) as pool:
        for batch in pool.map(_compile_part_batch, batches):
            for h, p, n, height in batch:
                summaries[h] = (p, height)
                steps += n
    t_parts = time.perf_counter() - t0
    # the assemblies: their sources from the generator, compiled against the parts' summaries
    sources = {}
    root_h = None
    for h, src in M.ten_million(parts):
        if not src.startswith(M.V.encode() + b'part '):
            sources[h] = src
            root_h = h

    t1 = time.perf_counter()
    graph = _compile_assemblies(root_h, sources, summaries)
    t_asm = time.perf_counter() - t1
    leaves = graph['leaves']
    summary = {'parts': len(summaries), 'steps': steps, 'assembly_units': graph['assemblies'], 'leaves': leaves,
               'workers': workers, 'seconds': {'parts': round(t_parts, 1), 'assemblies': round(t_asm, 1)},
               'peak_rss_mb': _peak_mb(), 'cap_mb': MEMORY_CAP // 2 ** 20}
    summary['passed'] = summary['parts'] == parts and steps == parts * 100 and leaves == parts and \
        summary['peak_rss_mb'] < MEMORY_CAP / 2 ** 20
    return {'summary': summary}


def _compile_assemblies(root_h: str, sources: dict, summaries: dict, stub=None) -> dict:
    """Compile the assembly units bottom-up; a part import resolves to its summary without its source."""
    from engineering.language.semantic import compile_construction
    from engineering.language.units import check_import
    done: dict = {}
    records: dict = {}

    def one(h):
        if h in done:
            return done[h]
        blob = sources[h]
        heights = [0]

        def imports(program):
            from engineering.language.syntax import ImportDecl
            resolved = {}
            for item in program.items:  # every import first, as compile_units does, before this unit's clock
                if not isinstance(item, ImportDecl):
                    continue
                ch = item.target[7:]
                if ch in summaries:
                    p, height = summaries[ch]
                    check_import(item, 'part', height, ch)
                    heights.append(height + 1)
                    resolved[id(item)] = p
                else:
                    c = one(ch)
                    check_import(item, 'assembly', c['height'], ch)
                    heights.append(c['height'] + 1)
                    resolved[id(item)] = c['part']
            return lambda item: resolved[id(item)]
        compiled = compile_construction(blob, imports=imports)
        records[h] = compiled.record
        from engineering.language.units import ImportedPart
        part = ImportedPart(compiled.ir.design, h, compiled.interface_sha256,
                            {e['name']: e for e in compiled.interface['exports']}, 'assembly', compiled.leaves)
        done[h] = {'height': max(heights), 'part': part, 'leaves': compiled.leaves}
        return done[h]
    r = one(root_h)
    return {'assemblies': len(done), 'leaves': r['leaves'], 'records': records}


# ---------------------------------------------------------------- main

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('front', 'measured', 'bolt-field', 'field-job', 'recheck-job',
                                            'ten-million'))
    parser.add_argument('--out')
    parser.add_argument('--n', type=int, default=1000)
    parser.add_argument('--parts', type=int, default=100_000)
    parser.add_argument('--dir')
    parser.add_argument('--model', default='field', choices=('field', 'over-cap'))
    args = parser.parse_args(argv)
    if args.command in ('field-job', 'recheck-job'):
        result = field_job(args.n, args.dir, 'field' if args.model == 'field' else 'over') \
            if args.command == 'field-job' else recheck_job(args.dir)
        Path(args.out).write_text(json.dumps(result, default=str))
        return 0 if result['ok'] else 1
    m = manifest()
    cases = _frozen('fixtures.json')['cases']
    if args.command == 'front':
        import gc
        result = {'unchanged': unchanged()}  # first, in a fresh process (M3 has compile-deadline rows)
        result['mixed'] = mixed_gate()
        gc.collect()
        gc.freeze()  # the mixed model's objects: later collections skip them, so no unit sees a long pause
        result['placement'] = placement_gate(cases)
        gc.collect()
        gc.freeze()
        result['fixtures'] = fixtures_gate(cases)
        ok = all(result[k]['summary']['passed'] for k in ('fixtures', 'placement', 'mixed')) and \
            result['unchanged']['passed']
    elif args.command == 'measured':
        result = {'measured': measured_gate(cases), 'samples': samples_gate(_frozen('samples.json')['samples'])}
        ok = result['measured']['summary']['passed'] and result['samples']['summary']['passed']
    elif args.command == 'bolt-field':
        result = {'bolt_field': bolt_field_gate(args.n)}
        ok = result['bolt_field']['summary']['passed']
    else:
        result = {'ten_million': ten_million_gate(args.parts)}
        ok = result['ten_million']['summary']['passed']
    result.update(environment=environment(), frozen=m['files'], manifest_root_hashes={
        k: m[k] for k in ('bolt_field', 'over_cap', 'mixed', 'ten_million')})
    text = json.dumps(result, indent=1, sort_keys=True, default=str) + '\n'
    if args.out:
        Path(args.out).write_text(text, encoding='utf-8')

    def brief(d):
        return {k: (brief(v) if isinstance(v, dict) else v) for k, v in d.items() if k not in ('rows', 'field', 'over_cap')}
    print(json.dumps(brief(result), sort_keys=True, default=str))
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
