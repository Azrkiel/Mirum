"""MEL R1 (operator obligations in MEL 0.3): build and freeze the expression corpus, run the gate, write evidence.

    PYTHONPATH=.:backend python scripts/mel_r1.py freeze             # once, before any scored run
    PYTHONPATH=.:backend python scripts/mel_r1.py all --out R1.json  # the gate (no CAD needed)
    PYTHONPATH=.:backend python scripts/mel_r1.py verdicts           # the verdict digest only (Windows CI)

The corpus is generated here from a fixed seed, with every expectation computed by this script's own small
evaluator (not the compiler's): for a valid program, the binary64 value the field must compile to; for a seeded
fault, the code and the line and column where it must be reported. ``freeze`` writes
``backend/tests/fixtures/r1/corpus.json``; its SHA-256 is pinned in FROZEN_CORPUS_SHA256 before the first scored
run, and every run refuses to start if the file changed.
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
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / 'backend/tests/fixtures/r1'
FROZEN_CORPUS_SHA256 = '9dec7f75ed2b6a57a792c38aa75cbdead4fc261858a4133b1a7e7f4a79d5ce1a'
SEED = 20261221
VALID_TARGET = 170  # random valid programs, besides the hand-written valid ones

# ---------------------------------------------------------------- the generator's own evaluator
# A node: ('lit', number, unit) | ('bin', op, a, b) | ('sqrt', a) | ('paren', a) | ('neg', a)
FACTORS = {None: ('1', 0), 'mm': ('1', 1), 'cm': ('10', 1), 'm': ('1000', 1), 'in': ('25.4', 1), 'kg': ('1', 0),
           'g': ('0.001', 0)}


def lit(number: str, unit: str | None = None):
    return ('lit', number, unit)


def P(node):
    return ('paren', node) if node[0] == 'bin' else node


def B(op, a, b):
    return ('bin', op, P(a), P(b))


def SQ(a):
    return ('sqrt', a)


def text(node) -> str:
    k = node[0]
    if k == 'lit':
        return node[1] if node[2] is None else f'{node[1]} {node[2]}'
    if k == 'bin':
        return f'{text(node[2])} {node[1]} {text(node[3])}'
    if k == 'sqrt':
        return f'sqrt({text(node[1])})'
    if k == 'paren':
        return f'({text(node[1])})'
    return f'-{text(node[1])}'


def offset_of(node, target) -> int | None:
    """Character offset of ``target`` (by identity) inside ``text(node)``."""
    if node is target:
        return 0
    k = node[0]
    if k == 'bin':
        left = offset_of(node[2], target)
        if left is not None:
            return left
        right = offset_of(node[3], target)
        return None if right is None else len(text(node[2])) + 3 + right
    if k in ('sqrt', 'paren', 'neg'):
        inner = offset_of(node[1], target)
        if inner is None:
            return None
        return inner + {'sqrt': 5, 'paren': 1, 'neg': 1}[k]
    return None


def fval(node) -> float:
    """binary64, as LANGUAGE-0.3.md says: each literal rounded once, left to right, IEEE sqrt."""
    k = node[0]
    if k == 'lit':
        factor = FACTORS[node[2]][0]
        with localcontext() as ctx:
            ctx.prec = 300
            return float(Fraction(Decimal(node[1]) * Decimal(factor)))
    if k == 'bin':
        a, b = fval(node[2]), fval(node[3])
        if node[1] == '+':
            return a + b
        if node[1] == '-':
            return a - b
        if node[1] == '*':
            return a * b
        return a / b if b != 0 else math.inf
    if k == 'sqrt':
        a = fval(node[1])
        return math.sqrt(a) if a >= 0 else math.nan
    if k == 'paren':
        return fval(node[1])
    return -fval(node[1])


def dims(node) -> int:
    """Length exponent (the corpus uses length and dimensionless only, plus kg in the require rows)."""
    k = node[0]
    if k == 'lit':
        return FACTORS[node[2]][1]
    if k == 'bin':
        a, b = dims(node[2]), dims(node[3])
        return a + b if node[1] == '*' else a - b if node[1] == '/' else a
    if k == 'sqrt':
        return dims(node[1]) // 2
    return dims(node[1])


# ---------------------------------------------------------------- programs

HEAD = 'language mirum "0.3";\ndesign r1_{n} {{\n'
SKETCH = ('  sketch s {{\n    plane = "XY";\n    offset = 0 mm;\n    profile = [["circle", 0 mm, 0 mm, {r}]];\n'
          '  }}\n')
EXTRUDE = '  extrude body {{\n    profile = s;\n    distance = {d};\n  }}\n'
REQUIRE = '  require {{\n    mass_max = {m};\n    density = 2700 kg_per_m3;\n  }}\n'


def program(n: int, *, d='10 mm', r='5 mm', lets=(), m=None) -> tuple[str, dict]:
    """Source text and the (line, column) where each placeholder's text starts."""
    lines = HEAD.format(n=n)
    where = {}
    for name, value in lets:
        lines += f'  let {name} = '
        where[f'let:{name}'] = (lines.count('\n') + 1, len(lines.split('\n')[-1]) + 1)
        lines += f'{value};\n'
    sk = SKETCH.format(r=r)
    where['radius'] = (lines.count('\n') + 4, len('    profile = [["circle", 0 mm, 0 mm, ') + 1)
    lines += sk
    where['distance'] = (lines.count('\n') + 3, len('    distance = ') + 1)
    lines += EXTRUDE.format(d=d)
    if m is not None:
        where['mass_max'] = (lines.count('\n') + 2, len('    mass_max = ') + 1)
        lines += REQUIRE.format(m=m)
    lines += '}\n'
    return lines, where


