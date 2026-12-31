"""Reverie 0.5 (R4) kinds, derived again from the source map's solved sketches (LANGUAGE-0.5.md section 2). Written
apart from the compiler's own code: arc centres come from the two chords' perpendicular bisectors, tangency from
the dot product of each end's radius with the other end's direction."""
from __future__ import annotations

from fractions import Fraction

FRAMES = {'XY': ((1, 0, 0), (0, 1, 0), (0, 0, 1)), 'YZ': ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
          'XZ': ((1, 0, 0), (0, 0, 1), (0, -1, 0))}
AXES = {'X': (1, 0, 0), 'Y': (0, 1, 0), 'Z': (0, 0, 1)}


def centre(a, m, b):
    """Centre of the circle through a, m, b: solve |c - a|^2 = |c - m|^2 = |c - b|^2 (two linear equations)."""
    a1, b1 = 2 * (m[0] - a[0]), 2 * (m[1] - a[1])
    c1 = m[0] ** 2 + m[1] ** 2 - a[0] ** 2 - a[1] ** 2
    a2, b2 = 2 * (b[0] - m[0]), 2 * (b[1] - m[1])
    c2 = b[0] ** 2 + b[1] ** 2 - m[0] ** 2 - m[1] ** 2
    det = a1 * b2 - a2 * b1
    return ((c1 * b2 - c2 * b1) / det, (a1 * c2 - a2 * c1) / det)


def _smooth(prev, cur) -> bool:
    """True when piece ``prev`` ends tangent to piece ``cur``'s start (pieces are (tag, a, b, mid, idx)), or when a free curve of Reverie
    0.10 leaves it open."""
    if 'curve' in (prev[0], cur[0]):
        return True
    p = prev[2]
    if prev[0] == 'line' and cur[0] == 'line':
        d1 = (prev[2][0] - prev[1][0], prev[2][1] - prev[1][1])
        d2 = (cur[2][0] - cur[1][0], cur[2][1] - cur[1][1])
        return d1[0] * d2[1] - d1[1] * d2[0] == 0
    if prev[0] == 'arc' and cur[0] == 'arc':  # two arcs: tangent when the centres and the point are collinear
        c1, c2 = centre(prev[1], prev[3], prev[2]), centre(cur[1], cur[3], cur[2])
        return (c1[0] - p[0]) * (c2[1] - p[1]) - (c1[1] - p[1]) * (c2[0] - p[0]) == 0
    arc, line = (prev, cur) if prev[0] == 'arc' else (cur, prev)
    c = centre(arc[1], arc[3], arc[2])
    d = (line[2][0] - line[1][0], line[2][1] - line[1][1])
    return (p[0] - c[0]) * d[0] + (p[1] - c[1]) * d[1] == 0  # a line is tangent where it is normal to the radius


def _at(plane, offset, u, v):
    fu, fv, fn = FRAMES[plane]
    return [offset * fn[i] + u * fu[i] + v * fv[i] for i in range(3)]


def _cap(plane, offset, sign):
    n = FRAMES[plane][2]
    return {'surface': 'planar', 'plane': {'point': [offset * c for c in n], 'normal': [sign * c for c in n]}}


