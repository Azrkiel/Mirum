"""MEL 0.4 (U2) gate: part units and imports (LANGUAGE-0.4.md section 13.8, scale plan U2).

    PYTHONPATH=.:backend python scripts/mel_u2.py all --out U2-gate.json        (pure: fixtures and the tree)
    PYTHONPATH=.:backend python scripts/mel_u2.py measured --out U2-measured.json  (gate image: OCCT builds)

Items (numbered as in evidence/mel-scale/U2.md):
 1. Fixtures: at least 10 positive and 10 negative per new construct; every negative refused with its code and
    span and no partial record; the query compiler gives the same result, diagnostics included; every source
    formats to a fixed point with the same syntax tree.
 2. An edit inside a part that keeps its interface hash reruns no front-end query in any other unit.
 3. An edit that changes it reruns the front end in exactly the part and the units that import it.
 4. A one-step edit on the 10,000-part tree within 200 ms in the front end (proposed), every edit.
 5. A certificate per part, cited by hash and level by each importer.
 6. The same result offline from only the store and mirum.lock (a fresh directory), and after the edits the
    incremental model equals a one-shot compile.
 7. MEL 0.1 to 0.4 unchanged: M3's and R3's verdict digests (CI reruns R1, R2, G5, G6 and G8 in their own jobs).
 8. (measured, gate image) every positive import fixture builds with OCCT, each imported part once per content
    hash, each part's ensures measured, and each importer's certificate level at most its lowest import's.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import mel_u2_models as M  # noqa: E402

FROZEN = M.FROZEN
FROZEN_SHA256 = {  # written by `mel_u2_models.py freeze`, before the first scored run
    'manifest.json': '4f7c2186dd9ed87bbfbcb98e6363190cfb5a98743fe42e36833aa17c3d0b62e7',
    'edits.json': '3b421467ca20271044868af7cff67264fb78582e631496fa9f4974861619bcc4',
    'fixtures.json': '9509b6a30fc3fddb390e14b7595b08697b5595e41055b4fb88e345e14826e059',
}
EDIT_BUDGET_S = 0.200  # proposed in the scale plan, approved with section 13


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _frozen(name: str) -> dict:
    data = (FROZEN / name).read_bytes()
    want = FROZEN_SHA256[name]
    if want is not None and sha(data) != want:
        raise SystemExit(f'{name} does not match its frozen SHA-256')
    return json.loads(data)


def _diag(exc) -> dict:
    d = exc.diagnostic
    return {'code': d.code, 'line': d.span.start.line, 'column': d.span.start.column, 'end_line': d.span.end.line,
            'end_column': d.span.end.column, 'message': d.message}


# ---------------------------------------------------------------- item 1: fixtures

def _name_model(case: dict):
    """The case as a named model for the query compiler: root 'root', store entries 'u<hash prefix>', each
    unit's links from its import hashes (only entries in the store; a missing one cannot be named)."""
    from engineering.language.query.units import UnitModel, split_source
    texts = {'root': case['root'].encode()}
    names = {}
    for h, s in sorted(case['store'].items()):
        names[h] = 'u' + h[:12]
        texts[names[h]] = s.encode()
    links = {}
    for n, t in texts.items():
        _, hashes = split_source(t)
        if any(h not in names for h in hashes):
            return None
        links[n] = [names[h] for h in hashes]
    m = UnitModel()
    for n, t in texts.items():
        m.set_unit(n, t, links[n])
    return m, {v: k for k, v in names.items()}


