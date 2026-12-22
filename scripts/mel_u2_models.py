"""MEL 0.4 (U2): generated part-import models, their edit sets and the construct fixtures.

- ``tree(seed, parts)``: a model of ``parts`` part units and one root design. Parts form a tree with fan-out up to
  10 (about four levels for 10,000 parts); one internal part in twenty also imports a leaf from another branch, so
  the graph is a DAG with shared parts. Each part extrudes one rectangular block, unions it with every part it
  imports, exports two selectors of its block and, one in four, states an ``ensures measured`` clause.
- ``edits(seed, model, count)``: single-unit edits, about 60% inside a part (a block's distance: the interface is
  kept), 20% to an export and 20% to a clause limit (the interface changes).
- ``fixtures()``: at least ten positive and ten negative cases for each new construct (part, export, import and a
  part's ensures measured), the gate's named negatives among them.

Everything is a pure function of the seed. ``freeze`` writes the tree's manifest, the edits and the fixtures to
``backend/tests/fixtures/mel_scale/u2/`` with their SHA-256 before the first scored run.

    PYTHONPATH=.:backend python scripts/mel_u2_models.py freeze
"""
from __future__ import annotations

import hashlib
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / 'backend/tests/fixtures/mel_scale/u2'
SEED = 20261226
PARTS = 10_000
EDIT_COUNT = 100
FANOUT = 10


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rect(x: int, y: int, w: int, z: int) -> str:
    return (f'[["start", {x} mm, {y} mm], ["line", "du", {w} mm, "horizontal"], ["line", "vertical", "dv", {w} mm], '
            f'["line", "horizontal", "u", {x} mm], ["close"]]')


def part_source(name: str, spec: dict, child_hashes: list[str], kind: str = 'part') -> bytes:
    lines = ['language mirum "0.4";']
    if kind == 'part':
        lines.append(f'part {name}')
        lines.append(f'  export top = body.{spec["top"]};')
        lines.append('  export rim = body.end_edges;')
        if spec.get('limit') is not None:
            lines.append(f'  ensures measured extent_z(body) <= {spec["limit"]} mm;')
        lines.append('{')
    else:
        lines.append(f'design {name} {{')
    for k, h in enumerate(child_hashes):
        lines.append(f'  use part c{k} = sha256:{h};')
    lines.append(f'  sketch s {{ plane = "XY"; offset = {spec["z"]} mm; profile = {_rect(spec["x"], spec["y"], spec["w"], spec["z"])}; }}')
    lines.append(f'  extrude body {{ profile = s; distance = {spec["d"]} mm; }}')
    last = 'body'
    for k in range(len(child_hashes)):
        lines.append(f'  boolean u{k} {{ operation = "union"; target = {last}; tool = c{k}; }}')
        last = f'u{k}'
    lines.append('}')
    return ('\n'.join(lines) + '\n').encode('ascii')


def tree(seed: int = SEED, parts: int = PARTS) -> dict:
    """{'root', 'units': {name: {'spec', 'links'}}, 'order': names, imports before importers}."""
    rng = random.Random(seed)
    names = [f'p{i:05d}' for i in range(parts)]
    links: dict[str, list[str]] = {n: [] for n in names}
    # breadth-first tree: part i's children are the next unassigned parts, up to FANOUT each
    nxt = 1
    top = []
    for i in range(min(FANOUT, parts)):
        top.append(names[i])
    nxt = len(top)
    queue = list(top)
    while nxt < parts and queue:
        parent = queue.pop(0)
        k = rng.randint(2, FANOUT)
        for _ in range(k):
            if nxt >= parts:
                break
            links[parent].append(names[nxt])
            queue.append(names[nxt])
            nxt += 1
    leaves = [n for n in names if not links[n]]
    for n in names:
        if links[n] and rng.random() < 0.05:  # a shared leaf from elsewhere
            extra = rng.choice(leaves)
            if extra not in links[n] and int(extra[1:]) > int(n[1:]):
                links[n].append(extra)
    units = {}
    for n in names:
        units[n] = {'spec': {'x': rng.randint(-500, 500), 'y': rng.randint(-500, 500), 'w': rng.randint(5, 40),
                             'z': rng.randint(0, 200), 'd': rng.randint(3, 60),
                             'top': 'end_cap', 'limit': rng.randint(400, 900) if rng.random() < 0.25 else None},
                    'links': links[n]}
    units['model'] = {'spec': {'x': 0, 'y': 0, 'w': 50, 'z': 0, 'd': 5, 'top': 'end_cap', 'limit': None},
                      'links': top, 'kind': 'design'}
    order = []
    seen = set()

    def visit(n):  # post-order: imports first
        if n in seen:
            return
        seen.add(n)
        for c in units[n]['links']:
            visit(c)
        order.append(n)
    sys.setrecursionlimit(10_000)
    visit('model')
    return {'root': 'model', 'units': units, 'order': order}


