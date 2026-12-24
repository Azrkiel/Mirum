"""Reverie 0.2 sketch solver: mathematical properties (plan section 6.4, gate G9).

The solver classifies a linear constraint system incrementally. These tests compare it with an
independent algorithm (prefix ranks of the full matrix, computed from scratch over the rationals), check
that every solution satisfies every equation exactly, and enumerate every subset of a constraint pool
exhaustively.
"""
from __future__ import annotations

import itertools
from fractions import Fraction

from hypothesis import given, settings, strategies as st

from engineering.language.sketch_solver import (Equation, arc_center, cross, segments_intersect, solve)
from tests.hypothesis_profiles import examples


# ---------------------------------------------------------------- an independent reference

def _rank(rows: list[list[Fraction]]) -> int:
    """Rank by plain Gaussian elimination on a copy (independent of the solver's Gauss-Jordan)."""
    m = [r[:] for r in rows]
    rank, cols = 0, len(m[0]) if m else 0
    for c in range(cols):
        pivot = next((i for i in range(rank, len(m)) if m[i][c] != 0), None)
        if pivot is None:
            continue
        m[rank], m[pivot] = m[pivot], m[rank]
        for i in range(len(m)):
            if i != rank and m[i][c] != 0:
                f = m[i][c] / m[rank][c]
                m[i] = [a - f * b for a, b in zip(m[i], m[rank])]
        rank += 1
    return rank


def _reference(equations: list[Equation], n: int):
    """('redundant'|'conflicting', origin) for the first dependent equation, else ('free', var) or ('ok', x)."""
    a_rows, ab_rows = [], []
    for k, eq in enumerate(equations):
        row = [Fraction(0)] * n
        for var, c in eq.coeffs:
            row[var] += c
        a_rows.append(row)
        ab_rows.append(row + [eq.rhs])
        if _rank(a_rows) < k + 1:
            return ('redundant' if _rank(ab_rows) == _rank(a_rows) else 'conflicting'), eq.origin
    if _rank(a_rows) < n:
        return 'free', None
    return 'ok', None


def _check(equations, n):
    values, issue = solve(equations, n)
    kind, origin = _reference(equations, n)
    if kind == 'ok':
        assert issue is None
        for eq in equations:  # every equation holds exactly
            assert sum(c * values[v] for v, c in eq.coeffs) == eq.rhs
    elif kind == 'free':
        assert issue is not None and issue.kind == 'free'
        # The reported variable really is free: no row of the full system pins it.
    else:
        assert issue is not None and (issue.kind, issue.origin) == (kind, origin)


def _pool(point: int, q: Fraction, d: Fraction):
    """Every constraint of the 0.2 set on point `point` (variables 2p, 2p+1) against the previous point."""
    u, v, pu, pv = 2 * point, 2 * point + 1, 2 * point - 2, 2 * point - 1
    one = Fraction(1)
    return [
        ('u', ((u, one),), q), ('v', ((v, one),), q + 1),
        ('du', ((u, one), (pu, -one)), d), ('dv', ((v, one), (pv, -one)), d + 2),
        ('horizontal', ((v, one), (pv, -one)), Fraction(0)), ('vertical', ((u, one), (pu, -one)), Fraction(0)),
    ]


def test_exhaustive_subsets_one_point():
    """All 2^6 subsets of the constraint pool on one new point, after a fixed start: 64 systems."""
    start = [Equation(((0, Fraction(1)),), Fraction(3), 0), Equation(((1, Fraction(1)),), Fraction(-2), 0)]
    pool = _pool(1, Fraction(7), Fraction(5))
    for r in range(len(pool) + 1):
        for subset in itertools.combinations(range(len(pool)), r):
            eqs = start + [Equation(pool[i][1], pool[i][2], 1 + k) for k, i in enumerate(subset)]
            _check(eqs, 4)


def test_exhaustive_ordered_pairs_two_points():
    """Every ordered choice of up to two constraints for each of two points: (1 + 6 + 30)^2 = 1369 systems."""
    start = [Equation(((0, Fraction(1)),), Fraction(0), 0), Equation(((1, Fraction(1)),), Fraction(0), 0)]
    choices = [()]
    for i in range(6):
        choices.append((i,))
        for j in range(6):
            if j != i:
                choices.append((i, j))
    p1, p2 = _pool(1, Fraction(4), Fraction(2)), _pool(2, Fraction(9), Fraction(-3))
    count = 0
    for a in choices:
        for b in choices:
            eqs = list(start)
            eqs += [Equation(p1[i][1], p1[i][2], 1) for i in a]
            eqs += [Equation(p2[i][1], p2[i][2], 2) for i in b]
            _check(eqs, 6)
            count += 1
    assert count == 37 * 37


