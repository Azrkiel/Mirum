"""Reverie 0.4 (U2): part units and imports (LANGUAGE-0.4.md section 13)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from engineering.language.diagnostics import ReverieError
from engineering.language.formatter import format_source
from engineering.language.lexer import tokenize_v0_3, tokenize_v0_4
from engineering.language.parser import parse_v0_4
from engineering.language.query.engine import Engine
from engineering.language.query.units import FRONT_END, UnitModel, split_source
from engineering.language.semantic import compile_construction
from engineering.language.units import UnitError, compile_units

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import mel_u2_models as M  # noqa: E402


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


BOLT = M.bolt()
H = 'sha256:' + sha(BOLT)
STORE = {sha(BOLT): BOLT}


def _code(src: bytes, store=STORE, **kw):
    with pytest.raises(UnitError) as info:
        compile_units(src, store.get, **kw)
    d = info.value.diagnostic
    return d.code, d.span.start.line, d.span.start.column, info.value.unit


# ---------------------------------------------------------------- front end

def test_hash_token_and_keywords_are_0_4_only():
    toks, _ = tokenize_v0_4(b'language mirum "0.4"; use part b = sha256:' + b'a' * 64 + b';')
    assert [t.kind for t in toks if t.text.startswith('sha256')] == ['hash']
    assert [t.kind for t in toks if t.text in ('part', 'use')] == ['keyword', 'keyword']
    toks3, _ = tokenize_v0_3(b'language mirum "0.3"; design part { let export = 1 mm; }')
    assert [t.kind for t in toks3 if t.text in ('part', 'export')] == ['ident', 'ident']
    toks, _ = tokenize_v0_4(b'language mirum "0.4"; x sha256 : length')
    assert 'hash' not in [t.kind for t in toks]


def test_part_header_and_imports_format_to_a_fixed_point():
    src = M.importer(H, kind='part', name='mid', header='  export face = b.head_face; // kept\n')
    once = format_source(src)
    assert format_source(once.encode()) == once
    assert parse_v0_4(once.encode()) == parse_v0_4(src)
    assert '  use part b = ' + H + ';' in once and 'part mid\n  export face = b.head_face; // kept\n{' in once


def test_part_interface_ignores_step_names_and_bodies_but_not_exports():
    a = compile_construction(BOLT)
    renamed = compile_construction(BOLT.replace(b'extrude head ', b'extrude cap ').replace(b'= head.', b'= cap.')
                                   .replace(b'tool = head;', b'tool = cap;'))
    longer = compile_construction(M.bolt(length=31))
    other = compile_construction(BOLT.replace(b'export head_face = head.end_cap;', b'export head_face = head.start_cap;'))
    assert a.unit_kind == 'part' and a.interface['part'] == 'bolt'
    assert a.interface_sha256 == renamed.interface_sha256 == longer.interface_sha256
    assert other.interface_sha256 != a.interface_sha256
    assert [p.id for p in a.ir.check_plan.predicates] == ['ensures.bolt.1']
    assert a.ir.registry_version == 'mirum_operation_registry_v0_8'


def test_import_is_one_part_import_step_and_registry_v0_9():
    g = compile_units(M.importer(H), STORE.get)
    root = g.units[g.root].compiled
    step = root.ir.construction.steps[0]
    assert step.operation == 'part.import' and step.args['content_sha256'].text == sha(BOLT)
    assert step.args['interface_sha256'].text == g.units[sha(BOLT)].compiled.interface_sha256
    assert root.ir.registry_version == 'mirum_operation_registry_v0_9'
    assert g.units[g.root].record['imports'][0]['content_sha256'] == sha(BOLT)
    assert list(g.units) == [sha(BOLT), g.root]  # imports compile first


def test_designs_without_imports_keep_their_bytes():
    src = b'language mirum "0.4";\ndesign d {\n  sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 2 mm]]; }\n  extrude e { profile = s; distance = 1 mm; }\n}\n'
    c = compile_construction(src)
    assert c.ir.registry_version == 'mirum_operation_registry_v0_8' and c.imports == () and c.interface is None


# ---------------------------------------------------------------- refusals

def test_store_errors_refuse_the_whole_model():
    assert _code(M.importer('sha256:' + '1' * 64))[0] == 'MEL-C028'
    assert _code(M.importer(H), {sha(BOLT): BOLT + b' '})[0] == 'MEL-C028'
    assert _code(M.importer('"parts/bolt.mir"'))[0] == 'MEL-C029'
    assert _code(M.importer('bolt'))[0] == 'MEL-C029'
    with pytest.raises(ReverieError) as info:
        compile_construction(M.importer(H))  # no store at all
    assert info.value.diagnostic.code == 'MEL-C028'


def test_cycle_depth_and_unit_caps():
    a = M.importer('sha256:' + 'b' * 64, kind='part', name='pa', header='  export f = plate.end_cap;\n')
    b = M.importer('sha256:' + 'a' * 64, kind='part', name='pb', header='  export f = plate.end_cap;\n')
    code, *_ = _code(a, {'a' * 64: a, 'b' * 64: b}, verify=False)
    assert code == 'MEL-C030'
    store, top = {}, None
    for k in range(65):
        src = M.importer(top, kind='part', name=f'q{k}', header='  export f = plate.end_cap;\n') if top else M.bolt(name=f'q{k}')
        store[sha(src)] = src
        top = 'sha256:' + sha(src)
    assert _code(M.importer(top), store)[:3] == ('MEL-R009', 3, 16)
    assert compile_units(M.importer(top), store.get, max_depth=65).units
    assert _code(M.importer(top), store, max_units=10)[0] == 'MEL-R010'


def test_imported_steps_are_invisible():
    assert _code(M.importer(H, '  fillet f { target = out; edges = [b.shank]; radius = 1 mm; }\n'))[0] == 'MEL-C031'
    assert _code(M.importer(H, '  fillet f { target = out; edges = [b.head.end_edges]; radius = 1 mm; }\n'))[0] == 'MEL-C031'
    assert _code(M.importer(H, '  name t = b.tip;\n'))[0] == 'MEL-C031'
    g = compile_units(M.importer(H, extra='  let tip = b.tip;\n'), STORE.get)
    assert g.units[g.root].compiled.ir.output == 'out'


def test_part_rules():
    assert _code(M.importer('sha256:' + sha(M.importer(H))), {**STORE, sha(M.importer(H)): M.importer(H)})[0] == 'MEL-C032'
    with pytest.raises(ReverieError) as info:
        compile_construction(BOLT.replace(b'{\n  sketch s', b'{\n  require { mass_max = 1 kg; }\n  sketch s'))
    assert info.value.diagnostic.code == 'MEL-C032'
    with pytest.raises(ReverieError) as info:
        parse_v0_4(M.importer(H).replace(b'  use part b = ' + H.encode() + b';\n', b'').replace(
            b'  extrude plate', b'  use part b = ' + H.encode() + b';\n  extrude plate'))
    assert info.value.diagnostic.code == 'MEL-P004'


# ---------------------------------------------------------------- query compiler

def _small_model():
    model = M.tree(3, 40)
    texts = M.sources(model)
    qm = UnitModel()
    for n in model['order']:
        qm.set_unit(n, texts[n], model['units'][n]['links'])
    return model, texts, qm


def test_query_model_equals_one_shot_and_hash_path_stays_out_of_the_front_end():
    model, texts, qm = _small_model()
    assert qm.model('model')['ok']
    g = compile_units(texts['model'], {sha(t): t for t in texts.values()}.get)
    for n, t in texts.items():
        assert qm.link(n)['ir'] == g.units[sha(t)].compiled.ir_bytes.decode() and qm.link(n)['record'] == g.units[sha(t)].record
    leaf = next(n for n in model['order'] if not model['units'][n]['links'] and n != 'model')
    parents = [n for n, u in model['units'].items() if leaf in u['links']]
    for change, value in (('distance', 59), ('export', 'start_cap')):
        old = dict(texts)
        changed_iface = M.apply_edit(model, {'unit': leaf, 'change': change, 'value': value})
        texts[leaf] = M.part_source(leaf, model['units'][leaf]['spec'], [])
        todo = [leaf]
        seen = set()
        while todo:
            n = todo.pop()
            for p, u in model['units'].items():
                if n in u['links'] and p not in seen:
                    seen.add(p)
                    todo.append(p)
        for p in sorted(seen, key=lambda x: model['order'].index(x)):
            for c in model['units'][p]['links']:
                texts[p] = texts[p].replace(sha(old[c]).encode(), sha(texts[c]).encode())
        qm.engine.trace = []
        for n in {leaf} | seen:
            qm.set_text(n, texts[n])
        assert qm.model('model')['ok']
        front = {k for q, k in qm.engine.trace if q in FRONT_END}
        assert front == ({leaf} | set(parents) if changed_iface else {leaf}), change
        qm.engine.trace = None
    g = compile_units(texts['model'], {sha(t): t for t in texts.values()}.get)
    assert all(qm.link(n)['ir'] == g.units[sha(t)].compiled.ir_bytes.decode() for n, t in texts.items())


def test_push_engine_gives_the_pull_engines_results():
    for push in (False, True):
        e = Engine(push=push)

        @e.query('double')
        def double(ctx, key):
            return int(ctx.input(key)) * 2

        @e.query('total')
        def total(ctx, _):
            return sum(ctx.read('double', k) for k in ('a', 'b'))
        e.set_input('a', b'1')
        e.set_input('b', b'2')
        assert e.get('total', '') == 6
        e.set_input('a', b'5')
        assert e.get('total', '') == 14
        e.set_input('b', b'2')
        assert e.get('total', '') == 14


def test_split_source_zeroes_only_import_hashes():
    body, hashes = split_source(M.importer(H))
    assert hashes == [sha(BOLT)] and b'sha256:' + b'0' * 64 in body and len(body) == len(M.importer(H))


# ---------------------------------------------------------------- store, lock, certificates

def test_offline_compile_from_store_and_lock(tmp_path):
    from engineering.program.content_store import ContentStore
    from engineering.program.part_units import compile_model, read_lock, write_lock
    root = M.importer(H)
    store = ContentStore(tmp_path / 'store')
    store.put(BOLT)
    store.put(root)
    write_lock(tmp_path / 'mirum.lock', {'bolt': H, 'bracket': 'sha256:' + sha(root)})
    lock = read_lock((tmp_path / 'mirum.lock').read_bytes())
    g = compile_model(store, lock, 'bracket')
    assert g.units[g.root].record == compile_units(root, STORE.get).units[g.root].record
    with pytest.raises(ValueError):
        read_lock(b'{"schema_version": "mirum_lock_v0_1", "units": {"bolt": "parts/bolt.mir"}}')
    (tmp_path / 'store' / sha(BOLT)[:2] / sha(BOLT)[2:]).write_bytes(BOLT + b' ')
    with pytest.raises(UnitError) as info:
        compile_model(store, lock, 'bracket')
    assert info.value.diagnostic.code == 'MEL-C028' and 'does not hash' in info.value.diagnostic.message


def test_certificates_cite_imports_by_hash():
    from engineering.program.part_units import certificate_sha256, unit_certificates
    mid = M.importer(H, kind='part', name='mid', header='  export face = b.head_face;\n')
    root = M.importer('sha256:' + sha(mid))
    store = {**STORE, sha(mid): mid}
    g = compile_units(root, store.get)
    certs = unit_certificates(g, {**store, g.root: root})
    cited = certs[g.root]['imports'][0]
    assert cited['content_sha256'] == sha(mid) and cited['certificate_sha256'] == certificate_sha256(certs[sha(mid)])
    assert cited['verified'] is False and cited['ensures_relied_on'] is False  # unbuilt, and no rechecker verdict
    assert certs[sha(BOLT)]['unit']['kind'] == 'part'


def _maps(root, store):
    from engineering.program.source_map import source_map
    return {sha(s): source_map(s) for s in [*store.values(), root]}


def test_rechecker_agrees_on_parts_and_imports():
    import mirum_recheck
    from engineering.program.part_units import unit_certificates
    mid = M.importer(H, kind='part', name='mid', header='  export face = b.head_face;\n')
    root = M.importer('sha256:' + sha(mid))
    store = {**STORE, sha(mid): mid}
    g = compile_units(root, store.get)
    sources = {**store, g.root: root}
    certs = unit_certificates(g, sources)
    res = mirum_recheck.recheck_units(_maps(root, store), g.root, certificates=certs, sources=sources,
                                      ir_bytes={h: u.compiled.ir_bytes for h, u in g.units.items()})
    assert all(res[h]['agree'] for h in g.units), {h: res[h].get('differences') for h in g.units}
    assert res[g.root]['unit']['imports'][0]['content_sha256'] == sha(mid)
    assert res[sha(BOLT)]['unit']['interface_sha256'] == g.units[sha(BOLT)].compiled.interface_sha256


def test_rechecker_catches_a_changed_interface_hash_and_refuses_like_the_compiler():
    import mirum_recheck
    g = compile_units(M.importer(H), STORE.get)
    ir = json.loads(g.units[g.root].compiled.ir_bytes)
    ir['construction']['steps'][0]['args']['interface_sha256']['text'] = 'f' * 64
    irb = {h: u.compiled.ir_bytes for h, u in g.units.items()}
    irb[g.root] = json.dumps(ir, sort_keys=True, separators=(',', ':')).encode()
    res = mirum_recheck.recheck_units(_maps(M.importer(H), STORE), g.root, ir_bytes=irb)
    assert not res[g.root]['agree'] and res[sha(BOLT)]['agree']
    bad = M.importer(H, '  fillet f { target = out; edges = [b.shank]; radius = 1 mm; }\n')
    res = mirum_recheck.recheck_units(_maps(bad, STORE), sha(bad), ir_bytes={sha(BOLT): compile_construction(BOLT).ir_bytes})
    assert res[sha(bad)]['decision']['rechecker_code'] == 'MEL-C031'


def test_rechecker_refuses_a_store_entry_that_does_not_hash_to_its_name():
    import mirum_recheck
    from engineering.program.source_map import source_map
    root = M.importer(H)
    maps = {sha(root): source_map(root), sha(BOLT): source_map(BOLT + b' ')}
    res = mirum_recheck.recheck_units(maps, sha(root))
    assert res[sha(root)]['decision']['rechecker_code'] == 'MEL-C028'


def test_ir_validator_ties_part_import_to_registry_v0_9():
    from engineering.program.ir_v0_2 import ProgramIRV0_2
    g = compile_units(M.importer(H), STORE.get)
    record = json.loads(g.units[g.root].compiled.ir_bytes)
    record['registry_version'] = 'mirum_operation_registry_v0_8'
    with pytest.raises(ValueError, match='registry v0_9'):
        ProgramIRV0_2.model_validate(record, strict=False)


def test_worker_builds_each_import_once():
    if importlib.util.find_spec('OCP') is None:
        pytest.skip('OCP is not installed here; the gate image builds every fixture (mel-u2-measured)')
    import tempfile
    from engineering.program.adapters import _occt_construct_worker as W
    root = M.importer(H, '  fillet f { target = out; edges = [b.rim]; radius = 1 mm; }\n')
    g = compile_units(root, STORE.get)
    units = {h: {'ir': json.loads(u.compiled.ir_bytes), 'exports': [dict(e) for e in u.compiled.exports]}
             for h, u in g.units.items()}
    r = W.run_request({'ir': units[g.root]['ir'], 'out_dir': tempfile.mkdtemp(), 'units': units})
    assert r['ok'] and r['parts_built'] == [sha(BOLT)]


def test_frozen_inputs_match_their_hashes():
    import mel_u2
    import mel_u2r
    for name, want in mel_u2.FROZEN_SHA256.items():
        assert want is not None and sha((M.FROZEN / name).read_bytes()) == want, name
    assert sha(mel_u2r.TAMPERS.read_bytes()) == mel_u2r.TAMPERS_SHA256