def _len_literal(rng: random.Random):
    unit = rng.choice(('mm', 'mm', 'mm', 'cm', 'in', 'm'))
    value = rng.uniform(0.5, 200.0) / {'mm': 1, 'cm': 10, 'in': 25.4, 'm': 1000}[unit]
    digits = rng.choice((0, 1, 2, 3))
    number = f'{value:.{digits}f}'
    if Decimal(number) <= 0:
        number = '1'
    return lit(number, unit)


def _k(rng: random.Random):
    return lit(rng.choice(('2', '3', '4', '0.5', '1.5', '2.25', '0.1', '7', '10', '0.75')))


def gen_len(rng: random.Random, depth: int):
    """A positive length expression (exact and binary64 both > 0)."""
    if depth <= 0:
        return _len_literal(rng)
    form = rng.choice(('lit', 'add', 'mul', 'div', 'hyp', 'sub', 'ratio', 'mean', 'lit'))
    if form == 'lit':
        return _len_literal(rng)
    if form == 'add':
        return B('+', gen_len(rng, depth - 1), gen_len(rng, depth - 1))
    if form == 'mul':
        return B('*', gen_len(rng, depth - 1), _k(rng))
    if form == 'div':
        return B('/', gen_len(rng, depth - 1), _k(rng))
    if form == 'hyp':
        a, b = gen_len(rng, depth - 1), gen_len(rng, depth - 1)
        return SQ(B('+', B('*', a, a), B('*', b, b)))
    if form == 'sub':
        a = gen_len(rng, depth - 1)
        small = lit(f'{fval(a) * rng.uniform(0.05, 0.45):.3f}', 'mm')
        if Decimal(small[1]) <= 0:
            return a
        return B('-', a, small)
    if form == 'ratio':
        return B('*', gen_len(rng, depth - 1), B('/', _k(rng), _k(rng)))
    a, b, c = gen_len(rng, depth - 1), gen_len(rng, depth - 1), gen_len(rng, depth - 1)
    return B('/', B('*', a, b), c)


