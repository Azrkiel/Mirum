"""Reverie 0.2 sketch constraint solver (LANGUAGE-0.2.md section 7.2).

Every constraint is a linear equation in the point coordinates. The system is solved exactly over the
rationals (each binary64 input is an exact rational), equation by equation in source order, by
Gauss-Jordan elimination; each solved coordinate is rounded to binary64 once at the end. Exactness makes
the classification a theorem, not a tolerance:

* an equation that reduces to 0 = 0 against the earlier ones is redundant (over-constrained);
* an equation that reduces to 0 = c, c != 0, conflicts (over-constrained);
* a column without a pivot after the last equation is a free coordinate (under-constrained).

Pure Python, stdlib only (fractions). No geometry kernel.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

__all__ = ['Equation', 'SolveIssue', 'solve', 'Segment', 'segments_intersect', 'cross', 'arc_center']


@dataclass(frozen=True)
class Equation:
    coeffs: tuple[tuple[int, Fraction], ...]  # (variable index, coefficient), coefficient != 0
    rhs: Fraction
    origin: int  # index of the profile entry that introduced it (for the diagnostic span)


@dataclass(frozen=True)
class SolveIssue:
    kind: str  # 'redundant' | 'conflicting' | 'free'
    origin: int  # entry index (redundant/conflicting) or variable index (free)


def solve(equations: list[Equation], n_vars: int, check=None):
    """Return (values, None) with exact Fractions, or (None, SolveIssue).

    ``check`` is called once per equation (the compile deadline)."""
    pivots: dict[int, dict[int, Fraction]] = {}  # pivot variable -> row (var -> coeff), pivot coeff 1
    rhs: dict[int, Fraction] = {}
    for eq in equations:
        if check is not None:
            check()
        row: dict[int, Fraction] = {}
        for var, c in eq.coeffs:
            row[var] = row.get(var, Fraction(0)) + c
        row = {v: c for v, c in row.items() if c != 0}
        b = eq.rhs
        # Reduce against every pivot (rows are fully reduced, so one pass suffices).
        for var in sorted(row):
            if var in pivots and row.get(var, 0) != 0:
                factor = row[var]
                for v2, c2 in pivots[var].items():
                    row[v2] = row.get(v2, Fraction(0)) - factor * c2
                b = b - factor * rhs[var]
                row = {v: c for v, c in row.items() if c != 0}
        if not row:
            return None, SolveIssue('redundant' if b == 0 else 'conflicting', eq.origin)
        pivot = min(row)
        scale = row[pivot]
        row = {v: c / scale for v, c in row.items()}
        b = b / scale
        # Eliminate the new pivot from the existing rows (keep reduced row echelon form).
        for pv, prow in pivots.items():
            f = prow.get(pivot)
            if f:
                for v2, c2 in row.items():
                    prow[v2] = prow.get(v2, Fraction(0)) - f * c2
                for v in [v for v, c in prow.items() if c == 0]:
                    del prow[v]
                rhs[pv] = rhs[pv] - f * b
        pivots[pivot] = row
        rhs[pivot] = b
    for var in range(n_vars):
        if var not in pivots:
            return None, SolveIssue('free', var)
    # Full rank square system in reduced form: each row is exactly x_pivot = rhs.
    return [rhs[v] for v in range(n_vars)], None


# ---------------------------------------------------------------- exact planar predicates

Point = tuple[Fraction, Fraction]


@dataclass(frozen=True)
class Segment:
    kind: str  # 'line' | 'arc'
    start: Point
    end: Point
    via: Point | None = None
    origin: int = 0
    through: tuple = ()  # Reverie 0.10: the points of a curve between its ends, or of a loop after its first


def cross(o: Point, a: Point, b: Point) -> Fraction:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _on_segment(p: Point, a: Point, b: Point) -> bool:
    return (min(a[0], b[0]) <= p[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= p[1] <= max(a[1], b[1]))


def segments_intersect(a1: Point, a2: Point, b1: Point, b2: Point) -> bool:
    """Exact closed-segment intersection test (touching counts)."""
    d1, d2 = cross(b1, b2, a1), cross(b1, b2, a2)
    d3, d4 = cross(a1, a2, b1), cross(a1, a2, b2)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)):
        return True
    return ((d1 == 0 and _on_segment(a1, b1, b2)) or (d2 == 0 and _on_segment(a2, b1, b2))
            or (d3 == 0 and _on_segment(b1, a1, a2)) or (d4 == 0 and _on_segment(b2, a1, a2)))


def arc_center(p: Point, q: Point, r: Point) -> Point | None:
    """Centre of the circle through three points (exact), or None when they are collinear."""
    d = 2 * (p[0] * (q[1] - r[1]) + q[0] * (r[1] - p[1]) + r[0] * (p[1] - q[1]))
    if d == 0:
        return None
    p2, q2, r2 = p[0] ** 2 + p[1] ** 2, q[0] ** 2 + q[1] ** 2, r[0] ** 2 + r[1] ** 2
    ux = (p2 * (q[1] - r[1]) + q2 * (r[1] - p[1]) + r2 * (p[1] - q[1])) / d
    uy = (p2 * (r[0] - q[0]) + q2 * (p[0] - r[0]) + r2 * (q[0] - p[0])) / d
    return ux, uy
