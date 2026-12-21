"""Exact arithmetic for the rechecker: decimal literals, units, the sketch system and planar predicates.

Written from LANGUAGE-0.2.md sections 6 and 7.2. Standard library only.
"""
from __future__ import annotations

from decimal import Decimal, localcontext
from fractions import Fraction

# Section 6: unit -> (dimension, exact factor to the canonical unit, exact offset).
UNIT_TABLE = {
    'mm': ('length', '1', '0'), 'cm': ('length', '10', '0'), 'm': ('length', '1000', '0'),
    'um': ('length', '0.001', '0'), 'in': ('length', '25.4', '0'), 'deg': ('angle', '1', '0'),
    'kg': ('mass', '1', '0'), 'g': ('mass', '0.001', '0'),
    'kg_per_m3': ('density', '0.000000001', '0'), 'g_per_cm3': ('density', '0.000001', '0'),
    'K': ('temperature', '1', '0'), 'degC': ('temperature', '1', '273.15'),
}
CANONICAL_UNIT = {'length': 'mm', 'angle': 'deg', 'mass': 'kg', 'density': 'kg_per_mm3', 'temperature': 'K',
                  'dimensionless': '1'}


def exact_quantity(number: str, unit: str | None) -> tuple[str, Fraction]:
    """(dimension, exact canonical value). An unknown unit raises LookupError."""
    if unit is None:
        return 'dimensionless', Fraction(Decimal(number))
    if unit not in UNIT_TABLE:
        raise LookupError(unit)
    dimension, factor, offset = UNIT_TABLE[unit]
    with localcontext() as ctx:
        ctx.prec = 400
        value = Decimal(number) * Decimal(factor) + Decimal(offset)
    return dimension, Fraction(value)


def to_float(x: Fraction) -> float:
    """Round once to binary64; -0.0 is written 0.0."""
    f = float(x)
    return 0.0 if f == 0 else f


# ---------------------------------------------------------------- the linear system of a sketch

class SystemIssue(Exception):
    def __init__(self, kind: str, where: int):
        super().__init__(kind)
        self.kind = kind  # 'redundant' | 'conflicting' | 'free'
        self.where = where  # equation's entry index, or the free variable's index


def solve_system(rows: list[tuple[dict[int, Fraction], Fraction, int]], n_vars: int) -> list[Fraction]:
    """Solve the equations in order. Each row is ({var: coeff}, rhs, entry index). An equation that is a
    combination of the earlier ones is redundant (0 = 0) or conflicting (0 = c != 0); a variable that is not
    determined after the last equation is free (the lowest index first)."""
    basis: list[tuple[list[Fraction], Fraction]] = []  # dense rows in echelon form with their lead column
    leads: list[int] = []
    for coeffs, rhs, origin in rows:
        vec = [Fraction(0)] * n_vars
        for var, c in coeffs.items():
            vec[var] += c
        b = Fraction(rhs)
        for (row, rb), lead in zip(basis, leads):
            if vec[lead] != 0:
                f = vec[lead] / row[lead]
                vec = [x - f * y for x, y in zip(vec, row)]
                b -= f * rb
        nonzero = [i for i, x in enumerate(vec) if x != 0]
        if not nonzero:
            raise SystemIssue('redundant' if b == 0 else 'conflicting', origin)
        lead = nonzero[0]
        # Keep the echelon basis reduced in the new lead column, so later rows reduce in one pass.
        for k, ((row, rb), lk) in enumerate(zip(basis, leads)):
            if row[lead] != 0:
                f = row[lead] / vec[lead]
                basis[k] = ([x - f * y for x, y in zip(row, vec)], rb - f * b)
        basis.append((vec, b))
        leads.append(lead)
    determined = set(leads)
    for var in range(n_vars):
        if var not in determined:
            raise SystemIssue('free', var)
    values = [Fraction(0)] * n_vars
    for (row, rb), lead in zip(basis, leads):
        others = [i for i, x in enumerate(row) if x != 0 and i != lead]
        assert not others  # pragma: no cover - fully reduced, square, full rank
        values[lead] = rb / row[lead]
    return values


# ---------------------------------------------------------------- planar predicates (exact)

def orient(o, a, b) -> Fraction:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _within_box(p, a, b) -> bool:
    return min(a[0], b[0]) <= p[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= p[1] <= max(a[1], b[1])


def closed_segments_meet(p1, p2, q1, q2) -> bool:
    """Do the closed segments p1p2 and q1q2 share a point (touching included)?"""
    s1, s2 = _sign(orient(q1, q2, p1)), _sign(orient(q1, q2, p2))
    s3, s4 = _sign(orient(p1, p2, q1)), _sign(orient(p1, p2, q2))
    if s1 * s2 < 0 and s3 * s4 < 0:
        return True
    return ((s1 == 0 and _within_box(p1, q1, q2)) or (s2 == 0 and _within_box(p2, q1, q2))
            or (s3 == 0 and _within_box(q1, p1, p2)) or (s4 == 0 and _within_box(q2, p1, p2)))


def _sign(x) -> int:
    return (x > 0) - (x < 0)


def circle_centre(p, q, r):
    """Centre of the circle through three non-collinear points (exact)."""
    ax, ay = q[0] - p[0], q[1] - p[1]
    bx, by = r[0] - p[0], r[1] - p[1]
    d = 2 * (ax * by - ay * bx)
    a2, b2 = ax * ax + ay * ay, bx * bx + by * by
    return p[0] + (by * a2 - ay * b2) / d, p[1] + (ax * b2 - bx * a2) / d
