"""Write the frozen MEL 0.2 geometry corpus (gate G1) with closed-form answers.

    python scripts/mel_v0_2_corpus.py OUT_DIR

Every program comes with its analytic volume (mm³) and centroid (mm), and a bounding box where the solid
is bounded by planes only. The answers are computed here from textbook formulas, written independently
of the compiler and of engineering.program.construct_geometry: box and prism volumes, Pappus for solids
of revolution and sweeps, inclusion-exclusion for booleans, the fillet/chamfer cross-section loss on a
right-angle edge, the frustum formula for ruled lofts, and first moments for centroids.

The corpus is generated once and frozen: its manifest hash is recorded before any geometry run, and it is
never regenerated or edited to make a gate pass.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

PLANES = {
    'XY': ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    'YZ': ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
    'XZ': ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
}


def num(x: float) -> str:
    """A MEL number literal for x (at most 4 decimals, no exponent, no leading zeros)."""
    text = f'{x:.4f}'.rstrip('0').rstrip('.')
    return '0' if text in ('-0', '') else text


def q(x: float, unit: str = 'mm') -> str:
    return f'{num(x)} {unit}'


def world(plane, offset, u, v, w=0.0):
    U, V, N = PLANES[plane]
    return tuple(offset * N[i] + u * U[i] + v * V[i] + w * N[i] for i in range(3))


class Prog:
    def __init__(self, design: str):
        self.design = design
        self.lines: list[str] = []

    def raw(self, text: str):
        self.lines.append('  ' + text)

    def step(self, kind: str, name: str, **fields):
        self.lines.append(f'  {kind} {name} {{')
        for k, v in fields.items():
            self.lines.append(f'    {k} = {v};')
        self.lines.append('  }')

    def rect(self, name, plane, offset, u0, v0, a, b, style=0, unit='mm'):
        f = (lambda x: q(x)) if unit == 'mm' else (lambda x: q(x / 10, 'cm'))
        if style == 0:
            entries = [f'["start", {f(u0)}, {f(v0)}]', f'["line", "du", {f(a)}, "horizontal"]',
                       f'["line", "vertical", "dv", {f(b)}]', f'["line", "horizontal", "u", {f(u0)}]', '["close"]']
        elif style == 1:
            entries = [f'["start", {f(u0)}, {f(v0)}]', f'["line", "u", {f(u0 + a)}, "v", {f(v0)}]',
                       f'["line", "u", {f(u0 + a)}, "v", {f(v0 + b)}]', f'["line", "u", {f(u0)}, "v", {f(v0 + b)}]',
                       '["close"]']
        else:
            entries = [f'["start", {f(u0)}, {f(v0)}]', f'["line", "du", {f(a)}, "dv", {f(0)}]',
                       f'["line", "du", {f(0)}, "dv", {f(b)}]', f'["line", "du", {f(-a)}, "dv", {f(0)}]',
                       '["close"]']
        self.sketch(name, plane, offset, entries)

    def sketch(self, name, plane, offset, entries):
        body = ',\n      '.join(entries)
        self.step('sketch', name, plane=f'"{plane}"', offset=q(offset), profile=f'[\n      {body}\n    ]')

    def circle(self, name, plane, offset, cu, cv, r):
        self.sketch(name, plane, offset, [f'["circle", {q(cu)}, {q(cv)}, {q(r)}]'])

    def text(self) -> str:
        return f'language mirum "0.2";\ndesign {self.design} {{\n' + '\n'.join(self.lines) + '\n}\n'


CORPUS: list[dict] = []


def add(name: str, prog: Prog, volume: float, centroid, formula: str, bbox=None):
    CORPUS.append({'name': name, 'source': prog.text(), 'volume': volume, 'centroid': list(centroid),
                   'bbox': list(bbox) if bbox is not None else None, 'formula': formula})


def box_bbox(plane, offset, u0, v0, a, b, h):
    pts = [world(plane, offset, u, v, w) for u in (u0, u0 + a) for v in (v0, v0 + b) for w in (0, h)]
    return [min(p[i] for p in pts) for i in range(3)] + [max(p[i] for p in pts) for i in range(3)]


def gen():
    # 1. Rectangular prisms: 24 programs over planes, offsets, constraint styles and units.
    k = 0
    for plane in ('XY', 'YZ', 'XZ'):
        for style in (0, 1, 2):
            for (a, b, h, u0, v0, off) in ((40, 20, 10, 0, 0, 0), (12.5, 7.25, 3, -5, 2.5, 4)):
                k += 1
                p = Prog(f'box_{k}')
                p.rect('s', plane, off, u0, v0, a, b, style)
                p.step('extrude', 'body', profile='s', distance=q(h))
                c = world(plane, off, u0 + a / 2, v0 + b / 2, h / 2)
                add(f'box_{k}', p, a * b * h, c, 'V = a b h', box_bbox(plane, off, u0, v0, a, b, h))
    for (a, b, h) in ((30, 20, 5), (100, 60, 15), (8, 8, 8), (250, 10, 2), (55, 35, 12), (16, 4, 40)):
        k += 1
        p = Prog(f'box_{k}')
        p.rect('s', 'XY', 0, 0, 0, a, b, 0, unit='cm')
        p.step('extrude', 'body', profile='s', distance=q(h / 10, 'cm'))
        add(f'box_{k}', p, a * b * h, (a / 2, b / 2, h / 2), 'V = a b h (cm literals)', [0, 0, 0, a, b, h])
    # 2. Cylinders: 10.
    for i, (r, h, cu, cv, plane, off) in enumerate(((5, 20, 0, 0, 'XY', 0), (12.5, 4, 10, -3, 'XY', 2),
                                                    (3, 30, 0, 0, 'YZ', 0), (7, 7, 5, 5, 'XZ', 1),
                                                    (20, 1, 0, 0, 'XY', 0), (1.5, 50, 2, 2, 'YZ', 10),
                                                    (9, 9, -4, 3, 'XZ', 0), (33, 2.5, 0, 0, 'XY', -5),
                                                    (4, 16, 1, 1, 'XY', 0), (6.25, 12, 0, 0, 'YZ', 3)), 1):
        p = Prog(f'cylinder_{i}')
        p.circle('s', plane, off, cu, cv, r)
        p.step('extrude', 'body', profile='s', distance=q(h))
        add(f'cylinder_{i}', p, math.pi * r * r * h, world(plane, off, cu, cv, h / 2), 'V = pi r^2 h')
    # 3. Triangular and L-shaped prisms: 10.
    for i, (pts, h) in enumerate((([(0, 0), (30, 0), (0, 20)], 5), ([(0, 0), (10, 0), (5, 8)], 12),
                                  ([(-5, -5), (15, -5), (15, 10)], 3), ([(0, 0), (40, 10), (10, 30)], 6),
                                  ([(2, 2), (22, 2), (12, 20)], 9)), 1):
        p = Prog(f'triangle_{i}')
        (x0, y0), (x1, y1), (x2, y2) = pts
        p.sketch('s', 'XY', 0, [f'["start", {q(x0)}, {q(y0)}]', f'["line", "u", {q(x1)}, "v", {q(y1)}]',
                                f'["line", "u", {q(x2)}, "v", {q(y2)}]', '["close"]'])
        p.step('extrude', 'body', profile='s', distance=q(h))
        area = abs((x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)) / 2
        add(f'triangle_{i}', p, area * h, ((x0 + x1 + x2) / 3, (y0 + y1 + y2) / 3, h / 2), 'V = A h, triangle')
    for i, (w, hgt, t, h) in enumerate(((40, 30, 8, 5), (20, 20, 4, 10), (60, 15, 5, 3), (25, 50, 10, 7),
                                        (10, 10, 2, 20)), 1):
        # L: rectangles [0,w]x[0,t] and [0,t]x[t,hgt]
        p = Prog(f'lshape_{i}')
        p.sketch('s', 'XY', 0, ['["start", 0 mm, 0 mm]', f'["line", "du", {q(w)}, "horizontal"]',
                                f'["line", "vertical", "v", {q(t)}]', f'["line", "horizontal", "u", {q(t)}]',
                                f'["line", "vertical", "v", {q(hgt)}]', '["line", "horizontal", "u", 0 mm]',
                                '["close"]'])
        p.step('extrude', 'body', profile='s', distance=q(h))
        a1, a2 = w * t, t * (hgt - t)
        cx = (a1 * w / 2 + a2 * t / 2) / (a1 + a2)
        cy = (a1 * t / 2 + a2 * (t + (hgt - t) / 2)) / (a1 + a2)
        add(f'lshape_{i}', p, (a1 + a2) * h, (cx, cy, h / 2), 'V = (A1 + A2) h, L section',
            [0, 0, 0, w, hgt, h])
    # 4. Slots (two semicircular ends): 5. The second arc ends at the start, so "close" adds nothing.
    for i, (L, r, h) in enumerate(((20, 5, 3), (50, 2, 10), (10, 10, 4), (30, 7.5, 6), (8, 1, 1)), 1):
        p = Prog(f'slot_{i}')
        p.sketch('s', 'XY', 0, [f'["start", 0 mm, {q(-r)}]', f'["line", "du", {q(L)}, "horizontal"]',
                                f'["arc", "via", {q(r)}, {q(r)}, "du", 0 mm, "dv", {q(2 * r)}]',
                                '["line", "horizontal", "u", 0 mm]',
                                f'["arc", "via", {q(-r)}, {q(-r)}, "u", 0 mm, "v", {q(-r)}]',
                                '["close"]'])
        p.step('extrude', 'body', profile='s', distance=q(h))
        add(f'slot_{i}', p, (2 * r * L + math.pi * r * r) * h, (L / 2, 0.0, h / 2), 'V = (2 r L + pi r^2) h')
    # 5. Revolved rectangles about Z (tubes, sectors): 10.
    for i, (ri, ro, h, ang) in enumerate(((0, 10, 20, 360), (5, 10, 20, 360), (8, 9, 3, 360), (0, 4, 40, 360),
                                          (2, 12, 6, 360), (5, 10, 20, 180), (0, 10, 10, 90), (3, 6, 4, 270),
                                          (1, 2, 1, 360), (10, 25, 5, 120)), 1):
        p = Prog(f'revolve_rect_{i}')
        p.rect('s', 'XZ', 0, ri, 0, ro - ri, h, 0)
        p.step('revolve', 'body', profile='s', axis='"Z"', angle=q(ang, 'deg'))
        theta = math.radians(ang)
        V = theta / 2 * (ro ** 2 - ri ** 2) * h
        if ang == 360:
            c = (0.0, 0.0, h / 2)
        else:
            # Annular sector in the XY plane from angle 0 (the +X axis) turning towards +Y about +Z.
            # XZ sketch: u = X, v = Z, normal -Y; rotation about +Z by +theta (right-handed).
            rbar = (2 / 3) * (ro ** 3 - ri ** 3) / (ro ** 2 - ri ** 2) * math.sin(theta / 2) / (theta / 2)
            c = (rbar * math.cos(theta / 2), rbar * math.sin(theta / 2), h / 2)
        add(f'revolve_rect_{i}', p, V, c, 'Pappus, rectangle about Z')
    # 6. Cones: revolve right triangles about Z: 5.
    for i, (r, h) in enumerate(((10, 20), (5, 5), (12.5, 3), (2, 30), (7, 14)), 1):
        p = Prog(f'cone_{i}')
        p.sketch('s', 'XZ', 0, ['["start", 0 mm, 0 mm]', f'["line", "du", {q(r)}, "horizontal"]',
                                f'["line", "u", 0 mm, "v", {q(h)}]', '["close"]'])
        p.step('revolve', 'body', profile='s', axis='"Z"', angle='360 deg')
        add(f'cone_{i}', p, math.pi * r * r * h / 3, (0.0, 0.0, h / 4), 'V = pi r^2 h / 3')
    # 7. Tori: revolve circles about Z: 5.
    for i, (R, r) in enumerate(((20, 5), (10, 2), (50, 10), (6, 1), (15, 7.5)), 1):
        p = Prog(f'torus_{i}')
        p.circle('s', 'XZ', 0, R, 0, r)
        p.step('revolve', 'body', profile='s', axis='"Z"', angle='360 deg')
        add(f'torus_{i}', p, 2 * math.pi ** 2 * R * r * r, (0.0, 0.0, 0.0), 'V = 2 pi^2 R r^2')
    # 8. Box minus through-cylinder: 10.
    for i, (a, b, h, cu, cv, r) in enumerate(((40, 20, 10, 20, 10, 5), (30, 30, 5, 10, 10, 3),
                                              (60, 20, 8, 45, 10, 6), (25, 25, 25, 12.5, 12.5, 10),
                                              (50, 40, 3, 10, 30, 4), (16, 16, 16, 8, 8, 2),
                                              (100, 50, 10, 70, 20, 15), (12, 30, 6, 6, 22, 3.5),
                                              (80, 80, 4, 40, 40, 30), (20, 10, 2, 15, 5, 2.5)), 1):
        p = Prog(f'bore_{i}')
        p.rect('s', 'XY', 0, 0, 0, a, b, i % 3)
        p.step('extrude', 'block', profile='s', distance=q(h))
        p.circle('c', 'XY', 0, cu, cv, r)
        p.step('extrude', 'pin', profile='c', distance=q(h))
        p.step('boolean', 'body', operation='"subtract"', target='block', tool='pin')
        vb, vc = a * b * h, math.pi * r * r * h
        V = vb - vc
        c = ((vb * a / 2 - vc * cu) / V, (vb * b / 2 - vc * cv) / V, h / 2)
        add(f'bore_{i}', p, V, c, 'V = a b h - pi r^2 h')
    # 9. Union and intersection of two overlapping boxes: 10.
    for i, (a1, b1, h1, ox, oy, a2, b2, h2) in enumerate(((20, 20, 10, 10, 5, 20, 10, 10),
                                                          (10, 10, 10, 5, 5, 10, 10, 10),
                                                          (30, 10, 5, 20, 0, 30, 10, 5),
                                                          (40, 40, 2, 10, 10, 20, 20, 2),
                                                          (15, 15, 15, 5, 5, 15, 15, 15)), 1):
        for op in ('union', 'intersect'):
            p = Prog(f'{op}_{i}')
            p.rect('s1', 'XY', 0, 0, 0, a1, b1, 0)
            p.step('extrude', 'one', profile='s1', distance=q(h1))
            p.rect('s2', 'XY', 0, ox, oy, a2, b2, 1)
            p.step('extrude', 'two', profile='s2', distance=q(h2))
            p.step('boolean', 'body', operation=f'"{op}"', target='one', tool='two')
            ix0, ix1 = max(0, ox), min(a1, ox + a2)
            iy0, iy1 = max(0, oy), min(b1, oy + b2)
            hz = min(h1, h2)
            vi = (ix1 - ix0) * (iy1 - iy0) * hz
            ci = ((ix0 + ix1) / 2, (iy0 + iy1) / 2, hz / 2)
            v1, v2 = a1 * b1 * h1, a2 * b2 * h2
            c1, c2 = (a1 / 2, b1 / 2, h1 / 2), (ox + a2 / 2, oy + b2 / 2, h2 / 2)
            if op == 'intersect':
                add(f'{op}_{i}', p, vi, ci, 'V = overlap box', [ix0, iy0, 0, ix1, iy1, hz])
            else:
                V = v1 + v2 - vi
                c = tuple((v1 * c1[j] + v2 * c2[j] - vi * ci[j]) / V for j in range(3))
                add(f'{op}_{i}', p, V, c, 'V(A u B) = V(A) + V(B) - V(A n B)',
                    [min(0, ox), min(0, oy), 0, max(a1, ox + a2), max(b1, oy + b2), max(h1, h2)])
    # 10. Fillets and chamfers on lateral edges of a box: 20.
    for i, (a, b, h, r, which) in enumerate(((40, 20, 10, 3, 'all'), (30, 30, 5, 5, 'all'), (50, 20, 8, 2, 'one'),
                                             (20, 20, 20, 9, 'all'), (60, 40, 4, 10, 'two'), (12, 8, 6, 1, 'all'),
                                             (100, 30, 10, 14, 'all'), (25, 25, 3, 12, 'one'),
                                             (18, 9, 12, 4, 'two'), (70, 50, 6, 20, 'all')), 1):
        for kind in ('fillet', 'chamfer'):
            p = Prog(f'{kind}_{i}')
            p.rect('s', 'XY', 0, 0, 0, a, b, 0)
            p.step('extrude', 'block', profile='s', distance=q(h))
            edges = {'all': 'block.side_edges', 'one': 'block.side_edge_3',
                     'two': '[block.side_edge_1, block.side_edge_3]'}[which]
            size = 'radius' if kind == 'fillet' else 'distance'
            p.step(kind, 'body', target='block', edges=edges, **{size: q(r)})
            loss = (1 - math.pi / 4) * r * r if kind == 'fillet' else r * r / 2
            # Removed prism per corner, its section centroid offset from the corner along both axes:
            # fillet spandrel 10 r / (3 (4 - pi))... measured from the corner: r - (2 r)/(3 (4 - pi)) * ...
            # The spandrel centroid lies at distance d = r (10 - 3 pi) / (3 (4 - pi)) from the corner along
            # each axis; the chamfer triangle centroid at r / 3.
            d = r * (10 - 3 * math.pi) / (3 * (4 - math.pi)) if kind == 'fillet' else r / 3
            corners = {1: (0, 0, 1, 1), 2: (a, 0, -1, 1), 3: (a, b, -1, -1), 4: (0, b, 1, -1)}
            chosen = {'all': (1, 2, 3, 4), 'one': (3,), 'two': (1, 3)}[which]
            V = a * b * h - len(chosen) * loss * h
            mx = a * b * h * a / 2 - sum(loss * h * (corners[c][0] + corners[c][2] * d) for c in chosen)
            my = a * b * h * b / 2 - sum(loss * h * (corners[c][1] + corners[c][3] * d) for c in chosen)
            add(f'{kind}_{i}', p, V, (mx / V, my / V, h / 2),
                f'V = a b h - n {"(1 - pi/4) r^2" if kind == "fillet" else "d^2 / 2"} h')
    # 11. Open-top shells: 10.
    for i, (a, b, h, t) in enumerate(((40, 30, 20, 2), (20, 20, 20, 1), (60, 40, 10, 3), (10, 10, 30, 0.5),
                                      (100, 50, 25, 5), (15, 25, 8, 1.5), (30, 30, 5, 1), (50, 10, 12, 2),
                                      (24, 18, 16, 4), (80, 60, 40, 6)), 1):
        p = Prog(f'shell_{i}')
        p.rect('s', 'XY', 0, 0, 0, a, b, 0)
        p.step('extrude', 'block', profile='s', distance=q(h))
        p.step('shell', 'body', target='block', remove='block.end_cap', thickness=q(t))
        vo, vi = a * b * h, (a - 2 * t) * (b - 2 * t) * (h - t)
        V = vo - vi
        cz = (vo * h / 2 - vi * (t + (h - t) / 2)) / V
        add(f'shell_{i}', p, V, (a / 2, b / 2, cz), 'V = a b h - (a - 2t)(b - 2t)(h - t)', [0, 0, 0, a, b, h])
    # 12. Linear patterns of bosses united with a plate: 10.
    for i, (n, s, r, hb) in enumerate(((3, 20, 4, 5), (5, 12, 3, 2), (2, 30, 8, 10), (4, 15, 5, 3),
                                       (6, 10, 2, 8), (3, 25, 10, 1), (8, 6, 2, 4), (2, 50, 20, 6),
                                       (4, 22, 7, 7), (5, 18, 6, 2)), 1):
        a, b, h = s * n + 10, 4 * r + 10, 5
        p = Prog(f'pattern_linear_{i}')
        p.rect('s', 'XY', 0, 0, 0, a, b, 0)
        p.step('extrude', 'plate', profile='s', distance=q(h))
        p.circle('c', 'XY', h, 5 + s / 2, b / 2, r)
        p.step('extrude', 'boss', profile='c', distance=q(hb))
        p.step('pattern', 'bosses', target='boss', arrangement='"linear"', count=str(n), direction='"X"',
               spacing=q(s))
        p.step('boolean', 'body', operation='"union"', target='plate', tool='bosses')
        vp, vb = a * b * h, math.pi * r * r * hb
        V = vp + n * vb
        cx = (vp * a / 2 + vb * sum(5 + s / 2 + k * s for k in range(n))) / V
        cz = (vp * h / 2 + n * vb * (h + hb / 2)) / V
        add(f'pattern_linear_{i}', p, V, (cx, b / 2, cz), 'V = plate + n pi r^2 h_b')
    # 13. Polar patterns (full turn) of bosses about Z on a disc: 5.
    for i, (n, R, r, hb, D) in enumerate(((4, 20, 3, 5, 30), (6, 15, 2, 4, 25), (3, 30, 6, 10, 45),
                                          (8, 40, 4, 2, 50), (5, 10, 2, 6, 18)), 1):
        h = 4
        p = Prog(f'pattern_polar_{i}')
        p.circle('d', 'XY', 0, 0, 0, D)
        p.step('extrude', 'disc', profile='d', distance=q(h))
        p.circle('c', 'XY', h, R, 0, r)
        p.step('extrude', 'boss', profile='c', distance=q(hb))
        p.step('pattern', 'bosses', target='boss', arrangement='"polar"', count=str(n), axis='"Z"',
               step=q(360 / n, 'deg'))
        p.step('boolean', 'body', operation='"union"', target='disc', tool='bosses')
        vd, vb = math.pi * D * D * h, math.pi * r * r * hb
        V = vd + n * vb
        add(f'pattern_polar_{i}', p, V, (0.0, 0.0, (vd * h / 2 + n * vb * (h + hb / 2)) / V),
            'V = disc + n pi r^2 h_b')
    # 14. Sweeps of circles along a line and along a quarter arc: 10.
    for i, (r, L) in enumerate(((2, 30), (5, 10), (1, 100), (7.5, 20), (3, 3)), 1):
        p = Prog(f'sweep_line_{i}')
        p.circle('c', 'XY', 0, 0, 0, r)
        p.sketch('path', 'XZ', 0, ['["start", 0 mm, 0 mm]', f'["line", "u", 0 mm, "v", {q(L)}]'])
        p.step('sweep', 'body', profile='c', path='path')
        add(f'sweep_line_{i}', p, math.pi * r * r * L, (0.0, 0.0, L / 2), 'V = pi r^2 L')
    for i, (r, k) in enumerate(((2, 4), (1, 2), (5, 6), (3, 3), (0.5, 0.8)), 1):
        # Quarter arc in the XZ plane, centre (R, 0), R = 5k, from (0, 0) (tangent +Z) through the
        # Pythagorean point (2k, 4k) to (R, R): every coordinate is an exact decimal on the circle.
        R = 5 * k
        p = Prog(f'sweep_arc_{i}')
        p.circle('c', 'XY', 0, 0, 0, r)
        p.sketch('path', 'XZ', 0, ['["start", 0 mm, 0 mm]',
                                   f'["arc", "via", {q(2 * k)}, {q(4 * k)}, "u", {q(R)}, "v", {q(R)}]'])
        p.step('sweep', 'body', profile='c', path='path')
        theta = math.pi / 2
        dist = (R + r * r / (4 * R)) * math.sin(theta / 2) / (theta / 2)
        cu, cv = R + dist * math.cos(3 * math.pi / 4), dist * math.sin(3 * math.pi / 4)
        add(f'sweep_arc_{i}', p, math.pi * r * r * R * theta, world('XZ', 0, cu, cv),
            'Pappus: V = pi r^2 R theta, centroid (R + r^2/(4R)) sin(a)/a')
    # 15. Ruled lofts between centred squares on parallel planes (frusta): 10.
    for i, (s1, s2, h) in enumerate(((20, 10, 15), (10, 20, 5), (30, 30, 10), (8, 4, 12), (50, 25, 20),
                                     (6, 12, 6), (40, 10, 30), (14, 7, 7), (22, 11, 11), (16, 32, 8)), 1):
        p = Prog(f'loft_{i}')
        p.rect('a', 'XY', 0, -s1 / 2, -s1 / 2, s1, s1, 0)
        p.rect('b', 'XY', h, -s2 / 2, -s2 / 2, s2, s2, 0)
        p.step('loft', 'body', profiles='[a, b]', mode='"ruled"')
        A1, A2 = s1 * s1, s2 * s2
        g = math.sqrt(A1 * A2)
        V = h / 3 * (A1 + A2 + g)
        cz = h * (A1 + 2 * g + 3 * A2) / (4 * (A1 + g + A2))
        add(f'loft_{i}', p, V, (0.0, 0.0, cz), 'frustum V = h/3 (A1 + A2 + sqrt(A1 A2))',
            [-max(s1, s2) / 2, -max(s1, s2) / 2, 0, max(s1, s2) / 2, max(s1, s2) / 2, h])


def main(out: Path) -> int:
    gen()
    out.mkdir(parents=True, exist_ok=True)
    entries = []
    for i, item in enumerate(CORPUS, 1):
        name = f'{i:03d}_{item["name"]}.mir'
        data = item['source'].encode('utf-8')
        (out / name).write_bytes(data)
        entries.append({'file': name, 'source_sha256': hashlib.sha256(data).hexdigest(), 'formula': item['formula'],
                        'volume_mm3': item['volume'], 'centroid_mm': item['centroid'], 'bbox_mm': item['bbox']})
    manifest = {'schema': 'mel_v0_2_corpus_v1', 'count': len(entries), 'tolerances': {
        'volume_relative': 1e-6, 'position_mm': 1e-6}, 'programs': entries}
    text = json.dumps(manifest, indent=1, sort_keys=True) + '\n'
    (out / 'manifest.json').write_text(text, encoding='utf-8')
    print(len(entries), hashlib.sha256(text.encode('utf-8')).hexdigest())
    return 0


if __name__ == '__main__':
    sys.exit(main(Path(sys.argv[1])))
