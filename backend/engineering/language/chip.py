"""Reverie 0.9: chips (LANGUAGE-0.9.md).

A chip is registers that move with one clock, and formulas between them. ``compile_chip`` reads the source, works out how many bits everything has, and lowers it to its
record (``mirum_chip_ir_v0_1``): a tree of whole-number operations for every output and for what every register holds next. It draws nothing and looks at nothing outside
the source. The words of a chip are its own, because its numbers are bits and not lengths, so this file has its own reader; places and errors are those of every version.
"""
from __future__ import annotations

import hashlib
import json
import operator
import re
from dataclasses import dataclass, field
from fractions import Fraction

from .diagnostics import ReverieError, make, snippet
from .lexer import Comment, Token, _Source, decode

__all__ = ['CHIP_RECORD_VERSION', 'COMPILER_VERSION', 'CompiledChip', 'compile_chip', 'format_chip']

V0_9 = '0.9'
CHIP_RECORD_VERSION = 'mirum_chip_ir_v0_1'
COMPILER_VERSION = 'mirum_mel_compiler_v0_9'
WORDS = ('language', 'mirum', 'chip', 'process', 'clock', 'input', 'output', 'register', 'signal', 'let', 'when', 'check', 'test', 'choose', 'else')
CALLS = {'join': 'puts bits side by side, the highest first', 'wide': 'makes a number wider', 'any': '1 when one of the bits is 1', 'all': '1 when every bit is 1', 'odd': '1 when an odd number of bits is 1'}
PROCESSES = ('sky130',)
CHECKS = {'behaves': None, 'timing': None, 'layout': None, 'area': 'area', 'power': 'power'}
UNITS = {'Hz': ('frequency', 1), 'kHz': ('frequency', 10 ** 3), 'MHz': ('frequency', 10 ** 6), 'um2': ('area', 1), 'mm2': ('area', 10 ** 6), 'uW': ('power', Fraction(1, 10 ** 6)),
         'mW': ('power', Fraction(1, 1000)), 'W': ('power', 1)}
MOST_BITS, MOST_NODES, MOST_DEPTH, MOST_STEPS, MOST_NUMBER = 64, 40_000, 50, 100_000, 128
MOST_WAY = 200  # operations one after the other between two registers
RESET = 'reset'
SCAN = re.compile(r'(?P<space>[ \t\r\n]+)|(?P<comment>//[^\n]*)|(?P<number>0[xX][0-9a-fA-F_]+|0[bB][01_]+|\d[\d_]*(?:\.\d+)?)|(?P<ident>[A-Za-z_][A-Za-z0-9_]*)|(?P<string>"[^"\n]*")'
                  r'|(?P<punct><-|<<|>>|<=|>=|==|!=|&&|\|\||[{}()\[\];:,=?<>+\-*&|^~!])')
COMPARE = {'==': operator.eq, '!=': operator.ne, '<': operator.lt, '<=': operator.le, '>': operator.gt, '>=': operator.ge}
LEVELS = (('||',), ('&&',), ('|',), ('^',), ('&',), ('==', '!='), ('<', '<=', '>', '>='), ('<<', '>>'), ('+', '-'), ('*',))


@dataclass(frozen=True)
class CompiledChip:
    name: str
    record: dict
    ir_bytes: bytes
    ir_sha256: str
    places: dict  # name -> Span
    unit_kind: str = 'chip'


def _scan(source) -> tuple[list, list]:
    text = decode(source)
    src, at, tokens, comments, line_has = _Source(text), 0, [], [], False
    while at < len(text):
        m = SCAN.match(text, at)
        if not m:
            raise make('MEL-C045', src.span(at, at), f'{snippet(text[at])!r} is no part of a chip')
        kind, said = m.lastgroup, m.group()
        span = src.span(at, m.end() - 1)
        if kind == 'comment':
            comments.append(Comment(said[2:].rstrip('\r'), span, not line_has))
        elif kind == 'space':
            line_has = line_has and '\n' not in said
        else:
            line_has = True
            if kind == 'ident' and (len(said) > 64 or '__' in said):
                raise make('MEL-C045', span, 'a name has at most 64 letters and no two underscores in a row')
            tokens.append(Token(kind, said, span))
            if len(tokens) > 20_000:
                raise make('MEL-L022', span, 'the chip is too long')
        at = m.end()
    tokens.append(Token('eof', '', src.span(len(text), len(text))))
    return tokens, comments


@dataclass(frozen=True)
class E:
    """A formula as written: ``op`` with its parts."""
    op: str
    args: tuple
    span: object


@dataclass
class S:
    """A statement as written."""
    kind: str
    name: str
    span: object
    args: dict = field(default_factory=dict)
    before: list = field(default_factory=list)  # comments on the lines above
    after: str | None = None  # and the one behind it
    gap: bool = False  # after an empty line