HAND_VALID = [
    '5 mm + (0.1 + 0.2 - 0.3) * 1 mm',          # exact zero as a factor is allowed
    '(0.1 + 0.2 - 0.3) * 1 mm + 1 mm',
    '1 mm + 1 mm / (sqrt(2) - 1)',               # decided nonzero divisor with a sqrt
    'sqrt(2 mm * 2 mm)',                         # a perfect square is exact
    '(1 in - 25.4 mm) + 3 mm',                   # an exact zero term
    '1 mm / sqrt(0.25)',
    '100 mm / (3 * 0.1 - 0.3 + 1)',
    '10 mm * sqrt(2) / sqrt(2)',
    '10 mm * (1.4142135623730951 - sqrt(2)) + 5 mm',
    'sqrt(1e-300 * 1e-300) * 1 mm + 1 mm',       # an underflow to zero is finite
    '2 mm * -3 * -1',
    '-(-4 mm)',
    '(((((1 mm)))))',
    '1 m / 1000',
    '1 in * 2',
    'sqrt(3 mm * 3 mm + 4 mm * 4 mm)',
    '0.1 mm + 0.2 mm',
    '1e-3 m + 1 mm',
    '1 mm / (sqrt(3) * sqrt(3) + 1)',            # an undecided zero inside a nonzero divisor is decided
    'sqrt(sqrt(16)) * 1 mm',
]
HAND_VALID_LETS = [
    ([('k', 'sqrt(2)')], '10 mm * k'),
    ([('w', '100 mm / 4'), ('h', 'w / 2 + 1 mm')], 'h'),
    ([('a', '3 mm'), ('b', 'a * a')], 'b / a'),
    ([('area', '6 mm * 7 mm')], 'area / 3 mm'),
    ([('t', '2 mm'), ('u', 't')], 'u + t'),
    ([('d', '[1 mm + 1 mm, 3 mm]'), ('e', '5 mm - 1 mm')], 'e'),
]
ZERO_EXACT = ['2 mm - 2 mm', '1 in - 25.4 mm', '0.1 + 0.2 - 0.3', '1 m - 1000 mm', '3 * 0.1 - 0.3', 'sqrt(4) - 2',
              'sqrt(0.25) - 0.5', '2 cm - 20 mm', '0.3 - 0.1 * 3', '1e-3 m - 1 mm', '7 * 0.1 - 0.7',
              '0.5 * 4 - 2', 'sqrt(9 mm * 1 mm * 1 mm * 1 mm) - 3 mm * 1 mm', '10 / 4 - 2.5', '1.1 * 1.1 - 1.21']
NEG_EXACT = ['4 mm * 1 mm - 5 mm * 1 mm', '1 - 1.0000001', '0.1 + 0.2 - 0.30000000000000004', '2 - 3',
             '1 cm * 1 cm - 101 mm * 1 mm', '0 - 1e-300', '3 * 0.1 - 0.31', '1e-20 - 2e-20', '25.4 mm * 1 mm - 1 in * 1 in',
             '2.25 - 1.5 * 1.5 - 0.000001']
IRRATIONAL = [2, 3, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15]


def _row(n, category, src, where, *, code=None, at=None, field=None, value=None):
    row = {'id': f'r1-{n:03d}', 'category': category, 'source': src,
           'source_sha256': hashlib.sha256(src.encode()).hexdigest()}
    if code is None:
        row['expected'] = {'decision': 'accepted', 'field': field, 'value': repr(value)}
    else:
        row['expected'] = {'decision': 'refused', 'code': code, 'line': at[0], 'column': at[1]}
    return row


def _fault(n, category, expr, target, code, place='distance'):
    off = offset_of(expr, target)
    assert off is not None, (category, text(expr))
    if place == 'distance':
        src, where = program(n, d=text(expr))
        line, col = where['distance']
    else:  # a let that the distance reads
        src, where = program(n, d='x * 1', lets=[('x', text(expr))])
        line, col = where['let:x']
    return _row(n, category, src, where, code=code, at=(line, col + off))


