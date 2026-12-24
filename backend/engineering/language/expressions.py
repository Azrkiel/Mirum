"""Reverie 0.3 arithmetic: dimensions, binary64 values and exactly decided obligations (LANGUAGE-0.3.md, Reverie R1).

Every expression is evaluated twice, on purpose:

* **binary64**, the compiled value: each literal rounded once, operators left to right, no reassociation, no fused
  multiply-add, ``sqrt`` correctly rounded (``math.sqrt``). This value goes into the IR.
* **exactly**, to decide obligations: each literal's exact rational (its decimal times the exact unit factor),
  ``+ - * /`` over the rationals, and ``sqrt`` exact for perfect squares and otherwise an interval with rational
  ends (``SQRT_BITS`` below). An obligation is decided when the exact value, or the whole interval, lies on one
  side; otherwise it is undecided (MEL-C026) and the design is refused.

Obligations: a divisor is not zero, a ``sqrt`` argument is not negative (MEL-C024 when it fails), and every
binary operation's and ``sqrt``'s binary64 result is finite (MEL-C024). Each discharged obligation is reported to
the caller for the design certificate.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from math import isqrt

from .diagnostics import Span, make, snippet
from .syntax import BinOp, ListV2, Neg, Paren, Quantity, Ref, Sqrt, String

__all__ = ['Val', 'Interval', 'Dimensioned', 'evaluate', 'fold', 'expression_text', 'dims_text', 'SQRT_BITS',
           'is_expression', 'literal_val']

SQRT_BITS = 256  # an irrational sqrt is enclosed in [r, r + 1] / (d * 2^k), k = SQRT_BITS + bit length of d
# (length, mass, time, temperature, angle)
DIMENSION_VECTORS = {
    'length': (1, 0, 0, 0, 0), 'mass': (0, 1, 0, 0, 0), 'density': (-3, 1, 0, 0, 0),
    'temperature': (0, 0, 0, 1, 0), 'angle': (0, 0, 0, 0, 1), 'dimensionless': (0, 0, 0, 0, 0),
}
_NAMED = {v: k for k, v in DIMENSION_VECTORS.items()}
CANONICAL = {'length': 'mm', 'angle': 'deg', 'mass': 'kg', 'density': 'kg_per_mm3', 'temperature': 'K',
             'dimensionless': '1'}
_BASE_UNITS = ('mm', 'kg', 's', 'K', 'deg')
# the source unit used to write a folded value back as a literal: (unit, power of ten to shift the decimal)
_SOURCE_UNIT = {'length': ('mm', 0), 'angle': ('deg', 0), 'mass': ('kg', 0), 'density': ('kg_per_m3', 9),
                'temperature': ('K', 0), 'dimensionless': (None, 0)}


@dataclass(frozen=True)
class Interval:
    lo: Fraction
    hi: Fraction


@dataclass(frozen=True)
class Val:
    dims: tuple
    exact: object  # Fraction or Interval
    f: float


@dataclass(frozen=True)
class Dimensioned:
    """A folded value whose dimension has no unit in 0.2 (an area, say): usable inside expressions only."""
    dims: tuple
    span: Span

    @property
    def text(self) -> str:
        return dims_text(self.dims)


def is_expression(value) -> bool:
    return isinstance(value, (BinOp, Neg, Sqrt, Paren))


def dims_text(dims: tuple) -> str:
    name = _NAMED.get(dims)
    if name is not None:
        return CANONICAL[name]
    parts = []
    for unit, power in zip(_BASE_UNITS, dims):
        if power == 1:
            parts.append(unit)
        elif power:
            parts.append(f'{unit}^{power}')
    return '*'.join(parts)


def expression_text(node) -> str:
    """The expression as the 0.3 formatter writes it (one line)."""
    if isinstance(node, Quantity):
        return node.number if node.unit is None else f'{node.number} {node.unit}'
    if isinstance(node, Ref):
        return node.text
    if isinstance(node, Paren):
        return f'({expression_text(node.inner)})'
    if isinstance(node, Neg):
        return f'-{expression_text(node.operand)}'
    if isinstance(node, Sqrt):
        return f'sqrt({expression_text(node.arg)})'
    if isinstance(node, BinOp):
        return f'{expression_text(node.left)} {node.op} {expression_text(node.right)}'
    if isinstance(node, String):
        import json
        return json.dumps(node.value, ensure_ascii=True)
    if isinstance(node, ListV2):
        return '[' + ', '.join(expression_text(i) for i in node.items) + ']'
    return '?'  # pragma: no cover


# ---------------------------------------------------------------- exact values

def _lohi(x) -> tuple[Fraction, Fraction]:
    return (x.lo, x.hi) if isinstance(x, Interval) else (x, x)


def _iv(lo: Fraction, hi: Fraction):
    return lo if lo == hi else Interval(lo, hi)


def _add(a, b):
    if not isinstance(a, Interval) and not isinstance(b, Interval):
        return a + b
    (al, ah), (bl, bh) = _lohi(a), _lohi(b)
    return _iv(al + bl, ah + bh)


def _neg(a):
    if not isinstance(a, Interval):
        return -a
    return Interval(-a.hi, -a.lo)


def _mul(a, b):
    if not isinstance(a, Interval) and not isinstance(b, Interval):
        return a * b
    (al, ah), (bl, bh) = _lohi(a), _lohi(b)
    p = (al * bl, al * bh, ah * bl, ah * bh)
    return _iv(min(p), max(p))


def _div(a, b):
    if not isinstance(a, Interval) and not isinstance(b, Interval):
        return a / b
    (bl, bh) = _lohi(b)
    return _mul(a, _iv(1 / bh, 1 / bl))  # b's sign is decided before any division


def _sqrt_bounds(q: Fraction) -> tuple[Fraction, Fraction]:
    """Rational bounds lo <= sqrt(q) <= hi for q >= 0; lo == hi exactly when q is a perfect square."""
    if q == 0:
        return Fraction(0), Fraction(0)
    n, d = q.numerator, q.denominator
    rn, rd = isqrt(n), isqrt(d)
    if rn * rn == n and rd * rd == d:
        r = Fraction(rn, rd)
        return r, r
    k = SQRT_BITS + d.bit_length()
    m = n * d << (2 * k)  # sqrt(n / d) = sqrt(n * d) / d
    r = isqrt(m)
    scale = d << k
    return Fraction(r, scale), Fraction(r + 1, scale)


def _sqrt(a):
    lo, hi = _lohi(a)
    lo_lo, _ = _sqrt_bounds(max(lo, Fraction(0)))
    _, hi_hi = _sqrt_bounds(hi)
    return _iv(lo_lo, hi_hi)


def _sign(x) -> int | None:
    """-1, 0 or 1 when decided; None when an interval contains zero (it is never exactly zero then)."""
    if not isinstance(x, Interval):
        return (x > 0) - (x < 0)
    if x.lo > 0:
        return 1
    if x.hi < 0:
        return -1
    return None


# ---------------------------------------------------------------- binary64 values

def _f_div(a: float, b: float) -> float:
    if b == 0.0:
        return math.nan if a == 0.0 or a != a else math.copysign(math.inf, a) * math.copysign(1.0, b)
    return a / b


def _f_sqrt(a: float) -> float:
    return math.sqrt(a) if a >= 0 else math.nan


# ---------------------------------------------------------------- evaluation

class _Evaluator:
    def __init__(self, resolve, convert, on_obligation, cost):
        self.resolve = resolve  # Ref -> Val (raises ReverieError)
        self.convert = convert  # (number, unit) -> (dimension name, exact Fraction); KeyError: unknown unit
        self.on_obligation = on_obligation  # dict -> None
        self.cost = cost  # (units, span) -> None

    def oblige(self, node, rule: str, value: float, dims: tuple, op_span: Span) -> None:
        self.on_obligation({'id': f'op.{op_span.start.line}.{op_span.start.column}.{rule}', 'span': node.span,
                            'value': 0.0 if value == 0 else value, 'unit': dims_text(dims), 'rule': rule})

    def finite(self, node, value: float, dims: tuple, op_span: Span, op: str) -> None:
        if not math.isfinite(value):
            raise make('MEL-C024', node.span, f'{snippet(expression_text(node))} is not finite in binary64 '
                       f'(the {op} overflows or is undefined)')
        self.oblige(node, 'finite', value, dims, op_span)

    def run(self, node) -> Val:
        if isinstance(node, Quantity):
            try:
                dim, exact = self.convert(node.number, node.unit)
            except KeyError:
                raise make('MEL-C011', node.span, f'unknown unit {snippet(node.unit or "")!r}') from None
            f = float(exact)
            if not math.isfinite(f):
                raise make('MEL-C012', node.span, 'the value is not finite after conversion')
            return Val(DIMENSION_VECTORS[dim], exact, f)
        if isinstance(node, Ref):
            return self.resolve(node)
        if isinstance(node, Paren):
            return self.run(node.inner)
        if isinstance(node, Neg):
            v = self.run(node.operand)
            return Val(v.dims, _neg(v.exact), -v.f)
        if isinstance(node, Sqrt):
            self.cost(1, node.span)
            v = self.run(node.arg)
            if any(p % 2 for p in v.dims):
                raise make('MEL-C010', node.span, f'sqrt needs a dimension with even powers, not '
                           f'{dims_text(v.dims)}')
            sign = _sign(v.exact)
            if sign is None and v.exact.lo >= 0:
                sign = 1  # an enclosure that starts at zero is not negative
            text = snippet(expression_text(node.arg))
            if sign is None:
                raise make('MEL-C026', node.arg.span, f'cannot decide that {text} is not negative')
            if sign < 0:
                raise make('MEL-C024', node.arg.span, f'sqrt of a negative value: {text} < 0')
            dims = tuple(p // 2 for p in v.dims)
            self.oblige(node, 'nonnegative', v.f, v.dims, node.op_span)
            f = _f_sqrt(v.f)
            self.finite(node, f, dims, node.op_span, 'sqrt')
            return Val(dims, _sqrt(v.exact), f)
        if isinstance(node, BinOp):
            self.cost(1, node.span)
            a = self.run(node.left)
            b = self.run(node.right)
            if node.op in '+-':
                if a.dims != b.dims:
                    raise make('MEL-C010', node.span, f'{node.op} needs equal dimensions, not {dims_text(a.dims)} '
                               f'and {dims_text(b.dims)}')
                if node.op == '+':
                    val = Val(a.dims, _add(a.exact, b.exact), a.f + b.f)
                else:
                    val = Val(a.dims, _add(a.exact, _neg(b.exact)), a.f - b.f)
            elif node.op == '*':
                val = Val(tuple(x + y for x, y in zip(a.dims, b.dims)), _mul(a.exact, b.exact), a.f * b.f)
            else:
                sign = _sign(b.exact)
                text = snippet(expression_text(node.right))
                if sign is None:
                    raise make('MEL-C026', node.right.span, f'cannot decide that the divisor {text} is not zero')
                if sign == 0:
                    raise make('MEL-C024', node.right.span, f'division by zero: the divisor {text} is zero')
                self.oblige(node, 'nonzero', b.f, b.dims, node.op_span)
                val = Val(tuple(x - y for x, y in zip(a.dims, b.dims)), _div(a.exact, b.exact), _f_div(a.f, b.f))
            self.finite(node, val.f, val.dims, node.op_span, {'+': 'sum', '-': 'difference', '*': 'product',
                                                              '/': 'quotient'}[node.op])
            return val
        raise make('MEL-C009', node.span, 'expected a quantity in an expression')


def evaluate(node, *, resolve, convert, on_obligation, cost) -> Val:
    return _Evaluator(resolve, convert, on_obligation, cost).run(node)


def literal_val(node: Quantity, convert) -> Val:
    """The Val of a plain quantity literal (a let written as a literal, read inside an expression)."""
    return _Evaluator(None, convert, lambda ob: None, lambda u, s: None).run(node)


def fold(val: Val, span: Span):
    """The literal a field sees: the binary64 value written as its shortest round-trip decimal in the dimension's
    canonical source unit, so a field given an expression behaves exactly as if that literal were written there.
    A dimension with no 0.2 unit folds to ``Dimensioned`` (usable in expressions only)."""
    name = _NAMED.get(val.dims)
    if name is None:
        return Dimensioned(val.dims, span)
    unit, shift = _SOURCE_UNIT[name]
    f = 0.0 if val.f == 0 else val.f
    number = repr(f)
    if shift:
        from decimal import Decimal
        number = str(Decimal(number).scaleb(shift))
    return Quantity(number, unit, span)