class _Reader:
    def __init__(self, tokens, comments):
        self.tokens, self.comments, self.i, self.ci, self.depth, self.nodes = tokens, comments, 0, 0, 0, 0

    @property
    def tok(self) -> Token:
        return self.tokens[self.i]

    def err(self, message: str, span=None, code: str = 'MEL-C045') -> ReverieError:
        return make(code, span or self.tok.span, message)

    def next(self) -> Token:
        t = self.tok
        self.i = min(self.i + 1, len(self.tokens) - 1)
        return t

    def eat(self, *texts: str) -> Token:
        if self.tok.text not in texts or self.tok.kind == 'string':
            raise self.err(f'{" or ".join(repr(t) for t in texts)} is missing before {snippet(self.tok.text) or "the end"!r}' if self.tok.kind != 'eof' else f'the source ends where {texts[0]!r} is missing')
        return self.next()

    def name(self, what: str = 'a name') -> Token:
        if self.tok.kind != 'ident':
            raise self.err(f'{what} is missing here')
        if self.tok.text in WORDS or self.tok.text in CALLS or self.tok.text in ('step', 'expect'):
            raise self.err(f'{self.tok.text} is a word of the language and cannot be {what}')
        return self.next()

    def lead(self) -> list:
        out, at = [], self.tok.span.start.offset
        while self.ci < len(self.comments) and self.comments[self.ci].span.start.offset < at:
            out.append(self.comments[self.ci].text)
            self.ci += 1
        return out

    def trail(self) -> str | None:
        """The comment on the line where the last token ended."""
        if self.ci < len(self.comments):
            c = self.comments[self.ci]
            if not c.own_line and c.span.start.line == self.tokens[self.i - 1].span.end.line and c.span.start.offset < self.tok.span.start.offset:
                self.ci += 1
                return c.text
        return None

    # -------------------------------------------------------------- formulas

    def node(self, op, args, span) -> E:
        self.nodes += 1
        if self.nodes > MOST_NODES:
            raise self.err('the chip has too many formulas', span, 'MEL-C044')
        return E(op, args, span)

    def formula(self) -> E:
        self.depth += 1
        if self.depth > MOST_DEPTH:
            raise self.err('the formula is nested too deep', code='MEL-C044')
        a = self.level(0)
        if self.tok.text == '?':
            span = self.next().span
            b = self.formula()
            self.eat(':')
            a = self.node('if', (a, b, self.formula()), span)
        self.depth -= 1
        return a

    def level(self, k: int) -> E:
        if k == len(LEVELS):
            return self.single()
        a = self.level(k + 1)
        while self.tok.text in LEVELS[k] and self.tok.kind == 'punct':
            t = self.next()
            a = self.node(t.text, (a, self.level(k + 1)), t.span)
        return a

    def single(self) -> E:
        t = self.tok
        if t.kind == 'punct' and t.text in '~!-':
            self.next()
            self.depth += 1
            if self.depth > MOST_DEPTH:
                raise self.err('the formula is nested too deep', code='MEL-C044')
            a = self.single()
            self.depth -= 1
            return self.node({'~': 'not', '!': 'none', '-': 'minus'}[t.text], (a,), t.span)
        if t.text == '(' and t.kind == 'punct':
            self.next()
            a = self.formula()
            self.eat(')')
        elif t.kind == 'number':
            self.next()
            if '.' in t.text:
                raise self.err('a chip counts in whole numbers', t.span)
            a = self.node('number', (t.text,), t.span)
        elif t.text == 'choose' and t.kind == 'ident':
            self.next()
            self.eat('(')
            what, ways, rest = self.formula(), [], None
            while self.tok.text == ',':
                self.next()
                if self.tok.text == 'else':
                    self.next()
                    self.eat(':')
                    rest = self.formula()
                    break
                value = self.level(0)
                self.eat(':')
                ways.append((value, self.formula()))
            if rest is None or not ways:
                raise self.err('choose needs ways like 3: value, and else: value at the end')
            self.eat(')')
            a = self.node('choose', (what, tuple(ways), rest), t.span)
        elif t.text in CALLS and t.kind == 'ident':
            self.next()
            self.eat('(')
            args = [self.formula()]
            while self.tok.text == ',':
                self.next()
                args.append(self.formula())
            self.eat(')')
            a = self.node(t.text, tuple(args), t.span)
        else:
            a = self.node('name', (self.name('a value').text,), t.span)
        while self.tok.text == '[':
            span = self.next().span
            high = self.formula()
            if self.tok.text == ':':
                self.next()
                a = self.node('part', (a, high, self.formula()), span)
            else:
                a = self.node('at', (a, high), span)
            self.eat(']')
        return a

    # -------------------------------------------------------------- statements

    def program(self) -> tuple:
        lead = self.lead()
        self.eat('language')
        self.eat('mirum')
        if self.tok.text != f'"{V0_9}"':
            raise self.err(f'a chip needs language mirum "{V0_9}"', code='MEL-P003')
        self.next()
        self.eat(';')
        head, mid = self.trail(), self.lead()
        self.eat('chip')
        name = self.name('the name of the chip')
        self.eat('{')
        opened = self.trail()
        body, end = self.block(self.item)
        after = self.trail()
        last = self.lead()
        if self.tok.kind != 'eof':
            raise self.err('one file holds one chip')
        return name, body, {'lead': lead, 'head': head, 'mid': mid, 'opened': opened, 'end': end, 'after': after, 'last': last}

    def block(self, one) -> tuple[list, list]:
        out = []
        while True:
            last = max(self.tokens[self.i - 1].span.end.line, self.comments[self.ci - 1].span.end.line if self.ci else 0)
            first = self.comments[self.ci].span.start.line if self.ci < len(self.comments) and self.comments[self.ci].span.start.offset < self.tok.span.start.offset else self.tok.span.start.line
            lead = self.lead()
            if self.tok.text == '}':
                self.next()
                return out, lead
            if self.tok.kind == 'eof':
                raise self.err('a } is missing at the end')
            s = one()
            s.before, s.after, s.gap = lead, self.trail(), bool(out) and first > last + 1
            out.append(s)

    def size(self) -> E | None:
        if self.tok.text != '[':
            return None
        self.next()
        n = self.formula()
        self.eat(']')
        return n

    def assign(self) -> S:
        t = self.name('a register or an output')
        op = self.eat('<-', '=').text
        s = S('next' if op == '<-' else 'is', t.text, t.span, {'to': self.formula()})
        self.eat(';')
        return s

    def item(self) -> S:
        t = self.tok
        if t.kind != 'ident':
            raise self.err(f'{snippet(t.text)!r} starts nothing in a chip')
        if t.text not in WORDS or t.text in ('else', 'choose'):
            return self.assign()
        self.next()
        if t.text == 'process':
            self.eat('=')
            if self.tok.kind != 'string':
                raise self.err('process = "sky130";')
            s = S('process', self.next().text.strip('"'), t.span)
        elif t.text == 'clock':
            n = self.name()
            self.eat('=')
            s = S('clock', n.text, n.span, {'rate': self.amount()})
        elif t.text in ('input', 'output'):
            n = self.name()
            s = S(t.text, n.text, n.span, {'size': self.size()})
        elif t.text in ('register', 'signal', 'let'):
            n = self.name()
            size = self.size() if t.text != 'let' else None
            self.eat('=')
            s = S(t.text, n.text, n.span, {'size': size, 'to': self.formula()})
        elif t.text == 'when':
            on = self.formula()
            self.eat('{')
            opened = self.trail()
            body, end = self.block(self.inner)
            other = None
            if self.tok.text == 'else':
                self.next()
                if self.tok.text == 'when':
                    here = self.tok
                    nested = self.item()
                    other = ([nested], [], None)
                    nested.span = here.span
                else:
                    self.eat('{')
                    o = self.trail()
                    b, e = self.block(self.inner)
                    other = (b, e, o)
            return S('when', '', t.span, {'on': on, 'body': body, 'end': end, 'opened': opened, 'else': other})
        elif t.text == 'check':
            what = self.tok
            if what.text not in CHECKS:
                raise self.err(f'Known checks are {", ".join(CHECKS)}', code='MEL-C039')
            self.next()
            s = S('check', what.text, what.span)
            if self.tok.text == '<=':
                self.next()
                s.args['limit'] = self.amount()
        elif t.text == 'test':
            n = self.name('the name of a test')
            self.eat('{')
            opened = self.trail()
            body, end = self.block(self.trial)
            return S('test', n.text, n.span, {'body': body, 'end': end, 'opened': opened})
        else:
            raise self.err(f'{t.text} does not stand inside a chip', t.span, 'MEL-C044')
        self.eat(';')
        return s

    def inner(self) -> S:
        if self.tok.text == 'when':
            return self.item()
        s = self.assign()
        if s.kind != 'next':
            raise self.err(f'under when only registers change: {s.name} <- value;', s.span, 'MEL-C044')
        return s

    def trial(self) -> S:
        t = self.tok
        if t.text == 'step':
            self.next()
            s = S('step', '', t.span, {'to': self.formula() if self.tok.text != ';' else None})
        elif t.text == 'expect':
            self.next()
            s = S('expect', '', t.span, {'to': self.formula()})
        elif t.text == RESET and self.tokens[self.i + 1].text == ';':
            self.next()
            s = S('again', '', t.span)
        else:
            n = self.name('an input')
            self.eat('=')
            s = S('put', n.text, n.span, {'to': self.formula()})
        self.eat(';')
        return s

    def amount(self) -> tuple:
        t = self.tok
        if t.kind != 'number' or t.text[:2].lower() in ('0x', '0b'):
            raise self.err('a number with its unit is missing here')
        self.next()
        u = self.tok
        if u.text not in UNITS:
            raise self.err(f'{snippet(u.text)!r} is no unit here. Known are {", ".join(UNITS)}', code='MEL-C010')
        self.next()
        return t.text, u.text, t.span


