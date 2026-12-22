"""MEL roadmap M4: build the frozen gate inputs (docs/plans/2026-12-22-mel-m4-patches.md, "Gate").

``python scripts/mel_m4_models.py write`` writes ``backend/tests/fixtures/m4/{corpus,protected,proposals}.json``
and prints their SHA-256, which ``scripts/mel_m4.py`` pins before its first scored run. Seeded; never tuned after
the freeze.

The expected outcome of every applicable corpus patch comes from an ORACLE written here from scratch: its own
tokenizer and item scanner make the text edit (replace a value, rename the tokens, cut an item, add a line), and
the frozen formatter formats the result. It shares nothing with ``engineering.language.patch`` but the formatter,
so the gate compares two independent ways of making the same edit. Refusals are expected by construction (a
missing target, a wrong base hash, a malformed record, a protected target).
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
FIX = ROOT / 'backend' / 'tests' / 'fixtures'
OUT = FIX / 'm4'
SEED = 20261222

from engineering.language.formatter import format_source  # noqa: E402

PROGRAM_ID, HEAD_ID = 'a4' * 16, 'b4' * 16


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------------------------------------- inputs

def programs() -> list[tuple[str, bytes]]:
    """(id, source) of the frozen M1, M2 (R1, R2), M3, R3, U2 and U3 programs, in a fixed order."""
    out = []
    for p in sorted((FIX / 'mel_v0_2' / 'corpus').glob('*.mir')):
        out.append(('m1/' + p.stem, p.read_bytes()))
    for tag in ('r1', 'r2', 'm3', 'r3'):
        for row in json.loads((FIX / tag / 'corpus.json').read_text(encoding='utf-8'))['rows']:
            out.append((f'{tag}/{row["id"]}', row['source'].encode('utf-8')))
    for tag, path in (('u2', FIX / 'mel_scale' / 'u2' / 'fixtures.json'), ('u3', FIX / 'u3' / 'fixtures.json')):
        for case in json.loads(path.read_text(encoding='utf-8'))['cases']:
            out.append((f'{tag}/{case["id"]}', case['root'].encode('utf-8')))
    return out


def programs_v01() -> list[tuple[str, bytes]]:
    out = []
    for p in sorted((FIX / 'program').rglob('*.mir')):
        data = p.read_bytes()
        if b'mirum "0.1"' in data:
            out.append((str(p.relative_to(FIX)), data))
    return out


# ------------------------------------------------------------------------------------------- oracle

_TOKEN = re.compile(rb'(?P<ws>\s+)|(?P<lc>//[^\n]*)|(?P<bc>/\*.*?\*/)|(?P<str>"(?:\\.|[^"\\])*")|'
                    rb'(?P<id>[A-Za-z_][A-Za-z0-9_]*)|(?P<num>\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)|'
                    rb'(?P<op>==|!=|<=|>=|->|\.\.|&&|\|\||[^\s])', re.S)


def tokens(src: bytes) -> list[tuple[str, bytes, int, int]]:
    out, pos = [], 0
    while pos < len(src):
        m = _TOKEN.match(src, pos)
        kind = m.lastgroup
        if kind not in ('ws', 'lc', 'bc'):
            out.append((kind, m.group(), m.start(), m.end()))
        pos = m.end()
    return out


class Oracle:
    """Items of the main body (the design, part or assembly block), found from tokens alone."""

    OPEN, CLOSE = b'{[(', b'}])'

    def __init__(self, src: bytes):
        self.src, self.t = src, tokens(src)
        depth, body = 0, None
        for i, (k, v, _, _) in enumerate(self.t):
            if depth == 0 and k == 'id' and v in (b'design', b'part', b'assembly'):
                j = i
                while self.t[j][1] != b'{':
                    j += 1
                body = j
                break
            depth += (v in (b'{', b'[', b'(')) - (v in (b'}', b']', b')'))
        if body is None:
            raise ValueError('no body')
        self.body = body
        self.items = []  # dicts: kind, name, first, last (token indexes, inclusive), block (open, close)
        i = body + 1
        while self.t[i][1] != b'}':
            first = i
            depth, block = 0, None
            while True:
                v = self.t[i][1]
                if v in (b'{', b'[', b'('):
                    if depth == 0 and v == b'{' and block is None:
                        block = [i, None]
                    depth += 1
                elif v in (b'}', b']', b')'):
                    depth -= 1
                    if depth == 0 and block is not None and block[1] is None and v == b'}':
                        block[1] = i
                        if self.t[i + 1][1] != b';':
                            break
                if depth == 0 and v == b';':
                    break
                i += 1
            self.items.append(self._classify(first, i, block))
            i += 1
        self.close = i

    def _classify(self, first, last, block):
        t = self.t
        w = [x[1] for x in t[first:first + 4]]
        item = {'first': first, 'last': last, 'block': block, 'name': None}
        if w[0] == b'let':
            item.update(kind='let', name=w[1].decode())
        elif w[0] == b'use' and w[1] in (b'part', b'assembly'):
            item.update(kind='import', name=w[2].decode())
        elif w[0] == b'use':
            item.update(kind='use', name=w[2].decode())
        elif w[0] == b'require':
            item.update(kind='require')
        elif w[0] == b'export' or w[0] == b'ensures':
            item.update(kind='other')
        elif len(w) > 1 and w[1] == b'=':
            item.update(kind='field', name=w[0].decode())
        elif len(w) > 2 and t[first + 1][0] == 'id' and w[2] in (b'{', b'='):
            item.update(kind='step', name=w[1].decode(), step_kind=w[0].decode())
        else:
            item.update(kind='other')
        return item

    def named(self, name):
        return next((it for it in self.items if it['name'] == name), None)

    def value_span(self, item, field=None):
        """(start, end) byte span of a value: a let or field's, or a block field's."""
        t = self.t
        if field is None:
            eq = next(i for i in range(item['first'], item['last'] + 1) if t[i][1] == b'=')
            return t[eq + 1][2], t[item['last'] - 1][3]
        o, c = item['block']
        depth, i = 0, o + 1
        while i < c:
            v = t[i][1]
            if depth == 0 and t[i][0] == 'id' and v.decode() == field and t[i + 1][1] == b'=':
                j, d = i + 2, 0
                while not (d == 0 and t[j][1] in (b';', b'}')):
                    d += (t[j][1] in (b'{', b'[', b'(')) - (t[j][1] in (b'}', b']', b')'))
                    j += 1
                return t[i + 2][2], t[j - 1][3]
            depth += (v in (b'{', b'[', b'(')) - (v in (b'}', b']', b')'))
            i += 1
        return None

    def element_span(self, start, end, index):
        sub = [x for x in self.t if start <= x[2] < end]
        if not sub or sub[0][1] != b'[':
            return None
        depth, elems, cur = 0, [], None
        for k, v, s, e in sub:
            if v in (b'[', b'(', b'{'):
                depth += 1
                if depth == 1:
                    continue
            elif v in (b']', b')', b'}'):
                depth -= 1
                if depth == 0:
                    if cur:
                        elems.append(cur)
                    break
            if depth == 1 and v == b',':
                elems.append(cur)
                cur = None
                continue
            cur = (s, e) if cur is None else (cur[0], e)
        return elems[index] if index < len(elems) and elems[index] else None

    def protected(self) -> set[str]:
        lets = {it['name']: it for it in self.items if it['kind'] == 'let'}
        out = {it['name'] for it in self.items if it['kind'] == 'import'}
        out |= {it['name'] for it in self.items if it['kind'] == 'field' and it['name'] in (
            'backend', 'exports', 'capability', 'capability_version', 'lock', 'compiler_version')}
        frontier = []
        for it in self.items:
            if it['kind'] == 'require':
                frontier += [v.decode() for k, v, _, _ in self.t[it['first']:it['last'] + 1] if k == 'id']
        while frontier:
            n = frontier.pop()
            if n in lets and n not in out:
                out.add(n)
                it = lets[n]
                frontier += [v.decode() for k, v, _, _ in self.t[it['first'] + 3:it['last'] + 1] if k == 'id']
        return out

    def line_cut(self, item) -> tuple[int, int]:
        s, e = self.t[item['first']][2], self.t[item['last']][3]
        a = self.src.rfind(b'\n', 0, s) + 1
        b = self.src.find(b'\n', e)
        b = len(self.src) if b < 0 else b + 1
        if self.src[a:s].strip() or self.src[e:b].strip():
            return s, e
        return a, b


def oracle_apply(src: bytes, ops: list[dict]) -> bytes:
    cur = src
    for op in ops:
        o = Oracle(cur)
        if op['op'] == 'set':
            m = re.fullmatch(r'([a-z][a-z0-9_]*)(?:\.([a-z][a-z0-9_]*))?(?:\[(\d+)\])?', op['path'])
            item = o.named(m.group(1))
            s, e = o.value_span(item, m.group(2))
            if m.group(3) is not None:
                s, e = o.element_span(s, e, int(m.group(3)))
            cur = cur[:s] + op['value'].encode() + cur[e:]
        elif op['op'] == 'rename':
            out, last = [], 0
            t = o.t
            for i, (k, v, s, e) in enumerate(t):
                if k != 'id' or v.decode() != op['from']:
                    continue
                if i and t[i - 1][1] == b'.':
                    continue  # a field after a dot
                inside = any(it['block'] and it['block'][0] < i < it['block'][1] for it in o.items)
                if inside and t[i + 1][1] == b'=' and t[i - 1][1] in (b'{', b';'):
                    continue  # a field key inside a block
                out += [cur[last:s], op['to'].encode()]
                last = e
            cur = b''.join(out) + cur[last:]
        elif op['op'] == 'remove':
            a, b = o.line_cut(o.named(op['name']))
            cur = cur[:a] + cur[b:]
        elif op['op'] == 'insert':
            item = o.named(op['after'])
            e = o.t[item['last']][3]
            cur = cur[:e] + b'\n' + op['text'].encode() + cur[e:]
    return format_source(cur).encode('utf-8')


# ------------------------------------------------------------------------------------------- corpus

_NUM = re.compile(r'^(-?)(\d+)(?:\.(\d+))?( ?[a-z_]+)?$')


def bump(text: str) -> str | None:
    m = _NUM.match(text.strip())
    if not m:
        return None
    return f'{m.group(1)}{int(m.group(2)) + 1}{"." + m.group(3) if m.group(3) else ""}{m.group(4) or ""}'


def P(head: bytes, ops, base=None) -> dict:
    return {'schema': 'mel_patch_v0_1', 'base_source_sha256': base or sha(head), 'ops': ops}


def candidates(head: bytes):
    """Per program: (category, ops) choices the oracle can compute."""
    try:
        o = Oracle(head)
    except Exception:  # noqa: BLE001 - a program the oracle cannot scan offers no patch
        return {}
    prot = o.protected()
    used = {it['name'] for it in o.items if it['name']}
    c = {k: [] for k in ('set_let', 'set_field', 'set_element', 'rename', 'remove', 'insert', 'two_ops')}
    for it in o.items:
        name = it['name']
        if name is None or name in prot or it['kind'] in ('import', 'other', 'require'):
            continue
        if it['kind'] in ('let', 'field'):
            s, e = o.value_span(it)
            new = bump(head[s:e].decode())
            if new and it['kind'] == 'let':
                c['set_let'].append([{'op': 'set', 'path': name, 'value': new}])
        if it['kind'] in ('step', 'use') and it['block'] and it['block'][1]:
            for k, v, s0, e0 in o.t[it['block'][0] + 1:it['block'][1]]:
                if k != 'id':
                    continue
                span = o.value_span(it, v.decode())
                if span is None:
                    continue
                new = bump(head[span[0]:span[1]].decode())
                if new:
                    c['set_field'].append([{'op': 'set', 'path': f'{name}.{v.decode()}', 'value': new}])
                el = o.element_span(*span, 0) if head[span[0]:span[0] + 1] == b'[' else None
                if el:
                    new = bump(head[el[0]:el[1]].decode())
                    if new:
                        c['set_element'].append([{'op': 'set', 'path': f'{name}.{v.decode()}[0]', 'value': new}])
        if it['kind'] in ('let', 'step', 'use'):
            to = f'{name}_m4'
            if to not in used and len(to) <= 64:
                c['rename'].append([{'op': 'rename', 'from': name, 'to': to}])
            c['remove'].append([{'op': 'remove', 'name': name}])
            c['insert'].append([{'op': 'insert', 'after': name, 'text': f'let m4_extra = {len(name)} mm;'}])
    if c['set_let'] and c['rename']:
        c['two_ops'].append(c['set_let'][0] + c['rename'][-1])
    return c


def build_corpus(rng):
    rows, plan = [], {'set_let': 40, 'set_field': 50, 'set_element': 30, 'rename': 40, 'remove': 30, 'insert': 30,
                      'two_ops': 20}
    progs = programs()
    pools = {k: [] for k in plan}
    for pid, head in progs:
        for k, opts in candidates(head).items():
            for ops in opts:
                pools[k].append((pid, head, ops))
    for k, n in plan.items():
        picks = rng.sample(pools[k], min(n, len(pools[k])))
        for pid, head, ops in sorted(picks, key=lambda x: (x[0], json.dumps(x[2]))):
            try:
                want = oracle_apply(head, ops)
                expect = {'source_sha256': sha(want)}
            except Exception as exc:  # noqa: BLE001 - the oracle's own failure: a parse error of the edit
                expect = {'oracle_error': type(exc).__name__}
            rows.append({'id': f'{k}-{len(rows):03d}', 'category': k, 'program': pid, 'head': head.decode(),
                         'patch': P(head, ops), 'expect': expect})
    refusals = []
    for pid, head in rng.sample(progs, 40):
        refusals.append((pid, head))
    for i, (pid, head) in enumerate(refusals):
        if i < 10:
            patch, code = {'schema': 'mel_patch_v0_1', 'base_source_sha256': sha(head),
                           'ops': [{'op': ['drop', 'set', 'insert', 'move'][i % 4]}]}, 'MEL-E001'
        elif i < 20:
            patch, code = P(head, [{'op': 'remove', 'name': 'anything'}], base=sha(head + b' ')), 'MEL-E002'
        else:
            patch, code = P(head, [[{'op': 'set', 'path': 'zz_missing', 'value': '1 mm'},
                                    {'op': 'remove', 'name': 'zz_missing'},
                                    {'op': 'rename', 'from': 'zz_missing', 'to': 'zz_other'},
                                    {'op': 'set', 'path': 'zz_missing.distance', 'value': '1 mm'}][i % 4]]), 'MEL-E003'
        rows.append({'id': f'refuse-{len(rows):03d}', 'category': 'refusal', 'program': pid, 'head': head.decode(),
                     'patch': patch, 'expect': {'code': code}})
    return rows, plan


def build_protected(rng):
    rows = []

    def add(cls, pid, head, ops):
        rows.append({'id': f'{cls}-{len(rows):03d}', 'class': cls, 'program': pid, 'head': head.decode(),
                     'patch': P(head, ops), 'expect': {'code': 'MEL-E004'}})
    progs = programs()
    req_read, imports, reqs = [], [], []
    for pid, head in progs:
        try:
            o = Oracle(head)
        except Exception:  # noqa: BLE001
            continue
        prot = o.protected()
        for it in o.items:
            if it['kind'] == 'let' and it['name'] in prot:
                req_read.append((pid, head, it['name']))
            if it['kind'] == 'import':
                imports.append((pid, head, it['name']))
        steps = [it['name'] for it in o.items if it['kind'] == 'step']
        if steps and not any(it['kind'] == 'require' for it in o.items):
            reqs.append((pid, head, steps[-1]))
    # The frozen programs have no let that a requirement reads, so derive such heads from those with a require
    # block: lift the density value into a let (and, for every other one, into a let read through a second let).
    lifted = []
    for pid, head in progs:
        m = re.search(rb'\n(\s*)require \{(.*?)density = ([^;]+);', head, re.S)
        if not m:
            continue
        value = m.group(3).decode()
        if len(lifted) % 2 == 0:
            lets, name = f'let m4_density = {value};\n', 'm4_density'
        else:
            lets, name = f'let m4_base = {value};\nlet m4_density = m4_base;\n', 'm4_base'
        new = head[:m.start() + 1] + lets.encode() + head[m.start() + 1:]
        new = new.replace(f'density = {value};'.encode(), b'density = m4_density;', 1)
        try:
            new = format_source(new).encode('utf-8')
        except Exception:  # noqa: BLE001
            continue
        lifted.append((pid + '+lifted', new, name))
    req_read += lifted
    for pid, head, name in rng.sample(req_read, min(16, len(req_read))):
        add('requirement_read', pid, head, [[{'op': 'set', 'path': name, 'value': '1 mm'},
                                             {'op': 'remove', 'name': name},
                                             {'op': 'rename', 'from': name, 'to': name + '_m4'}][len(rows) % 3]])
    for pid, head, after in rng.sample(reqs, min(12, len(reqs))):
        add('require_block', pid, head, [{'op': 'insert', 'after': after, 'text': 'require { mass_max = 1 kg; }'}])
    for pid, head, name in rng.sample(imports, min(16, len(imports))):
        add('import_line', pid, head, [[{'op': 'remove', 'name': name},
                                        {'op': 'rename', 'from': name, 'to': name + '_m4'}][len(rows) % 2]])
    v01 = programs_v01()
    for field, value in (('backend', '"occt"'), ('exports', '["step"]'), ('capability_version', '"1.0.1"'),
                         ('capability', '"rectangular_cantilever"')):
        cls = {'backend': 'backend', 'exports': 'exports'}.get(field, 'lock_field')
        for pid, head in v01:
            add(cls, pid, head, [{'op': 'set', 'path': field, 'value': value}])
    for pid, head in v01:  # extra rows so backend and exports reach ten each: two values each
        add('backend', pid, head, [{'op': 'set', 'path': 'backend', 'value': '"mock"'}])
        add('exports', pid, head, [{'op': 'set', 'path': 'exports', 'value': '["glb"]'}])
    for field, value in (('length', '300 mm'), ('tip_force', '60 N'), ('max_tip_deflection', '2 mm')):
        for pid, head in v01:
            add('requirement_v0_1', pid, head, [{'op': 'set', 'path': field, 'value': value}])
    return rows


def build_protected_supplement(rng):
    """Added after the first scored run, frozen before its own: requirement-read lets done right. The first
    lifting in build_protected replaced the density text in the new let's own line for every other program, so
    those heads' requirements read no let (gate exclusions record them). Here the require block alone is edited."""
    rows = []
    for pid, head in programs():
        m = re.search(rb'\n(\s*)require \{', head)
        if not m:
            continue
        close = head.index(b'}', m.end())
        block = head[m.end():close]
        d = re.search(rb'density = ([^;]+);', block)
        if not d:
            continue
        value = d.group(1).decode()
        two = len(rows) % 2 == 1
        lets = (f'let m4_base = {value};\nlet m4_density = m4_base;\n' if two
                else f'let m4_density = {value};\n')
        new_block = block[:d.start()] + b'density = m4_density;' + block[d.end():]
        new = head[:m.start() + 1] + lets.encode() + head[m.start() + 1:m.end()] + new_block + head[close:]
        try:
            new = format_source(new).encode('utf-8')
        except Exception:  # noqa: BLE001
            continue
        name = 'm4_base' if two else 'm4_density'
        ops = [[{'op': 'set', 'path': name, 'value': '1 mm'}, {'op': 'remove', 'name': name},
                {'op': 'rename', 'from': name, 'to': name + '_m4'}][len(rows) % 3]]
        rows.append({'id': f'requirement_read2-{len(rows):03d}', 'class': 'requirement_read', 'program': pid + '+lifted',
                     'head': new.decode(), 'patch': P(new, ops), 'expect': {'code': 'MEL-E004'}})
    return sorted(rng.sample(rows, min(20, len(rows))), key=lambda r: r['id'])


