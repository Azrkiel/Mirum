"""The sizes of a Reverie design as SolidWorks equations.

Mirum's compiled steps hold numbers only; the formulas live in the source. This reads them back, so that changing
``wall`` in SolidWorks moves everything that Reverie said depends on ``wall``. A formula is trusted only when it gives
the number the compiler gave; anything else falls back to that number.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

LENGTH, ANGLE, PLAIN = (1, 0, 0, 0, 0), (0, 0, 0, 0, 1), (0, 0, 0, 0, 0)
# Names that SolidWorks equations already use for something else.
TAKEN = {'sin', 'cos', 'tan', 'sec', 'cosec', 'cotan', 'arcsin', 'arccos', 'arctan', 'arcsec', 'arccosec', 'arccotan', 'abs',
         'exp', 'log', 'sqr', 'int', 'sgn', 'if', 'iif', 'pi', 'and', 'or', 'not', 'suppressed', 'unsuppressed'}
LONGEST = 400  # characters of one formula, since a line of Basic holds 1,023; a longer one is written as its number


class NotAFormula(Exception):
    pass


def number(value) -> str:
    """A number as SolidWorks and Basic both read it: decimal point, never an exponent."""
    exact = Fraction(value)
    if exact.denominator == 1:
        return str(exact.numerator)
    return format(Decimal(repr(float(exact))), 'f')


@dataclass(frozen=True)
class Formula:
    """``constant`` plus a multiple of each named size, or of each product, quotient or root that is not a plain
    multiple. ``value`` is the number in mm, degrees or a count, worked out the way Reverie works it out."""
    terms: tuple  # ((text, Fraction), ...)
    constant: Fraction
    value: float
    dims: tuple

    @property
    def fixed(self) -> bool:
        return not self.terms

    def text(self) -> str:
        if self._alone and self.terms[0][0].startswith('('):
            return self.terms[0][0][1:-1]
        parts = []
        for text, by in sorted(self.terms, key=lambda t: t[1] < 0):
            size = abs(by)
            one = text if size.numerator == 1 else f'{number(size.numerator)} * {text}'
            if size.denominator != 1:
                one += f' / {number(size.denominator)}'
            parts.append((by < 0, one))
        if self.constant or not parts:
            parts.append((self.constant < 0 and bool(parts), number(abs(self.constant) if parts else self.constant)))
        lead = '0 - ' if parts[0][0] else ''
        return lead + parts[0][1] + ''.join((' - ' if less else ' + ') + one for less, one in parts[1:])

    @property
    def _alone(self) -> bool:
        return len(self.terms) == 1 and self.terms[0][1] == 1 and not self.constant

    def _inside(self) -> str:
        if self._alone:
            return self.terms[0][0]
        return self.text() if self.fixed and self.constant >= 0 else f'({self.text()})'

    def __add__(self, other):
        if self.dims != other.dims:
            raise NotAFormula
        terms = dict(self.terms)
        for text, by in other.terms:
            terms[text] = terms.get(text, 0) + by
        return Formula(tuple((t, by) for t, by in terms.items() if by), self.constant + other.constant,
                       self.value + other.value, self.dims)

    def __neg__(self):
        return Formula(tuple((t, -by) for t, by in self.terms), -self.constant, -self.value, self.dims)

    def __sub__(self, other):
        return self + -other

    def _times(self, by: Fraction, value: float, dims: tuple):
        terms = tuple((t, was * by) for t, was in self.terms) if by else ()
        return Formula(terms, self.constant * by, value, dims)

    def __mul__(self, other):
        dims, value = tuple(a + b for a, b in zip(self.dims, other.dims)), self.value * other.value
        if other.fixed:
            return self._times(other.constant, value, dims)
        if self.fixed:
            return other._times(self.constant, value, dims)
        return _whole(f'({self._inside()} * {other._inside()})', value, dims)

    def __truediv__(self, other):
        if other.value == 0:
            raise NotAFormula
        dims, value = tuple(a - b for a, b in zip(self.dims, other.dims)), self.value / other.value
        if other.fixed:
            return self._times(1 / other.constant, value, dims)
        if self.fixed and not self.constant:
            return constant(0.0, dims)
        return _whole(f'({self._inside()} / {other._inside()})', value, dims)

    def root(self):
        if self.value < 0 or any(p % 2 for p in self.dims):
            raise NotAFormula
        dims, value = tuple(p // 2 for p in self.dims), math.sqrt(self.value)
        return constant(value, dims) if self.fixed else _whole(f'sqr({self.text()})', value, dims)


def constant(value: float, dims: tuple = LENGTH) -> Formula:
    return Formula((), Fraction(value), value, dims)


def _whole(text: str, value: float, dims: tuple) -> Formula:
    if len(text) > LONGEST:
        raise NotAFormula
    return Formula(((text, Fraction(1)),), Fraction(0), value, dims)


def same(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


class Sizes:
    """The named sizes of a design, and the formula behind each number of its steps."""

    def __init__(self, source: bytes):
        from engineering.language.expressions import DIMENSION_VECTORS
        from engineering.language.lower_construct import convert_quantity_exact
        from engineering.language.parser import parse_construction
        from engineering.language.syntax import BinOp, LetDecl, ListV2, Neg, Paren, Quantity, Ref, Sqrt, StepDecl, String
        self._types = dict(BinOp=BinOp, ListV2=ListV2, Neg=Neg, Paren=Paren, Quantity=Quantity, Ref=Ref, Sqrt=Sqrt,
                           String=String)
        self._convert, self._vectors = convert_quantity_exact, DIMENSION_VECTORS
        self._known: dict = {}  # let -> Formula, or its list
        self.named: dict = {}  # name in SolidWorks -> (formula that defines it, let name)
        self.steps: dict = {}  # step -> {field: node}
        self.kinds: dict = {}  # step -> the word before its name
        for item in parse_construction(source).items:
            if isinstance(item, LetDecl):
                self._let(item)
            elif isinstance(item, StepDecl):
                self.steps[item.name] = {f.name: f.value for f in item.fields}
                self.kinds[item.name] = item.kind

    def _let(self, item) -> None:
        node = self._list(item.value)
        if isinstance(node, self._types['ListV2']):
            self._known[item.name] = node
            return
        try:
            made = self._read(item.value)
        except NotAFormula:
            return
        if made.dims in (LENGTH, ANGLE, PLAIN):
            name = item.name
            while name.lower() in TAKEN or name in self.named:
                name += '_'
            self.named[name] = (made, item.name)
            made = Formula(((f'"{name}"', Fraction(1)),), Fraction(0), made.value, made.dims)
        self._known[item.name] = made

    def _list(self, node):
        """``node``, or the list that the let it names holds."""
        if isinstance(node, self._types['Ref']) and len(node.parts) == 1:
            held = self._known.get(node.parts[0])
            if isinstance(held, self._types['ListV2']):
                return held
        return node

    def _read(self, node) -> Formula:
        t = self._types
        if isinstance(node, t['Quantity']):
            dimension, exact = self._convert(node.number, node.unit)
            return Formula((), exact, float(exact), self._vectors[dimension])
        if isinstance(node, t['Ref']):
            held = self._known.get(node.parts[0]) if len(node.parts) == 1 else None
            if isinstance(held, Formula):
                return held
        elif isinstance(node, t['Paren']):
            return self._read(node.inner)
        elif isinstance(node, t['Neg']):
            return -self._read(node.operand)
        elif isinstance(node, t['Sqrt']):
            return self._read(node.arg).root()
        elif isinstance(node, t['BinOp']):
            a, b = self._read(node.left), self._read(node.right)
            return a + b if node.op == '+' else a - b if node.op == '-' else a * b if node.op == '*' else a / b
        raise NotAFormula

    def of(self, node, value: float, dims: tuple = LENGTH) -> Formula:
        """The formula of ``node`` when it gives ``value``, the compiler's number; otherwise that number."""
        try:
            made = self._read(node)
            if made.dims == dims and same(made.value, value) and len(made.text()) <= LONGEST:
                return made
        except (NotAFormula, AttributeError, KeyError):
            pass
        return constant(value, dims)

    def field(self, step: str, name: str, value: float, dims: tuple = LENGTH) -> Formula:
        return self.of(self.steps.get(step, {}).get(name), value, dims)

    def profile(self, step: str, corners: list, vias: list) -> list | None:
        """[(u, v)] formulas of the corners of a path, in order, and of the ``via`` points of its arcs. Reverie solves
        its profile rules together, so a corner can take its place from a later one."""
        t = self._types
        try:
            entries = [list(e.items) for e in self._list(self.steps[step]['profile']).items]
            points: list = [[self._read(entries[0][1]), self._read(entries[0][2])]]
            rules, bends = [], []  # (corner, axis, formula, whether it counts from the corner before)
            for entry in entries[1:]:
                tag, rest = entry[0].value, entry[1:]
                if tag == 'close':
                    break
                at = len(points)
                points.append([None, None])
                bend = None
                if tag == 'arc':
                    bend, rest = (self._read(rest[1]), self._read(rest[2])), rest[3:]
                bends.append(bend)
                while rest:
                    word = rest.pop(0).value
                    if word in ('horizontal', 'vertical'):
                        rules.append((at, word == 'horizontal', constant(0.0), True))
                    else:
                        rules.append((at, word[-1] == 'v', self._read(rest.pop(0)), word[0] == 'd'))
            moved = True
            while moved:
                moved = False
                for at, axis, by, relative in rules:
                    here, before = points[at][axis], points[at - 1][axis]
                    if here is None and not (relative and before is None):
                        points[at][axis], moved = before + by if relative else by, True
                    elif relative and before is None and here is not None:
                        points[at - 1][axis], moved = here - by, True
        except (NotAFormula, AttributeError, KeyError, IndexError, TypeError):
            return None
        if any(p is None or p.dims != LENGTH or len(p.text()) > LONGEST for pair in points for p in pair):
            return None
        middles = [None if b is None else (points[k][0] + b[0], points[k][1] + b[1]) for k, b in enumerate(bends)]
        if len(points) > len(corners):  # the path ends where it began, so its last corner is its first
            points = points[:len(corners)]
        wanted = [*corners, *(m for m in vias if m is not None)]
        found = [*points, *(m for m in middles if m is not None)]
        if len(wanted) != len(found) or not all(same(f.value, w) for fs, ws in zip(found, wanted) for f, w in zip(fs, ws)):
            return None
        middles += [None] * (len(vias) - len(middles))  # the straight side that "close" adds
        return [tuple(p) for p in points], middles

    def used(self, texts) -> list:
        """[(name, formula)] of every size that ``texts`` need, each after the ones it needs itself."""
        want, queue = set(), list(texts)
        while queue:
            text = queue.pop()
            for name in text.split('"')[1::2]:
                if name in self.named and name not in want:
                    want.add(name)
                    queue.append(self.named[name][0].text())
        return [(name, made) for name, (made, _) in self.named.items() if name in want]