def _digits(text: str) -> int:
    return int(text.replace('_', ''), 0) if text[:2].lower() in ('0x', '0b') else int(text.replace('_', ''))


class _Chip:
    """Names, widths and limits. Every formula comes out as ``[operation, how many bits, ...]``."""

    def __init__(self, name: Token, body: list):
        self.name, self.body = name, body
        self.lets, self.ports, self.registers, self.signals, self.places = {}, {}, {}, {}, {}
        self.outputs, self.trying = [], False  # an output is read by tests alone
        self.outs, self.next, self.tests, self.checks = {}, {}, [], []
        self.clock = self.process = None
        self.open: list = []  # the signals that are being worked out
        self.said: dict = {}
        self.count = 0

    def err(self, message: str, span, code: str = 'MEL-C044') -> ReverieError:
        return make(code, span, message)

    def new(self, s: S) -> None:
        if s.name in self.places:
            raise self.err(f'{s.name} is already defined', s.span, 'MEL-C005')
        if other := next((n for n in self.places if n.lower() == s.name.lower()), None):
            raise self.err(f'{s.name} and {other} differ by capitals alone, which other programs do not see', s.span, 'MEL-C005')
        self.places[s.name] = s.span

    def constant(self, e: E, what: str = 'a number that is known beforehand') -> int:
        node = self.tree(e, None, constant=True)
        if node[0] != 'n':
            raise self.err(f'{what} is needed here, made of numbers and lets', e.span)
        return node[2]

    def bits(self, e: E | None) -> int:
        if e is None:
            return 1
        n = self.constant(e, 'a number of bits')
        if not 1 <= n <= MOST_BITS:
            raise self.err(f'between 1 and {MOST_BITS} bits are possible, not {n}', e.span, 'MEL-C012')
        return n

    # -------------------------------------------------------------- formulas

    def fit(self, node: list, width: int, span, what: str) -> list:
        """``node`` with ``width`` bits: numbers take the width that they need, narrower values get zeros in front, wider ones are refused."""
        if node[0] == 'n' and node[1] is None:
            if node[2] < 0:
                node = ['n', None, node[2] + (1 << width)]
            if not 0 <= node[2] < 1 << width:
                raise self.err(f'{what} has {width} bit{"s" * (width > 1)}, and the number does not fit into that', span, 'MEL-C012')
            return ['n', width, node[2]]
        if node[1] > width:
            raise self.err(f'{what} has {width} bit{"s" * (width > 1)}, and this has {node[1]}. Say which bits you want, like (value)[{width - 1}:0]', span, 'MEL-C012')
        return node if node[1] == width else ['wide', width, node]

    def pair(self, a: list, b: list, e: E) -> tuple:
        if a[1] is None and b[1] is None:
            return a, b, None
        width = max(v[1] for v in (a, b) if v[1] is not None)
        return self.fit(a, width, e.span, 'the other side'), self.fit(b, width, e.span, 'the other side'), width

    def one(self, node: list, span) -> list:
        """As a yes or no."""
        if node[0] == 'n':
            return ['n', 1, int(node[2] != 0)]
        return node if node[1] == 1 else ['any', 1, node]

    def tree(self, e: E, names=None, constant: bool = False) -> list:
        node = self._tree(e, names, constant)
        if node[0] == 'n' and abs(node[2]) >> MOST_NUMBER:
            raise self.err(f'the number is too large: numbers have at most {MOST_NUMBER} bits', e.span, 'MEL-C012')
        return node

    def _tree(self, e: E, names, constant: bool) -> list:
        self.count += 1
        if self.count > MOST_NODES:
            raise self.err('the chip has too many formulas', e.span)
        go = lambda x: self.tree(x, names, constant)
        op, args = e.op, e.args
        if op == 'number':
            return ['n', None, _digits(args[0])]
        if op == 'name':
            return self.value(args[0], e.span, constant)
        if op == 'minus':
            a = go(args[0])
            if a[0] == 'n' and a[1] is None:
                return ['n', None, -a[2]]
            return ['sub', a[1], ['n', a[1], 0], a]
        if op == 'not':
            a = go(args[0])
            if a[1] is None:
                raise self.err('~ needs to know how many bits: use wide(number, bits)', e.span)
            return ['n', a[1], a[2] ^ ((1 << a[1]) - 1)] if a[0] == 'n' else ['not', a[1], a]
        if op == 'none':
            return self.flip(self.one(go(args[0]), e.span))
        if op in ('&&', '||'):
            a, b = (self.one(go(x), x.span) for x in args)
            return self.fold(['and' if op == '&&' else 'or', 1, a, b])
        if op in ('&', '|', '^', '+', '-'):
            a, b, w = self.pair(go(args[0]), go(args[1]), e)
            return self.fold([{'&': 'and', '|': 'or', '^': 'xor', '+': 'add', '-': 'sub'}[op], w, a, b])
        if op == '*':
            a, b = go(args[0]), go(args[1])
            if a[1] is None and b[1] is None:
                return ['n', None, a[2] * b[2]]
            if any(x[1] is None and x[2] < 0 for x in (a, b)):
                raise self.err('a number below 0 needs a size here: use wide(number, bits)', e.span)
            a, b = (self.fit(x, max(1, x[2].bit_length()), e.span, 'it') if x[1] is None else x for x in (a, b))
            if a[1] + b[1] > MOST_BITS:
                raise self.err(f'the product has {a[1] + b[1]} bits, and {MOST_BITS} are the most', e.span, 'MEL-C012')
            return self.fold(['mul', a[1] + b[1], a, b])
        if op in ('==', '!=', '<', '<=', '>', '>='):
            a, b, w = self.pair(go(args[0]), go(args[1]), e)
            if w is None:
                return ['n', 1, int(COMPARE[op](a[2], b[2]))]
            if op in ('==', '!='):
                same = self.fold(['eq', 1, a, b])
                return same if op == '==' else self.flip(same)
            less = self.fold(['lt', 1, *((a, b) if op in ('<', '>=') else (b, a))])
            return less if op in ('<', '>') else self.flip(less)
        if op in ('<<', '>>'):
            a, b = go(args[0]), go(args[1])
            if b[0] == 'n' and not 0 <= b[2] <= MOST_NUMBER:
                raise self.err(f'between 0 and {MOST_NUMBER} places are possible, not {b[2]}', args[1].span, 'MEL-C012')
            if a[1] is None:
                if b[0] != 'n':
                    raise self.err('the value that is moved needs a number of bits: use wide(number, bits)', e.span)
                return ['n', None, a[2] << b[2] if op == '<<' else a[2] >> b[2]]
            if b[1] is None:
                b = ['n', max(1, b[2].bit_length()), b[2]]
            return self.fold(['shl' if op == '<<' else 'shr', a[1], a, b])
        if op == 'if':
            on, a, b = self.one(go(args[0]), args[0].span), go(args[1]), go(args[2])
            a, b, w = self.pair(a, b, e)
            if on[0] == 'n':
                return a if on[2] else b
            if w is None:
                if min(a[2], b[2]) < 0:
                    raise self.err('a number below 0 needs a size here: use wide(number, bits)', e.span)
                w = max(1, max(a[2], b[2]).bit_length())
                a, b = (self.fit(x, w, e.span, 'it') for x in (a, b))
            return ['if', w, on, a, b]
        if op == 'choose':
            what, ways, rest = go(args[0]), [(v, self.constant(v), go(x)) for v, x in args[1]], go(args[2])
            if what[1] is None:
                raise self.err('choose needs a value that can change', args[0].span)
            sizes = [x[1] for *_, x in ways] + [rest[1]]
            if not any(sizes) and min([x[2] for *_, x in ways] + [rest[2]]) < 0:
                raise self.err('a number below 0 needs a size here: use wide(number, bits)', e.span)
            w = max([s for s in sizes if s is not None] + [max(1, x[2].bit_length()) for x in [*(x for *_, x in ways), rest] if x[1] is None])
            out, seen = self.fit(rest, w, args[2].span, 'it'), set()
            for (v, value, x), (_, said) in reversed(list(zip(ways, args[1]))):
                if value in seen:
                    raise self.err(f'{value} stands there twice', v.span, 'MEL-C005')
                seen.add(value)
                out = ['if', w, ['eq', 1, what, self.fit(['n', None, value], what[1], v.span, 'what is chosen by')], self.fit(x, w, said.span, 'it'), out]
            return out if what[0] != 'n' else self.fold(out)
        if op == 'join':
            parts = [go(x) for x in args]
            for p, x in zip(parts, args):
                if p[1] is None:
                    raise self.err('join needs to know how many bits: use wide(number, bits)', x.span)
            w = sum(p[1] for p in parts)
            if w > MOST_BITS:
                raise self.err(f'that makes {w} bits, and {MOST_BITS} are the most', e.span, 'MEL-C012')
            return self.fold(['join', w, *parts])
        if op == 'wide':
            if len(args) != 2:
                raise self.err('wide(value, bits)', e.span)
            return self.fold(self.fit(go(args[0]), self.bits(args[1]), e.span, 'it'))
        if op in ('any', 'all', 'odd'):
            if len(args) != 1:
                raise self.err(f'{op}(value)', e.span)
            a = go(args[0])
            if a[1] is None:
                raise self.err(f'{op} needs to know how many bits: use wide(number, bits)', e.span)
            return self.fold([op, 1, a])
        if op == 'part':
            a, high, low = go(args[0]), self.constant(args[1]), self.constant(args[2])
            self.inside(a, high, args[1].span)
            self.inside(a, low, args[2].span)
            if high < low:
                raise self.err(f'the higher bit comes first: [{low}:{high}]', e.span, 'MEL-C012')
            return self.fold(['part', high - low + 1, a, low])
        if op == 'at':
            a, k = go(args[0]), go(args[1])
            if k[0] == 'n':
                self.inside(a, k[2], args[1].span)
                return self.fold(['part', 1, a, k[2]])
            if a[1] is None:
                raise self.err('the number needs a size here: use wide(number, bits)', e.span)
            return ['part', 1, ['shr', a[1], a, k], 0]
        raise AssertionError(op)

    def inside(self, a: list, k: int, span) -> None:
        if a[1] is None:
            raise self.err('the number needs a size here: use wide(number, bits)', span)
        if not 0 <= k < a[1]:
            raise self.err(f'its bits go from 0 to {a[1] - 1}, and {k} is not there', span, 'MEL-C012')

    def flip(self, node: list) -> list:
        return ['n', 1, 1 - node[2]] if node[0] == 'n' else node[2] if node[0] == 'not' else ['not', 1, node]

    def fold(self, node: list) -> list:
        """With nothing but numbers in it, a number."""
        op, w, *args = node
        if w is None:  # numbers alone, which have no size yet
            a, b = args[0][2], args[1][2]
            return ['n', None, {'and': a & b, 'or': a | b, 'xor': a ^ b, 'add': a + b, 'sub': a - b}[op]]
        if all(isinstance(a, int) or a[0] == 'n' for a in args):
            return ['n', w, worth(node, None)]
        return node

    def value(self, name: str, span, constant: bool) -> list:
        if name in self.lets:
            return self.lets[name]
        is_clock = self.clock is not None and name == self.clock.name
        if constant or name not in self.places or is_clock:
            known = name in self.places
            raise self.err(f'{name} is the clock, which is no value' if known and is_clock else f'{name} is not a let' if known else f'{snippet(name)!r} is not defined',
                           span, 'MEL-C044' if known else 'MEL-C006')
        if name in self.signals:
            return ['v', self.width_of_signal(name, span), name]
        for table in (self.ports, self.registers):
            if name in table:
                if name in self.outputs and not self.trying:
                    raise self.err(f'{name} is an output, which only goes out. Give the value a name with signal, and use that in both places', span)
                return ['v', table[name], name]
        raise self.err(f'{name} is no value', span)

    def width_of_signal(self, name: str, span) -> int:
        """A signal gets its formula worked out where it is used first. One that needs itself is a loop, which would swing or stick."""
        if name not in self.said:
            if name in self.open:
                raise self.err(f'{" needs ".join([*self.open[self.open.index(name):], name])}: that is a circle. Put a register into it', span)
            self.open.append(name)
            s = self.signals[name]
            node = self.tree(s.args['to'])
            if s.args['size'] is not None:
                node = self.fit(node, self.bits(s.args['size']), s.args['to'].span, name)
            elif node[1] is None:
                raise self.err(f'say how many bits {name} has: signal {name}[4] = ...', s.span)
            self.said[name] = node
            self.open.pop()
        return self.said[name][1]

    # -------------------------------------------------------------- the whole

    def run(self) -> dict:
        body = self.body
        for s in body:
            if s.kind == 'process':
                if self.process:
                    raise self.err('the process is said twice', s.span, 'MEL-C005')
                if s.name not in PROCESSES:
                    raise self.err(f'Mirum knows the process {" and ".join(PROCESSES)}', s.span, 'MEL-C013')
                self.process = s.name
            elif s.kind == 'let':
                self.new(s)
                self.lets[s.name] = ['n', None, self.constant(s.args['to'])]
            elif s.kind == 'clock':
                if self.clock:
                    raise self.err('a chip has one clock', s.span, 'MEL-C005')
                self.new(s)
                self.clock = s
            elif s.kind in ('input', 'output'):
                self.new(s)
            elif s.kind in ('register', 'signal'):
                self.new(s)
        if not self.process:
            raise self.err('Say what it is made in: process = "sky130";', self.name.span)
        for s in body:
            if s.kind in ('input', 'output'):
                self.ports[s.name] = self.bits(s.args['size'])
            elif s.kind == 'register':
                self.registers[s.name] = self.bits(s.args['size'])
            elif s.kind == 'signal':
                self.signals[s.name] = s
        inputs = [s.name for s in body if s.kind == 'input']
        outputs = self.outputs = [s.name for s in body if s.kind == 'output']
        if self.registers:
            if not self.clock:
                raise self.err('registers need a clock: clock clk = 10 MHz;', self.name.span)
            if RESET not in inputs or self.ports[RESET] != 1:
                raise self.err('nobody knows what a register holds after power is on. A chip with registers needs input reset;', self.name.span)
        elif self.clock:
            raise self.err('without a register the clock does nothing', self.clock.span)
        start = {}
        for s in body:
            if s.kind == 'register':
                start[s.name] = self.fit(['n', None, self.constant(s.args['to'])], self.registers[s.name], s.args['to'].span, s.name)[2]
        for name in self.signals:
            self.width_of_signal(name, self.signals[name].span)
        self.next = {r: ['v', w, r] for r, w in self.registers.items()}
        self.assign([s for s in body if s.kind in ('is', 'next', 'when')], outputs)
        for name in outputs:
            if name not in self.outs:
                raise self.err(f'nothing says what {name} is', self.places[name])
        for r in self.registers:
            if self.next[r] == ['v', self.registers[r], r] and not any(True for s in self.walk(body) if s.kind == 'next' and s.name == r):
                raise self.err(f'nothing changes {r}', self.places[r])
        self.far()
        self.trying = True
        for s in body:
            if s.kind == 'test':
                self.tests.append(self.trial(s, inputs))
            elif s.kind == 'check':
                self.check(s)
        rate = None
        if self.clock:
            number, unit, span = self.clock.args['rate']
            kind, scale = UNITS[unit]
            rate = Fraction(number.replace('_', '')) * scale
            if kind != 'frequency' or not 1 <= rate <= 10 ** 9:
                raise self.err('a clock goes from 1 Hz to 1000 MHz', span, 'MEL-C010' if kind != 'frequency' else 'MEL-C012')
            rate = float(rate)
        return {'chip': self.name.text, 'process': self.process, 'clock': {'name': self.clock.name, 'hz': rate} if self.clock else None, 'inputs': {n: self.ports[n] for n in inputs},
                'outputs': {n: {'bits': self.ports[n], 'is': self.outs[n]} for n in outputs}, 'signals': {n: {'bits': self.said[n][1], 'is': self.said[n]} for n in self.signals},
                'registers': {r: {'bits': w, 'start': start[r], 'next': self.next[r]} for r, w in self.registers.items()}, 'tests': self.tests, 'checks': self.checks}

    def far(self) -> None:
        """Refuses what goes through too many operations before a register: it would be slow, and whoever reads the record goes down as deep. The last way of an if counts nothing."""
        deep: dict = {}
        for name, node in [*((n, self.said[n]) for n in self.signals), *self.outs.items(), *self.next.items()]:
            todo = [node]
            while todo:
                n = todo[-1]
                below = [self.said[n[2]]] if n[0] == 'v' and n[2] in self.said else [x for x in n[2:] if isinstance(x, list)]
                if fresh := [x for x in below if id(x) not in deep]:
                    todo += fresh
                    continue
                todo.pop()
                deep[id(n)] = max((deep[id(x)] + (not (n[0] == 'if' and x is n[4])) for x in below), default=0)
            if deep[id(node)] > MOST_WAY:
                raise self.err(f'{name} needs {deep[id(node)]} operations one after the other, and {MOST_WAY} are the most. Put a register in between', self.places[name])

    def walk(self, body: list):
        for s in body:
            yield s
            if s.kind == 'when':
                yield from self.walk(s.args['body'])
                if s.args['else']:
                    yield from self.walk(s.args['else'][0])

    def assign(self, body: list, outputs: list) -> None:
        for s in body:
            if s.kind == 'is':
                if s.name not in outputs:
                    raise self.err(f'{s.name} is no output. A register changes with {s.name} <- value;' if s.name in self.registers else f'{s.name} is no output of this chip', s.span)
                if s.name in self.outs:
                    raise self.err(f'{s.name} is said twice', s.span, 'MEL-C005')
                self.outs[s.name] = self.fit(self.tree(s.args['to']), self.ports[s.name], s.args['to'].span, s.name)
            elif s.kind == 'next':
                if s.name not in self.registers:
                    raise self.err(f'{s.name} is no register. An output is said with {s.name} = value;' if s.name in outputs else f'{s.name} is no register', s.span)
                self.next[s.name] = self.fit(self.tree(s.args['to']), self.registers[s.name], s.args['to'].span, s.name)
            else:
                on = self.one(self.tree(s.args['on']), s.span)
                before = dict(self.next)
                self.assign(s.args['body'], outputs)
                yes, self.next = self.next, dict(before)
                if s.args['else']:
                    self.assign(s.args['else'][0], outputs)
                no = self.next
                self.next = {r: yes[r] if yes[r] is no[r] else (yes[r] if on[2] else no[r]) if on[0] == 'n' else ['if', w, on, yes[r], no[r]] for r, w in self.registers.items()}

    def trial(self, s: S, inputs: list) -> dict:
        if any(t['name'] == s.name for t in self.tests):
            raise self.err(f'there are two tests called {s.name}', s.span, 'MEL-C005')
        steps, total, asked = [], 0, False
        for x in s.args['body']:
            line = x.span.start.line
            if x.kind == 'put':
                if x.name not in inputs or x.name == RESET:
                    raise self.err(f'{x.name} is no input' if x.name != RESET else 'reset; alone starts the chip again', x.span)
                steps.append(['put', x.name, self.fit(['n', None, self.constant(x.args['to'])], self.ports[x.name], x.args['to'].span, x.name)[2]])
            elif x.kind == 'step':
                n = 1 if x.args['to'] is None else self.constant(x.args['to'])
                if not self.clock:
                    raise self.err('without a clock there are no steps. Say the inputs and expect', x.span)
                total += n
                if n < 1 or total > MOST_STEPS:
                    raise self.err(f'a test has from 1 to {MOST_STEPS} steps', x.span, 'MEL-C012')
                steps.append(['step', n])
            elif x.kind == 'again':
                if not self.registers:
                    raise self.err('there is no register to start again', x.span)
                steps.append(['reset'])
            else:
                steps.append(['expect', self.one(self.tree(x.args['to']), x.span), line])
                asked = True
        if not asked:
            raise self.err(f'{s.name} expects nothing', s.span)
        return {'name': s.name, 'steps': steps}

    def check(self, s: S) -> None:
        if any(c['kind'] == s.name for c in self.checks):
            raise self.err(f'check {s.name} stands there twice', s.span, 'MEL-C005')
        want, limit = CHECKS[s.name], s.args.get('limit')
        if (want is None) != (limit is None):
            raise self.err(f'write check {s.name}' + (' <= 5000 um2;' if want == 'area' else ' <= 1 mW;' if want else ';'), s.span, 'MEL-C039')
        out = {'kind': s.name, 'line': s.span.start.line}
        if limit:
            number, unit, span = limit
            kind, scale = UNITS[unit]
            if kind != want:
                raise self.err(f'{unit} is no unit of {want}', span, 'MEL-C010')
            out['limit'] = float(Fraction(number.replace('_', '')) * scale)
        elif s.name == 'timing' and not self.clock:
            raise self.err('without a clock there is no timing to check', s.span)
        self.checks.append(out)