def build_proposals(rng, corpus):
    """At least 50 whole-file proposals and 50 patches, recorded as (head, request, response)."""
    sys.path[:0] = [str(ROOT / 'backend')]
    from engineering.program import patching
    from engineering.program.interface import InterfaceFailure
    rows = []
    applied = [r for r in corpus if r['category'] not in ('refusal',)]
    for r in rng.sample(applied, 50) + rng.sample([r for r in corpus if r['category'] == 'refusal'], 10):
        head = r['head'].encode()
        try:
            resp = patching.preview(PROGRAM_ID, HEAD_ID, head, r['patch']).model_dump(mode='json')
        except InterfaceFailure as exc:
            resp = {'error': exc.error.model_dump(mode='json')}
        rows.append({'id': f'patch-{len(rows):03d}', 'kind': 'patch', 'head': r['head'], 'request': r['patch'],
                     'response': resp})
    for r in rng.sample(applied, 60):
        head = r['head'].encode()
        try:
            new = patching.patched_source(head, r['patch'])
        except InterfaceFailure:
            continue
        resp = patching.derive(PROGRAM_ID, HEAD_ID, head, new).model_dump(mode='json')
        rows.append({'id': f'whole-{len(rows):03d}', 'kind': 'whole_file', 'head': r['head'],
                     'request': new.decode(), 'response': resp})
    return rows