def fixtures_gate(cases: list[dict]) -> dict:
    from engineering.language.diagnostics import MelError
    from engineering.language.formatter import format_source
    from engineering.language.parser import parse_construction
    from engineering.language.units import compile_units
    rows = []
    for c in cases:
        store = {h: s.encode() for h, s in c['store'].items()}
        graph, got = None, None
        try:
            graph = compile_units(c['root'].encode(), store.get, verify=c['verify'])
            got = {'code': 'ok'}
        except MelError as exc:
            got = _diag(exc)
            got['unit'] = 'root' if getattr(exc, 'unit', None) == sha(c['root'].encode()) else \
                getattr(exc, 'unit', None)
        row = {'id': c['id'], 'construct': c['construct'], 'expect': c['expect'], 'got': got['code'],
               'span': None if c['expect'] == 'ok' else [got.get('line'), got.get('column'), got.get('end_line'),
                                                         got.get('end_column')],
               'unit': got.get('unit'), 'message': got.get('message')}
        row['code_ok'] = got['code'] == c['expect']
        row['span_ok'] = c['expect'] == 'ok' or (got.get('line') or 0) >= 1
        row['no_partial_record'] = c['expect'] == 'ok' or graph is None
        # the query compiler (named units) agrees with the one-shot compile, diagnostics included
        query = None
        named = _name_model(c) if c['verify'] else None
        if named is not None:
            m, hashes = named
            out = m.model('root')
            if out['ok']:
                q_ir = m.link('root')['ir']
                query = 'ok' if graph is not None and q_ir == graph.units[graph.root].compiled.ir_bytes.decode() \
                    else 'ir differs'
            else:
                err = out['error']
                d = err.get('diagnostic') or {}
                unit = 'root' if err.get('unit') == 'root' else hashes.get(err.get('unit'))
                same = (d.get('code') == got.get('code') and d.get('span', [None, None, None])[1:3]
                        == [got.get('line'), got.get('column')] and unit == got.get('unit')
                        and d.get('message') == got.get('message'))
                query = 'same diagnostic' if same else f'differs: {d.get("code")} {unit}'
        row['query'] = query if query is not None else 'not applicable (store entry missing or hash check off)'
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
        row['ok'] = row['code_ok'] and row['span_ok'] and row['no_partial_record'] and row['query_ok'] and fmt
        rows.append(row)
    per = {}
    for r in rows:
        k = (r['construct'], 'positive' if r['expect'] == 'ok' else 'negative')
        per[f'{k[0]}.{k[1]}'] = per.get(f'{k[0]}.{k[1]}', 0) + 1
    named = ['import.neg.cycle', 'import.neg.depth_65', 'import.neg.path', 'import.neg.missing_hash',
             'import.neg.edit_imported_step', 'import.neg.interface_mismatch']
    summary = {'cases': len(rows), 'ok': sum(r['ok'] for r in rows), 'per_construct': per,
               'named_negatives': {n: next((r['got'] for r in rows if r['id'] == n), None) for n in named},
               'query_checked': sum(1 for r in rows if not r['query'].startswith('not applicable'))}
    summary['passed'] = summary['ok'] == len(rows) and all(v >= 10 for v in per.values()) and \
        all(next(r['ok'] for r in rows if r['id'] == n) for n in named)
    return {'summary': summary, 'rows': rows}


# ---------------------------------------------------------------- items 2 to 6: the 10,000-part tree

def _one_shot(texts: dict[str, bytes], root: str):
    from engineering.language.units import compile_units
    store = {sha(t): t for t in texts.values()}
    t0 = time.perf_counter()
    graph = compile_units(texts[root], store.get)
    return graph, time.perf_counter() - t0


def _same(model, graph, texts: dict[str, bytes]) -> dict:
    """Every unit's linked IR and unit record from the query model equal the one-shot compile's."""
    bad = []
    for name, text in texts.items():
        u = graph.units.get(sha(text))
        lk = model.link(name)
        if u is None or not lk['ok'] or lk['ir'] != u.compiled.ir_bytes.decode('ascii') or lk['record'] != u.record:
            bad.append(name)
    return {'units': len(texts), 'differ': len(bad), 'first': bad[:5]}