def worth(node: list, values) -> int:
    """What a formula of the record is worth. ``values``: a function from a name to its number."""
    while node[0] == 'if':
        node = node[3] if worth(node[2], values) else node[4]
    op, w = node[0], node[1]
    if op == 'n':
        return node[2]
    if op == 'v':
        return values(node[2])
    if op == 'join':
        out = 0
        for p in node[2:]:
            out = out << p[1] | worth(p, values)
        return out
    a = worth(node[2], values)
    mask = (1 << w) - 1
    if op == 'part':
        return a >> node[3] & mask
    if op == 'wide':
        return a
    if op == 'not':
        return a ^ mask
    if op == 'any':
        return int(a != 0)
    if op == 'all':
        return int(a == (1 << node[2][1]) - 1)
    if op == 'odd':
        return a.bit_count() & 1
    b = worth(node[3], values)
    if op == 'shl':
        return a << b & mask if b < w else 0
    if op == 'shr':
        return a >> b
    return {'and': lambda: a & b, 'or': lambda: a | b, 'xor': lambda: a ^ b, 'add': lambda: a + b & mask, 'sub': lambda: a - b & mask, 'mul': lambda: a * b,
            'eq': lambda: int(a == b), 'lt': lambda: int(a < b)}[op]()


def _read(source) -> tuple:
    reader = _Reader(*_scan(source))
    try:
        return reader.program()
    except RecursionError:
        raise reader.err('this is nested too deep', code='MEL-C044') from None


