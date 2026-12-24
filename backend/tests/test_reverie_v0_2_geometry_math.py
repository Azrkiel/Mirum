"""Closed-form geometry behind Reverie 0.2 (plan section 6.4, gate G9), checked without a kernel.

Each closed form used by the corpus or the selectors is checked against an independent route: triangle
fans for polygon areas, fine polygonisation for arcs, numerical first moments for the fillet spandrel and
for Pappus' centroid of a torus sector, and the corpus answers themselves against area x height and Pappus
computed from the compiled IR.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from engineering.language.semantic import compile_construction
from engineering.program import construct_geometry as G
from tests.hypothesis_profiles import examples

CORPUS = Path(__file__).resolve().parent / 'fixtures' / 'mel_v0_2' / 'corpus'


def poly(points):
    return {'segments': [{'kind': 'line', 'start': points[i], 'end': points[(i + 1) % len(points)]}
                         for i in range(len(points))]}


def fan(points):
    """Area and centroid by a triangle fan from the first vertex (independent of Green's theorem)."""
    a0 = points[0]
    area = cx = cy = 0.0
    for b, c in zip(points[1:], points[2:]):
        t = ((b[0] - a0[0]) * (c[1] - a0[1]) - (c[0] - a0[0]) * (b[1] - a0[1])) / 2
        area += t
        cx += t * (a0[0] + b[0] + c[0]) / 3
        cy += t * (a0[1] + b[1] + c[1]) / 3
    return area, (cx / area, cy / area)


@settings(max_examples=examples(200))
@given(angles=st.lists(st.floats(min_value=0, max_value=2 * math.pi, exclude_max=True), min_size=3, max_size=16,
                       unique=True),
       radii=st.lists(st.floats(min_value=1, max_value=100), min_size=16, max_size=16),
       shift=st.tuples(st.floats(-50, 50), st.floats(-50, 50)))
def test_green_equals_triangle_fan_for_star_polygons(angles, radii, shift):
    angles = sorted(angles)
    if any(b - a < 1e-3 for a, b in zip(angles, angles[1:] + [angles[0] + 2 * math.pi])):
        return
    pts = [(shift[0] + r * math.cos(t), shift[1] + r * math.sin(t)) for t, r in zip(angles, radii)]
    a1, c1 = G.profile_area_centroid(poly(pts))
    a2, c2 = fan(pts)
    assert a1 == pytest.approx(a2, rel=1e-9, abs=1e-9)
    assert c1[0] == pytest.approx(c2[0], rel=1e-7, abs=1e-7) and c1[1] == pytest.approx(c2[1], rel=1e-7, abs=1e-7)


@pytest.mark.parametrize('start,via,end', [((10, -1), (11, 0), (10, 1)), ((0, 0), (5, 5), (10, 0)),
                                           ((0, 0), (5, -5), (10, 0)), ((3, 0), (0, 3), (-3, 0)),
                                           ((1, 2), (4, 6), (8, 1))])
def test_arc_green_matches_a_fine_polygon(start, via, end):
    """Close the arc with its chord; Green's closed form equals the limit of a 20,000-gon."""
    arc = {'kind': 'arc', 'start': start, 'via': via, 'end': end}
    exact, centroid = G.profile_area_centroid({'segments': [arc, {'kind': 'line', 'start': end, 'end': start}]})
    (cx, cy), r, t0, sweep = G.arc_param(arc)
    n = 20000
    pts = [(cx + r * math.cos(t0 + sweep * k / n), cy + r * math.sin(t0 + sweep * k / n)) for k in range(n + 1)]
    approx, c2 = G.profile_area_centroid(poly(pts))
    assert exact == pytest.approx(approx, rel=1e-7)
    assert centroid[0] == pytest.approx(c2[0], abs=1e-6) and centroid[1] == pytest.approx(c2[1], abs=1e-6)


@pytest.mark.parametrize('r', [0.5, 1, 3, 12.5])
def test_fillet_spandrel_area_and_centroid(r):
    """The region a fillet removes at a right-angle corner: (1 - pi/4) r^2, centroid r (10 - 3 pi)/(3 (4 - pi))
    from the corner along each axis (the corpus uses both)."""
    n = 20000
    arc = [(r - r * math.cos(t), r - r * math.sin(t)) for t in (math.pi / 2 * k / n for k in range(n + 1))]
    pts = [(0.0, 0.0)] + arc[::-1]  # corner, then the quarter circle from (r, 0) to (0, r)
    area, c = G.profile_area_centroid(poly(pts))
    assert abs(area) == pytest.approx((1 - math.pi / 4) * r * r, rel=1e-7)
    d = r * (10 - 3 * math.pi) / (3 * (4 - math.pi))
    assert c[0] == pytest.approx(d, rel=1e-6) and c[1] == pytest.approx(d, rel=1e-6)


@pytest.mark.parametrize('R,r', [(20, 5), (10, 2), (6, 1), (15, 7.5)])
def test_torus_sector_centroid_radius(R, r):
    """For a disc of radius r centred at distance R from the axis, ∫ρ² dA / ∫ρ dA = R + r²/(4R)."""
    n = 2000
    num = den = 0.0
    for i in range(n):
        for j in range(n // 4):
            rho_local = r * (i + 0.5) / n
            phi = 2 * math.pi * (j + 0.5) / (n // 4)
            dA = rho_local * (r / n) * (2 * math.pi / (n // 4))
            rho = R + rho_local * math.cos(phi)
            num += rho * rho * dA
            den += rho * dA
    assert num / den == pytest.approx(R + r * r / (4 * R), rel=1e-6)


@settings(max_examples=examples(200))
@given(s1=st.floats(0.1, 100), s2=st.floats(0.1, 100), h=st.floats(0.1, 100))
def test_frustum_equals_prismatoid(s1, s2, h):
    """The frustum formula the corpus uses equals the prismatoid formula h/6 (A1 + 4 Am + A2)."""
    a1, a2, am = s1 * s1, s2 * s2, ((s1 + s2) / 2) ** 2
    assert h / 3 * (a1 + a2 + math.sqrt(a1 * a2)) == pytest.approx(h / 6 * (a1 + 4 * am + a2), rel=1e-12)


def _manifest():
    return json.loads((CORPUS / 'manifest.json').read_text(encoding='utf-8'))['programs']


EXTRUDE_ONLY = ('box_', 'cylinder_', 'triangle_', 'lshape_', 'slot_')
REVOLVE_FULL = ('cone_', 'torus_')


@pytest.mark.parametrize('entry', [e for e in _manifest()
                                   if e['file'][4:].startswith(EXTRUDE_ONLY + REVOLVE_FULL + ('revolve_rect_',))],
                         ids=lambda e: e['file'])
def test_corpus_answers_by_an_independent_route(entry):
    """Extrusions: V = A h and centroid = profile centroid + h/2 along the normal. Revolutions: Pappus,
    V = theta x_bar A. A, x_bar come from the compiled IR, not from the corpus generator."""
    ir = compile_construction((CORPUS / entry['file']).read_bytes()).ir
    steps = {s.id: s for s in ir.construction.steps}
    body = steps[ir.output]
    sketch = G.sketch_from_args(json.loads(steps[body.args['profile'].target].model_dump_json())['args'])
    area, (cu, cv) = G.profile_area_centroid(sketch)
    area = abs(area)
    if body.operation == 'construct.extrude':
        h = body.args['distance'].value
        volume = area * h
        centroid = G.add(G.world(sketch, (cu, cv)), G.scale(G.PLANE_FRAMES[sketch['plane']][2], h / 2))
        assert volume == pytest.approx(entry['volume_mm3'], rel=1e-9)
        assert all(a == pytest.approx(b, abs=1e-9) for a, b in zip(centroid, entry['centroid_mm']))
    else:
        theta = math.radians(body.args['angle'].value)
        assert body.args['axis'].text == 'Z' and sketch['plane'] == 'XZ'
        assert theta * abs(cu) * area == pytest.approx(entry['volume_mm3'], rel=1e-9)
