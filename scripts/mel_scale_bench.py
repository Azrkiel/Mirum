"""MEL scale plan, phase U1 gate: the query compiler against today's one-shot compile.

    PYTHONPATH=.:backend python scripts/mel_scale_bench.py u1 --sizes 10k,100k,1m --out U1.json

Items (docs/plans/2026-12-22-mel-u1-query.md, section 4):
1. equivalence: every corpus program and fixture compiled through the engine, written to the store and read back by
   a new process's engine, equals today's one-shot compile, IR bytes and diagnostic (code, span, message) alike;
2. edits: for every S2 edit and every frozen random edit on each stand-in, the hash nodes recomputed are at most
   4 x ceil(log2 n) plus (1 + ceil(log2 n)) for each true dependent, where the true dependents are the steps whose
   content hash changed in a cold compile of the file before and after;
3. incremental equals cold: after the edits, a cold engine with an empty store gives the same model root and the
   same output hash for every query;
4. a new engine on the warm store runs no query for the unchanged model;
5. every seeded corrupted store entry is detected and recomputed, never used, and the memo table's own corruption
   starts the engine cold.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import importlib.util
import json
import math
import os
import platform
import random
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / 'backend/tests/fixtures/mel_scale/u1'
FROZEN_MANIFEST_SHA256 = "e70489630784c5232b7b87373915b88c7597421368e03f51b69739e4b1289fb0"
FROZEN_EDITS_SHA256 = "27dbc42024c403c4257476c2af991e2e7f81439f4b40684d703637505e7e2faa"


def _gen():
    spec = importlib.util.spec_from_file_location('mel_scale_models', ROOT / 'scripts/mel_scale_models.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _frozen() -> tuple[dict, dict]:
    m, e = (FROZEN / 'manifest.json').read_bytes(), (FROZEN / 'edits.json').read_bytes()
    for data, pin, what in ((m, FROZEN_MANIFEST_SHA256, 'manifest'), (e, FROZEN_EDITS_SHA256, 'edits')):
        if hashlib.sha256(data).hexdigest() != pin:
            raise SystemExit(f'frozen {what} changed; refusing to run')
    manifest = json.loads(m)
    gen = _gen()
    if hashlib.sha256((ROOT / 'scripts/mel_scale_models.py').read_bytes()).hexdigest() != manifest['generator_sha256']:
        raise SystemExit('the model generator changed after the freeze; refusing to run')
    return manifest, json.loads(e), gen


def _canonical(v) -> bytes:
    return json.dumps(v, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()


def corpus_programs() -> list:
    """(label, bytes) for every corpus program and fixture this repo keeps for MEL 0.1 to 0.4."""
    out = []
    for path in sorted(glob.glob(str(ROOT / 'backend/tests/fixtures/mel_v0_2/**/*.mir'), recursive=True)):
        out.append((os.path.relpath(path, ROOT), Path(path).read_bytes()))
    for path in sorted(glob.glob(str(ROOT / 'backend/tests/fixtures/**/*.mir'), recursive=True)):
        rel = os.path.relpath(path, ROOT)
        if 'mel_v0_2' not in rel:
            out.append((rel, Path(path).read_bytes()))
    for name in ('r1', 'r2', 'm3', 'r3'):
        corpus = json.loads((ROOT / f'backend/tests/fixtures/{name}/corpus.json').read_text(encoding='utf-8'))
        for row in corpus['rows']:
            out.append((f'{name}:{row["id"]}', row['source'].encode()))
            if 'longhand' in row:
                out.append((f'{name}:{row["id"]}:longhand', row['longhand'].encode()))
            if 'after' in row:
                out.append((f'{name}:{row["id"]}:after', row['after'].encode()))
    return out


def equivalence() -> dict:
    """Item 1, through a store written by one engine and read back by another."""
    from engineering.language.query.compiler import ModelCompiler, one_shot
    from engineering.program.content_store import ContentStore
    progs = corpus_programs()
    files = {f'f{i:05d}.mir': data for i, (_, data) in enumerate(progs)}
    tmp = tempfile.mkdtemp(prefix='u1-eq-')
    try:
        first = ModelCompiler(ContentStore(Path(tmp)))
        first.set_files(files)
        first.root()
        first.engine.save()
        second = ModelCompiler(ContentStore(Path(tmp)))
        second.set_files(files)
        second.root()
        rows, diag = [], 0
        for (label, data), name in zip(progs, sorted(files)):
            ref = one_shot(data)
            got = second.compile(name)
            diag += not ref['ok']
            rows.append({'program': label, 'same': _canonical(got) == _canonical(ref), 'ok': ref['ok']})
        return {'programs': len(rows), 'with_diagnostic': diag, 'same': sum(r['same'] for r in rows),
                'second_engine_runs': second.counters()['queries_run'],
                'different': [r['program'] for r in rows if not r['same']],
                'passed': all(r['same'] for r in rows) and second.counters()['queries_run'] == 0}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _changed_leaves(before: bytes, after: bytes) -> tuple[set, int]:
    """Step ids whose content hash differs in cold compiles of one file before and after an edit, and the count
    of steps after."""
    from engineering.language.query.compiler import _leaf_hash, _records, one_shot

    def hashes(src):
        r = one_shot(src)
        if not r['ok'] or '"construction"' not in r['ir']:
            return {}
        out: dict = {}
        for sid, text, _ in _records(r['ir']):
            out[sid] = _leaf_hash(text, out)
        return out
    a, b = hashes(before), hashes(after)
    return {k for k in set(a) | set(b) if a.get(k) != b.get(k)}, len(b)


def _bound(n: int, dependents: int) -> int:
    lg = max(1, math.ceil(math.log2(max(n, 2))))
    return 4 * lg + dependents * (1 + lg)


def run_edits(mc, files: dict, edit_list: list, n_leaves: int, label: str) -> dict:
    from engineering.language.query.compiler import one_shot
    rows = []
    for e in edit_list:
        name = e['file']
        before = files[name]
        if 'after' in e:  # a whole-file edit (S2's renames and comments)
            after = e['after']
        else:
            lines = before.decode().split('\n')
            assert lines[e['line'] - 1] == e['old'], e['id']  # one whole line, found by its number
            lines[e['line'] - 1] = e['new']
            after = '\n'.join(lines).encode()
        changed, _ = _changed_leaves(before, after)
        dependents = max(0, len(changed) - 1)
        c0 = mc.counters()
        t0 = time.perf_counter()
        mc.set_file(name, after)
        mc.root()
        seconds = time.perf_counter() - t0
        c1 = mc.counters()
        files[name] = after
        nodes = c1['hash_nodes'] - c0['hash_nodes']
        same = _canonical(mc.compile(name)) == _canonical(one_shot(after))
        rows.append({'id': e['id'], 'file': name, 'kind': e.get('kind'), 'hash_nodes': nodes,
                     'leaf_hashes': c1['leaf_hashes'] - c0['leaf_hashes'],
                     'merkle_nodes': c1['merkle_nodes'] - c0['merkle_nodes'], 'true_changed': len(changed),
                     'bound': _bound(n_leaves, dependents), 'within': nodes <= _bound(n_leaves, dependents),
                     'queries_run': c1['queries_run'] - c0['queries_run'], 'compile_same': same,
                     'seconds': round(seconds, 6)})
    secs = [r['seconds'] for r in rows] or [0.0]
    return {'label': label, 'edits': len(rows), 'within_bound': sum(r['within'] for r in rows),
            'compile_same': sum(r['compile_same'] for r in rows),
            'max_hash_nodes': max((r['hash_nodes'] for r in rows), default=0),
            'max_ratio_to_bound': max((r['hash_nodes'] / r['bound'] for r in rows), default=0.0),
            'edit_seconds_p50': statistics.median(secs), 'edit_seconds_max': max(secs),
            'passed': all(r['within'] and r['compile_same'] for r in rows), 'rows': rows}


def s2_edits() -> dict:
    """The speed plan's S2 edit corpus: each edit applied to its base exactly as S2 applied it (its own
    ``apply_edit``, checked against the frozen edited hash), the base and the edit as a one-file model."""
    from engineering.language.query.compiler import ModelCompiler
    spec = importlib.util.spec_from_file_location('mel_speed_s2', ROOT / 'scripts/mel_speed_s2.py')
    s2mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(s2mod)
    s2 = json.loads((ROOT / 'backend/tests/fixtures/mel_speed/s2/edits.json').read_text(encoding='utf-8'))
    out_rows = []
    for e in s2['edits']:
        base = s2mod._base_path(e['base']).read_bytes()
        after = s2mod.apply_edit(base.decode('utf-8'), e['block'], e['old'], e['new']).encode('utf-8')
        if hashlib.sha256(after).hexdigest() != e['edited_sha256']:
            raise SystemExit(f"S2 edit {e['id']} does not reproduce its frozen edited source")
        files = {'base.mir': base}
        mc = ModelCompiler()
        mc.set_files(files)
        mc.root()
        n = len(mc.leaves('base.mir'))
        out_rows += run_edits(mc, files, [{'id': e['id'], 'file': 'base.mir', 'after': after}], n, 's2')['rows']
    return {'edits': len(out_rows), 'within_bound': sum(r['within'] for r in out_rows),
            'compile_same': sum(r['compile_same'] for r in out_rows),
            'passed': all(r['within'] and r['compile_same'] for r in out_rows) and len(out_rows) == len(s2['edits']),
            'rows': out_rows}


def stand_in(gen, manifest: dict, edit_sets: dict, label: str, seed: int, corruptions: int = 20) -> dict:
    """Items 2 to 5 on one stand-in model."""
    from engineering.language.query.compiler import ModelCompiler
    from engineering.program.content_store import ContentStore
    files = gen.model(seed, manifest['models'][label]['steps_requested'])
    got = gen.manifest(files)['model_sha256']
    assert got == manifest['models'][label]['model_sha256'], 'the generated model differs from the frozen manifest'
    tmp = Path(tempfile.mkdtemp(prefix=f'u1-{label}-'))
    try:
        store = ContentStore(tmp)
        mc = ModelCompiler(store)
        t0 = time.perf_counter()
        mc.set_files(files)
        mc.root()
        cold_seconds = time.perf_counter() - t0
        n_leaves = sum(len(mc.leaves(f)) for f in files)
        cold = mc.counters()
        edits = run_edits(mc, files, edit_sets[label], n_leaves, label)
        root = mc.root()
        mc.engine.save()
        # item 3: a cold engine, empty store, on the edited model
        cold_mc = ModelCompiler()
        t1 = time.perf_counter()
        cold_mc.set_files(files)
        cold_root = cold_mc.root()
        recold_seconds = time.perf_counter() - t1
        outs = {k: m.out for k, m in mc.engine.memo.items()}
        cold_outs = {k: m.out for k, m in cold_mc.engine.memo.items()}
        del cold_mc
        same_outputs = outs == cold_outs
        # item 4: a new engine on the warm store
        warm = ModelCompiler(ContentStore(tmp))
        t2 = time.perf_counter()
        warm.set_files(files)
        warm_root = warm.root()
        warm_seconds = time.perf_counter() - t2
        warm_counters = warm.counters()
        del warm
        # item 5: seeded corruption of stored outputs, then of the memo table itself
        rng = random.Random(f'{seed}:corrupt:{label}')
        victims = rng.sample(sorted({m.out for m in mc.engine.memo.values()}), corruptions)
        for digest in victims:
            path = tmp / digest[:2] / digest[2:]
            data = bytearray(path.read_bytes())
            data[rng.randrange(len(data))] ^= 0x5A
            path.write_bytes(bytes(data))
        cstore = ContentStore(tmp)
        corrupted = ModelCompiler(cstore)
        corrupted.set_files(files)
        corrupted_root = corrupted.root()
        detected = set(cstore.corrupted)
        cc = corrupted.counters()
        del corrupted
        memo_ref = ContentStore(tmp).ref('memo')
        path = tmp / memo_ref[:2] / memo_ref[2:]
        data = bytearray(path.read_bytes())
        data[len(data) // 2] ^= 0x5A
        path.write_bytes(bytes(data))
        mstore = ContentStore(tmp)
        memo_bad = ModelCompiler(mstore)
        memo_bad.set_files(files)
        memo_bad_root = memo_bad.root()
        memo_case = {'memo_detected': memo_ref in mstore.corrupted, 'started_cold':
                     memo_bad.counters()['queries_reused'] == 0, 'root_same': memo_bad_root == cold_root}
        del memo_bad
        result = {
            'label': label, 'files': len(files), 'steps': n_leaves, 'model_sha256': got,
            'cold_seconds': round(cold_seconds, 3), 'cold_counters': {k: v for k, v in cold.items() if k != 'by_query'},
            'edits': edits,
            'incremental_equals_cold': {'root_same': root == cold_root, 'all_outputs_same': same_outputs,
                                        'queries': len(outs), 'cold_seconds_after_edits': round(recold_seconds, 3),
                                        'passed': root == cold_root and same_outputs},
            'warm_restart': {'root_same': warm_root == root, 'queries_run': warm_counters['queries_run'],
                             'queries_reused': warm_counters['queries_reused'], 'seconds': round(warm_seconds, 3),
                             'passed': warm_root == root and warm_counters['queries_run'] == 0},
            'corruption': {'seeded': len(victims), 'detected': len(detected & set(victims)),
                           'store_misses': cc['store_misses'], 'root_same': corrupted_root == cold_root, **memo_case,
                           'passed': set(victims) <= detected and corrupted_root == cold_root
                           and all(memo_case.values())},
        }
        result['edit_share_of_cold'] = round(edits['edit_seconds_p50'] / cold_seconds, 6) if cold_seconds else None
        result['passed'] = (edits['passed'] and result['incremental_equals_cold']['passed']
                            and result['warm_restart']['passed'] and result['corruption']['passed'])
        return result
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def environment() -> dict:
    return {'python': sys.version.split()[0], 'platform': platform.platform(), 'cpu_count': os.cpu_count(),
            'ci_job': os.environ.get('MEL_U1_CI_JOB')}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('u1',))
    parser.add_argument('--sizes', default='10k,100k')
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    manifest, edit_sets, gen = _frozen()
    result = {'equivalence': equivalence(), 's2_edits': s2_edits(), 'stand_ins': {},
              'frozen': {'manifest_sha256': FROZEN_MANIFEST_SHA256, 'edits_sha256': FROZEN_EDITS_SHA256,
                         'seed': manifest['seed'], 'generator_sha256': manifest['generator_sha256']},
              'environment': environment()}
    for label in args.sizes.split(','):
        result['stand_ins'][label] = stand_in(gen, manifest, edit_sets['sets'], label, manifest['seed'])
    result['passed'] = (result['equivalence']['passed'] and result['s2_edits']['passed']
                        and all(s['passed'] for s in result['stand_ins'].values()))
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=1, sort_keys=True) + '\n', encoding='utf-8')

    def brief(d):
        if isinstance(d, dict):
            return {k: brief(v) for k, v in d.items() if k not in ('rows', 'different')}
        return d
    print(json.dumps(brief(result), sort_keys=True))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