def parse_expr(s: str):
    """A tiny parser for the hand-written expressions above (the generator's own, same grammar)."""
    toks, i = [], 0
    while i < len(s):
        c = s[i]
        if c.isspace():
            i += 1
        elif c in '+-*/()':
            toks.append(c)
            i += 1
        elif c.isdigit():
            j = i
            while j < len(s) and (s[j].isdigit() or s[j] in '.e' or (s[j] == '-' and s[j - 1] == 'e')):
                j += 1
            toks.append(('num', s[i:j]))
            i = j
        else:
            j = i
            while j < len(s) and (s[j].isalnum() or s[j] == '_'):
                j += 1
            toks.append(('id', s[i:j]))
            i = j
    pos = [0]

    def peek():
        return toks[pos[0]] if pos[0] < len(toks) else None

    def take():
        pos[0] += 1
        return toks[pos[0] - 1]

    def expr():
        left = term()
        while peek() in ('+', '-'):
            op = take()
            left = ('bin', op, left, term())
        return left

    def term():
        left = unary()
        while peek() in ('*', '/'):
            op = take()
            left = ('bin', op, left, unary())
        return left

    def unary():
        if peek() == '-':
            take()
            inner = unary()
            if inner[0] == 'lit' and not inner[1].startswith('-'):
                return ('lit', '-' + inner[1], inner[2])
            return ('neg', inner)
        return primary()

    def primary():
        t = take()
        if t == '(':
            inner = expr()
            take()
            return ('paren', inner)
        if t == ('id', 'sqrt'):
            take()
            inner = expr()
            take()
            return ('sqrt', inner)
        if t[0] == 'num':
            nxt = peek()
            if isinstance(nxt, tuple) and nxt[0] == 'id' and nxt[1] in FACTORS:
                take()
                return ('lit', t[1], nxt[1])
            return ('lit', t[1], None)
        return ('ref', t[1])
    return expr()


