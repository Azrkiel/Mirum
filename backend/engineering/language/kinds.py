"""Reverie 0.5 (R4): the kind of every selector, computed exactly from the step that made it (LANGUAGE-0.5.md
section 2). Kinds are compile-time facts: they never change the IR of a program the compiler accepts.

A face is ``{'kind': 'planar' | 'cylindrical' | 'conical' | 'spherical' | 'toroidal' | 'none', 'plane': None |
(point, normal)}`` with the plane's point and outward normal as exact rationals in mm; an edge is ``{'kind': 'line' |
'circular', 'corner': bool}`` (``corner`` is False when the two faces it joins are tangent along it); an edge set is
``{'members': [(selector, edge), ...]}``.
"""
from __future__ import annotations

from fractions import Fraction

PLANE_FRAMES = {
    'XY': ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    'YZ': ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
    'XZ': ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
}
EDGES = ('line', 'circular', 'spline')
AXIS_VECTORS = {'X': (1, 0, 0), 'Y': (0, 1, 0), 'Z': (0, 0, 1)}
FACE_KINDS = ('planar', 'cylindrical', 'conical', 'spherical', 'toroidal', 'none', 'freeform')  # freeform: 0.10
SIDES = {'line': 'planar', 'arc': 'cylindrical', 'curve': 'freeform', 'loop': 'freeform'}  # of an extruded segment
CURVES = {'line': 'line', 'arc': 'circular', 'curve': 'spline', 'loop': 'spline'}


def _world(plane: str, offset: Fraction, uv) -> tuple:
    u_axis, v_axis, normal = PLANE_FRAMES[plane]
    return tuple(offset * n + uv[0] * a + uv[1] * b for a, b, n in zip(u_axis, v_axis, normal))


def _scale(vec, k) -> tuple:
    return tuple(Fraction(k) * c for c in vec)


def circumcentre(a, b, c) -> tuple:
    """The exact centre of the circle through three non-collinear points (u, v)."""
    d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    a2, b2, c2 = a[0] ** 2 + a[1] ** 2, b[0] ** 2 + b[1] ** 2, c[0] ** 2 + c[1] ** 2
    return ((a2 * (b[1] - c[1]) + b2 * (c[1] - a[1]) + c2 * (a[1] - b[1])) / d,
            (a2 * (c[0] - b[0]) + b2 * (a[0] - c[0]) + c2 * (b[0] - a[0])) / d)


def _tangent(seg, at_start: bool) -> tuple:
    """A direction (not unit) of a segment at one of its ends, in sketch coordinates."""
    if seg.kind == 'line':
        return (seg.end[0] - seg.start[0], seg.end[1] - seg.start[1])
    c = circumcentre(seg.start, seg.via, seg.end)
    p = seg.start if at_start else seg.end
    r = (p[0] - c[0], p[1] - c[1])
    return (-r[1], r[0])  # perpendicular to the radius; only its line matters here


def _corner(prev, seg) -> bool:
    """Whether segment ``seg`` meets the previous one at a corner (not tangentially) at its start point."""
    if prev.kind == 'curve' or seg.kind == 'curve':
        return False  # Reverie 0.10: where a free curve goes is the kernel's, so no corner can be shown
    a, b = _tangent(prev, False), _tangent(seg, True)
    return a[0] * b[1] - a[1] * b[0] != 0


def _signed_area2(points) -> Fraction:
    return sum(points[i][0] * points[(i + 1) % len(points)][1] - points[(i + 1) % len(points)][0] * points[i][1]
               for i in range(len(points)))


def face(kind: str, plane=None) -> dict:
    return {'kind': kind, 'plane': plane}