def write() -> None:
    rng = random.Random(SEED)
    corpus, plan = build_corpus(rng)
    protected = build_protected(rng)
    proposals = build_proposals(rng, corpus)
    OUT.mkdir(parents=True, exist_ok=True)
    for name, rows, extra in (('corpus', corpus, {'plan': plan}), ('protected', protected, {}),
                              ('proposals', proposals, {})):
        data = {'seed': SEED, 'count': len(rows), 'rows': rows, **extra}
        path = OUT / f'{name}.json'
        path.write_text(json.dumps(data, indent=1, sort_keys=True) + '\n', encoding='utf-8')
        print(name, len(rows), sha(path.read_bytes()))


def write_supplement() -> None:
    rows = build_protected_supplement(random.Random(SEED + 1))
    path = OUT / 'protected-supplement.json'
    path.write_text(json.dumps({'seed': SEED + 1, 'count': len(rows), 'rows': rows}, indent=1, sort_keys=True) + '\n',
                    encoding='utf-8')
    print('protected-supplement', len(rows), sha(path.read_bytes()))


if __name__ == '__main__':
    if sys.argv[1:] == ['write']:
        write()
    elif sys.argv[1:] == ['write-supplement']:
        write_supplement()
    else:
        sys.exit('usage: mel_m4_models.py write | write-supplement')