def generate() -> list[dict]:
    rng = random.Random(SEED)
    rows: list[dict] = []
    n = 0
    # valid: hand-written, then random lengths in four places
    for s in HAND_VALID:
        n += 1
        src, where = program(n, d=s)
        rows.append(_row(n, 'valid', src, where, field='distance', value=fval(parse_expr(s))))
    for lets, d in HAND_VALID_LETS:
        n += 1
        src, where = program(n, d=d, lets=lets)
        rows.append(_row(n, 'valid', src, where, field='distance', value=None))
    produced = 0
    while produced < VALID_TARGET:
        e = gen_len(rng, rng.choice((1, 2, 2, 3)))
        v = fval(e)
        if not (math.isfinite(v) and v > 0) or dims(e) != 1 or len(text(e)) > 400:
            continue
        n += 1
        place = rng.choice(('distance', 'distance', 'distance', 'radius', 'mass'))
        if place == 'distance':
            src, where = program(n, d=text(e))
            rows.append(_row(n, 'valid', src, where, field='distance', value=v))
        elif place == 'radius':
            src, where = program(n, r=text(e))
            rows.append(_row(n, 'valid', src, where, field='radius', value=v))
        else:
            mass = B('/', B('*', e, lit('2', 'kg')), lit('1', 'mm'))
            src, where = program(n, m=text(mass))
            rows.append(_row(n, 'valid', src, where, field='mass_max', value=fval(mass)))
        produced += 1
    # seeded faults
    for k, z in enumerate(ZERO_EXACT * 2):
        n += 1
        zero = ('paren', parse_expr(z))
        num = gen_len(rng, 1) if dims(parse_expr(z)) == 0 else B('*', gen_len(rng, 1), gen_len(rng, 0))
        expr = ('bin', '/', P(num), zero)
        rows.append(_fault(n, 'divide_by_zero', expr, zero, 'MEL-C024', 'let' if k % 5 == 4 else 'distance'))
    for k, neg in enumerate(NEG_EXACT * 3):
        n += 1
        arg = parse_expr(neg)
        root = ('sqrt', arg)
        expr = ('bin', '*', root, lit('1', 'mm')) if dims(arg) == 0 else root
        rows.append(_fault(n, 'negative_sqrt', expr, arg, 'MEL-C024', 'let' if k % 6 == 5 else 'distance'))
    overflow_forms = []
    for e in ('1e300', '1e200', '1e308', '1e250'):
        big = ('bin', '*', lit(e, 'mm'), lit(e))
        overflow_forms.append((('bin', '/', ('paren', big), lit('1', 'm')), big))
        big2 = ('bin', '*', lit(e), lit(e))
        overflow_forms.append((('bin', '*', ('paren', big2), lit('1', 'mm')), big2))
        sq = ('bin', '+', lit('1e308', 'mm'), lit('1e308', 'mm'))
        overflow_forms.append((sq, sq))
        tiny = ('bin', '/', lit('1', 'mm'), lit('1e-' + e[2:]))  # 1e(e) mm, finite
        overflow_forms.append((('bin', '*', ('paren', tiny), lit(f'1e{320 - int(e[2:])}')), None))
    for k, (expr, target) in enumerate(overflow_forms):
        if target is None:  # 1 mm / 1e-300 = 1e300 mm, then times 1e20 overflows at the outer product
            target = expr
        n += 1
        rows.append(_fault(n, 'overflow', expr, target, 'MEL-C024', 'let' if k % 7 == 6 else 'distance'))
    for k, c in enumerate(('1.4142135623730951', '1.7320508075688772', '2.23606797749979', '2.449489742783178')):
        n += 1
        root = {'1.4142135623730951': '2', '1.7320508075688772': '3', '2.23606797749979': '5',
                '2.449489742783178': '6'}[c]
        divisor = ('paren', ('bin', '-', lit(c), ('sqrt', lit(root))))
        expr = ('bin', '/', lit('1', 'mm'), divisor)  # exact divisor nonzero, binary64 divisor 0: inf
        rows.append(_fault(n, 'overflow', expr, expr, 'MEL-C024'))
    for k in range(34):
        n += 1
        a = gen_len(rng, 1)
        form = k % 4
        if form == 0:
            expr = ('bin', '-', P(a), P(a))  # exactly zero
        elif form == 1:
            expr = ('bin', '-', P(a), ('bin', '*', P(a), lit('2')))  # negative
        elif form == 2:
            expr = ('bin', '*', P(a), lit('-1'))
        else:
            expr = ('bin', '-', lit('1', 'mm'), lit('1.5', 'mm'))
        rows.append(_fault(n, 'out_of_range', expr, expr, 'MEL-C012'))
    for k, q in enumerate(IRRATIONAL * 2):
        n += 1
        zero = ('bin', '-', ('bin', '*', ('sqrt', lit(str(q))), ('sqrt', lit(str(q)))), lit(str(q)))
        if k % 2 == 0:
            divisor = ('paren', zero)
            expr = ('bin', '/', lit('10', 'mm'), divisor)
            rows.append(_fault(n, 'undecided', expr, divisor, 'MEL-C026'))
        else:
            expr = ('bin', '*', ('sqrt', zero), lit('1', 'mm'))
            rows.append(_fault(n, 'undecided', expr, zero, 'MEL-C026'))
    for k, (expr, target) in enumerate([
            (('bin', '+', lit('1', 'mm'), lit('1', 'kg')), 'self'), (('bin', '-', lit('2', 'mm'), lit('1')), 'self'),
            (('bin', '*', lit('2', 'mm'), lit('3', 'mm')), 'self'), (('sqrt', lit('4', 'mm')), 'self'),
            (('bin', '/', lit('2', 'mm'), lit('1', 'mm')), 'self'), (('bin', '+', lit('1', 'in'), lit('0.5')), 'self'),
            (('sqrt', ('bin', '*', lit('2', 'mm'), lit('2', 'mm'))), None), (('bin', '*', lit('1', 'kg'), lit('2')), 'self'),
            (('bin', '+', lit('3', 'cm'), ('bin', '*', lit('1', 'mm'), lit('1', 'mm'))), 'self'),
            (('bin', '-', lit('1', 'm'), lit('1', 'g')), 'self'), (('sqrt', ('bin', '*', lit('8', 'mm'), lit('2'))), 'self'),
            (('bin', '*', lit('1', 'mm'), ('bin', '/', lit('1', 'mm'), lit('1', 'kg'))), 'self'),
    ]):
        if target is None:
            continue
        n += 1
        rows.append(_fault(n, 'dimension', expr, expr, 'MEL-C010'))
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
    payload = {'plan': 'MEL R1 (docs/plans/2026-12-21-mel-r1.md)', 'frozen': '2026-12-21', 'seed': SEED,
               'count': len(rows), 'counts': counts, 'rows': rows,
               'rule': ('expectations come from this script\'s own evaluator: binary64 left to right for values; '
                        'the seeded fault\'s code and the line and column of its expression')}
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