def sources(model: dict) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for n in model['order']:
        u = model['units'][n]
        out[n] = part_source(n, u['spec'], [sha(out[c]) for c in u['links']], u.get('kind', 'part'))
    return out


def edits(seed: int, model: dict, count: int = EDIT_COUNT) -> list[dict]:
    """Each edit names a part and a change: ``distance`` (interface kept), ``export`` or ``limit`` (changed).
    Edits apply in order and every one changes its part: the generator tracks the specs as it goes."""
    import copy
    rng = random.Random(seed * 7 + 1)
    specs = {n: copy.deepcopy(u['spec']) for n, u in model['units'].items()}
    parts = [n for n in model['order'] if n != model['root']]
    limited = [p for p in parts if specs[p]['limit'] is not None]
    out = []
    for _ in range(count):
        roll = rng.random()
        if roll < 0.6:
            n = rng.choice(parts)
            value = rng.choice([v for v in range(3, 61) if v != specs[n]['d']])
            out.append({'unit': n, 'change': 'distance', 'value': value})
            specs[n]['d'] = value
        elif roll < 0.8:
            n = rng.choice(parts)
            value = 'start_cap' if specs[n]['top'] == 'end_cap' else 'end_cap'
            out.append({'unit': n, 'change': 'export', 'value': value})
            specs[n]['top'] = value
        else:
            n = rng.choice(limited)
            value = rng.choice([v for v in range(400, 901) if v != specs[n]['limit']])
            out.append({'unit': n, 'change': 'limit', 'value': value})
            specs[n]['limit'] = value
    return out


def apply_edit(model: dict, edit: dict) -> bool:
    """Apply one edit to the model's specs; returns whether the part's interface changes."""
    spec = model['units'][edit['unit']]['spec']
    if edit['change'] == 'distance':
        spec['d'] = edit['value']
        return False
    if edit['change'] == 'export':
        changed = spec['top'] != edit['value']
        spec['top'] = edit['value']
        return changed
    changed = spec['limit'] != edit['value']
    spec['limit'] = edit['value']
    return changed


# ---------------------------------------------------------------- construct fixtures

BOLT = '''language mirum "0.4";
part {name}
  export head_face = head.end_cap;
  export rim = head.end_edges;
  export tip = [0 mm, 0 mm, {tip} mm];
  ensures measured volume(out) <= {vol} mm * 1 mm * 1 mm;
{{
  sketch s {{ plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, {r} mm]]; }}
  extrude shank {{ profile = s; distance = {len} mm; }}
  sketch h {{ plane = "XY"; offset = {len} mm; profile = {head}; }}
  extrude head {{ profile = h; distance = 5 mm; }}
  boolean out {{ operation = "union"; target = shank; tool = head; }}
}}
'''


def _square(c: int) -> str:
    return _rect(-c, -c, 2 * c, 0)


def bolt(name='bolt', r=4, length=30, c=7, tip='2.5', vol=20000) -> bytes:
    return BOLT.format(name=name, r=r, len=length, head=_square(c), tip=tip, vol=vol).encode('ascii')


def importer(target: str, body: str = '', name='bracket', kind='design', header='', extra='') -> bytes:
    head = f'part {name}\n{header}{{' if kind == 'part' else f'design {name} {{'
    return (f'language mirum "0.4";\n{head}\n  use part b = {target};\n{extra}'
            '  sketch s { plane = "XY"; offset = 0 mm; profile = ' + _square(20) + '; }\n'
            '  extrude plate { profile = s; distance = 8 mm; }\n'
            '  boolean out { operation = "union"; target = plate; tool = b; }\n' + body + '}\n').encode('ascii')