def centre(a, via, b) -> tuple:
    """The formulas of the centre of the arc through three points."""
    if same(a[0].value + b[0].value, 2 * via[0].value) and same(a[1].value + b[1].value, 2 * via[1].value):
        raise NotAFormula  # a straight line

    def middle(k):
        return (a[k] + b[k])._times(Fraction(1, 2), (a[k].value + b[k].value) / 2, LENGTH)
    half = (middle(0), middle(1))
    ends = math.hypot(b[0].value - half[0].value, b[1].value - half[1].value)
    top = math.hypot(via[0].value - half[0].value, via[1].value - half[1].value)
    if same(ends, top) and same(ends, math.hypot(a[0].value - half[0].value, a[1].value - half[1].value)):
        return half  # a half circle, which stays one when its sizes change
    two = constant(2.0, PLAIN)
    # Measured from the first point, which keeps the text short.
    p, q = (via[0] - a[0], via[1] - a[1]), (b[0] - a[0], b[1] - a[1])
    across = two * (p[0] * q[1] - p[1] * q[0])
    pp, qq = p[0] * p[0] + p[1] * p[1], q[0] * q[0] + q[1] * q[1]
    return (a[0] + (q[1] * pp - p[1] * qq) / across, a[1] + (p[0] * qq - q[0] * pp) / across)
