"""Reverie 0.3 arithmetic for the rechecker, written from LANGUAGE-0.3.md (Reverie R1). Standard library only.

Works on source-map expression nodes (``binary``, ``neg``, ``sqrt``, ``paren``). Each node gives a triple: the
dimension exponents over (length, mass, time, temperature, angle), an exact enclosure ``(lo, hi)`` of rationals
(``lo == hi`` when the value is known exactly), and the binary64 value. An obligation is decided when the
enclosure lies on one side; an enclosure that straddles the boundary without being the exact point is undecided.
"""
from __future__ import annotations

import math
from fractions import Fraction
from math import isqrt

from .exact import exact_quantity

EXPRESSION_KINDS = ('binary', 'neg', 'sqrt', 'paren')
SQRT_BITS = 256  # LANGUAGE-0.3.md: an irrational sqrt(n/d) is enclosed in [r, r+1] / (d * 2^k), k = 256 + bits(d)
DIMS = {'length': (1, 0, 0, 0, 0), 'mass': (0, 1, 0, 0, 0), 'density': (-3, 1, 0, 0, 0),
        'temperature': (0, 0, 0, 1, 0), 'angle': (0, 0, 0, 0, 1), 'dimensionless': (0, 0, 0, 0, 0)}
NAME_OF = {v: k for k, v in DIMS.items()}
UNIT_OF = {'length': 'mm', 'angle': 'deg', 'mass': 'kg', 'density': 'kg_per_mm3', 'temperature': 'K',
           'dimensionless': '1'}
BASE = ('mm', 'kg', 's', 'K', 'deg')
# a folded value is written as a literal in this unit; the decimal point moves by the shift
LITERAL_UNIT = {'length': ('mm', 0), 'angle': ('deg', 0), 'mass': ('kg', 0), 'density': ('kg_per_m3', 9),
                'temperature': ('K', 0), 'dimensionless': (None, 0)}


class Problem(Exception):
    def __init__(self, code: str, span: dict, message: str):
        super().__init__(message)
        self.code, self.span, self.message = code, span, message


def unit_text(d: tuple) -> str:
    if d in NAME_OF:
        return UNIT_OF[NAME_OF[d]]
    out = []
    for name, p in zip(BASE, d):
        if p:
            out.append(name if p == 1 else f'{name}^{p}')
    return '*'.join(out)


def text_of(n: dict) -> str:
    k = n['kind']
    if k == 'quantity':
        return n['number'] if n['unit'] is None else n['number'] + ' ' + n['unit']
    if k == 'ref':
        return '.'.join(n['parts'])
    if k == 'paren':
        return '(' + text_of(n['inner']) + ')'
    if k == 'neg':
        return '-' + text_of(n['operand'])
    if k == 'sqrt':
        return 'sqrt(' + text_of(n['arg']) + ')'
    if k == 'binary':
        return text_of(n['left']) + ' ' + n['op'] + ' ' + text_of(n['right'])
    return '?'


def _root_enclosure(q: Fraction) -> tuple[Fraction, Fraction]:
    if q <= 0:
        return Fraction(0), Fraction(0)
    a, b = q.numerator, q.denominator
    sa, sb = isqrt(a), isqrt(b)
    if sa * sa == a and sb * sb == b:
        return Fraction(sa, sb), Fraction(sa, sb)
    k = SQRT_BITS + b.bit_length()
    root = isqrt((a * b) << (2 * k))
    den = b << k
    return Fraction(root, den), Fraction(root + 1, den)


def _side(lo: Fraction, hi: Fraction):
    """-1, 0, 1, or None for an enclosure that contains zero but is not the exact point zero."""
    if lo > 0:
        return 1
    if hi < 0:
        return -1
    if lo == hi == 0:
        return 0
    return None