def _field_value(ir, field: str):
    if field == 'distance':
        return next(s for s in ir.construction.steps if s.id == 'body').args['distance'].value
    if field == 'radius':
        return next(s for s in ir.construction.steps if s.id == 's').args['segments'].items[0].items[3].value
    return next(p for p in ir.check_plan.predicates if p.id == 'require.mass_max').limit.value


def verdicts(payload: dict) -> dict:
    """Items 1 to 4: each program's verdict against its frozen expectation, and a digest of all verdicts."""
    from engineering.language.diagnostics import MelError
    from engineering.language.semantic import compile_construction
    rows = []
    for row in payload['rows']:
        src = row['source'].encode()
        exp = row['expected']
        out = {'id': row['id'], 'category': row['category']}
        try:
            c = compile_construction(src)
            out['decision'] = 'accepted'
            if exp.get('field'):
                out['value'] = repr(_field_value(c.ir, exp['field']))
            out['ir_sha256'] = c.ir_sha256
            out['obligations'] = [[o['id'], o['rule'], repr(o['value'])] for o in c.operator_obligations]
        except MelError as exc:
            d = exc.diagnostic
            out.update(decision='refused', code=d.code, line=d.span.start.line, column=d.span.start.column)
        if exp['decision'] == 'accepted':
            ok = out['decision'] == 'accepted' and (exp['value'] == 'None' or out.get('value') == exp['value'])
        else:
            ok = out['decision'] == 'refused' and out.get('code') == exp['code'] and \
                (out.get('line'), out.get('column')) == (exp['line'], exp['column'])
        out['as_expected'] = ok
        rows.append(out)
    digest = hashlib.sha256(json.dumps([{k: v for k, v in r.items()} for r in rows], sort_keys=True,
                                       separators=(',', ':')).encode()).hexdigest()

    def count(cat):
        return sum(1 for r in rows if r['category'] == cat), sum(1 for r in rows if r['category'] == cat
                                                                and r['as_expected'])
    summary = {cat: dict(zip(('programs', 'as_expected'), count(cat))) for cat in payload['counts']}
    valid_refused = [r['id'] for r in rows if r['category'] == 'valid' and r['decision'] != 'accepted']
    undecided_passed = [r['id'] for r in rows if r['category'] == 'undecided' and r['decision'] == 'accepted']
    faults = [c for c in ('divide_by_zero', 'negative_sqrt', 'overflow', 'out_of_range')]
    summary.update(
        item1_passed=all(summary[c]['programs'] == summary[c]['as_expected'] for c in faults),
        item2_passed=summary['valid']['programs'] == summary['valid']['as_expected'] and not valid_refused,
        item3_passed=summary['undecided']['programs'] == summary['undecided']['as_expected'] and not undecided_passed,
        false_refusals=valid_refused, undecided_passed=undecided_passed, verdict_digest=digest,
        as_expected=sum(r['as_expected'] for r in rows), programs=len(rows))
    return {'summary': summary, 'rows': rows}