def selector_kinds(step_kind: str, sketch, *, axis: str | None = None, distance: Fraction | None = None,
                   angle_full: bool = True, profiles=None) -> dict:
    """selector -> kind record for one step (LANGUAGE-0.5.md section 2.1). ``sketch`` is the step's profile
    (form, plane, offset, segments, points, radius); ``profiles`` the loft's sketches in order."""
    out: dict = {}
    if step_kind == 'extrude':
        _, _, n = PLANE_FRAMES[sketch.plane]
        top = sketch.offset + distance
        out['start_cap'] = face('planar', (_scale(n, sketch.offset), _scale(n, -1)))
        out['end_cap'] = face('planar', (_scale(n, top), tuple(Fraction(c) for c in n)))
        if sketch.form == 'circle':
            out['side_1'] = face('cylindrical')
            out['start_edge_1'] = out['end_edge_1'] = {'kind': 'circular', 'corner': True}
            out['start_edges'] = {'members': [('start_edge_1', out['start_edge_1'])]}
            out['end_edges'] = {'members': [('end_edge_1', out['end_edge_1'])]}
            return out
        segs = sketch.segments
        lines_only = all(s.kind == 'line' for s in segs)
        orient = (1 if _signed_area2([s.start for s in segs]) > 0 else -1) if lines_only else 0
        u_axis, v_axis, _ = PLANE_FRAMES[sketch.plane]
        for k, s in enumerate(segs, start=1):
            plane = None
            if s.kind == 'line' and orient:
                du, dv = s.end[0] - s.start[0], s.end[1] - s.start[1]
                nu, nv = dv * orient, -du * orient  # outward in (u, v) for a counter-clockwise path
                normal = tuple(nu * a + nv * b for a, b in zip(u_axis, v_axis))
                plane = (_world(sketch.plane, sketch.offset, s.start), normal)
            out[f'side_{k}'] = face(SIDES[s.kind], plane)
            curve = CURVES[s.kind]
            out[f'start_edge_{k}'] = {'kind': curve, 'corner': True}
            out[f'end_edge_{k}'] = {'kind': curve, 'corner': True}
            if sketch.form != 'loop':
                out[f'side_edge_{k}'] = {'kind': 'line', 'corner': _corner(segs[k - 2], s)}
        count = len(segs)
        for group in ('start_edge', 'end_edge') if sketch.form == 'loop' else ('start_edge', 'end_edge', 'side_edge'):
            out[group + 's'] = {'members': [(f'{group}_{k}', out[f'{group}_{k}']) for k in range(1, count + 1)]}
    elif step_kind == 'revolve':
        u_axis, v_axis, _ = PLANE_FRAMES[sketch.plane]
        perp = 1 if AXIS_VECTORS[axis] == u_axis else 0  # the sketch coordinate measured away from the axis
        along = 1 - perp
        if sketch.form == 'circle':
            out['side_1'] = face('toroidal')
        for k, s in enumerate(sketch.segments, start=1):
            if s.kind in ('curve', 'loop'):
                kind = 'freeform'
            elif s.kind == 'arc':
                c = circumcentre(s.start, s.via, s.end)
                kind = 'spherical' if c[perp] == 0 else 'toroidal'
            elif s.start[perp] == 0 and s.end[perp] == 0:
                kind = 'none'  # on the axis: sweeps no area
            elif s.start[perp] == s.end[perp]:
                kind = 'cylindrical'
            elif s.start[along] == s.end[along]:
                kind = 'planar'
            else:
                kind = 'conical'
            out[f'side_{k}'] = face(kind)
        if not angle_full:
            out['start_cap'] = out['end_cap'] = face('planar')
    elif step_kind in ('sweep', 'coil', 'pipe'):
        out['start_cap'] = out['end_cap'] = face('planar')
    elif step_kind == 'loft':
        first, last = profiles[0], profiles[-1]
        _, _, n = PLANE_FRAMES[first.plane]
        out['start_cap'] = face('planar', (_scale(n, first.offset), _scale(n, -1)))
        out['end_cap'] = face('planar', (_scale(n, last.offset), tuple(Fraction(c) for c in n)))
    return out


def describe(record: dict) -> str:
    """A selector's kind in words, for messages."""
    if 'members' in record:
        return 'set of ' + ', '.join(sorted({describe(m) for _, m in record['members']}))
    if record['kind'] in EDGES:
        return f"{record['kind']} edge" + ('' if record.get('corner', True) else ' between tangent faces')
    return 'face that sweeps no area' if record['kind'] == 'none' else f"{record['kind']} face"


def _dec(x: Fraction) -> str:
    """An exact terminating rational as decimal text (planes are sums and products of decimal literals)."""
    num, den = x.numerator, x.denominator
    k = 0
    while den != 1:
        if den % 2 == 0:
            num, den = num * 5, den // 2
        elif den % 5 == 0:
            num, den = num * 2, den // 5
        else:  # pragma: no cover - planes come from decimal literals only
            raise ValueError('not a terminating decimal')
        k += 1
    sign, digits = ('-' if num < 0 else ''), str(abs(num)).rjust(k + 1, '0')
    text = digits[:len(digits) - k] + ('.' + digits[len(digits) - k:] if k else '')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return sign + text


def kind_json(record: dict) -> dict:
    """A kind record as it stands in a 0.5 part interface (LANGUAGE-0.5.md section 2.3)."""
    if 'members' in record:
        return {'members': [kind_json(m) for _, m in record['members']]}
    if record['kind'] in EDGES:
        return {'curve': record['kind'], 'corner': record['corner']}
    out = {'surface': record['kind']}
    if record.get('plane') is not None:
        point, normal = record['plane']
        out['plane'] = {'point': [_dec(Fraction(c)) for c in point], 'normal': [_dec(Fraction(c)) for c in normal]}
    return out


def kinds_from_json(data: dict) -> dict:
    """The kind record of an imported export's interface entry."""
    if 'members' in data:
        return {'members': [(f'member_{k}', kinds_from_json(m)) for k, m in enumerate(data['members'], start=1)]}
    if 'curve' in data:
        return {'kind': data['curve'], 'corner': data['corner']}
    plane = None
    if 'plane' in data:
        plane = (tuple(Fraction(c) for c in data['plane']['point']), tuple(Fraction(c) for c in data['plane']['normal']))
    return {'kind': data['surface'], 'plane': plane}
