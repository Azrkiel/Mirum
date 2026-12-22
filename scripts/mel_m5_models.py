"""MEL roadmap M5: build the frozen view-edit set (docs/plans/2026-12-22-mel-m5-sync.md, "Gate").

``python scripts/mel_m5_models.py write`` writes ``backend/tests/fixtures/m5/view_edits.json`` and prints its SHA-256,
which ``scripts/mel_m5.py`` pins before its first scored run. Seeded; never tuned after the freeze.

The expected outcome of every edit comes from this file's own reading of the source, with M4's independent
token-based oracle (``mel_m4_models.Oracle`` and ``oracle_apply``) making the expected file. It shares nothing with
``engineering.language.view_edit`` but the frozen formatter.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT), str(ROOT / 'scripts')]
FIX = ROOT / 'backend' / 'tests' / 'fixtures'
OUT = FIX / 'm5'
SEED = 20261223

from mel_m4_models import Oracle, bump, oracle_apply  # noqa: E402

_NUM = re.compile(rb'^-?\d+(?:\.\d+)? ?[a-z_]+$')


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def programs() -> list[tuple[str, bytes]]:
    out = [('m1/' + p.stem, p.read_bytes()) for p in sorted((FIX / 'mel_v0_2' / 'corpus').glob('*.mir'))]
    for tag in ('r1', 'r2', 'm3', 'r3'):
        for row in json.loads((FIX / tag / 'corpus.json').read_text(encoding='utf-8'))['rows']:
            out.append((f'{tag}/{row["id"]}', row['source'].encode('utf-8')))
    for row in json.loads((FIX / 'm4' / 'protected-supplement.json').read_text(encoding='utf-8'))['rows']:
        out.append(('m4/' + row['id'], row['head'].encode('utf-8')))  # heads with a let the requirements read
    return out


def _value(o: Oracle, item, field=None) -> bytes:
    s, e = o.value_span(item, field)
    return o.src[s:e].strip()


def _lets(o: Oracle) -> dict:
    return {it['name']: it for it in o.items if it['kind'] == 'let'}


def _ids(text: bytes) -> list[str]:
    return [m.decode() for m in re.findall(rb'(?<![\w."])([a-z_][a-z0-9_]*)(?![\w"])', text)]


def _arg_names(o: Oracle, item) -> list[str]:
    t, (a, b) = o.t, item['block']
    depth, out = 0, []
    for i in range(a + 1, b):
        v = t[i][1]
        if depth == 0 and t[i][0] == 'id' and t[i + 1][1] == b'=' and t[i - 1][1] in (b'{', b';'):
            out.append(v.decode())
        depth += (v in (b'{', b'[', b'(')) - (v in (b'}', b']', b')'))
    return out


def _component_step(src: bytes, comp: str):
    """(step, field) of the first step with a field in component ``comp``'s body, read from tokens."""
    from mel_m4_models import tokens
    t = tokens(src)
    for i in range(len(t) - 2):
        if t[i][1] == b'component' and t[i + 1][1].decode() == comp:
            j = i
            while t[j][1] != b'{':
                j += 1
            depth, k = 1, j + 1
            while depth and k < len(t) - 3:
                if depth == 1 and t[k][0] == 'id' and t[k + 1][0] == 'id' and t[k + 2][1] == b'{' \
                        and t[k + 3][0] == 'id' and t[k + 4][1] == b'=':
                    return t[k + 1][1].decode(), t[k + 3][1].decode()
                depth += (t[k][1] in (b'{', b'[', b'(')) - (t[k][1] in (b'}', b']', b')'))
                k += 1
    return None


def classify(o: Oracle, value: bytes, lets: dict, prot: set):
    """('literal', None) | ('let', name) | ('expression', offers) | ('protected', name) for a field's value."""
    seen = set()
    while re.fullmatch(rb'[a-z_][a-z0-9_]*', value) and value.decode() in lets and value.decode() not in seen:
        name = value.decode()
        seen.add(name)
        inner = _value(o, lets[name])
        if _NUM.match(inner):
            return ('protected', name) if name in prot else ('let', name)
        value = inner
    if _NUM.match(value):
        return 'literal', None
    return 'expression', sorted({n for n in _ids(value) if n in lets})


