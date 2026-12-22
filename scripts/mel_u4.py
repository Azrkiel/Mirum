"""MEL scale U4, local half: gate (docs/plans/2026-12-22-mel-u4-local.md).

Commands (each prints a JSON summary and exits 0 only when its items pass):

- ``local`` (gate image, with ``MIRUM_STEP_REPRODUCIBLE=1``, S2's setting): on the 1,000-part slice of U3's mixed
  assembly, item 1 (a parallel build on local cores and a one-process build give byte-identical STEP files and
  certificates; geometry time per stage), item 2 (a rebuild with a warm build store gives the same outputs, and
  no certificate comes from the store), item 3 (the poisoned store: every seeded entry refused, none used) and
  item 4 (after a one-part edit the composed recheck rechecks only that part and its ancestors, and agrees).
- ``ten-million`` (Linux): item 6 (MEL 0.1 to 0.4 unchanged, first, in a fresh process) and item 5 (U3's
  10,000,000-step model through U1's and U2's edit criteria, the query memo on disk).

Inputs are frozen by ``scripts/mel_u4_models.py freeze`` before the first scored run; the gate refuses to run if
a hash differs.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import gc
import hashlib
import json
import math
import os
import platform
import resource
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'scripts'))

import mel_u3_models as M  # noqa: E402
import mel_u4_models as U  # noqa: E402

FROZEN = U.FROZEN
FROZEN_MANIFEST_SHA256 = 'c07559502c859072bbb268671d4feb70bb3aa4c306a4ec747d70284d086762c9'  # manifest.json
MEMORY_CAP = 4 * 1024 ** 3
EDIT_BUDGET_MS = 200  # proposed, as in U2
MEMO_VALUES = 250_000  # query outputs kept in memory at most; the rest are read back from the store when needed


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
    for script, key in (('mel_u4_models.py', 'generator_sha256'), ('mel_u3_models.py', 'u3_generator_sha256')):
        if sha((ROOT / 'scripts' / script).read_bytes()) != m[key]:
            raise SystemExit(f'scripts/{script} differs from the frozen generator')
    return m


def environment() -> dict:
    return {'python': sys.version.split()[0], 'platform': platform.platform(), 'cpus': os.cpu_count(),
            'ci_job': os.environ.get('MEL_U4_CI_JOB'), 'image': os.environ.get('MIRUM_IMAGE_DIGEST'),
            'reproducible_step': os.environ.get('MIRUM_STEP_REPRODUCIBLE') == '1'}


def _peak_mb(who=resource.RUSAGE_SELF) -> float:
    return round(resource.getrusage(who).ru_maxrss / 1024, 1)


# ---------------------------------------------------------------- items 1 to 4: the slice (gate image)

def _digests(out_dir: Path, out: dict) -> dict:
    return {'certificates': sha(json.dumps(out['certificates'], sort_keys=True).encode()),
            'model_step': sha((out_dir / 'model.step').read_bytes()),
            'part_steps': sha('\n'.join(sorted(sha(p.read_bytes()) for p in out_dir.glob('part-*/model.step')))
                              .encode())}


def _certify(graph, sources, out_dir, workers, store=None, env=None):
    from engineering.program import assembly_build as B
    t0 = time.perf_counter()
    out = B.certify(graph, sources, out_dir, workers=workers, store=store, environment=env)
    seconds = time.perf_counter() - t0
    root_m = out['measurements'][graph.root]
    return out, {'workers': workers, 'seconds': round(seconds, 1), 'part_builds': out['part_builds'],
                 'part_certificates': out['part_certificates'],
                 'root_step': {k: root_m.get('step', {}).get(k) for k in ('products', 'instances', 'matches',
                                                                           'max_placement_error_mm')},
                 'root_seconds': root_m.get('seconds'), 'step_seconds': root_m.get('step', {}).get('seconds'),
                 'levels': sorted({str(c.get('level', {}).get('reported')) for c in out['certificates'].values()})}


def _recheck(graph, sources, out, memo, counts):
    import mirum_recheck
    from engineering.program.source_map import source_map
    maps = {h: source_map(sources[h]) for h in graph.units}
    irb = {h: u.compiled.ir_bytes for h, u in graph.units.items()}
    return mirum_recheck.recheck_units(maps, graph.root, ir_bytes=irb, certificates=out['certificates'],
                                       measurements=out['measurements'], sources=sources, memo=memo, counts=counts)


def _poison(bstore, env, part: str, case: str, fresh: dict) -> dict:
    """Damage the stored entry of ``part`` one way, then look it up against the fresh build."""
    from engineering.program.build_store import entry_key
    store = bstore.store
    ref = 'build-' + entry_key(part, env)
    good = store.ref(ref)
    manifest = json.loads(store.get(good))
    if case == 'step_bytes':
        p = store._path(manifest['step_sha256'])
        p = p if p.exists() else p.with_name(p.name + '.z')
        saved = p.read_bytes()
        data = bytearray(saved)
        data[len(data) // 2] ^= 1
        p.write_bytes(bytes(data))
    elif case == 'manifest_bytes':
        p = store._path(good)
        p = p if p.exists() else p.with_name(p.name + '.z')
        saved = p.read_bytes()
        data = bytearray(saved)
        data[len(data) // 2] ^= 1
        p.write_bytes(bytes(data))
    else:
        forged = dict(manifest)
        if case == 'other_ocp_wheel':
            forged['environment'] = {**env, 'ocp_wheel_sha256': sha(b'another OCP wheel')}
        elif case == 'other_c_library':
            forged['environment'] = {**env, 'c_library': 'musl 1.2.4'}
        else:  # forged_certificate: a stored certificate that claims more than the build earned
            cert = json.loads(store.get(manifest['certificate_sha256']))
            cert['level'] = {**cert.get('level', {}), 'reported': 'L4'}
            forged['certificate_sha256'] = store.put_json(cert)
        store.set_ref(ref, store.put_json(forged))
        saved = None
    before = len(bstore.rejected)
    verdict = bstore.check(part, env, **fresh)
    reasons = [r['reason'] for r in bstore.rejected[before:]]
    # the same entry asked for under another kernel binary or C library is never even found
    other = [bstore.get(part, {**env, 'ocp_wheel_sha256': sha(b'x')}), bstore.get(part, {**env, 'c_library': 'x'})]
    # put the store back for the next case
    if case in ('step_bytes', 'manifest_bytes'):
        bstore.put(part, env, **fresh)
    else:
        store.set_ref(ref, good)
    return {'case': case, 'part': part, 'verdict': verdict, 'reasons': reasons,
            'detected': verdict not in ('equal', 'missing'), 'other_kernel_found': sum(o is not None for o in other)}


def local_gate(edits: dict, m: dict, dry_parts: int | None = None) -> dict:
    from engineering.language.units import compile_units
    from engineering.program import assembly_build as B
    from engineering.program.build_store import BuildStore
    from engineering.program.content_store import ContentStore
    if os.environ.get('MIRUM_STEP_REPRODUCIBLE') != '1':
        raise SystemExit('run with MIRUM_STEP_REPRODUCIBLE=1 (S2 setting): byte identity needs a fixed STEP header')
    workers = os.cpu_count() or 1
    if dry_parts:  # a smaller dry run (not scored): two groups; the frozen edit folds into its range
        per = dry_parts // 2
        root, store, info = M.mixed(parts=dry_parts, groups=2, per=per)
        edits = {**edits, 'slice_edit': {**edits['slice_edit'], 'group': edits['slice_edit']['group'] % 2,
                                         'index': edits['slice_edit']['index'] % per}}
    else:
        per = U.SLICE['per']
        root, store, info = U.slice_model()
    out: dict = {'slice': {'parts': info['parts'], 'placements': info['placements'],
                           'root_ok': None if dry_parts else sha(root) == m['slice_root_sha256']}}
    graph = compile_units(root, store.get, verify=True)
    sources = {**store, graph.root: root}
    env = B.local_environment()
    work = Path(tempfile.mkdtemp(prefix='u4-'))
    bstore = BuildStore(ContentStore(work / 'store', compress=True))
    # item 1 and the cold store: in parallel, with an empty store (every check 'missing', every build put)
    a_dir, b_dir = work / 'parallel', work / 'one'
    a, a_info = _certify(graph, sources, a_dir, workers, bstore, env)
    a_store = sorted(set(a['store'].values()))
    # item 1 and item 2: in one process, against the warm store (every fresh build compared with its entry)
    b, b_info = _certify(graph, sources, b_dir, 1, bstore, env)
    b_store = {v: sum(1 for x in b['store'].values() if x == v) for v in set(b['store'].values())}
    da, db = _digests(a_dir, a), _digests(b_dir, b)
    out['item1'] = {'parallel': a_info, 'one_process': b_info, 'digests_parallel': da, 'digests_one_process': db,
                    'byte_identical': da == db, 'environment_key': env,
                    'geometry': {'distinct_parts': len([h for h in graph.units
                                                        if graph.units[h].compiled.unit_kind != 'assembly']),
                                 'placements': info['placements'],
                                 'part_builds': a['part_builds'], 'speedup': round(b_info['seconds'] /
                                                                                   max(a_info['seconds'], 1e-9), 2)}}
    out['item1']['passed'] = out['item1']['byte_identical'] and a['part_builds'] == out['item1']['geometry'][
        'distinct_parts'] and a_info['root_step']['matches'] is True and out['slice']['root_ok'] is not False
    out['item2'] = {'cold_store_checks': a_store, 'warm_store_checks': b_store, 'store_entries': bstore.put_count,
                    'certificates_taken_from_store': 0, 'outputs_identical': da == db,
                    'note': 'option B (Kevin has not chosen A): every part is built; the store is checked, never used'}
    out['item2']['passed'] = a_store == ['missing'] and set(b_store) == {'equal'} and da == db
    # item 3: the poisoned store, each case on a seeded part of the slice
    parts = sorted(h for h in graph.units if graph.units[h].compiled.unit_kind != 'assembly')
    rows = []
    for p in edits['poison']:
        h = parts[p['part_rank'] % len(parts)]
        step = (b_dir / ('part-' + h[:16]) / 'model.step').read_bytes()
        fresh = {'step': step, 'report': b['measurements'][h], 'certificate': b['certificates'][h]}
        rows.append(_poison(bstore, env, h, p['case'], fresh))
    want = {'step_bytes': 'step_sha256', 'manifest_bytes': 'manifest_hash', 'other_ocp_wheel': 'ocp_wheel_sha256',
            'other_c_library': 'c_library', 'forged_certificate': 'certificate'}
    for r in rows:
        r['expected_reason'] = want[r['case']]
        r['ok'] = r['detected'] and r['reasons'] == [r['expected_reason']] and r['other_kernel_found'] == 0
    out['item3'] = {'cases': len(rows), 'detected': sum(r['detected'] for r in rows), 'used': 0, 'rows': rows,
                    'passed': all(r['ok'] for r in rows) and len(rows) == len(want)}
    # item 4: composed recheck, before and after a one-part edit
    memo: dict = {}
    first: dict = {}
    res = _recheck(graph, sources, b, memo, first)
    e = edits['slice_edit']
    old_name = f'p{e["group"] * per + e["index"]}'
    old = next(s for s in store.values() if s.startswith(M.V.encode() + b'part ' + old_name.encode() + b'\n'))
    new = U.edit_depth(old, e['depth'])
    names = {sha(root): 'root', **{h: 'u' + h[:16] for h in store}}
    texts = {names[h]: s for h, s in {**store, sha(root): root}.items()}
    from engineering.language.query.units import split_source
    links = {n: [names[x] for x in split_source(t)[1]] for n, t in texts.items()}
    importers = {n: [] for n in texts}
    for n, ls in links.items():
        for c in ls:
            importers[c].append(n)
    prev = dict(texts)
    texts[names[sha(old)]] = new
    changed = U.repin(texts, links, importers, names[sha(old)], prev)
    root2 = texts['root']
    store2 = {sha(t): t for n, t in texts.items() if n != 'root'}
    graph2 = compile_units(root2, store2.get, verify=True)
    sources2 = {**store2, graph2.root: root2}
    c, c_info = _certify(graph2, sources2, work / 'edited', workers)
    after: dict = {}
    res2 = _recheck(graph2, sources2, c, memo, after)
    changed_h = set(graph2.units) - set(graph.units)
    iface_kept = graph2.units[sha(new)].compiled.interface_sha256 == graph.units[sha(old)].compiled.interface_sha256
    out['item4'] = {'units': len(graph.units), 'first_rechecked': len(first.get('rechecked', [])),
                    'units_rewritten_by_the_edit': len(changed), 'changed_units': len(changed_h),
                    'rechecked_after_edit': len(after.get('rechecked', [])),
                    'carried_after_edit': len(after.get('carried', [])),
                    'rechecked_equals_changed': sorted(after.get('rechecked', [])) == sorted(changed_h),
                    'agree_before': all(r.get('agree') for r in res.values()),
                    'agree_after': all(r.get('agree') for r in res2.values()), 'interface_kept': iface_kept,
                    'edited_build': c_info}
    out['item4']['passed'] = (out['item4']['rechecked_equals_changed'] and len(changed_h) == 3
                              and out['item4']['agree_before'] and out['item4']['agree_after']
                              and out['item4']['first_rechecked'] == len(graph.units) and iface_kept)
    shutil.rmtree(work, ignore_errors=True)
    return out


# ---------------------------------------------------------------- item 5: the 10,000,000-step model (Linux)

def _memo_batch(args) -> list:
    """Worker: fill the query memo for a batch of parts into the shared on-disk store; save this batch's memo table
    under its own ref. Returns (name, content hash) per part."""
    store_dir, ref, indices = args
    from engineering.language.query.units import UnitModel
    from engineering.program.content_store import ContentStore
    m = UnitModel(store=ContentStore(store_dir, compress=True))
    out = []
    for i in indices:
        src = M.big_part(i)
        h = sha(src)
        name = 'u' + h[:16]
        m.set_unit(name, src, [])
        r = m.model(name)
        if not r['ok'] or not m.engine.get('interface', name)['ok']:  # the interface too, which importers read
            raise RuntimeError(f'part {i} did not compile: {r}')
        out.append((i, name, h))
    m.engine.save(ref)
    return out


def ten_million_gate(edits: dict, m: dict, parts: int | None = None, workers: int | None = None) -> dict:
    from engineering.language.query.units import FRONT_END, UnitModel, split_source
    from engineering.language.units import compile_units
    from engineering.program.content_store import ContentStore
    parts = parts or edits['ten_million_parts']
    workers = workers or os.cpu_count() or 1
    work = Path(tempfile.mkdtemp(prefix='u4-memo-'))
    store_dir = work / 'store'
    t0 = time.perf_counter()
    batches = [(str(store_dir), f'memo-{k // 500}', list(range(k, min(k + 500, parts))))
               for k in range(0, parts, 500)]

    def init():
        resource.setrlimit(resource.RLIMIT_DATA, (MEMORY_CAP, MEMORY_CAP))
    by_index = {}
    with cf.ProcessPoolExecutor(workers, initializer=init) as pool:
        for batch in pool.map(_memo_batch, batches):
            for i, name, h in batch:
                by_index[i] = name
    t_fill = time.perf_counter() - t0
    # every unit's source: parts named as the workers named them; assemblies by their hash
    texts, names = {}, {}
    for h, src in M.ten_million(parts):
        n = 'u' + h[:16]
        names[h] = n
        texts[n] = src
    root_name = n
    links, importers = {}, {x: [] for x in texts}
    for x, t in texts.items():  # a source with no 'sha256:' has no import line (each part of this model)
        links[x] = [names[c] for c in split_source(t)[1]] if b'sha256:' in t else []
        for c in links[x]:
            importers[c].append(x)
    steps = parts * 100
    bound = 4 * math.log2(steps)
    t1 = time.perf_counter()
    qm = UnitModel(store=ContentStore(store_dir, compress=True), max_values=MEMO_VALUES,
                   memo_refs=tuple(b[1] for b in batches))
    for x, t in texts.items():
        qm.set_unit(x, t, links[x])
    first = qm.model(root_name)
    t_warm = time.perf_counter() - t1
    warm_counts = qm.engine.counters.as_dict()
    full = parts == edits['ten_million_parts']
    want = m['ten_million_root_sha256']
    root_ok = (sha(texts[root_name]) == want['root_sha256'] and len(texts) == want['units']) if full else None
    gc.collect()
    gc.freeze()
    rows = []
    for k, e in enumerate(edits['ten_million_edits']):
        name = by_index[e['part'] % parts]  # a smaller dry run folds the frozen parts into its range
        iface_before = qm.engine.get('interface', name)['interface_sha256']
        old_texts = {name: texts[name]}
        x = name
        while importers[x]:  # the one path above a part (each part is placed once)
            x = importers[x][0]
            old_texts[x] = texts[x]
        new = U.edit_peg(texts[name], e['peg'], e['x'])
        if new == texts[name]:
            new = U.edit_peg(texts[name], e['peg'], e['x'] + 1)
        texts[name] = new
        changed = U.repin(texts, links, importers, name, {**texts, **old_texts})
        qm.engine.trace = []
        t2 = time.perf_counter()
        for c in changed:
            qm.set_text(c, texts[c])
        res = qm.model(root_name)
        ms = (time.perf_counter() - t2) * 1000
        trace = qm.engine.trace
        qm.engine.trace = None
        front = sorted({key for q, key in trace if q in FRONT_END})
        own = sum(1 for _, key in trace if key == name)
        others = sorted({key for _, key in trace if key != name})
        iface_after = qm.engine.get('interface', name)['interface_sha256']
        one = compile_units(new, lambda h: None)
        same_record = qm.link(name)['record'] == one.units[one.root].record
        row = {'part': e['part'] % parts, 'unit': name, 'ms': round(ms, 1), 'queries_run': len(trace),
               'queries_in_the_part': own, 'bound_4_log2_n': round(bound, 1),
               'other_units_with_queries': len(others), 'units_rewritten': len(changed),
               'others_all_true_dependents': set(others) <= changed, 'front_end_units': front,
               'interface_kept': iface_before == iface_after, 'record_equals_one_shot': same_record,
               'ok': bool(res['ok'])}
        row['passed'] = (row['ok'] and front == [name] and own <= bound and row['others_all_true_dependents']
                         and row['interface_kept'] and same_record and ms <= EDIT_BUDGET_MS)
        rows.append(row)
    final_root = qm.model(root_name)['root']
    # U1: a restarted process with a warm store reruns no query for the unchanged model
    qm.engine.save('memo-main')
    gc.unfreeze()  # frozen objects are never collected: without this the first engine would stay in memory
    del qm
    gc.collect()
    t3 = time.perf_counter()
    q2 = UnitModel(store=ContentStore(store_dir, compress=True), max_values=MEMO_VALUES, memo_refs=('memo-main',))
    for x, t in texts.items():
        q2.set_unit(x, t, links[x])
    again = q2.model(root_name)
    restart = {'seconds': round(time.perf_counter() - t3, 1), 'queries_run': q2.engine.counters.queries_run,
               'store_misses': q2.engine.counters.store_misses, 'same_root': again['root'] == final_root}
    disk = sum(f.stat().st_size for f in store_dir.rglob('*') if f.is_file())
    secs = sorted(r['ms'] for r in rows)
    summary = {'parts': parts, 'steps': steps, 'units': len(texts), 'workers': workers,
               'seconds': {'fill_memo_in_workers': round(t_fill, 1), 'warm_model': round(t_warm, 1)},
               'warm_queries': warm_counts, 'first_ok': bool(first['ok']), 'root_matches_u3_manifest': root_ok,
               'edits': len(rows), 'edits_passed': sum(r['passed'] for r in rows),
               'edit_ms_median': secs[len(secs) // 2] if secs else None, 'edit_ms_worst': secs[-1] if secs else None,
               'max_queries_in_the_part': max((r['queries_in_the_part'] for r in rows), default=0),
               'max_queries_run': max((r['queries_run'] for r in rows), default=0),
               'bound_4_log2_n': round(bound, 1), 'restart': restart, 'store_bytes': disk,
               'peak_rss_mb': _peak_mb(), 'workers_peak_rss_mb': _peak_mb(resource.RUSAGE_CHILDREN),
               'cap_mb': MEMORY_CAP // 2 ** 20}
    summary['passed'] = (first['ok'] and root_ok is not False and rows and all(r['passed'] for r in rows)
                         and restart['queries_run'] == 0 and restart['store_misses'] == 0 and restart['same_root']
                         and summary['peak_rss_mb'] < summary['cap_mb']
                         and summary['workers_peak_rss_mb'] < summary['cap_mb'])
    shutil.rmtree(work, ignore_errors=True)
    return {'summary': summary, 'rows': rows}


def unchanged() -> dict:
    from mel_u2 import unchanged as u2_unchanged
    return u2_unchanged()


# ---------------------------------------------------------------- main

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('local', 'ten-million'))
    parser.add_argument('--out')
    parser.add_argument('--parts', type=int)
    args = parser.parse_args(argv)
    m = manifest()
    edits = json.loads((FROZEN / 'edits.json').read_text())
    if args.command == 'local':
        result = local_gate(edits, m, args.parts)
        ok = all(result[k]['passed'] for k in ('item1', 'item2', 'item3', 'item4'))
    else:
        result = {'item6_unchanged': unchanged()}
        gc.collect()
        result['item5'] = ten_million_gate(edits, m, args.parts)
        ok = result['item6_unchanged']['passed'] and result['item5']['summary']['passed']
    result.update(environment=environment(), frozen=m['files'], manifest=m)
    text = json.dumps(result, indent=1, sort_keys=True, default=str) + '\n'
    if args.out:
        Path(args.out).write_text(text, encoding='utf-8')

    def brief(d):
        return {k: (brief(v) if isinstance(v, dict) else v) for k, v in d.items() if k not in ('rows', 'manifest')}
    print(json.dumps(brief(result), sort_keys=True, default=str))
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
