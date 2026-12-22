"""MEL 0.4 (U2.R) gate: the independent rechecker covers parts and imports.

    PYTHONPATH=.:backend python scripts/mel_u2r.py freeze                  (writes the tamper set, once)
    PYTHONPATH=.:backend python scripts/mel_u2r.py all --out U2R-gate.json  (pure)
    PYTHONPATH=.:backend python scripts/mel_u2r.py measured --out U2R-measured.json  (gate image: OCCT)

Inputs: U2's frozen fixtures and 10,000-part tree (scripts/mel_u2.py), and a frozen set of seeded tampers.
Items:
 1. Every unit of every positive fixture: the rechecker, from the source maps alone and its own summaries of
    each import, agrees with the compiler's IR, obligations, interface hash, cited imports and certificate.
 2. Every negative fixture: the rechecker refuses the unit the compiler refuses, with the same code. (The cycle
    fixture's stand-in hashes do not hash to their names, so the rechecker refuses it as MEL-C028; recorded.)
 3. Every unit of the 10,000-part tree: agreement as in item 1.
 4. Seeded tampers of the compiler's records (IR, certificate, unit, imports, levels): every one is caught.
 5. (gate image) Built parts: the rechecker agrees with each measured certificate; an import counts as verified
    only then, so an importer relies on its ensures; no level above the lowest import's.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import platform
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import mel_u2 as U  # noqa: E402
import mel_u2_models as M  # noqa: E402

TAMPERS = ROOT / 'backend/tests/fixtures/mel_scale/u2r/tampers.json'
TAMPERS_SHA256 = '7870730c1edfae923819f9759c4f546a70c786f8dbe8fc94bc7ed4219194c338'  # written by `freeze`, before the first scored run


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _model(case: dict):
    """(graph or None, the compiler's error code or None, sources by hash, source maps by hash, root hash)."""
    from engineering.language.diagnostics import MelError
    from engineering.language.units import compile_units
    from engineering.program.source_map import source_map
    store = {h: s.encode() for h, s in case['store'].items()}
    root = case['root'].encode()
    graph = code = unit = None
    try:
        graph = compile_units(root, store.get, verify=case['verify'])
    except MelError as exc:
        code = exc.diagnostic.code
        unit = getattr(exc, 'unit', None)
    sources = {**store, sha(root): root}
    maps = {}
    for h, s in sources.items():
        try:
            maps[h] = source_map(s)
        except MelError:
            pass
    return graph, code, unit, sources, maps, sha(root)


def _compiled_parts(sources: dict) -> dict:
    """content hash -> IR bytes of each store entry that compiles as a model of its own (for a refused root)."""
    from engineering.language.diagnostics import MelError
    from engineering.language.units import compile_units
    out = {}
    for h, s in sources.items():
        try:
            g = compile_units(s, sources.get)
        except MelError:
            continue
        for k, u in g.units.items():
            out[k] = u.compiled.ir_bytes
    return out


def _recheck(graph, sources: dict, maps: dict, measurements=None) -> tuple[dict, dict]:
    import mirum_recheck
    from engineering.program.part_units import unit_certificates
    certs = unit_certificates(graph, sources, measurements=measurements)
    irb = {h: u.compiled.ir_bytes for h, u in graph.units.items()}
    res = mirum_recheck.recheck_units(maps, graph.root, ir_bytes=irb, certificates=certs, sources=sources,
                                      measurements=measurements)
    return certs, res


def fixtures_gate(cases: list[dict]) -> dict:
    import mirum_recheck
    rows = []
    for c in cases:
        graph, code, unit, sources, maps, root = _model(c)
        row = {'id': c['id'], 'expect': c['expect']}
        if graph is not None:
            _, res = _recheck(graph, sources, maps)
            bad = [h[:12] for h in graph.units if not res.get(h, {}).get('agree')]
            row.update(units=len(graph.units), disagree=bad, ok=not bad and len(res) == len(graph.units))
        else:
            where = unit or root
            if where not in maps:  # a lexical or syntax refusal: the parser is in the trusted base, so the
                row.update(compiler=code, rechecker=None, ok=True,  # rechecker starts from its source map
                           note='not applicable: refused by the trusted parser, no source map to recheck')
                rows.append(row)
                continue
            res = mirum_recheck.recheck_units(maps, root, ir_bytes=_compiled_parts(sources), sources=sources)
            stand_in = c['id'] == 'import.neg.cycle'
            r = res.get(root if stand_in else where, {})
            got = r.get('decision', {}).get('rechecker_code') or r.get('refused_import')
            row.update(compiler=code, rechecker=got, unit_is_root=where == root)
            row['ok'] = got == code or (stand_in and got == 'MEL-C028')
            if stand_in:
                row['note'] = ('stand-in hashes do not hash to their names: the rechecker refuses the root\'s '
                               'import as MEL-C028')
        rows.append(row)
    pos = [r for r in rows if r['expect'] == 'ok']
    neg = [r for r in rows if r['expect'] != 'ok']
    summary = {'positive': len(pos), 'positive_agree': sum(r['ok'] for r in pos),
               'units_agree': sum(r['units'] for r in pos if r['ok']), 'negative': len(neg),
               'negative_same_code': sum(r['ok'] for r in neg if 'not applicable' not in r.get('note', '')),
               'negative_parser_refusals': sum(1 for r in neg if 'not applicable' in r.get('note', ''))}
    summary['passed'] = summary['positive_agree'] == len(pos) and \
        summary['negative_same_code'] + summary['negative_parser_refusals'] == len(neg)
    return {'summary': summary, 'rows': rows}


def tree_gate(manifest: dict) -> dict:
    import gc
    model = M.tree(manifest['seed'], manifest['parts'])
    texts = M.sources(model)
    from engineering.language.units import compile_units
    from engineering.program.source_map import source_map
    sources = {sha(t): t for t in texts.values()}
    graph = compile_units(texts[model['root']], sources.get)
    gc.collect()
    gc.freeze()
    maps = {h: source_map(t) for h, t in sources.items()}
    _, res = _recheck(graph, sources, maps)
    bad = [h for h in graph.units if not res.get(h, {}).get('agree')]
    out = {'units': len(graph.units), 'agree': len(graph.units) - len(bad), 'first_disagreements': bad[:3],
           'manifest_root_ok': sha(texts[model['root']]) == manifest['root_sha256']}
    out['passed'] = not bad and out['manifest_root_ok']
    return out


# ---------------------------------------------------------------- seeded tampers

TAMPER_KINDS = [
    ('ir.import.content_sha256', 'the importer IR names another content hash'),
    ('ir.import.interface_sha256', 'the importer IR names another interface hash'),
    ('ir.import.part', 'the importer IR names another part'),
    ('ir.registry', 'registry v0_8 for a unit that imports'),
    ('cert.unit.interface_sha256', "a part certificate's interface hash"),
    ('cert.unit.kind', 'a part certified as a design'),
    ('cert.imports.drop', 'an importer certificate drops a citation'),
    ('cert.imports.content_sha256', 'an importer cites another content hash'),
    ('cert.imports.interface_sha256', 'an importer cites another interface hash'),
    ('cert.level.raised', "an importer's level above its import's"),
    ('cert.obligation.linear', "an import's linear obligation removed"),
    ('cert.predicate.dropped', "a part's ensures predicate removed"),
]
TAMPER_CASES = ['import.pos.union', 'import.pos.chain', 'import.pos.two_imports', 'import.pos.shared',
                'import.pos.part_importer', 'import.pos.fillet_export']


def freeze(_args=None) -> int:
    rows = [{'case': c, 'kind': k, 'what': w} for c in TAMPER_CASES for k, w in TAMPER_KINDS]
    TAMPERS.parent.mkdir(parents=True, exist_ok=True)
    TAMPERS.write_text(json.dumps({'tampers': rows}, indent=1, sort_keys=True) + '\n')
    print('tampers.json', sha(TAMPERS.read_bytes()), len(rows))
    return 0


def _apply(kind: str, graph, certs: dict, irb: dict) -> bool:
    """Tamper the compiler's records in place; False when this case has nothing of this kind."""
    importer = next((h for h, u in graph.units.items() if u.compiled.imports), None)
    part = next((h for h, u in graph.units.items() if u.compiled.unit_kind == 'part'), None)
    if kind.startswith('ir.'):
        if importer is None:
            return False
        ir = json.loads(irb[importer])
        step = next(s for s in ir['construction']['steps'] if s['operation'] == 'part.import')
        if kind == 'ir.registry':
            ir['registry_version'] = 'mirum_operation_registry_v0_8'
        else:
            key = kind.split('.')[-1]
            step['args'][key]['text'] = 'f' * 64 if key != 'part' else 'other'
        irb[importer] = json.dumps(ir, sort_keys=True, separators=(',', ':')).encode()
        return True
    if kind.startswith('cert.unit.'):
        if part is None:
            return False
        certs[part]['unit'][kind.split('.')[-1]] = 'f' * 64 if kind.endswith('sha256') else 'design'
        return True
    if kind.startswith('cert.imports.') or kind == 'cert.level.raised' or kind == 'cert.obligation.linear':
        if importer is None:
            return False
        cert = certs[importer]
        if kind == 'cert.imports.drop':
            cert['imports'] = cert['imports'][1:]
        elif kind == 'cert.level.raised':
            cert['level'] = {'reported': 'L2', 'blocked_by': None, 'gates': False}
        elif kind == 'cert.obligation.linear':
            name = graph.units[importer].compiled.imports[0]['name']
            cert['obligations'] = [o for o in cert['obligations'] if o['id'] != f'design.linear.{name}']
        else:
            cert['imports'][0][kind.split('.')[-1]] = 'f' * 64
        return True
    if kind == 'cert.predicate.dropped':
        if part is None or not certs[part]['predicates']:
            return False
        certs[part]['predicates'] = certs[part]['predicates'][1:]
        return True
    raise ValueError(kind)


def tamper_gate(cases: list[dict], tampers: list[dict]) -> dict:
    import mirum_recheck
    by_id = {c['id']: c for c in cases}
    rows = []
    for t in tampers:
        graph, _, _, sources, maps, _ = _model(by_id[t['case']])
        certs, _ = _recheck(graph, sources, maps)
        irb = {h: u.compiled.ir_bytes for h, u in graph.units.items()}
        certs = copy.deepcopy(certs)
        applicable = _apply(t['kind'], graph, certs, irb)
        if not applicable:
            rows.append({**t, 'applicable': False, 'caught': None})
            continue
        res = mirum_recheck.recheck_units(maps, graph.root, ir_bytes=irb, certificates=certs, sources=sources)
        caught = [h[:12] for h in graph.units if not res.get(h, {}).get('agree')]
        rows.append({**t, 'applicable': True, 'caught': bool(caught), 'units': caught})
    used = [r for r in rows if r['applicable']]
    summary = {'tampers': len(rows), 'applicable': len(used), 'caught': sum(r['caught'] for r in used),
               'kinds_applied': len({r['kind'] for r in used})}
    summary['passed'] = summary['caught'] == len(used) and summary['kinds_applied'] == len(TAMPER_KINDS)
    return {'summary': summary, 'rows': rows}


# ---------------------------------------------------------------- measured (gate image)

def measured(cases: list[dict]) -> dict:
    from engineering.program.adapters.occt import OcctConstructAdapter
    from engineering.program.part_units import LEVEL_ORDER, unit_certificates
    import mirum_recheck
    adapter = OcctConstructAdapter()
    rows = []
    for c in cases:
        if c['expect'] != 'ok' or c['construct'] not in ('import', 'part', 'ensures') or c['id'] == 'import.pos.depth_64':
            continue
        graph, _, _, sources, maps, _ = _model(c)
        units = {h: {'ir': json.loads(u.compiled.ir_bytes), 'exports': [dict(e) for e in u.compiled.exports]}
                 for h, u in graph.units.items()}
        meas = {}
        for h, u in graph.units.items():
            r = adapter.build_sync(u.compiled.ir, Path(tempfile.mkdtemp(prefix='u2r-')), units)
            meas[h] = ({'ok': True, 'measured': dict(r.measured), 'reread': dict(r.reread),
                        'predicates': [dict(p) for p in r.predicates], 'step_sha256': r.step_sha256}
                       if r.ok else {'ok': False})
        irb = {h: u.compiled.ir_bytes for h, u in graph.units.items()}
        first = unit_certificates(graph, sources, measurements=meas)
        res = mirum_recheck.recheck_units(maps, graph.root, ir_bytes=irb, certificates=first, sources=sources,
                                          measurements=meas)
        agreed = {h: bool(res.get(h, {}).get('agree')) for h in graph.units}
        certs = unit_certificates(graph, sources, measurements=meas, rechecked=agreed)
        checks = []
        for h, u in graph.units.items():
            cert = certs[h]
            cited = cert.get('imports', [])
            checks.append({'unit': u.record['name'], 'built': meas[h]['ok'], 'agree': agreed[h],
                           'level': cert['level']['reported'], 'rechecker_level': res[h]['level']['reported'],
                           'imports_verified': [x['verified'] for x in cited],
                           'relied_on': [x['ensures_relied_on'] for x in cited],
                           'capped': all(LEVEL_ORDER[cert['level']['reported']] <= LEVEL_ORDER[x['level']] for x in cited)})
        ok = all(x['built'] and x['agree'] and x['capped'] for x in checks)
        rows.append({'id': c['id'], 'units': checks, 'ok': ok})
    summary = {'cases': len(rows), 'ok': sum(r['ok'] for r in rows),
               'units': sum(len(r['units']) for r in rows),
               'agree': sum(x['agree'] for r in rows for x in r['units']),
               'imports_verified': sum(v for r in rows for x in r['units'] for v in x['imports_verified']),
               'imports_cited': sum(len(x['imports_verified']) for r in rows for x in r['units'])}
    summary['passed'] = summary['ok'] == len(rows) and len(rows) >= 20 and summary['imports_verified'] > 0
    return {'summary': summary, 'rows': rows}


def environment() -> dict:
    return {'python': sys.version.split()[0], 'platform': platform.platform(), 'cpu_count': os.cpu_count(),
            'ci_job': os.environ.get('MEL_U2R_CI_JOB'), 'image': os.environ.get('MIRUM_IMAGE_DIGEST')}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('freeze', 'all', 'measured'))
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        return freeze(args)
    data = TAMPERS.read_bytes()
    if TAMPERS_SHA256 is not None and sha(data) != TAMPERS_SHA256:
        raise SystemExit('tampers.json does not match its frozen SHA-256')
    cases = U._frozen('fixtures.json')['cases']
    if args.command == 'measured':
        result = {'measured': measured(cases), 'environment': environment()}
        ok = result['measured']['summary']['passed']
    else:
        result = {'fixtures': fixtures_gate(cases), 'tree': tree_gate(U._frozen('manifest.json')),
                  'tampers': tamper_gate(cases, json.loads(data)['tampers']), 'environment': environment(),
                  'frozen': {**U.FROZEN_SHA256, 'tampers.json': TAMPERS_SHA256}}
        ok = all(result[k]['summary']['passed'] if 'summary' in result[k] else result[k]['passed']
                 for k in ('fixtures', 'tree', 'tampers'))
    text = json.dumps(result, indent=1, sort_keys=True) + '\n'
    if args.out:
        Path(args.out).write_text(text, encoding='utf-8')

    def brief(d):
        return {k: (brief(v) if isinstance(v, dict) else v) for k, v in d.items() if k != 'rows'}
    print(json.dumps(brief(result), sort_keys=True))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
