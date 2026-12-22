"""MEL 0.4, phase R3 (component contracts): build and freeze the corpus, run the gate, write evidence.

    PYTHONPATH=.:backend python scripts/mel_r3.py freeze              # once, before any scored run
    PYTHONPATH=.:backend python scripts/mel_r3.py all --out R3.json   # the pure gate (no CAD)
    python scripts/mel_r3.py measured --out R3-measured.json          # items 3 in the gate image (OCCT)

Every program records, as this script writes it, what must happen: accepted (with the measured predicates it must
carry and the state each must reach when built, from the closed-form volume, extent or distance), or refused with
its code, line and column and, for MEL-C025, the clause text and the evaluated arguments the message must name.
Interface edits are written in pairs (before, after) with whether the edit touches the interface.
``freeze`` writes ``backend/tests/fixtures/r3/corpus.json``; its SHA-256 is pinned in FROZEN_CORPUS_SHA256 before
the first scored run, and every run refuses to start if the file changed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / 'backend/tests/fixtures/r3'
FROZEN_CORPUS_SHA256 = "e7f5bc7abbd8c8b87846c65af52668a4bac49ffa0216d92889fe5d3524ec6f60"
SEED = 20261224

PLATE = ('  sketch s { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", 80 mm, '
         '"horizontal"], ["line", "vertical", "dv", 40 mm], ["line", "horizontal", "u", 0 mm], ["close"]]; }\n'
         '  extrude plate { profile = s; distance = 10 mm; }\n')


def _pos(text: str, key: str, needle: str | None = None, nth: int = 0, line_nth: int = 0, plus: int = 0) -> list[int]:
    lines = text.split('\n')
    hits = [i for i, ln in enumerate(lines) if key in ln]
    line = lines[hits[line_nth]]
    needle = key if needle is None else needle
    i = -1
    for _ in range(nth + 1):
        i = line.index(needle, i + 1)
    return [hits[line_nth] + 1, i + 1 + plus]


def program(comps: list[str], body: list[str], n: int) -> str:
    return 'language mirum "0.4";\n' + ''.join(c + '\n' for c in comps) + f'design r3_{n:03d} {{\n' + PLATE + \
        ''.join(b + '\n' for b in body) + '}\n'


def boss(where_r: str = '', where_h: str = '', clauses: tuple = ()) -> str:
    """A cylinder of radius r and height h standing on the plate at (u, v): body = base + cylinder."""
    head = (f'component boss(base: solid, u: length, v: length, r: length{where_r}, h: length{where_h})')
    lines = [head] + [f'  {c}' for c in clauses] if clauses else [head]
    open_ = '{' if clauses else None
    out = lines[:]
    if open_:
        out.append('{')
    else:
        out[-1] += ' {'
    out += ['  sketch c { plane = "XY"; offset = 10 mm; profile = [["circle", u, v, r]]; }',
            '  extrude pin { profile = c; distance = h; }',
            '  boolean body { operation = "union"; target = base; tool = pin; }', '}']
    return '\n'.join(out)


def pins(clauses: tuple = ()) -> str:
    """Two cylinders of radius r, gap apart, joined to the base: distance(a, b) = gap."""
    head = 'component pins(base: solid, r: length, gap: length)'
    out = [head] + [f'  {c}' for c in clauses] + ['{'] if clauses else [head + ' {']
    out += ['  let x2 = 10 mm + 2 * r + gap;',
            '  sketch ca { plane = "XY"; offset = 10 mm; profile = [["circle", 10 mm, 20 mm, r]]; }',
            '  sketch cb { plane = "XY"; offset = 10 mm; profile = [["circle", x2, 20 mm, r]]; }',
            '  extrude a { profile = ca; distance = 5 mm; }',
            '  extrude b { profile = cb; distance = 5 mm; }',
            '  boolean ab { operation = "union"; target = base; tool = a; }',
            '  boolean body { operation = "union"; target = ab; tool = b; }', '}']
    return '\n'.join(out)


def mm(x: float) -> str:
    return f'{x:g} mm'


def generate() -> list[dict]:
    rng = random.Random(SEED)
    rows: list[dict] = []

    def add(row):
        row['id'] = f'r3-{len(rows) + 1:03d}'
        rows.append(row)
    n = lambda: len(rows) + 1  # noqa: E731

    # --- accepted, one clause kind each (where, requires, ensures value), with random arguments in range
    for i in range(12):
        lo, hi = rng.randint(1, 3), rng.randint(6, 9)
        r, h = rng.randint(lo + 1, hi - 1), rng.randint(hi, 20)
        comp = boss(where_r=f' where {lo} mm < r and r <= {hi} mm')
        add({'category': 'accepted', 'clause': 'where', 'source': program(
            [comp], [f'  use boss k {{ base = plate; u = 20 mm; v = 20 mm; r = {r} mm; h = {h} mm; }}'], n()),
            'expected': {'decision': 'accepted', 'predicates': []}})
        k = rng.choice(('2', '3', '1.5'))
        comp = boss(clauses=(f'requires h >= r * {k};',))
        add({'category': 'accepted', 'clause': 'requires', 'source': program(
            [comp], [f'  use boss k {{ base = plate; u = 20 mm; v = 20 mm; r = {r} mm; '
                     f'h = {mm(math.ceil(r * float(k)) + rng.randint(0, 3))}; }}'], n()),
            'expected': {'decision': 'accepted', 'predicates': []}})
        comp = boss(clauses=(f'ensures value r * 2 + h <= {2 * hi + 20} mm and h != 0 mm;',))
        add({'category': 'accepted', 'clause': 'ensures_value', 'source': program(
            [comp], [f'  use boss k {{ base = plate; u = 20 mm; v = 20 mm; r = {r} mm; h = {h} mm; }}'], n()),
            'expected': {'decision': 'accepted', 'predicates': []}})

    # --- measured ensures: predicates with their closed-form values and the state each must reach when built
    for i in range(12):
        r, h = rng.randint(2, 6), rng.randint(4, 15)
        vol = math.pi * r * r * h
        up, down = rng.choice((3.2, 3.5)), rng.choice((3.0, 3.1))
        fails = i % 3 == 0  # every third program carries one clause that must fail when measured
        clauses = (f'ensures measured volume(pin) <= {up} * r * r * h;',
                   f'ensures measured volume(pin) >= {3.3 if fails else down} * r * r * h;',
                   'ensures measured extent_z(pin) <= h * 1.01;',
                   'ensures measured extent_x(pin) <= r * 2.02;')
        comp = boss(clauses=clauses)
        add({'category': 'measured', 'clause': 'ensures_measured', 'source': program(
            [comp], [f'  use boss k {{ base = plate; u = 20 mm; v = 20 mm; r = {r} mm; h = {h} mm; }}'], n()),
            'expected': {'decision': 'accepted', 'predicates': [
                {'id': 'ensures.k.1', 'kind': 'volume_le', 'subjects': ['k__pin'], 'limit': up * r * r * h,
                 'value': vol, 'state': 'passed'},
                {'id': 'ensures.k.2', 'kind': 'volume_ge', 'subjects': ['k__pin'],
                 'limit': (3.3 if fails else down) * r * r * h, 'value': vol,
                 'state': 'failed' if fails else 'passed'},
                {'id': 'ensures.k.3', 'kind': 'extent_z_le', 'subjects': ['k__pin'], 'limit': h * 1.01, 'value': h,
                 'state': 'passed'},
                {'id': 'ensures.k.4', 'kind': 'extent_x_le', 'subjects': ['k__pin'], 'limit': r * 2.02,
                 'value': 2 * r, 'state': 'passed'}]}})
    for i in range(6):
        r, gap = rng.randint(2, 4), rng.randint(3, 8)
        fails = i % 2 == 1
        limit = gap + 1 if fails else gap - 1
        comp = pins(clauses=(f'ensures measured distance(a, b) >= gap {"+" if fails else "-"} 1 mm;',))
        add({'category': 'measured', 'clause': 'ensures_measured', 'source': program(
            [comp], [f'  use pins two {{ base = plate; r = {r} mm; gap = {gap} mm; }}'], n()),
            'expected': {'decision': 'accepted', 'predicates': [
                {'id': 'ensures.two.1', 'kind': 'clearance_ge', 'subjects': ['two__a', 'two__b'], 'limit': limit,
                 'value': gap, 'state': 'failed' if fails else 'passed'}]}})
    # a nested instance scopes its predicate id by the full instance path
    comp_outer = ('component outer(base: solid, r: length) {\n'
                  '  use boss inner { base = base; u = 30 mm; v = 20 mm; r = r; h = 6 mm; }\n'
                  '  name body = inner.body;\n}')
    for r in (2, 3):
        comp = boss(clauses=('ensures measured volume(pin) <= 3.2 * r * r * h;',))
        add({'category': 'measured', 'clause': 'ensures_measured', 'source': program(
            [comp, comp_outer], [f'  use outer o {{ base = plate; r = {r} mm; }}'], n()),
            'expected': {'decision': 'accepted', 'predicates': [
                {'id': 'ensures.o__inner.1', 'kind': 'volume_le', 'subjects': ['o__inner__pin'],
                 'limit': 3.2 * r * r * 6, 'value': math.pi * r * r * 6, 'state': 'passed'}]}})

    # --- seeded violations: MEL-C025 at the call (where, requires) or at the clause (ensures value)
    for i in range(12):
        hi = rng.randint(5, 9)
        r = hi + rng.randint(1, 5) if i % 2 == 0 else 0
        comp = boss(where_r=f' where 0 mm < r and r <= {hi} mm')
        src = program([comp], [f'  use boss k {{ base = plate; u = 20 mm; v = 20 mm; r = {r} mm; h = 9 mm; }}'], n())
        add({'category': 'violation', 'clause': 'where', 'source': src, 'expected': {
            'decision': 'refused', 'code': 'MEL-C025', 'at': _pos(src, 'use boss k', f'r = {r} mm;', plus=4),
            'message_has': [f'r where 0 mm < r and r <= {hi} mm', f'r = {r} mm']}})
        r = rng.randint(3, 6)
        h = rng.randint(1, r - 1)
        comp = boss(clauses=('requires h >= r;',))
        src = program([comp], [f'  use boss k {{ base = plate; u = 20 mm; v = 20 mm; r = {r} mm; h = {h} mm; }}'],
                      n())
        add({'category': 'violation', 'clause': 'requires', 'source': src, 'expected': {
            'decision': 'refused', 'code': 'MEL-C025', 'at': _pos(src, 'use boss k', 'k {'),
            'message_has': ['requires h >= r', f'h = {h} mm', f'r = {r} mm']}})
        limit = rng.randint(4, 8)
        r = rng.randint(limit // 2 + 1, 9)
        comp = boss(clauses=(f'ensures value r * 2 <= {limit} mm;',))
        src = program([comp], [f'  use boss k {{ base = plate; u = 20 mm; v = 20 mm; r = {r} mm; h = 9 mm; }}'], n())
        add({'category': 'violation', 'clause': 'ensures_value', 'source': src, 'expected': {
            'decision': 'refused', 'code': 'MEL-C025', 'at': _pos(src, 'ensures value'),
            'message_has': [f'ensures value r * 2 <= {limit} mm', f'r = {r} mm']}})

    # --- static contract faults
    def fault(kind, comp, body, code, where):
        src = program([comp], body, n())
        add({'category': 'fault', 'clause': kind, 'source': src,
             'expected': {'decision': 'refused', 'code': code, 'at': where(src)}})
    use = ['  use boss k { base = plate; u = 20 mm; v = 20 mm; r = 3 mm; h = 9 mm; }']
    for i in range(2):
        fault('reads_later_param', boss(where_r=' where r < h'), use, 'MEL-C006', lambda s: _pos(s, 'r < h', 'r < h', plus=4))
        fault('reads_let_in_requires', boss(clauses=('requires q > 0 mm;',)), use, 'MEL-C006',
              lambda s: _pos(s, 'requires q', 'q >'))
        fault('reads_step', boss(clauses=('ensures value pin > 0 mm;',)), use, 'MEL-C006',
              lambda s: _pos(s, 'ensures value pin', 'pin'))
        fault('unknown_measure', boss(clauses=('ensures measured mass(pin) <= 1 kg;',)), use, 'MEL-C027',
              lambda s: _pos(s, 'mass(pin)', 'mass'))
        fault('measure_arity', boss(clauses=('ensures measured distance(pin) >= 1 mm;',)), use, 'MEL-C027',
              lambda s: _pos(s, 'distance(pin)', 'distance'))
        fault('measure_direction', boss(clauses=('ensures measured extent_z(pin) >= 1 mm;',)), use, 'MEL-C027',
              lambda s: _pos(s, 'extent_z(pin) >=', '>='))
        fault('measure_unknown_step', boss(clauses=('ensures measured volume(cap) <= 1 mm;',)), use, 'MEL-C006',
              lambda s: _pos(s, 'volume(cap)', 'cap'))
        fault('measure_dimension', boss(clauses=('ensures measured volume(pin) <= r * h;',)), use, 'MEL-C010',
              lambda s: _pos(s, 'volume(pin) <= r * h', 'r * h'))
        fault('compare_dimensions', boss(clauses=('requires h > 2;',)), use, 'MEL-C010',
              lambda s: _pos(s, 'requires h > 2', 'h > 2'))
        fault('undecided', boss(clauses=('requires sqrt(r * r * 2) * sqrt(2 * h * h) == 2 * r * h;',)), use,
              'MEL-C026', lambda s: _pos(s, 'requires sqrt', 'sqrt'))
        fault('where_on_solid', boss().replace('base: solid', 'base: solid where base > 0 mm'), use, 'MEL-C027',
              lambda s: _pos(s, 'where base', 'base >'))

    # --- interface edits: (before, after, touches the interface?)
    base = boss(where_r=' where 0 mm < r', clauses=('requires h >= r;', 'ensures measured volume(pin) <= 4 * r * r * h;'))
    call = ['  use boss k { base = plate; u = 20 mm; v = 20 mm; r = 3 mm; h = 9 mm; }']
    edits = [
        ('where_bound', base.replace('where 0 mm < r', 'where 0 mm < r and r <= 20 mm'), True),
        ('where_removed', base.replace(' where 0 mm < r', ''), True),
        ('requires_changed', base.replace('requires h >= r;', 'requires h >= r / 2;'), True),
        ('requires_added', base.replace('requires h >= r;', 'requires h >= r;\n  requires h <= 50 mm;'), True),
        ('ensures_limit', base.replace('<= 4 * r * r * h', '<= 5 * r * r * h'), True),
        ('ensures_removed', base.replace('\n  ensures measured volume(pin) <= 4 * r * r * h;', ''), True),
        ('param_type', base.replace('u: length', 'u: number').replace('[["circle", u, v, r]]',
                                                                       '[["circle", u * 1 mm, v, r]]'), True),
        ('param_renamed', base.replace('v: length', 'w: length').replace('[["circle", u, v, r]]',
                                                                          '[["circle", u, w, r]]'), None),
        ('body_offset', base.replace('offset = 10 mm', 'offset = 10 mm + 0 mm'), False),
        ('body_let', base.replace('  sketch c {', '  let rr = r;\n  sketch c {').replace('0 mm, 0 mm, r]', '0 mm, 0 mm, rr]'),
         False),
        ('body_profile', base.replace('[["circle", u, v, r]]', '[["circle", u, v, r * 1]]'), False),
        ('body_comment', base.replace('  extrude pin {', '  // the pin\n  extrude pin {'), False),
        ('format_only', base.replace('requires h >= r;', 'requires   h>=r ;'), False),
    ]
    for kind, after, touches in edits:
        before_src = program([base], call, n())
        after_call = {'param_renamed': [c.replace('v = 20 mm', 'w = 20 mm') for c in call],
                      'param_type': [c.replace('u = 20 mm', 'u = 20') for c in call]}.get(kind, call)
        add({'category': 'interface', 'clause': kind, 'source': before_src,
             'after': program([after], after_call, len(rows)),
             'expected': {'interface_changed': True if touches is None else touches}})
    return rows


def freeze(_args) -> int:
    from engineering.language.parser import parse_v0_4
    out = FROZEN / 'corpus.json'
    if out.exists():
        print('already frozen; never regenerate a frozen corpus')
        return 2
    rows = generate()
    for row in rows:  # every program must parse (nothing else is run before freezing)
        parse_v0_4(row['source'].encode())
        if 'after' in row:
            parse_v0_4(row['after'].encode())
        row['source_sha256'] = hashlib.sha256(row['source'].encode()).hexdigest()
    counts: dict = {}
    for r in rows:
        key = f"{r['category']}:{r['clause']}"
        counts[key] = counts.get(key, 0) + 1
    payload = {'plan': 'MEL 0.4 R3 (docs/plans/2026-12-21-mel-r3-contracts.md)', 'frozen': '2026-12-22',
               'seed': SEED, 'count': len(rows), 'counts': counts, 'rows': rows}
    FROZEN.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    print(out, hashlib.sha256(out.read_bytes()).hexdigest(), len(rows), counts)
    return 0


def _frozen() -> dict:
    data = (FROZEN / 'corpus.json').read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != FROZEN_CORPUS_SHA256:
        raise SystemExit(f'frozen corpus {digest} != {FROZEN_CORPUS_SHA256}; refusing to run')
    return json.loads(data)


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


def corpus_gate(payload: dict) -> dict:
    import mirum_recheck
    from engineering.language.diagnostics import MelError
    from engineering.language.formatter import format_source
    from engineering.language.parser import parse_v0_4
    from engineering.language.semantic import compile_construction
    from engineering.program.certificate import certificate
    from engineering.program.construct_session import ConstructSession
    from engineering.program.source_map import source_map
    rows = []
    for row in payload['rows']:
        src = row['source'].encode()
        smap = source_map(src)
        exp = row['expected']
        out = {'id': row['id'], 'category': row['category'], 'clause': row['clause']}
        try:
            c = compile_construction(src)
            cert = certificate(c, smap)
            r = mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=cert, source=src)
            preds = [p for p in json.loads(c.ir_bytes)['check_plan']['predicates'] if p['id'].startswith('ensures.')]
            out.update(decision='accepted', ir_sha256=c.ir_sha256, work_units=c.work_units, agree=r['agree'],
                       differences=r['differences'][:3],
                       contract_obligations=len(c.contract_obligations),
                       predicates=[{'id': p['id'], 'kind': p['kind'], 'subjects': p['subjects'],
                                    'limit': p['limit']['value']} for p in preds],
                       not_evaluated_listed=sorted(p['id'] for p in preds) == sorted(
                           i for i in cert['assumptions']['not_evaluated'] if i.startswith('ensures.')),
                       requirements_unaffected=c.fixed_requirements_sha256 == _fixed_without_ensures(c))
        except MelError as exc:
            d = exc.diagnostic
            r = mirum_recheck.recheck(smap, ir_bytes=None, compiler_code=d.code, source=src)
            rs = r['decision'].get('rechecker_span') or {}
            out.update(decision='refused', code=d.code, line=d.span.start.line, column=d.span.start.column,
                       message=d.message, agree=r['agree'],
                       same_span=(rs.get('line'), rs.get('column')) == (d.span.start.line, d.span.start.column))
        if row['category'] == 'interface':
            after = row['after'].encode()
            ca = compile_construction(after)
            before_if, after_if = dict(c.interfaces), dict(ca.interfaces)
            changed = before_if != after_if
            guarded = ConstructSession(build=False, fixed_contracts=True)
            guarded.propose(src)
            proposal = guarded.propose(after)
            open_ = ConstructSession(build=False)
            open_.propose(src)
            reviewed = open_.propose(after)
            smap_a = source_map(after)
            ra = mirum_recheck.recheck(smap_a, ir_bytes=ca.ir_bytes, certificate=certificate(ca, smap_a), source=after)
            out.update(interface_changed=changed, guarded_accepted=proposal.accepted,
                       guarded_reason=(proposal.diagnostic or {}).get('code'),
                       review_flagged=bool(reviewed.contract_changes), after_agree=ra['agree'])
            out['as_expected'] = (changed == exp['interface_changed'] and proposal.accepted == (not changed)
                                  and (proposal.diagnostic or {}).get('code') == ('contract_changed' if changed
                                                                                 else None)
                                  and reviewed.accepted and bool(reviewed.contract_changes) == changed
                                  and ra['agree'])
        elif exp['decision'] == 'accepted':
            want = [{k: p[k] for k in ('id', 'kind', 'subjects')} for p in exp['predicates']]
            got = [{k: p[k] for k in ('id', 'kind', 'subjects')} for p in out.get('predicates', [])]
            limits = all(_close(p['limit'], q['limit']) for p, q in zip(exp['predicates'], out.get('predicates', [])))
            out['as_expected'] = (out['decision'] == 'accepted' and want == got and limits
                                  and out['not_evaluated_listed'] and out['requirements_unaffected'])
        else:
            out['as_expected'] = (out['decision'] == 'refused' and out['code'] == exp['code']
                                  and [out['line'], out['column']] == exp['at']
                                  and all(m in out['message'] for m in exp.get('message_has', [])))
        once = format_source(src)
        out['format_round_trip'] = parse_v0_4(once.encode()) == parse_v0_4(src) and format_source(once) == once
        rows.append(out)
    by: dict = {}
    for r in rows:
        s = by.setdefault(f"{r['category']}:{r['clause']}", {'programs': 0, 'as_expected': 0})
        s['programs'] += 1
        s['as_expected'] += r['as_expected']
    accepted = [r for r in rows if r['decision'] == 'accepted']
    refused = [r for r in rows if r['decision'] == 'refused']

    def count(cat, clause=None):
        return sum(v['programs'] for k, v in by.items() if k.startswith(cat + ':') and (clause is None or
                                                                                           k.endswith(':' + clause)))
    summary = {'programs': len(rows), 'by': by, 'missed': [r['id'] for r in rows if not r['as_expected']],
               'agree': sum(r['agree'] for r in rows), 'same_span': sum(r['same_span'] for r in refused),
               'refused': len(refused), 'accepted': len(accepted),
               'format_round_trip': sum(r['format_round_trip'] for r in rows)}
    summary['item2_passed'] = (all(count('violation', c) >= 10 for c in ('where', 'requires', 'ensures_value'))
                               and all(count('accepted', c) >= 10 for c in ('where', 'requires', 'ensures_value'))
                               and count('measured') >= 10
                               and all(v['as_expected'] == v['programs'] for k, v in by.items()
                                       if k.split(':')[0] in ('accepted', 'violation', 'fault')))
    summary['item3_pure_passed'] = all(v['as_expected'] == v['programs'] for k, v in by.items()
                                       if k.startswith('measured:'))
    summary['item4_passed'] = all(v['as_expected'] == v['programs'] for k, v in by.items()
                                  if k.startswith('interface:'))
    summary['rechecker_passed'] = summary['agree'] == len(rows) and summary['same_span'] == len(refused)
    summary['format_passed'] = summary['format_round_trip'] == len(rows)
    summary['verdict_digest'] = hashlib.sha256(json.dumps(
        [{k: r.get(k) for k in ('id', 'decision', 'code', 'line', 'column', 'ir_sha256', 'work_units',
                                'interface_changed')} for r in rows],
        sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return {'summary': summary, 'rows': rows}


def _fixed_without_ensures(c) -> str:
    from engineering.program.ir_v0_2 import fixed_requirements_sha256
    preds = [p for p in c.ir.check_plan.predicates if p.id.startswith('require.')]
    return fixed_requirements_sha256(preds, c.ir.check_plan.reads)


def m3_unchanged() -> dict:
    """Item 1: contract-free components compile exactly as in M3 (the M3 gate's verdict digest)."""
    spec = __import__('importlib.util').util.spec_from_file_location('mel_m3', ROOT / 'scripts/mel_m3.py')
    mod = __import__('importlib.util').util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    corpus = mod.corpus_gate(mod._frozen())['summary']
    want = '522aaad35ed6b72c116ce7de8a4bc35d5f9587cb80f6e2e1479b6e8fa4bb6c0e'
    return {'verdict_digest': corpus['verdict_digest'], 'expected': want,
            'equivalent': corpus['equivalence'], 'passed': corpus['verdict_digest'] == want and corpus['item1_passed']}


def measured(payload: dict) -> dict:
    """Item 3 in the gate image: build every measured program with OCCT and compare each ensures predicate's
    state and value with the closed form; the rechecker agrees with the certificate and the measurement."""
    import mirum_recheck
    from engineering.language.semantic import compile_construction
    from engineering.program.adapters.occt import OcctConstructAdapter
    from engineering.program.certificate import certificate
    from engineering.program.source_map import source_map
    import tempfile
    rows = []
    adapter = OcctConstructAdapter()
    for row in payload['rows']:
        if row['category'] != 'measured':
            continue
        src = row['source'].encode()
        c = compile_construction(src)
        out_dir = Path(tempfile.mkdtemp(prefix='r3-'))
        result = adapter.build_sync(c.ir, out_dir)
        got = {p['id']: p for p in result.predicates} if result.ok else {}
        checks = []
        for p in row['expected']['predicates']:
            g = got.get(p['id'], {})
            value_ok = isinstance(g.get('value'), (int, float)) and abs(g['value'] - p['value']) <= 1e-4 * max(
                1.0, abs(p['value']))
            checks.append({'id': p['id'], 'state': g.get('state'), 'expected_state': p['state'],
                           'value': g.get('value'), 'closed_form': p['value'],
                           'ok': g.get('state') == p['state'] and value_ok})
        if result.ok:  # as scripts/mel_r5.py records a build for the certificate
            measurement = {'ok': True, 'measured': dict(result.measured), 'reread': dict(result.reread),
                           'predicates': [dict(p) for p in result.predicates], 'step_sha256': result.step_sha256}
        else:
            measurement = {'ok': False, 'error': {'code': result.diagnostics[0].code if result.diagnostics else None}}
        smap = source_map(src)
        cert = certificate(c, smap, measurement=measurement)
        r = mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=cert, measurement=measurement, source=src)
        rows.append({'id': row['id'], 'built': result.ok, 'checks': checks, 'agree': r['agree'],
                     'differences': r['differences'][:3], 'ok': result.ok and all(x['ok'] for x in checks)
                     and r['agree']})
    summary = {'programs': len(rows), 'built': sum(r['built'] for r in rows), 'ok': sum(r['ok'] for r in rows),
               'predicates': sum(len(r['checks']) for r in rows),
               'failed_as_expected': sum(1 for r in rows for x in r['checks']
                                         if x['expected_state'] == 'failed' and x['ok'])}
    summary['passed'] = summary['ok'] == len(rows) and len(rows) >= 10
    return {'summary': summary, 'rows': rows}