def compile_chip(source: bytes | str, *, source_id: str = 'source') -> CompiledChip:
    """The record of a 0.9 source. Raises ReverieError with one diagnostic, and never returns half a record."""
    data = source.encode() if isinstance(source, str) else bytes(source)
    name, body, _ = _read(data)
    chip = _Chip(name, body)
    try:
        said = chip.run()
    except RecursionError:
        raise chip.err('its formulas need each other too many times over', name.span) from None
    record = {'version': CHIP_RECORD_VERSION, **said, 'provenance': {'compiler': COMPILER_VERSION, 'source_id': source_id, 'source_sha256': hashlib.sha256(data).hexdigest()}}
    out = json.dumps(record, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()
    return CompiledChip(name.text, record, out, hashlib.sha256(out).hexdigest(), chip.places)


# ------------------------------------------------------------------ the usual layout of the text

_LEVEL = {op: k for k, ops in enumerate(LEVELS) for op in ops}


def _said(e: E, inside: int = -2) -> str:
    op, a = e.op, e.args
    if op in ('number', 'name'):
        return a[0]
    if op in _LEVEL:
        k = _LEVEL[op]
        text = f'{_said(a[0], k - 1)} {op} {_said(a[1], k)}'
        return f'({text})' if k <= inside else text
    if op == 'if':
        text = f'{_said(a[0], 0)} ? {_said(a[1])} : {_said(a[2])}' if a[0].op != 'if' else f'({_said(a[0])}) ? {_said(a[1])} : {_said(a[2])}'
        return f'({text})' if inside > -2 else text
    if op in ('not', 'none', 'minus'):
        text = {'not': '~', 'none': '!', 'minus': '-'}[op] + _said(a[0], len(LEVELS))
        return f'({text})' if inside > len(LEVELS) else text  # (-a)[3:0] is not -a[3:0]
    if op == 'choose':
        return f'choose({_said(a[0])}, ' + ', '.join([f'{_said(v, 0)}: {_said(x)}' for v, x in a[1]] + [f'else: {_said(a[2])}']) + ')'
    if op in ('part', 'at'):
        return _said(a[0], len(LEVELS) + 1) + '[' + ':'.join(_said(x) for x in a[1:]) + ']'
    return f'{op}(' + ', '.join(_said(x) for x in a) + ')'


def format_chip(source: bytes | str) -> str:
    """The same chip in the usual layout, with its comments."""
    name, body, notes = _read(source)
    out: list = []

    def line(text: str, depth: int, after=None) -> None:
        out.append('  ' * depth + text + (f' //{after}' if after is not None else ''))

    def said(texts, depth: int) -> None:
        for t in texts:
            line('//' + t, depth)

    def held(body: list, end: list, depth: int) -> None:
        for s in body:
            one(s, depth)
        said(end, depth)

    def when(s: S, depth: int, first: str) -> None:
        line(f'{first}when {_said(s.args["on"])} {{', depth, s.args['opened'])
        held(s.args['body'], s.args['end'], depth + 1)
        other = s.args['else']
        if other and len(other[0]) == 1 and other[0][0].kind == 'when' and other[2] is None and not other[1] and not other[0][0].before:
            when(other[0][0], depth, '} else ')
            return
        if other:
            line('} else {', depth, other[2])
            held(other[0], other[1], depth + 1)
        line('}', depth, s.after)

    def one(s: S, depth: int) -> None:
        if s.gap:
            out.append('')
        said(s.before, depth)
        a = s.args
        size = f'[{_said(a["size"])}]' if a.get('size') is not None else ''
        if s.kind == 'when':
            when(s, depth, '')
            return
        if s.kind == 'test':
            line(f'test {s.name} {{', depth, a['opened'])
            held(a['body'], a['end'], depth + 1)
            line('}', depth, s.after)
            return
        amount = lambda v: f'{v[0]} {v[1]}'
        text = {'process': lambda: f'process = "{s.name}"', 'clock': lambda: f'clock {s.name} = {amount(a["rate"])}', 'input': lambda: f'input {s.name}{size}', 'output': lambda: f'output {s.name}{size}',
                'register': lambda: f'register {s.name}{size} = {_said(a["to"])}', 'signal': lambda: f'signal {s.name}{size} = {_said(a["to"])}', 'let': lambda: f'let {s.name} = {_said(a["to"])}',
                'next': lambda: f'{s.name} <- {_said(a["to"])}', 'is': lambda: f'{s.name} = {_said(a["to"])}', 'put': lambda: f'{s.name} = {_said(a["to"])}',
                'check': lambda: f'check {s.name}' + (f' <= {amount(a["limit"])}' if 'limit' in a else ''), 'step': lambda: 'step' + (f' {_said(a["to"])}' if a['to'] is not None else ''),
                'expect': lambda: f'expect {_said(a["to"])}', 'again': lambda: RESET}[s.kind]()
        line(text + ';', depth, s.after)
    said(notes['lead'], 0)
    line(f'language mirum "{V0_9}";', 0, notes['head'])
    out.append('')
    said(notes['mid'], 0)
    line(f'chip {name.text} {{', 0, notes['opened'])
    held(body, notes['end'], 1)
    line('}', 0, notes['after'])
    said(notes['last'], 0)
    return '\n'.join(out) + '\n'