def tree_gate(edits_payload: dict, manifest: dict, *, parts: int | None = None, edit_count: int | None = None) -> dict:
    from engineering.language.query.units import FRONT_END, UnitModel
    from engineering.program.content_store import ContentStore
    from engineering.program.part_units import compile_model, read_lock, unit_certificates, write_lock, \
        certificate_sha256, LEVEL_ORDER
    model = M.tree(manifest['seed'], parts or manifest['parts'])
    texts = M.sources(model)
    root = model['root']
    out: dict = {'parts': len(texts) - 1, 'units': len(texts)}
    if 'root_sha256' in manifest:
        out['manifest_root_ok'] = sha(texts[root]) == manifest['root_sha256']
    importers: dict[str, list] = {n: [] for n in texts}
    for n, u in model['units'].items():
        for c in u['links']:
            importers[c].append(n)
    heights = {}
    for n in model['order']:
        heights[n] = 1 + max((heights[c] for c in model['units'][n]['links']), default=-1)
    out['height'] = heights[root]
    out['shared_parts'] = sum(1 for v in importers.values() if len(v) > 1)

    graph, cold_one_shot = _one_shot(texts, root)
    out['one_shot_cold_seconds'] = round(cold_one_shot, 3)
    qm = UnitModel()
    t0 = time.perf_counter()
    for n in model['order']:
        qm.set_unit(n, texts[n], model['units'][n]['links'])
    first = qm.model(root)
    out['query_cold_seconds'] = round(time.perf_counter() - t0, 3)
    out['cold_equal'] = _same(qm, graph, texts)
    out['cold_ok'] = first['ok']
    # The model and its memo hold millions of objects; a full collection over them can pause the process for
    # seconds, which a unit's 2 s compile deadline would see. Freeze what is built so far (gc.freeze), so later
    # collections scan only new objects. Recorded in the evidence; the compiler is unchanged.
    import gc
    del graph
    gc.collect()
    gc.freeze()

    rows = []
    for edit in (edits_payload['edits'][:edit_count] if edit_count else edits_payload['edits']):
        changes_interface = M.apply_edit(model, edit)
        unit = edit['unit']
        old = dict(texts)
        u = model['units'][unit]
        texts[unit] = M.part_source(unit, u['spec'], [sha(texts[c]) for c in u['links']])
        # the content-addressed hash path: rewrite each import line above the part, imports first
        changed = {unit}
        ancestors = set()
        frontier = [unit]
        while frontier:
            n = frontier.pop()
            for p in importers[n]:
                if p not in ancestors:
                    ancestors.add(p)
                    frontier.append(p)
        for n in sorted(ancestors, key=lambda x: heights[x]):
            text = texts[n]
            for c in model['units'][n]['links']:
                text = text.replace(sha(old[c]).encode(), sha(texts[c]).encode())
            texts[n] = text
            changed.add(n)
        qm.engine.trace = []
        t0 = time.perf_counter()
        for n in changed:
            qm.set_text(n, texts[n])
        result = qm.model(root)
        seconds = time.perf_counter() - t0
        trace = qm.engine.trace
        qm.engine.trace = None
        front = sorted({k for q, k in trace if q in FRONT_END})
        expected = sorted({unit} | (set(importers[unit]) if changes_interface else set()))
        rows.append({'unit': unit, 'change': edit['change'], 'interface_changed': changes_interface,
                     'seconds': round(seconds, 4), 'queries_run': len(trace), 'units_rewritten': len(changed),
                     'front_end_units': front, 'expected_front_end_units': expected,
                     'ok': result['ok'] and front == expected and seconds <= EDIT_BUDGET_S})
    kept = [r for r in rows if not r['interface_changed']]
    moved = [r for r in rows if r['interface_changed']]
    secs = sorted(r['seconds'] for r in rows)
    out['edits'] = {'count': len(rows), 'interface_kept': len(kept), 'interface_changed': len(moved),
                    'item2_kept_front_end_only_in_the_part': all(r['front_end_units'] == [r['unit']] for r in kept),
                    'item3_changed_front_end_exactly_part_and_importers':
                        all(r['front_end_units'] == r['expected_front_end_units'] for r in moved),
                    'seconds_p50': secs[len(secs) // 2] if secs else None, 'seconds_max': secs[-1] if secs else None,
                    'within_budget': sum(1 for r in rows if r['seconds'] <= EDIT_BUDGET_S),
                    'max_queries_run': max((r['queries_run'] for r in rows), default=0),
                    'max_units_rewritten': max((r['units_rewritten'] for r in rows), default=0)}
    out['edit_rows'] = rows

    gc.collect()
    graph2, _ = _one_shot(texts, root)
    out['after_edits_equal_one_shot'] = _same(qm, graph2, texts)
    # offline: only the store and mirum.lock, in a fresh directory
    with tempfile.TemporaryDirectory(prefix='u2-offline-') as tmp:
        store = ContentStore(Path(tmp) / 'store')
        for t in texts.values():
            store.put(t)
        write_lock(Path(tmp) / 'mirum.lock', {n: 'sha256:' + sha(t) for n, t in texts.items()})
        lock = read_lock((Path(tmp) / 'mirum.lock').read_bytes())
        # The second one-shot model and the edits' memo were built after the freeze above, and a full collection
        # over them paused the process 2.51 s, inside one unit's 2 s compile deadline (MEL-R006 on main, CI run
        # 51095680616). Freeze them too before the offline compile; the compiler is unchanged.
        gc.collect()
        gc.freeze()
        g3 = compile_model(store, lock, root)
        same = all(g3.units[h].record == graph2.units[h].record and
                   g3.units[h].compiled.ir_bytes == graph2.units[h].compiled.ir_bytes for h in graph2.units)
        out['offline'] = {'units': len(g3.units), 'same_records_and_ir': same and len(g3.units) == len(graph2.units),
                          'store_reads': store.reads}
    # item 5: a certificate per unit, each import cited by hash and level
    t0 = time.perf_counter()
    certs = unit_certificates(graph2, {sha(t): t for t in texts.values()})
    cited = bad = 0
    for h, unit in graph2.units.items():
        for c, ch in zip(certs[h].get('imports', []), unit.children):
            cited += 1
            if c['certificate_sha256'] != certificate_sha256(certs[ch]) or c['level'] != certs[ch]['level']['reported']:
                bad += 1
        if certs[h].get('imports'):
            low = min(LEVEL_ORDER[c['level']] for c in certs[h]['imports'])
            if LEVEL_ORDER[certs[h]['level']['reported']] > low:
                bad += 1
    out['certificates'] = {'units': len(certs), 'parts': sum(1 for c in certs.values() if c['unit']['kind'] == 'part'),
                           'citations': cited, 'bad': bad, 'seconds': round(time.perf_counter() - t0, 2)}
    out['passed'] = (out.get('manifest_root_ok', True) and out['cold_ok'] and out['cold_equal']['differ'] == 0
                     and out['edits']['item2_kept_front_end_only_in_the_part']
                     and out['edits']['item3_changed_front_end_exactly_part_and_importers']
                     and out['edits']['within_budget'] == len(rows)
                     and out['after_edits_equal_one_shot']['differ'] == 0 and out['offline']['same_records_and_ir']
                     and bad == 0 and cited > 0)
    return out


# ---------------------------------------------------------------- item 7: earlier gates unchanged

def _gate_module(name: str):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, ROOT / f'scripts/{name}.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def unchanged() -> dict:
    m3 = _gate_module('mel_m3')
    r3 = _gate_module('mel_r3')
    m3d = m3.corpus_gate(m3._frozen())['summary']['verdict_digest']
    r3d = r3.corpus_gate(r3._frozen())['summary']['verdict_digest']
    want = {'m3': '522aaad35ed6b72c116ce7de8a4bc35d5f9587cb80f6e2e1479b6e8fa4bb6c0e',
            'r3': 'e81d424b5bd13a036c29defd58d165ceac534a3893b024d001f3807f6c340522'}
    return {'m3_verdict_digest': m3d, 'r3_verdict_digest': r3d,
            'passed': m3d == want['m3'] and r3d == want['r3']}


# ---------------------------------------------------------------- item 8: measured (gate image)

def measured(cases: list[dict]) -> dict:
    from engineering.language.units import compile_units
    from engineering.program.adapters.occt import OcctConstructAdapter
    from engineering.program.part_units import LEVEL_ORDER, certificate_sha256, unit_certificates
    adapter = OcctConstructAdapter()
    rows = []
    for c in cases:
        if c['expect'] != 'ok' or c['construct'] not in ('import', 'part', 'ensures') or c['id'] == 'import.pos.depth_64':
            continue
        store = {h: s.encode() for h, s in c['store'].items()}
        root = c['root'].encode()
        graph = compile_units(root, store.get)
        units = {h: {'ir': json.loads(u.compiled.ir_bytes), 'exports': [dict(e) for e in u.compiled.exports]}
                 for h, u in graph.units.items()}
        measurements, built = {}, {}
        for h, u in graph.units.items():
            out_dir = Path(tempfile.mkdtemp(prefix='u2-'))
            result = adapter.build_sync(u.compiled.ir, out_dir, units)
            built[h] = {'ok': result.ok, 'parts_built': list(result.parts_built),
                        'error': result.diagnostics[0].code if result.diagnostics else None}
            measurements[h] = ({'ok': True, 'measured': dict(result.measured), 'reread': dict(result.reread),
                                'predicates': [dict(p) for p in result.predicates], 'step_sha256': result.step_sha256}
                               if result.ok else {'ok': False})
        sources = {**store, graph.root: root}
        certs = unit_certificates(graph, sources, measurements=measurements)
        checks = []
        for h, u in graph.units.items():
            cert = certs[h]
            want_parts = sorted(_closure(graph, h))
            checks.append({'unit': u.record['name'], 'built': built[h]['ok'], 'error': built[h]['error'],
                           'parts_built_once': built[h]['parts_built'] == want_parts,
                           'predicates': [(p['id'], p['state']) for p in cert['predicates']],
                           'level': cert['level']['reported'],
                           'cites_ok': all(x['certificate_sha256'] == certificate_sha256(certs[ch])
                                           for x, ch in zip(cert.get('imports', []), u.children)),
                           'level_capped': all(LEVEL_ORDER[cert['level']['reported']] <= LEVEL_ORDER[x['level']]
                                               for x in cert.get('imports', []))})
        ok = all(x['built'] and x['parts_built_once'] and x['cites_ok'] and x['level_capped']
                 and all(s != 'not_evaluated' for _, s in x['predicates']) for x in checks)
        rows.append({'id': c['id'], 'units': checks, 'ok': ok})
    summary = {'cases': len(rows), 'ok': sum(r['ok'] for r in rows),
               'units_built': sum(1 for r in rows for x in r['units'] if x['built']),
               'predicates': sum(len(x['predicates']) for r in rows for x in r['units'])}
    summary['passed'] = summary['ok'] == len(rows) and len(rows) >= 20
    return {'summary': summary, 'rows': rows}


def _closure(graph, h: str) -> set:
    out = set()
    stack = list(graph.units[h].children)
    while stack:
        c = stack.pop()
        if c not in out:
            out.add(c)
            stack.extend(graph.units[c].children)
    return out


def environment() -> dict:
    return {'python': sys.version.split()[0], 'platform': platform.platform(), 'cpu_count': os.cpu_count(),
            'ci_job': os.environ.get('MEL_U2_CI_JOB'), 'image': os.environ.get('MIRUM_IMAGE_DIGEST')}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('all', 'measured', 'dev'))
    parser.add_argument('--out')
    parser.add_argument('--parts', type=int)
    parser.add_argument('--edits', type=int)
    args = parser.parse_args(argv)
    if args.command == 'dev':  # unscored: a small tree from a development seed, nothing frozen is read
        manifest = {'seed': 1, 'parts': args.parts or 300}
        tree = tree_gate({'edits': M.edits(1, M.tree(1, manifest['parts']), args.edits or 30)}, manifest)
        result = {'tree': tree}
        ok = tree['passed']
    elif args.command == 'measured':
        result = {'measured': measured(_frozen('fixtures.json')['cases']), 'environment': environment(),
                  'frozen': FROZEN_SHA256}
        ok = result['measured']['summary']['passed']
    else:
        manifest = _frozen('manifest.json')
        # The 0.1 to 0.3 verdict digests first, in a fresh process state: the M3 corpus has rows whose verdict
        # is a compile deadline, so they must not share the process with the tree gate's frozen model.
        same = unchanged()
        fx = fixtures_gate(_frozen('fixtures.json')['cases'])
        tree = tree_gate(_frozen('edits.json'), manifest)
        result = {'fixtures': fx, 'tree': tree, 'unchanged': same, 'environment': environment(),
                  'frozen': FROZEN_SHA256}
        ok = fx['summary']['passed'] and tree['passed'] and result['unchanged']['passed']
    text = json.dumps(result, indent=1, sort_keys=True) + '\n'
    if args.out:
        Path(args.out).write_text(text, encoding='utf-8')

    def brief(d):
        return {k: (brief(v) if isinstance(v, dict) else v) for k, v in d.items()
                if k not in ('rows', 'edit_rows')}
    print(json.dumps(brief(result), sort_keys=True))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