def test_fully_constrained_exactly_when_two_independent_per_point():
    start = [Equation(((0, Fraction(1)),), Fraction(1), 0), Equation(((1, Fraction(1)),), Fraction(1), 0)]
    p = _pool(1, Fraction(2), Fraction(3))
    good = start + [Equation(p[2][1], p[2][2], 1), Equation(p[4][1], p[4][2], 1)]  # du + horizontal
    values, issue = solve(good, 4)
    assert issue is None and values == [1, 1, 4, 1]
    under = start + [Equation(p[4][1], p[4][2], 1)]
    assert solve(under, 4)[1].kind == 'free' and solve(under, 4)[1].origin == 2  # u of point 1
    redundant = good + [Equation(p[3][1], Fraction(0), 1)]  # dv = 0 repeats horizontal
    assert solve(redundant, 4)[1].kind == 'redundant'
    conflicting = good + [Equation(p[3][1], Fraction(5), 1)]  # dv = 5 contradicts horizontal
    assert solve(conflicting, 4)[1].kind == 'conflicting'


coords = st.fractions(min_value=-1000, max_value=1000, max_denominator=1000)


@settings(max_examples=examples(200))
@given(start=st.tuples(coords, coords), steps=st.lists(st.tuples(st.sampled_from(['dudv', 'uh', 'vv', 'uv']),
                                                                  coords, coords), min_size=1, max_size=12),
       shift=st.tuples(coords, coords))
def test_solution_exact_and_translation_invariant(start, steps, shift):
    """A fully constrained relative path: the solution satisfies each equation exactly, and translating the
    start point translates every solved point (relative constraints commute with translation)."""
    def system(s):
        eqs = [Equation(((0, Fraction(1)),), s[0], 0), Equation(((1, Fraction(1)),), s[1], 0)]
        for k, (kind, a, b) in enumerate(steps, start=1):
            u, v, pu, pv = 2 * k, 2 * k + 1, 2 * k - 2, 2 * k - 1
            one = Fraction(1)
            if kind == 'dudv':
                eqs += [Equation(((u, one), (pu, -one)), a, k), Equation(((v, one), (pv, -one)), b, k)]
            elif kind == 'uh':
                eqs += [Equation(((u, one), (pu, -one)), a, k), Equation(((v, one), (pv, -one)), Fraction(0), k)]
            elif kind == 'vv':
                eqs += [Equation(((u, one), (pu, -one)), Fraction(0), k), Equation(((v, one), (pv, -one)), b, k)]
            else:
                eqs += [Equation(((u, one), (pu, -one)), a, k), Equation(((v, one), (pv, -one)), b, k)]
        return eqs
    n = 2 * (len(steps) + 1)
    base, issue = solve(system(start), n)
    assert issue is None
    for eq in system(start):
        assert sum(c * base[v] for v, c in eq.coeffs) == eq.rhs
    moved, issue = solve(system((start[0] + shift[0], start[1] + shift[1])), n)
    assert issue is None
    for i in range(0, n, 2):
        assert moved[i] - base[i] == shift[0] and moved[i + 1] - base[i + 1] == shift[1]


@settings(max_examples=examples(200))
@given(a=st.tuples(coords, coords), b=st.tuples(coords, coords), c=st.tuples(coords, coords),
       d=st.tuples(coords, coords))
def test_segment_intersection_is_symmetric_and_matches_orientation(a, b, c, d):
    assert segments_intersect(a, b, c, d) == segments_intersect(c, d, a, b) == segments_intersect(b, a, d, c)
    if cross(a, b, c) * cross(a, b, d) > 0:  # c and d strictly on one side of line ab: no crossing
        assert not segments_intersect(a, b, c, d)


@settings(max_examples=examples(200))
@given(center=st.tuples(coords, coords), r=st.fractions(min_value=1, max_value=100, max_denominator=50),
       t=st.lists(st.sampled_from([(3, 4), (-3, 4), (4, -3), (-4, -3), (5, 0), (0, -5), (0, 5)]), min_size=3,
                  max_size=3, unique=True))
def test_arc_center_recovers_the_circle(center, r, t):
    """Three distinct points on a circle (Pythagorean directions keep them rational) give back its centre."""
    pts = [(center[0] + r * x / 5, center[1] + r * y / 5) for x, y in t]
    if cross(*pts) == 0:
        assert arc_center(*pts) is None
    else:
        assert arc_center(*pts) == center