class Arith:
    """``lookup(ref_node) -> (dims, lo, hi, f)``; ``charge(units, span)``; obligations collected in ``found``."""

    def __init__(self, lookup, charge):
        self.lookup, self.charge = lookup, charge
        self.found: dict[str, dict] = {}
        self.scope = ''  # Reverie 0.4: the instance an expression is expanded in

    def note(self, node: dict, rule: str, value: float, d: tuple) -> None:
        at = node['op_span']
        oid = f"op.{at['line']}.{at['column']}.{rule}" + (f'.{self.scope}' if self.scope else '')
        self.found.setdefault(oid, {'id': oid, 'span': node['span'], 'value': 0.0 if value == 0 else value,
                                    'unit': unit_text(d), 'rule': rule})

    def must_be_finite(self, node: dict, value: float, d: tuple) -> None:
        if value != value or value in (math.inf, -math.inf):
            raise Problem('MEL-C024', node['span'], 'not finite in binary64')
        self.note(node, 'finite', value, d)

    def value(self, n: dict):
        k = n['kind']
        if k == 'quantity':
            try:
                dim, q = exact_quantity(n['number'], n['unit'])
            except LookupError:
                raise Problem('MEL-C011', n['span'], 'unknown unit') from None
            f = float(q)
            if f != f or f in (math.inf, -math.inf):
                raise Problem('MEL-C012', n['span'], 'not finite after conversion')
            return DIMS[dim], q, q, f
        if k == 'ref':
            return self.lookup(n)
        if k == 'paren':
            return self.value(n['inner'])
        if k == 'neg':
            d, lo, hi, f = self.value(n['operand'])
            return d, -hi, -lo, -f
        if k == 'sqrt':
            self.charge(1, n['span'])
            d, lo, hi, f = self.value(n['arg'])
            if any(p % 2 for p in d):
                raise Problem('MEL-C010', n['span'], 'sqrt of an odd dimension')
            side = _side(lo, hi)
            if side is None:
                if lo >= 0:
                    side = 1
                else:
                    raise Problem('MEL-C026', n['arg']['span'], 'sign of the sqrt argument not decided')
            if side < 0:
                raise Problem('MEL-C024', n['arg']['span'], 'sqrt of a negative value')
            self.note(n, 'nonnegative', f, d)
            root = math.sqrt(f) if f >= 0 else math.nan
            half = tuple(p // 2 for p in d)
            self.must_be_finite(n, root, half)
            return half, _root_enclosure(lo)[0], _root_enclosure(hi)[1], root
        if k == 'binary':
            self.charge(1, n['span'])
            da, alo, ahi, fa = self.value(n['left'])
            db, blo, bhi, fb = self.value(n['right'])
            op = n['op']
            if op in ('+', '-'):
                if da != db:
                    raise Problem('MEL-C010', n['span'], 'unequal dimensions')
                if op == '+':
                    d, lo, hi, f = da, alo + blo, ahi + bhi, fa + fb
                else:
                    d, lo, hi, f = da, alo - bhi, ahi - blo, fa - fb
            elif op == '*':
                c = (alo * blo, alo * bhi, ahi * blo, ahi * bhi)
                d, lo, hi, f = tuple(x + y for x, y in zip(da, db)), min(c), max(c), fa * fb
            else:
                side = _side(blo, bhi)
                if side is None:
                    raise Problem('MEL-C026', n['right']['span'], 'divisor not decided')
                if side == 0:
                    raise Problem('MEL-C024', n['right']['span'], 'division by zero')
                self.note(n, 'nonzero', fb, db)
                c = (alo / blo, alo / bhi, ahi / blo, ahi / bhi)
                if fb == 0.0:
                    f = math.nan if fa == 0.0 or fa != fa else math.copysign(math.inf, fa) * math.copysign(1.0, fb)
                else:
                    f = fa / fb
                d, lo, hi = tuple(x - y for x, y in zip(da, db)), min(c), max(c)
            self.must_be_finite(n, f, d)
            return d, lo, hi, f
        raise Problem('MEL-C009', n['span'], 'expected a quantity')


def as_literal(d: tuple, f: float, span: dict) -> dict:
    """The source-map literal a field sees for a computed value (LANGUAGE-0.3.md: the shortest round-trip
    decimal in the canonical source unit); ``{'kind': 'value'}`` for a dimension without a 0.2 unit."""
    name = NAME_OF.get(d)
    if name is None:
        return {'kind': 'value', 'unit_text': unit_text(d), 'span': span}
    unit, shift = LITERAL_UNIT[name]
    number = repr(0.0 if f == 0 else f)
    if shift:
        from decimal import Decimal
        number = str(Decimal(number).scaleb(shift))
    return {'kind': 'quantity', 'number': number, 'unit': unit, 'span': span}
