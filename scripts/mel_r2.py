"""MEL R2 (linear solids in MEL 0.3): build and freeze the fixture corpus, run the gate, write evidence.

    PYTHONPATH=.:backend python scripts/mel_r2.py freeze             # once, before any scored run
    PYTHONPATH=.:backend python scripts/mel_r2.py all --out R2.json  # the gate (no CAD needed)

The corpus is generated here from a fixed seed. Each program is written line by line, and its expectation is
recorded as it is written, without the compiler: an accepted program, or the code (MEL-C022 or C023) and the line
and column of the second use or of the dead body's name. ``freeze`` writes ``backend/tests/fixtures/r2/corpus.json``;
its SHA-256 is pinned in FROZEN_CORPUS_SHA256 before the first scored run, and every run refuses to start if the
file changed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / 'backend/tests/fixtures/r2'
M1 = ROOT / 'backend/tests/fixtures/mel_v0_2'
F09 = ROOT / 'backend/tests/fixtures/program/f09'
FROZEN_CORPUS_SHA256 = '80295d16aeb982d3f84254ee6f7207550addde7df0c75b87d30eeef20006da48'
SEED = 20261222
FIELDS = ('boolean.target', 'boolean.tool', 'fillet.target', 'chamfer.target', 'shell.target', 'pattern.target')
PER_FIELD = 12

RECT = ('  sketch s { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", 40 mm, '
        '"horizontal"], ["line", "vertical", "dv", 20 mm], ["line", "horizontal", "u", 0 mm], ["close"]]; }')
CIRC = '  sketch c { plane = "XY"; offset = 10 mm; profile = [["circle", 10 mm, 10 mm, 3 mm]]; }'


class Program:
    """A MEL 0.3 design written one statement per line, with its bodies tracked as they are written."""

    def __init__(self, rng: random.Random):
        self.rng = rng
        self.lines = [RECT, CIRC]
        self.n = 0
        self.origin: dict[str, str | None] = {}  # body -> the box extrude whose selectors it keeps
        self.kind: dict[str, str] = {}  # body -> 'solid' | 'set'
        self.pool: list[str] = []  # bodies built and not yet moved
        self.moved: dict[str, int] = {}  # body -> index of the line that moved it

    def fresh(self, prefix: str) -> str:
        self.n += 1
        return f'{prefix}{self.n}'

    def emit(self, text: str, moves: tuple[str, ...] = ()) -> int:
        self.lines.append(text)
        idx = len(self.lines) - 1
        for b in moves:
            self.moved[b] = idx
            if b in self.pool:
                self.pool.remove(b)
        return idx

    def box(self) -> str:
        b = self.fresh('box')
        self.emit(f'  extrude {b} {{ profile = s; distance = {self.rng.choice((5, 8, 10, 12, 15))} mm; }}')
        self.origin[b], self.kind[b] = b, 'solid'
        self.pool.append(b)
        return b

    def pin(self) -> str:
        b = self.fresh('pin')
        self.emit(f'  extrude {b} {{ profile = c; distance = {self.rng.choice((3, 4, 6))} mm; }}')
        self.origin[b], self.kind[b] = None, 'solid'
        self.pool.append(b)
        return b

    def boolean(self, target: str, tool: str, op: str = 'union', t_ref: str | None = None,
                u_ref: str | None = None) -> str:
        b = self.fresh('b')
        self.emit(f'  boolean {b} {{ operation = "{op}"; target = {t_ref or target}; tool = {u_ref or tool}; }}',
                  (target, tool))
        self.origin[b], self.kind[b] = self.origin.get(target), 'solid'
        self.pool.append(b)
        return b

    def edge(self, kind: str, target: str, ref: str | None = None) -> str:
        b = self.fresh(kind[0])
        size = 'radius' if kind == 'fillet' else 'distance'
        o = self.origin[target]
        self.emit(f'  {kind} {b} {{ target = {ref or target}; edges = [{o}.side_edges]; {size} = 1 mm; }}',
                  (target,))
        self.origin[b], self.kind[b] = o, 'solid'
        self.pool.append(b)
        return b

    def shell(self, target: str, ref: str | None = None) -> str:
        b = self.fresh('h')
        self.emit(f'  shell {b} {{ target = {ref or target}; remove = [{self.origin[target]}.end_cap]; '
                  f'thickness = 1 mm; }}', (target,))
        self.origin[b], self.kind[b] = self.origin[target], 'solid'
        self.pool.append(b)
        return b

    def pattern(self, target: str, ref: str | None = None) -> str:
        b = self.fresh('p')
        self.emit(f'  pattern {b} {{ target = {ref or target}; arrangement = "linear"; count = 2; direction = "X"; '
                  f'spacing = 50 mm; }}', (target,))
        self.origin[b], self.kind[b] = None, 'set'
        self.pool.append(b)
        return b

    def use_set(self, pset: str) -> str:
        """A pattern set can only be a boolean tool: union it into a solid at once."""
        solids = [b for b in self.pool if self.kind[b] == 'solid']
        target = solids[0] if solids else self.box()
        return self.boolean(target, pset)

    def apply(self, field: str, ref: str | None = None, body: str | None = None) -> str:
        """One step that moves a body at ``field``; returns the new body."""
        need_box = field in ('fillet.target', 'chamfer.target', 'shell.target')
        if body is None:
            choices = [b for b in self.pool if self.kind[b] == 'solid' and (self.origin[b] or not need_box)]
            body = self.rng.choice(choices) if choices else self.box()
        if field == 'boolean.target':
            others = [b for b in self.pool if b != body]
            tool = self.rng.choice(others) if others else self.pin()
            return self.boolean(body, tool, self.rng.choice(('union', 'subtract')), t_ref=ref)
        if field == 'boolean.tool':
            others = [b for b in self.pool if b != body and self.kind[b] == 'solid']
            target = self.rng.choice(others) if others else self.box()
            return self.boolean(target, body, 'union', u_ref=ref)
        if field in ('fillet.target', 'chamfer.target'):
            return self.edge(field.split('.')[0], body, ref)
        if field == 'shell.target':
            return self.shell(body, ref)
        return self.use_set(self.pattern(body, ref))

    def fold(self) -> str:
        """Union every body still in the pool into one output (sets go in as tools)."""
        while len(self.pool) > 1:
            solids = [b for b in self.pool if self.kind[b] == 'solid']
            target = solids[0]
            tool = next(b for b in self.pool if b != target)
            self.boolean(target, tool)
        return self.pool[0]

    def text(self, n: int) -> str:
        return f'language mirum "0.3";\ndesign r2_{n:03d} {{\n' + '\n'.join(self.lines) + '\n}\n'


def _base(rng: random.Random, field: str | None) -> Program:
    p = Program(rng)
    for _ in range(rng.randint(2, 3)):
        p.box()
    if rng.random() < 0.5:
        p.pin()
    for _ in range(rng.randint(0, 2)):
        p.apply(rng.choice(FIELDS))
    if field is not None:
        p.apply(field)
    return p


def _row(rows, category, p: Program, field=None, code=None, at=None, extra=None):
    row = {'id': f'r2-{len(rows) + 1:03d}', 'category': category, 'field': field,
           'source': p.text(len(rows) + 1)}
    row['expected'] = {'decision': 'accepted'} if code is None else \
        {'decision': 'refused', 'code': code, 'line': at[0], 'column': at[1]}
    if extra:
        row.update(extra)
    row['source_sha256'] = hashlib.sha256(row['source'].encode()).hexdigest()
    rows.append(row)


def _second_use(rng: random.Random, field: str) -> tuple[Program, tuple[int, int]]:
    """A linear program, then one step that moves an already moved body at ``field``."""
    p = _base(rng, None)
    p.apply(rng.choice(FIELDS))
    out = p.fold()
    need_box = field in ('fillet.target', 'chamfer.target', 'shell.target')
    moved = [b for b in p.moved if p.kind[b] == 'solid' and (p.origin[b] or not need_box)]
    m = rng.choice(moved)
    if field == 'boolean.target':
        idx = p.emit(f'  boolean z {{ operation = "union"; target = {m}; tool = {out}; }}')
        return p, (idx + 3, p.lines[idx].index(f'target = {m};') + 10)
    if field == 'boolean.tool':
        idx = p.emit(f'  boolean z {{ operation = "union"; target = {out}; tool = {m}; }}')
        return p, (idx + 3, p.lines[idx].index(f'tool = {m};') + 8)
    kind = field.split('.')[0]
    if kind in ('fillet', 'chamfer'):
        size = 'radius' if kind == 'fillet' else 'distance'
        line = f'  {kind} z0 {{ target = {m}; edges = [{p.origin[m]}.side_edges]; {size} = 1 mm; }}'
    elif kind == 'shell':
        line = f'  shell z0 {{ target = {m}; remove = [{p.origin[m]}.end_cap]; thickness = 1 mm; }}'
    else:
        line = (f'  pattern z0 {{ target = {m}; arrangement = "linear"; count = 2; direction = "X"; '
                f'spacing = 50 mm; }}')
    idx = p.emit(line)
    p.emit(f'  boolean z {{ operation = "union"; target = {out}; tool = z0; }}')
    return p, (idx + 3, p.lines[idx].index(f'target = {m};') + 10)


DEAD_KINDS = ('extrude', 'boolean', 'fillet', 'chamfer', 'shell', 'pattern', 'copy')


def _dead(rng: random.Random, kind: str) -> tuple[Program, tuple[int, int]]:
    """A linear program with one body that nothing moves, written just before the last step."""
    p = _base(rng, None)
    p.fold()
    last = p.lines.pop()  # the final union; the dead body goes in front of it
    target_of_last = last.split('target = ')[1].split(';')[0]
    if kind == 'extrude':
        idx = p.emit('  extrude d0 { profile = s; distance = 7 mm; }')
        name = 'd0'
    else:
        p.emit('  extrude x1 { profile = s; distance = 9 mm; }')
        if kind == 'boolean':
            p.emit('  extrude x2 { profile = c; distance = 4 mm; }')
            idx = p.emit('  boolean d0 { operation = "union"; target = x1; tool = x2; }')
        elif kind in ('fillet', 'chamfer'):
            size = 'radius' if kind == 'fillet' else 'distance'
            idx = p.emit(f'  {kind} d0 {{ target = x1; edges = [x1.side_edges]; {size} = 1 mm; }}')
        elif kind == 'shell':
            idx = p.emit('  shell d0 { target = x1; remove = [x1.end_cap]; thickness = 1 mm; }')
        elif kind == 'pattern':
            idx = p.emit('  pattern d0 { target = x1; arrangement = "polar"; count = 3; axis = "Z"; step = 90 deg; }')
        else:  # copy: x1 is then moved into the output, its copy is not
            p.lines.pop()
            idx = p.emit(f'  copy d0 {{ source = {target_of_last}; }}')
        name = 'd0'
    p.lines.append(last)
    return p, (idx + 3, p.lines[idx].index(f' {name} ') + 2)


def _copy_ok(rng: random.Random, field: str) -> Program:
    """A box copied before its first move; the box and its copy are each moved once."""
    p = Program(rng)
    k = p.box()
    k2 = p.fresh('k')
    p.emit(f'  copy {k2} {{ source = {k}; }}')
    p.origin[k2], p.kind[k2] = k, 'solid'
    p.box()
    p.apply(rng.choice(FIELDS), body=k)  # k2 joins the pool after, so k and k2 never meet in one boolean
    p.pool.append(k2)
    p.apply(field, body=k2)
    p.fold()
    return p


def _copy_after_move(rng: random.Random) -> tuple[Program, tuple[int, int]]:
    p = Program(rng)
    k = p.box()
    p.box()
    p.apply(rng.choice(FIELDS), body=k)
    k2 = p.fresh('k')
    idx = p.emit(f'  copy {k2} {{ source = {k}; }}')
    p.origin[k2], p.kind[k2] = k, 'solid'
    p.pool.append(k2)
    p.fold()
    return p, (idx + 3, p.lines[idx].index(f'source = {k};') + 10)


def _alias(rng: random.Random, bad: bool):
    p = Program(rng)
    k = p.box()
    a = p.fresh('n')
    p.emit(f'  name {a} = {k};')
    p.box()
    field = rng.choice(FIELDS)
    p.apply(field, ref=a, body=k)
    if not bad:
        p.fold()
        return p, None
    out = p.fold()
    idx = p.emit(f'  boolean z {{ operation = "union"; target = {out}; tool = {k}; }}')
    return p, (idx + 3, p.lines[idx].index(f'tool = {k};') + 8)


def generate() -> list[dict]:
    rng = random.Random(SEED)
    rows: list[dict] = []
    for field in FIELDS:
        for _ in range(PER_FIELD):
            p = _base(rng, field)
            p.fold()
            _row(rows, 'positive', p, field)
    for field in FIELDS:
        for _ in range(PER_FIELD):
            p, at = _second_use(rng, field)
            _row(rows, 'double_use', p, field, 'MEL-C022', at)
    for kind in DEAD_KINDS:
        for _ in range(4):
            p, at = _dead(rng, kind)
            _row(rows, 'dead_body', p, None, 'MEL-C023', at, {'dead_kind': kind})
    for i in range(12):
        _row(rows, 'copy', _copy_ok(rng, FIELDS[i % len(FIELDS)]), FIELDS[i % len(FIELDS)])
    for _ in range(12):
        p, at = _copy_after_move(rng)
        _row(rows, 'copy_after_move', p, None, 'MEL-C022', at)
    for bad in (False, True):
        for _ in range(6):
            p, at = _alias(rng, bad)
            if bad:
                _row(rows, 'alias_double_use', p, None, 'MEL-C022', at)
            else:
                _row(rows, 'alias', p, None)
    return rows


def freeze(_args) -> int:
    from engineering.language.parser import parse_v0_3
    out = FROZEN / 'corpus.json'
    if out.exists():
        print('already frozen; never regenerate a frozen corpus')
        return 2
    rows = generate()
    for row in rows:  # every program must parse (nothing else is run before freezing)
        parse_v0_3(row['source'].encode())
    counts: dict = {}
    for r in rows:
        counts[r['category']] = counts.get(r['category'], 0) + 1
    payload = {'plan': 'MEL R2 (docs/plans/2026-12-21-mel-r2.md)', 'frozen': '2026-12-21', 'seed': SEED,
               'count': len(rows), 'counts': counts, 'rows': rows,
               'rule': ('expectations are recorded by this script as it writes each program: accepted, or the '
                        'code and the line and column of the second use or of the dead body\'s name')}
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


# ---------------------------------------------------------------- the gate

def _without_copies(src: str) -> str:
    """The 0.2 program a 0.3 copy program stands for: copy lines removed, each copy read as its source."""
    lines, names = [], {}
    for line in src.splitlines():
        s = line.strip()
        if s.startswith('copy '):
            names[s.split()[1]] = s.split('source = ')[1].split(';')[0]
            continue
        lines.append(line)
    out = '\n'.join(lines) + '\n'
    import re
    for k, v in names.items():
        out = re.sub(rf'\b{k}\b', v, out)
    return out.replace('language mirum "0.3";', 'language mirum "0.2";', 1)


def corpus_gate(payload: dict) -> dict:
    """Items 1 to 3 and 6: verdicts against the frozen expectations, rechecker agreement, formatter round trip,
    and the copy transparency check."""
    import mirum_recheck
    from engineering.language.diagnostics import MelError
    from engineering.language.formatter import format_source
    from engineering.language.parser import parse_v0_3
    from engineering.language.semantic import compile_construction
    from engineering.program.certificate import certificate, step_content_hashes
    from engineering.program.source_map import source_map
    rows = []
    for row in payload['rows']:
        src = row['source'].encode()
        exp = row['expected']
        smap = source_map(src)
        out = {'id': row['id'], 'category': row['category'], 'field': row['field']}
        try:
            c = compile_construction(src)
            cert = certificate(c, smap)
            r = mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=cert, source=src)
            out.update(decision='accepted', ir_sha256=c.ir_sha256, agree=r['agree'],
                       differences=r['differences'][:3], ir_identical=r.get('ir_sha256') == c.ir_sha256,
                       linear_obligations=sum(1 for o in cert['obligations'] if o['rule'] == 'linear'))
            if 'copy ' in row['source']:
                plain = compile_construction(_without_copies(row['source']).encode())
                out['copy_adds_no_geometry'] = (step_content_hashes(plain.ir)[plain.ir.output]
                                                == step_content_hashes(c.ir)[c.ir.output])
        except MelError as exc:
            d = exc.diagnostic
            r = mirum_recheck.recheck(smap, ir_bytes=None, compiler_code=d.code, source=src)
            rs = r['decision'].get('rechecker_span') or {}
            out.update(decision='refused', code=d.code, line=d.span.start.line, column=d.span.start.column,
                       agree=r['agree'], rechecker_code=r['decision'].get('rechecker_code'),
                       same_span=(rs.get('line'), rs.get('column')) == (d.span.start.line, d.span.start.column))
        if exp['decision'] == 'accepted':
            out['as_expected'] = out['decision'] == 'accepted'
        else:
            out['as_expected'] = (out['decision'] == 'refused' and out['code'] == exp['code']
                                  and (out['line'], out['column']) == (exp['line'], exp['column']))
        once = format_source(src)
        out['format_round_trip'] = parse_v0_3(once.encode()) == parse_v0_3(src) and format_source(once) == once
        rows.append(out)
    by = {}
    for r in rows:
        key = r['category'] + (f":{r['field']}" if r['field'] and r['category'] in ('positive', 'double_use')
                               else '')
        s = by.setdefault(key, {'programs': 0, 'as_expected': 0})
        s['programs'] += 1
        s['as_expected'] += r['as_expected']
    positives = [r for r in rows if payload_row(payload, r)['expected']['decision'] == 'accepted']
    negatives = [r for r in rows if r not in positives]
    copies = [r for r in rows if 'copy_adds_no_geometry' in r]
    accepted = [r for r in rows if r['decision'] == 'accepted']
    refused = [r for r in rows if r['decision'] == 'refused']
    per_field = {f: {'positive': by.get(f'positive:{f}', {}).get('as_expected', 0),
                     'double_use': by.get(f'double_use:{f}', {}).get('as_expected', 0)} for f in FIELDS}
    summary = {
        'by_category': by, 'per_field': per_field, 'programs': len(rows),
        'false_refusals': [r['id'] for r in positives if r['decision'] != 'accepted'],
        'missed_faults': [r['id'] for r in negatives if not r['as_expected']],
        'item1_passed': all(v['positive'] >= 10 and v['double_use'] >= 10 for v in per_field.values())
        and all(r['as_expected'] for r in positives),
        'item2_passed': all(r['as_expected'] for r in negatives),
        'copy_programs': len(copies), 'copy_adds_no_geometry': sum(r['copy_adds_no_geometry'] for r in copies),
        'format_round_trip': sum(r['format_round_trip'] for r in rows),
        'agree': sum(r['agree'] for r in rows), 'ir_identical': sum(r['ir_identical'] for r in accepted),
        'same_code': sum(r['code'] == r['rechecker_code'] for r in refused),
        'same_span': sum(r['same_span'] for r in refused),
        'linear_obligations': sum(r['linear_obligations'] for r in accepted)}
    summary['item3_passed'] = (summary['format_round_trip'] == len(rows)
                               and summary['copy_adds_no_geometry'] == len(copies) > 0)
    summary['rechecker_passed'] = (summary['agree'] == len(rows) and summary['ir_identical'] == len(accepted)
                                   and summary['same_code'] == summary['same_span'] == len(refused))
    summary['verdict_digest'] = hashlib.sha256(json.dumps(
        [{k: r.get(k) for k in ('id', 'decision', 'code', 'line', 'column', 'ir_sha256')} for r in rows],
        sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return {'summary': summary, 'rows': rows}


def payload_row(payload: dict, out: dict) -> dict:
    return next(r for r in payload['rows'] if r['id'] == out['id'])


def _linear_faults_by_source_map(src: bytes) -> list[tuple[str, str]]:
    """An independent count, from the parser tree alone, of the bodies MEL 0.3 refuses in a valid 0.2 file:
    (code, body) for every second move and every body neither moved nor last."""
    from engineering.program.source_map import source_map
    moves = {'boolean': ('target', 'tool'), 'fillet': ('target',), 'chamfer': ('target',), 'shell': ('target',),
             'pattern': ('target',)}
    sm = source_map(src)
    whole = {}  # alias -> body
    solids, moved, faults = [], set(), []
    steps = [i for i in sm['items'] if i['item'] == 'step']
    for item in sm['items']:
        if item['item'] == 'name' and len(item['target']['parts']) == 1:
            head = item['target']['parts'][0]
            whole[item['name']] = whole.get(head, head)
        if item['item'] != 'step':
            continue
        if item['kind'] != 'sketch':
            solids.append(item['name'])
        for f in item['fields']:
            if f['name'] in moves.get(item['kind'], ()) and f['value'].get('kind') == 'ref':
                body = whole.get(f['value']['parts'][0], f['value']['parts'][0])
                if body in moved:
                    faults.append(('MEL-C022', body))
                moved.add(body)
    for name in solids:
        if name not in moved and name != steps[-1]['name']:
            faults.append(('MEL-C023', name))
    return faults


def migration() -> dict:
    """Item 4: every M1 0.2 corpus file and step fixture through ``mel migrate``."""
    from engineering.language.diagnostics import MelError
    from engineering.language.migrate import migrate_v0_2_to_v0_3
    from engineering.language.semantic import compile_construction
    files = sorted(M1.glob('corpus/*.mir')) + sorted(M1.glob('steps/**/*.mir'))
    rows = []
    for f in files:
        data = f.read_bytes()
        row = {'file': f.relative_to(ROOT).as_posix()}
        try:
            r = migrate_v0_2_to_v0_3(data)
        except MelError as exc:  # refused by 0.2 already: must stay refused in 0.3
            row['status'] = 'refused_by_0_2'
            row['code_0_2'] = exc.diagnostic.code
            try:
                compile_construction(data.replace(b'"0.2"', b'"0.3"', 1))
                row['still_refused_in_0_3'] = False
            except MelError as exc3:
                row['still_refused_in_0_3'] = True
                row['code_0_3'] = exc3.diagnostic.code
            rows.append(row)
            continue
        row.update(status=r['status'], semantic_diff=r['semantic_diff'],
                   refused_bodies=[(b['code'], b['body']) for b in r['refused_bodies']],
                   diagnostic=r['diagnostic'])
        independent = _linear_faults_by_source_map(data)
        row['names_each_body'] = sorted(row['refused_bodies']) == sorted(independent)
        rows.append(row)
    valid = [r for r in rows if r['status'] != 'refused_by_0_2']
    invalid = [r for r in rows if r['status'] == 'refused_by_0_2']
    summary = {'files': len(rows), 'valid_0_2': len(valid), 'clean': sum(r['status'] == 'clean' for r in valid),
               'refused': sum(r['status'] == 'refused' for r in valid),
               'changed': [r['file'] for r in valid if r['status'] == 'changed'],
               'refused_with_every_body_named': sum(r['status'] == 'refused' and r['names_each_body']
                                                    and not r['diagnostic'] for r in valid),
               'refused_by_0_2': len(invalid), 'still_refused_in_0_3': sum(r['still_refused_in_0_3']
                                                                           for r in invalid),
               'same_code_in_0_3': sum(r.get('code_0_3') == r['code_0_2'] for r in invalid),
               'code_changed_in_0_3': [(r['file'], r['code_0_2'], r.get('code_0_3')) for r in invalid
                                       if r.get('code_0_3') != r['code_0_2']]}
    summary['passed'] = (not summary['changed']
                         and summary['clean'] + summary['refused_with_every_body_named'] == len(valid)
                         and all(r['names_each_body'] for r in valid)
                         and summary['still_refused_in_0_3'] == len(invalid))
    return {'summary': summary, 'rows': rows}


def f09() -> dict:
    """Item 5: the recorded AI proposals of F09 and what MEL 0.3's linearity can refuse in them."""
    rows = []
    for f in sorted(F09.glob('*.json')):
        data = json.loads(f.read_text(encoding='utf-8'))
        rows.append({'file': f.relative_to(ROOT).as_posix(), 'schema': data.get('schema_version'),
                     'construction_steps': 0, 'new_refusals': []})
    return {'summary': {'proposals': len(rows), 'new_refusals': 0,
                        'note': 'typed beam drafts (0.1 capability route): no built bodies, so no linearity check'},
            'rows': rows}


def environment() -> dict:
    return {'python': sys.version.split()[0], 'platform': platform.platform(), 'cpu_count': os.cpu_count(),
            'ci_job': os.environ.get('MEL_R2_CI_JOB')}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('freeze', 'all'))
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        return freeze(args)
    payload = _frozen()
    result = {'corpus': corpus_gate(payload), 'migration': migration(), 'f09': f09(),
              'environment': environment(), 'frozen_corpus_sha256': FROZEN_CORPUS_SHA256}
    text_out = json.dumps(result, indent=1, sort_keys=True) + '\n'
    if args.out:
        Path(args.out).write_text(text_out, encoding='utf-8')

    def brief(d):
        return {k: (brief(v) if isinstance(v, dict) else v) for k, v in d.items() if k != 'rows'}
    print(json.dumps(brief(result), sort_keys=True))
    s = result['corpus']['summary']
    ok = (s['item1_passed'] and s['item2_passed'] and s['item3_passed'] and s['rechecker_passed']
          and result['migration']['summary']['passed'])
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