def fixtures() -> list[dict]:
    """Each case: {'id', 'construct', 'expect': 'ok' | code, 'root': source, 'store': {hash: source},
    'verify': bool}; negatives also get 'line' and 'column' (recorded at freeze from the compiler)."""
    cases: list[dict] = []

    def add(cid, construct, root: bytes, store: list[bytes] = (), expect='ok', verify=True, raw_store=None):
        st = {sha(s): s.decode('ascii') for s in store}
        if raw_store:
            st.update(raw_store)
        cases.append({'id': cid, 'construct': construct, 'expect': expect, 'root': root.decode('ascii'),
                      'store': st, 'verify': verify})

    # ---- part: positives (a part compiles on its own; it can be imported)
    for k in range(10):
        b = bolt(name=f'bolt_{k}', r=3 + k % 3, length=20 + 2 * k, c=6 + k % 4)
        add(f'part.pos.{k}', 'part', b)
    # ---- part: negatives
    add('part.neg.require', 'part', bolt().replace(b'{\n  sketch s', b'{\n  require { mass_max = 1 kg; }\n  sketch s'),
        expect='MEL-C032')
    add('part.neg.last_set', 'part', bolt().replace(b'  boolean out { operation = "union"; target = shank; tool = head; }\n',
        b'  boolean out { operation = "union"; target = shank; tool = head; }\n  pattern ps { target = out; '
        b'arrangement = "linear"; count = 2; direction = "X"; spacing = 50 mm; }\n'), expect='MEL-C032')
    add('part.neg.import_design', 'part', importer('sha256:' + sha(importer('sha256:' + sha(bolt())))),
        [importer('sha256:' + sha(bolt())), bolt()], expect='MEL-C032')
    add('part.neg.no_steps', 'part', b'language mirum "0.4";\npart empty\n{\n}\n', expect='MEL-C020')
    add('part.neg.args', 'part', b'language mirum "0.4";\npart p(x: length) {\n}\n', expect='MEL-P004')
    add('part.neg.v03', 'part', bolt().replace(b'"0.4"', b'"0.3"').replace(b'  ensures measured volume(out) <= 20000 mm * 1 mm * 1 mm;\n', b''),
        expect='MEL-P004')
    add('part.neg.requires_clause', 'part', bolt().replace(b'  ensures measured volume', b'  requires 1 mm < 2 mm;\n  ensures measured volume'),
        expect='MEL-P004')
    add('part.neg.value_clause', 'part', bolt().replace(b'  ensures measured volume', b'  ensures value 1 mm < 2 mm;\n  ensures measured volume'),
        expect='MEL-P004')
    add('part.neg.name', 'part', bolt(name='Bolt'), expect='MEL-S010')
    add('part.neg.second_solid', 'part', bolt().replace(b'  boolean out {', b'  extrude extra { profile = h; distance = 1 mm; }\n'
        b'  boolean out {'), expect='MEL-C023')

    # ---- export: positives
    exports = ['head.end_cap', 'head.start_cap', 'head.end_edges', 'head.side_1', 'head.side_edges', 'shank.start_cap',
               'shank.side_1', 'head.end_edge_1', 'head.side_edge_2', 'shank.end_cap']
    for k, sel in enumerate(exports):
        add(f'export.pos.{k}', 'export', bolt().replace(b'export head_face = head.end_cap;',
                                                         f'export e{k} = {sel};'.encode()))
    # ---- export: negatives
    neg_exports = [('whole_step', 'export x = head;', 'MEL-C009'), ('no_selector', 'export x = head.top;', 'MEL-C008'),
                   ('unknown_step', 'export x = nope.end_cap;', 'MEL-C006'), ('two_selectors', 'export x = head.end_cap.x;', 'MEL-C008'),
                   ('point_two', 'export x = [1 mm, 2 mm];', 'MEL-C009'), ('point_angle', 'export x = [1 mm, 2 mm, 3 deg];', 'MEL-C010'),
                   ('duplicate', 'export rim = head.side_1;', 'MEL-C005'), ('sketch', 'export x = s.end_cap;', 'MEL-C008'),
                   ('dunder', 'export a__b = head.end_cap;', 'MEL-C027'), ('string', 'export x = "head";', 'MEL-C009')]
    for nid, text, code in neg_exports:
        add(f'export.neg.{nid}', 'export', bolt().replace(b'  export tip', f'  {text}\n  export tip'.encode()), expect=code)

    # ---- import: positives
    b0 = bolt()
    h0 = 'sha256:' + sha(b0)
    pos_imports = [
        ('union', ''),
        ('fillet_export', '  fillet f { target = out; edges = [b.rim]; radius = 1 mm; }\n'),
        ('name_export', '  name face = b.head_face;\n'),
        ('copy', None),
        ('point_let', None),
        ('two_imports', None),
        ('chain', None),
        ('shared', None),
        ('part_importer', None),
        ('reexport', None),
    ]
    for nid, body in pos_imports:
        if body is not None:
            add(f'import.pos.{nid}', 'import', importer(h0, body), [b0])
    add('import.pos.copy', 'import', importer(h0, '  boolean out2 { operation = "union"; target = out; tool = b2; }\n',
                                              extra='  copy b2 { source = b; }\n'), [b0])
    add('import.pos.point_let', 'import', importer(h0, extra='  let tip = b.tip;\n'), [b0])
    b1 = bolt(name='nut', r=5, length=12)
    add('import.pos.two_imports', 'import', importer(h0, '  boolean out2 { operation = "union"; target = out; tool = n; }\n')
        .replace(b'  use part b', ('  use part n = sha256:' + sha(b1) + ';\n  use part b').encode()), [b0, b1])
    mid = importer(h0, kind='part', name='mid', header='  export face = b.head_face;\n')
    add('import.pos.chain', 'import', importer('sha256:' + sha(mid)), [mid, b0])
    add('import.pos.shared', 'import', importer('sha256:' + sha(mid), '  boolean out2 { operation = "union"; target = out; tool = d; }\n')
        .replace(b'  use part b', ('  use part d = ' + h0 + ';\n  use part b').encode()), [mid, b0])
    add('import.pos.part_importer', 'import', mid, [b0])
    add('import.pos.reexport', 'import', importer('sha256:' + sha(mid), '  name f2 = b.face;\n'), [mid, b0])
    # ---- import: negatives (the gate's named cases first)
    missing = 'sha256:' + '1' * 64
    add('import.neg.missing_hash', 'import', importer(missing), [b0], expect='MEL-C028')
    add('import.neg.path', 'import', importer('"parts/bolt.mir"'), [b0], expect='MEL-C029')
    add('import.neg.url', 'import', importer('"https://example.com/bolt.mir"'), [b0], expect='MEL-C029')
    add('import.neg.bare_name', 'import', importer('bolt'), [b0], expect='MEL-C029')
    add('import.neg.short_hash', 'import', importer('sha256:' + sha(b0)[:40]), [b0], expect='MEL-C029')
    add('import.neg.edit_imported_step', 'import', importer(h0, '  fillet f { target = out; edges = [b.head.end_edges]; radius = 1 mm; }\n'),
        [b0], expect='MEL-C031')
    add('import.neg.read_internal_step', 'import', importer(h0, '  fillet f { target = out; edges = [b.shank]; radius = 1 mm; }\n'),
        [b0], expect='MEL-C031')
    renamed = bolt().replace(b'export rim = head.end_edges;', b'export edge_ring = head.end_edges;')
    add('import.neg.interface_mismatch', 'import', importer('sha256:' + sha(renamed),
        '  fillet f { target = out; edges = [b.rim]; radius = 1 mm; }\n'), [renamed], expect='MEL-C031')
    add('import.neg.point_as_selector', 'import', importer(h0, '  name t = b.tip;\n'), [b0], expect='MEL-C031')
    add('import.neg.bad_bytes', 'import', importer(h0), raw_store={h0[7:]: b0.decode('ascii') + ' '}, expect='MEL-C028')
    add('import.neg.used_twice', 'import', importer(h0, '  boolean out2 { operation = "union"; target = out; tool = b; }\n'),
        [b0], expect='MEL-C022')
    add('import.neg.unused', 'import', importer(h0).replace(b'tool = b;', b'tool = plate2;').replace(
        b'  boolean out', b'  extrude plate2 { profile = s; distance = 9 mm; }\n  boolean out'), [b0], expect='MEL-C023')
    add('import.neg.after_items', 'import', importer(h0).replace(b'  use part b = ' + h0.encode() + b';\n', b'').replace(
        b'  extrude plate', b'  use part b = ' + h0.encode() + b';\n  extrude plate'), [b0], expect='MEL-P004')
    add('import.neg.in_component', 'import', b'language mirum "0.4";\ncomponent k() {\n  use part b = ' + h0.encode()
        + b';\n}\ndesign d {\n}\n', [b0], expect='MEL-P004')
    add('import.neg.duplicate_name', 'import', importer(h0).replace(b'  sketch s', b'  sketch b { plane = "XY"; offset = 0 mm; '
        b'profile = [["circle", 0 mm, 0 mm, 1 mm]]; }\n  sketch s'), [b0], expect='MEL-C005')
    # a cycle needs two sources that name each other's hash, which SHA-256 makes impossible to write; with the
    # store's hash check off (verify False) the two entries below stand in for that collision
    cyc_a = importer('sha256:' + 'b' * 64, kind='part', name='pa', header='  export f = plate.end_cap;\n')
    cyc_b = importer('sha256:' + 'a' * 64, kind='part', name='pb', header='  export f = plate.end_cap;\n')
    add('import.neg.cycle', 'import', cyc_a, raw_store={'a' * 64: cyc_a.decode(), 'b' * 64: cyc_b.decode()},
        expect='MEL-C030', verify=False)
    chain_store, top = [], None
    for k in range(65):
        src = (importer(top, kind='part', name=f'q{k}', header='  export f = plate.end_cap;\n') if top else
               bolt(name=f'q{k}'))
        chain_store.append(src)
        top = 'sha256:' + sha(src)
    add('import.neg.depth_65', 'import', importer(top), chain_store, expect='MEL-R009')
    add('import.pos.depth_64', 'import', importer('sha256:' + sha(chain_store[-2])), chain_store[:-1])

    # ---- a part's ensures measured: positives and negatives
    measures = ['volume(out) <= 30000 mm * 1 mm * 1 mm', 'volume(out) >= 10 mm * 1 mm * 1 mm', 'extent_x(out) <= 20 mm',
                'extent_y(head) <= 20 mm', 'extent_z(out) <= 50 mm', 'distance(shank, head) >= 0 mm',
                'extent_z(shank) <= 40 mm', 'volume(head) <= 2000 mm * 1 mm * 1 mm', 'extent_x(head) <= 14 mm',
                'extent_z(head) <= 5 mm']
    for k, m in enumerate(measures):
        add(f'ensures.pos.{k}', 'ensures', bolt().replace(b'volume(out) <= 20000 mm * 1 mm * 1 mm', m.encode()))
    neg_ens = [('unknown_measure', 'mass(out) <= 1 mm', 'MEL-C027'), ('arity', 'volume(out, head) <= 1 mm', 'MEL-C027'),
               ('op', 'extent_x(out) >= 1 mm', 'MEL-C027'), ('dims', 'extent_x(out) <= 1 deg', 'MEL-C010'),
               ('volume_dims', 'volume(out) <= 5 mm', 'MEL-C010'), ('reads_name', 'extent_x(out) <= tip', 'MEL-C006'),
               ('unknown_subject', 'extent_x(nope) <= 1 mm', 'MEL-C006'), ('sketch_subject', 'extent_x(s) <= 1 mm', 'MEL-C007'),
               ('lt', 'extent_x(out) < 1 mm', 'MEL-C027'), ('distance_le', 'distance(shank, head) <= 1 mm', 'MEL-C027')]
    for nid, m, code in neg_ens:
        add(f'ensures.neg.{nid}', 'ensures', bolt().replace(b'volume(out) <= 20000 mm * 1 mm * 1 mm', m.encode()),
            expect=code)
    return cases


def freeze() -> int:
    FROZEN.mkdir(parents=True, exist_ok=True)
    model = tree()
    src = sources(model)
    manifest = {'seed': SEED, 'parts': PARTS, 'root': model['root'], 'units': len(src),
                'root_sha256': sha(src[model['root']]),
                'generator_sha256': sha(Path(__file__).read_bytes())}
    (FROZEN / 'manifest.json').write_text(json.dumps(manifest, indent=1, sort_keys=True) + '\n')
    (FROZEN / 'edits.json').write_text(json.dumps({'seed': SEED, 'edits': edits(SEED, model)}, indent=1,
                                                  sort_keys=True) + '\n')
    (FROZEN / 'fixtures.json').write_text(json.dumps({'cases': fixtures()}, indent=1, sort_keys=True) + '\n')
    for f in ('manifest.json', 'edits.json', 'fixtures.json'):
        print(f, sha((FROZEN / f).read_bytes()))
    return 0


if __name__ == '__main__':
    sys.exit(freeze() if sys.argv[1:] == ['freeze'] else 2)