def environment() -> dict:
    return {'python': sys.version.split()[0], 'platform': platform.platform(), 'cpu_count': os.cpu_count(),
            'ci_job': os.environ.get('MEL_R3_CI_JOB'), 'image': os.environ.get('MIRUM_IMAGE_DIGEST')}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('freeze', 'all', 'measured'))
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        return freeze(args)
    payload = _frozen()
    if args.command == 'measured':
        result = {'measured': measured(payload), 'environment': environment(),
                  'frozen_corpus_sha256': FROZEN_CORPUS_SHA256}
        ok = result['measured']['summary']['passed']
    else:
        corpus = corpus_gate(payload)
        result = {'corpus': corpus, 'm3_unchanged': m3_unchanged(), 'environment': environment(),
                  'frozen_corpus_sha256': FROZEN_CORPUS_SHA256,
                  'm4_patches': 'not applicable: no M4 structured patches exist on main; '
                                'ConstructSession(fixed_contracts=True) is the path they will take'}
        s = corpus['summary']
        ok = (s['item2_passed'] and s['item3_pure_passed'] and s['item4_passed'] and s['rechecker_passed']
              and s['format_passed'] and result['m3_unchanged']['passed'])
    text_out = json.dumps(result, indent=1, sort_keys=True) + '\n'
    if args.out:
        Path(args.out).write_text(text_out, encoding='utf-8')

    def brief(d):
        return {k: (brief(v) if isinstance(v, dict) else v) for k, v in d.items() if k != 'rows'}
    print(json.dumps(brief(result), sort_keys=True))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