def candidates(pid: str, head: bytes):
    try:
        o = Oracle(head)
    except Exception:  # noqa: BLE001
        return []
    lets, prot = _lets(o), o.protected()
    rows = []
    for it in o.items:
        if it['kind'] == 'step' and it['block'] and it['block'][1]:
            for field in _arg_names(o, it):
                value = _value(o, it, field)
                kind, info = classify(o, value, lets, prot)
                target = f'{it["name"]}.{field}'
                if kind == 'literal':
                    new = bump(value.decode())
                    rows.append(('literal', target, new, {'set': [target, new]}))
                elif kind == 'let':
                    new = bump(_value(o, lets[info]).decode())
                    rows.append(('bare_let', target, new, {'set': [info, new]}))
                elif kind == 'protected':
                    rows.append(('requirement', target, '1 mm', {'code': 'MEL-E004'}))
                elif re.search(rb'[-+*/()]', value) or info:
                    rows.append(('expression', target, '1 mm', {'code': 'MEL-E006', 'offers': info}))
        if it['kind'] == 'use' and it['block'] and it['block'][1]:
            args = _arg_names(o, it)
            offers = sorted(f'{it["name"]}.{a}' for a in args)
            body = _component_step(head, o.t[it['first'] + 1][1].decode())
            if body is not None:
                rows.append(('component_body', f'{it["name"]}.{body[0]}.{body[1]}', '1 mm',
                             {'code': 'MEL-E007', 'offers': offers}))
            for a in args:
                value = _value(o, it, a)
                if _NUM.match(value):
                    new = bump(value.decode())
                    rows.append(('call_argument', f'{it["name"]}.{a}', new, {'set': [f'{it["name"]}.{a}', new]}))
        if it['kind'] == 'let' and it['name'] in prot:
            rows.append(('requirement', it['name'], '1 kg', {'code': 'MEL-E004'}))
    return [(pid, head, *r) for r in rows]


def build(rng):
    plan = {'literal': 40, 'bare_let': 20, 'expression': 20, 'component_body': 15, 'call_argument': 15,
            'requirement': 12}
    pools = {k: [] for k in plan}
    for pid, head in programs():
        for row in candidates(pid, head):
            if row[2] in pools:
                pools[row[2]].append(row)
    # The frozen programs have no field that is a bare reference to a literal let, so derive such heads from
    # literal fields: lift the value into a let (every other one through a second let) and refer to it.
    from engineering.language.formatter import format_source
    for pid, head, _, target, new, _e in pools['literal']:
        if len(pools['bare_let']) >= 400:
            break
        o = Oracle(head)
        step, field = target.split('.')
        item = o.named(step)
        s, e = o.value_span(item, field)
        line = head.rfind(b'\n', 0, o.t[item['first']][2]) + 1
        value = head[s:e]
        two = len(pools['bare_let']) % 2 == 1
        lets = (b'let m5_a = ' + value + b';\nlet m5_b = m5_a;\n') if two else (b'let m5_a = ' + value + b';\n')
        ref = b'm5_b' if two else b'm5_a'
        derived = head[:line] + lets + head[line:s] + ref + head[e:]
        try:
            derived = format_source(derived).encode('utf-8')
            Oracle(derived)
        except Exception:  # noqa: BLE001
            continue
        pools['bare_let'].append((pid + '+let', derived, 'bare_let', target, new, {'set': ['m5_a', new]}))
    out = []
    for k, n in plan.items():
        for pid, head, kind, target, value, expect in sorted(rng.sample(pools[k], min(n, len(pools[k]))),
                                                              key=lambda r: (r[0], r[3])):
            if 'set' in expect:
                path, new = expect['set']
                try:
                    want = oracle_apply(head, [{'op': 'set', 'path': path, 'value': new}])
                    expect = {'source_sha256': sha(want), 'path': path}
                except Exception as exc:  # noqa: BLE001
                    expect = {'oracle_error': type(exc).__name__}
            out.append({'id': f'{kind}-{len(out):03d}', 'category': kind, 'program': pid, 'head': head.decode(),
                        'target': target, 'value': value, 'expect': expect})
    return out, plan, {k: len(v) for k, v in pools.items()}


def write() -> None:
    rows, plan, pools = build(random.Random(SEED))
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / 'view_edits.json'
    path.write_text(json.dumps({'seed': SEED, 'count': len(rows), 'plan': plan, 'pools': pools, 'rows': rows},
                               indent=1, sort_keys=True) + '\n', encoding='utf-8')
    print('view_edits', len(rows), pools, sha(path.read_bytes()))


if __name__ == '__main__':
    if sys.argv[1:] != ['write']:
        sys.exit('usage: mel_m5_models.py write')
    write()