def kinds(kind: str, sketch, axis: str | None = None, distance: Fraction | None = None, full_turn: bool = True,
          profiles=None) -> dict:
    """selector -> interface form: {'surface', 'plane'?} | {'curve', 'corner'} | {'members': [...]} (exact
    numbers; ``export_form`` turns planes into decimal text)."""
    out: dict = {}
    if kind == 'extrude':
        out['start_cap'] = _cap(sketch.plane, sketch.offset, -1)
        out['end_cap'] = _cap(sketch.plane, sketch.offset + distance, 1)
        if sketch.form == 'circle':
            out['side_1'] = {'surface': 'cylindrical'}
            out['start_edge_1'] = {'curve': 'circular', 'corner': True}
            out['end_edge_1'] = {'curve': 'circular', 'corner': True}
            out['start_edges'] = {'members': [out['start_edge_1']]}
            out['end_edges'] = {'members': [out['end_edge_1']]}
            return out
        pieces = sketch.segments
        straight = all(p[0] == 'line' for p in pieces)
        twice_area = sum(p[1][0] * p[2][1] - p[2][0] * p[1][1] for p in pieces)
        fu, fv, _ = FRAMES[sketch.plane]
        for k, piece in enumerate(pieces, start=1):
            entry = {'surface': {'line': 'planar', 'arc': 'cylindrical'}.get(piece[0], 'freeform')}
            if straight:
                du, dv = piece[2][0] - piece[1][0], piece[2][1] - piece[1][1]
                s = 1 if twice_area > 0 else -1
                entry['plane'] = {'point': _at(sketch.plane, sketch.offset, *piece[1]),
                                  'normal': [s * (dv * fu[i] - du * fv[i]) for i in range(3)]}
            out[f'side_{k}'] = entry
            curve = {'line': 'line', 'arc': 'circular'}.get(piece[0], 'spline')
            out[f'start_edge_{k}'] = {'curve': curve, 'corner': True}
            out[f'end_edge_{k}'] = {'curve': curve, 'corner': True}
            if piece[0] != 'loop':
                out[f'side_edge_{k}'] = {'curve': 'line', 'corner': not _smooth(pieces[k - 2], piece)}
        for group in ('start_edge', 'end_edge', 'side_edge')[:2 if sketch.form == 'loop' else 3]:
            out[group + 's'] = {'members': [out[f'{group}_{k}'] for k in range(1, len(pieces) + 1)]}
    elif kind == 'revolve':
        fu, _, _ = FRAMES[sketch.plane]
        away = 1 if AXES[axis] == fu else 0
        if sketch.form == 'circle':
            out['side_1'] = {'surface': 'toroidal'}
        for k, piece in enumerate(sketch.segments, start=1):
            a, b = piece[1], piece[2]
            if piece[0] in ('curve', 'loop'):
                surface = 'freeform'
            elif piece[0] == 'arc':
                surface = 'spherical' if centre(a, piece[3], b)[away] == 0 else 'toroidal'
            elif a[away] == b[away]:
                surface = 'none' if a[away] == 0 else 'cylindrical'
            elif a[1 - away] == b[1 - away]:
                surface = 'planar'
            else:
                surface = 'conical'
            out[f'side_{k}'] = {'surface': surface}
        if not full_turn:
            out['start_cap'] = {'surface': 'planar'}
            out['end_cap'] = {'surface': 'planar'}
    elif kind in ('sweep', 'coil', 'pipe'):
        out['start_cap'] = {'surface': 'planar'}
        out['end_cap'] = {'surface': 'planar'}
    elif kind == 'loft':
        out['start_cap'] = _cap(profiles[0].plane, profiles[0].offset, -1)
        out['end_cap'] = _cap(profiles[-1].plane, profiles[-1].offset, 1)
    return out


def _text(x) -> str:
    x = Fraction(x)
    k = 0
    while (x * 10 ** k).denominator != 1:
        k += 1
        if k > 400:  # pragma: no cover - planes come from decimal literals only
            raise ValueError('not a terminating decimal')
    whole = abs(x.numerator * 10 ** k // x.denominator)
    digits = str(whole).rjust(k + 1, '0')
    body = digits[:-k] + '.' + digits[-k:] if k else digits
    if k:
        body = body.rstrip('0').rstrip('.')
    return ('-' if x < 0 else '') + body


def export_form(entry: dict) -> dict:
    """The interface form with plane numbers as decimal text (LANGUAGE-0.5.md section 2.3)."""
    if 'members' in entry:
        return {'members': [export_form(m) for m in entry['members']]}
    if 'plane' in entry:
        return {'surface': entry['surface'], 'plane': {k: [_text(c) for c in entry['plane'][k]]
                                                       for k in ('point', 'normal')}}
    return dict(entry)


def check(field: str, entry: dict) -> tuple[str, bool]:
    """(the obligation's value, whether it holds) for one selector named in ``remove`` or ``edges``."""
    members = entry['members'] if 'members' in entry else [entry]
    if field == 'remove':
        bad = [m['surface'] for m in members if m.get('surface') != 'planar']
        return (bad[0] if bad else 'planar'), not bad
    ok = all(m.get('corner') for m in members)
    return ('corner' if ok else 'tangent'), ok