def agreement(payload: dict) -> dict:
    """Item 6: the rechecker agrees with the compiler on every corpus program; the formatter round-trips each."""
    import mirum_recheck
    from engineering.language.diagnostics import MelError
    from engineering.language.formatter import format_source
    from engineering.language.parser import parse_v0_3
    from engineering.language.semantic import compile_construction
    from engineering.program.certificate import certificate
    from engineering.program.source_map import source_map
    rows = []
    for row in payload['rows']:
        src = row['source'].encode()
        smap = source_map(src)
        out = {'id': row['id']}
        try:
            c = compile_construction(src)
            cert = certificate(c, smap)
            r = mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=cert, source=src)
            out.update(decision='accepted', agree=r['agree'], differences=r['differences'][:3],
                       ir_identical=r.get('ir_sha256') == c.ir_sha256,
                       operator_obligations=sum(1 for o in cert['obligations'] if o['id'].startswith('op.')))
        except MelError as exc:
            d = exc.diagnostic
            r = mirum_recheck.recheck(smap, ir_bytes=None, compiler_code=d.code, source=src)
            rs = r['decision'].get('rechecker_span') or {}
            out.update(decision='refused', agree=r['agree'], code=d.code,
                       rechecker_code=r['decision'].get('rechecker_code'),
                       same_span=(rs.get('line'), rs.get('column')) == (d.span.start.line, d.span.start.column))
        once = format_source(src)
        out['format_round_trip'] = parse_v0_3(once.encode()) == parse_v0_3(src) and format_source(once) == once
        rows.append(out)
    accepted = [r for r in rows if r['decision'] == 'accepted']
    refused = [r for r in rows if r['decision'] == 'refused']
    summary = {'programs': len(rows), 'agree': sum(r['agree'] for r in rows),
               'ir_identical': sum(r['ir_identical'] for r in accepted), 'accepted': len(accepted),
               'refused': len(refused), 'same_code': sum(r['code'] == r['rechecker_code'] for r in refused),
               'same_span': sum(r['same_span'] for r in refused),
               'operator_obligations': sum(r['operator_obligations'] for r in accepted),
               'format_round_trip': sum(r['format_round_trip'] for r in rows)}
    summary['passed'] = (summary['agree'] == len(rows) and summary['ir_identical'] == len(accepted)
                         and summary['same_code'] == summary['same_span'] == len(refused)
                         and summary['format_round_trip'] == len(rows))
    return {'summary': summary, 'rows': rows}


def environment() -> dict:
    return {'python': sys.version.split()[0], 'platform': platform.platform(), 'cpu_count': os.cpu_count(),
            'ci_job': os.environ.get('MEL_R1_CI_JOB')}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('freeze', 'verdicts', 'all'))
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        return freeze(args)
    payload = _frozen()
    result = {'verdicts': verdicts(payload)}
    if args.command == 'all':
        result['agreement'] = agreement(payload)
    result['environment'] = environment()
    result['frozen_corpus_sha256'] = FROZEN_CORPUS_SHA256
    text_out = json.dumps(result, indent=1, sort_keys=True) + '\n'
    if args.out:
        Path(args.out).write_text(text_out, encoding='utf-8')

    def brief(d):
        return {k: (brief(v) if isinstance(v, dict) else v) for k, v in d.items() if k != 'rows'}
    print(json.dumps(brief(result), sort_keys=True))
    ok = result['verdicts']['summary']['item1_passed'] and result['verdicts']['summary']['item2_passed'] and \
        result['verdicts']['summary']['item3_passed'] and \
        (args.command != 'all' or result['agreement']['summary']['passed'])
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
