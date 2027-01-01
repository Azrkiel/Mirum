"""Pure geometry for Reverie 0.2 construction steps (no kernel): world frames, selector signatures and the
closed-form answers the corpus and the mathematical tests use.

Selectors are resolved by their defining geometry, never by kernel topology order
(LANGUAGE-0.2.md section 7.3). A signature is one of:

* ``('plane', point, normal)``: a planar face lying in that plane with that outward normal;
* ``('face_point', point)``: a face containing that point;
* ``('edge', point, tangent)``: an edge through that point, parallel to that tangent there. The tangent is None for a free curve
  (Reverie 0.10), whose given point lies on no other edge.
"""
from __future__ import annotations

import math

PLANE_FRAMES = {
    'XY': ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    'YZ': ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)),
    'XZ': ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, -1.0, 0.0)),
}
AXIS_VECTORS = {'X': (1.0, 0.0, 0.0), 'Y': (0.0, 1.0, 0.0), 'Z': (0.0, 0.0, 1.0)}


def _q(value) -> float:
    return float(value['value'])


def sketch_from_args(args: dict) -> dict:
    """Decode the IR args of a construct.sketch step into plain floats."""
    plane = args['plane']['text']
    offset = _q(args['offset'])
    form = args['form']['text']
    segments = []
    for entry in args['segments']['items']:
        items = entry['items']
        kind = items[0]['text']
        nums = [_q(x) for x in items[1:]]
        if kind == 'circle':
            segments.append({'kind': 'circle', 'center': (nums[0], nums[1]), 'radius': nums[2]})
        elif kind == 'line':
            segments.append({'kind': 'line', 'start': (nums[0], nums[1]), 'end': (nums[2], nums[3])})
        elif kind in ('curve', 'loop'):  # Reverie 0.10
            points = list(zip(nums[::2], nums[1::2]))
            segments.append({'kind': kind, 'start': points[0], 'end': points[0] if kind == 'loop' else points[-1], 'points': points})
        else:
            segments.append({'kind': 'arc', 'start': (nums[0], nums[1]), 'via': (nums[2], nums[3]),
                             'end': (nums[4], nums[5])})
    return {'plane': plane, 'offset': offset, 'form': form, 'segments': segments}


def world(sketch: dict, p) -> tuple[float, float, float]:
    u, v, n = PLANE_FRAMES[sketch['plane']]
    o = sketch['offset']
    return tuple(o * n[i] + p[0] * u[i] + p[1] * v[i] for i in range(3))


def world_dir(sketch: dict, d) -> tuple[float, float, float] | None:
    if d is None:
        return None
    u, v, _ = PLANE_FRAMES[sketch['plane']]
    return tuple(d[0] * u[i] + d[1] * v[i] for i in range(3))


def add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def scale(a, s):
    return tuple(x * s for x in a)


def circle_center(p, q, r):
    d = 2 * (p[0] * (q[1] - r[1]) + q[0] * (r[1] - p[1]) + r[0] * (p[1] - q[1]))
    p2, q2, r2 = p[0] ** 2 + p[1] ** 2, q[0] ** 2 + q[1] ** 2, r[0] ** 2 + r[1] ** 2
    return ((p2 * (q[1] - r[1]) + q2 * (r[1] - p[1]) + r2 * (p[1] - q[1])) / d,
            (p2 * (r[0] - q[0]) + q2 * (p[0] - r[0]) + r2 * (q[0] - p[0])) / d)


def _segment_point_and_tangent(seg) -> tuple[tuple, tuple]:
    """A point on the segment (2D) and the tangent there (2D)."""
    if seg['kind'] == 'line':
        a, b = seg['start'], seg['end']
        return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), (b[0] - a[0], b[1] - a[1])
    if seg['kind'] == 'circle':
        c, r = seg['center'], seg['radius']
        return (c[0] + r, c[1]), (0.0, 1.0)
    if 'points' in seg:
        return seg['points'][len(seg['points']) // 2], None
    c = circle_center(seg['start'], seg['via'], seg['end'])
    v = seg['via']
    return v, (-(v[1] - c[1]), v[0] - c[0])


def _segment_start(seg):
    return seg['start']


def extrude_signatures(sketch: dict, distance: float) -> dict[str, list]:
    """Selector -> list of signatures for an extrude of ``sketch`` by ``distance`` along its normal."""
    n = PLANE_FRAMES[sketch['plane']][2]
    lift = scale(n, distance)
    mid = scale(n, distance / 2)
    segs = sketch['segments']
    out: dict[str, list] = {
        'start_cap': [('plane', world(sketch, (0.0, 0.0)), scale(n, -1.0))],
        'end_cap': [('plane', add(world(sketch, (0.0, 0.0)), lift), n)],
    }
    starts, ends, sides = [], [], []
    for k, seg in enumerate(segs, start=1):
        p2, t2 = _segment_point_and_tangent(seg)
        p, t = world(sketch, p2), world_dir(sketch, t2)
        out[f'side_{k}'] = [('face_point', add(p, mid))]
        out[f'start_edge_{k}'] = [('edge', p, t)]
        out[f'end_edge_{k}'] = [('edge', add(p, lift), t)]
        starts.append(out[f'start_edge_{k}'][0])
        ends.append(out[f'end_edge_{k}'][0])
        if seg['kind'] not in ('circle', 'loop'):
            out[f'side_edge_{k}'] = [('edge', add(world(sketch, _segment_start(seg)), mid), n)]
            sides.append(out[f'side_edge_{k}'][0])
    out['start_edges'] = starts
    out['end_edges'] = ends
    if sides:
        out['side_edges'] = sides
    return out


def rotate(p, axis: str, degrees: float):
    """Rotate a world point about a world axis through the origin (right-handed)."""
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    x, y, z = p
    if axis == 'X':
        return (x, c * y - s * z, s * y + c * z)
    if axis == 'Y':
        return (c * x + s * z, y, -s * x + c * z)
    return (c * x - s * y, s * x + c * y, z)


def revolve_signatures(sketch: dict, axis: str, angle: float) -> dict[str, list]:
    out: dict[str, list] = {}
    for k, seg in enumerate(sketch['segments'], start=1):
        p2, _ = _segment_point_and_tangent(seg)
        out[f'side_{k}'] = [('face_point', rotate(world(sketch, p2), axis, angle / 2))]
    if angle < 360:
        n = PLANE_FRAMES[sketch['plane']][2]
        origin = world(sketch, (0.0, 0.0))
        out['start_cap'] = [('plane', origin, None, n)]
        out['end_cap'] = [('plane', origin, None, rotate(n, axis, angle))]
    return out


def moved(turns: list, by, p, point: bool = True):
    """A world point (or a direction) after ``turns`` [(axis, degrees)] about the world axes and then ``by`` (Reverie 0.10)."""
    for axis, angle in turns:
        p = rotate(p, axis, angle)
    return add(p, by) if point else p


def move_signatures(signatures: dict, turns: list, by) -> dict:
    def one(s):
        if s[0] == 'face_point':
            return ('face_point', moved(turns, by, s[1]))
        rest = [None if v is None else moved(turns, by, v, False) for v in s[2:]]
        return (s[0], moved(turns, by, s[1]), *rest)
    return {name: [one(s) for s in rows] for name, rows in signatures.items()}


def coil_signatures(sketch: dict, axis: str, pitch: float, turns: float, hand: str) -> dict:
    n = PLANE_FRAMES[sketch['plane']][2]
    angle = 360 * turns * (1 if hand == 'right' else -1)
    way = scale(AXIS_VECTORS[axis], pitch * turns)
    return {'start_cap': [('plane', (0.0, 0.0, 0.0), None, n)], 'end_cap': [('plane', way, None, rotate(n, axis, angle))]}


def pipe_way(points: list, bend: float) -> tuple[list, float]:
    """The centre line of a pipe: [('line', a, b) | ('arc', a, middle, b)], and its length."""
    def unit(a, b):
        d = math.dist(a, b)
        return tuple((y - x) / d for x, y in zip(a, b))
    out, length, here = [], 0.0, points[0]
    for k in range(1, len(points) - 1):
        p = points[k]
        into, away = unit(points[k - 1], p), unit(p, points[k + 1])
        cross_ = (into[1] * away[2] - into[2] * away[1], into[2] * away[0] - into[0] * away[2], into[0] * away[1] - into[1] * away[0])
        turn = math.atan2(math.hypot(*cross_), sum(a * b for a, b in zip(into, away)))
        if turn < math.radians(0.001):  # as the compiler has it: no corner
            continue
        back = bend * math.tan(turn / 2)
        a, b = add(p, scale(into, -back)), add(p, scale(away, back))
        inward = unit((0.0, 0.0, 0.0), tuple(y - x for x, y in zip(into, away)))
        middle = add(p, scale(inward, bend / math.cos(turn / 2) - bend))
        if math.dist(here, a) > 1e-7:
            out.append(('line', here, a))
            length += math.dist(here, a)
        out.append(('arc', a, middle, b))
        length += bend * turn
        here = b
    if math.dist(here, points[-1]) > 1e-7:
        out.append(('line', here, points[-1]))
        length += math.dist(here, points[-1])
    return out, length


def pipe_signatures(points: list) -> dict:
    return {'start_cap': [('plane', points[0], None, tuple(b - a for a, b in zip(points[0], points[1])))],
            'end_cap': [('plane', points[-1], None, tuple(b - a for a, b in zip(points[-2], points[-1])))]}


def sweep_signatures(profile: dict, path: dict) -> dict[str, list]:
    n = PLANE_FRAMES[profile['plane']][2]
    start = world(profile, (0.0, 0.0))
    last = path['segments'][-1]
    end_point = world(path, last['end'])
    if last['kind'] == 'line':
        tangent = world_dir(path, (last['end'][0] - last['start'][0], last['end'][1] - last['start'][1]))
    else:
        c = circle_center(last['start'], last['via'], last['end'])
        e = last['end']
        tangent = world_dir(path, (-(e[1] - c[1]), e[0] - c[0]))
    return {'start_cap': [('plane', start, None, n)], 'end_cap': [('plane', end_point, None, tangent)]}


def loft_signatures(first: dict, last: dict) -> dict[str, list]:
    n = PLANE_FRAMES[first['plane']][2]
    return {'start_cap': [('plane', world(first, (0.0, 0.0)), scale(n, -1.0))],
            'end_cap': [('plane', world(last, (0.0, 0.0)), n)]}


# ---------------------------------------------------------------- closed-form answers

def profile_area_centroid(sketch: dict) -> tuple[float, tuple[float, float]]:
    """Signed area (counter-clockwise positive) and centroid of a closed profile.

    Green's theorem, segment by segment, with one consistent set of line integrals:
    A = 1/2 ∮ (x dy - y dx), ∫∫ x dA = 1/2 ∮ x² dy, ∫∫ y dA = -1/2 ∮ y² dx. Lines use the exact
    polynomial integrals, arcs the closed-form trigonometric ones."""
    segs = sketch['segments']
    if segs and segs[0]['kind'] == 'circle':
        return math.pi * segs[0]['radius'] ** 2, segs[0]['center']
    area = mx = my = 0.0
    for seg in segs:
        if seg['kind'] == 'line':
            (x0, y0), (x1, y1) = seg['start'], seg['end']
            area += (x0 * y1 - x1 * y0) / 2
            mx += (y1 - y0) * (x0 * x0 + x0 * x1 + x1 * x1) / 6
            my -= (x1 - x0) * (y0 * y0 + y0 * y1 + y1 * y1) / 6
        else:
            a_, m_x, m_y = arc_green(seg)
            area += a_
            mx += m_x
            my += m_y
    return area, (mx / area, my / area)


def arc_param(seg) -> tuple[tuple[float, float], float, float, float]:
    """(centre, radius, start angle, signed sweep) of a three-point arc."""
    c = circle_center(seg['start'], seg['via'], seg['end'])
    r = math.hypot(seg['start'][0] - c[0], seg['start'][1] - c[1])
    t0 = math.atan2(seg['start'][1] - c[1], seg['start'][0] - c[0])
    tv = math.atan2(seg['via'][1] - c[1], seg['via'][0] - c[0])
    t1 = math.atan2(seg['end'][1] - c[1], seg['end'][0] - c[0])
    two_pi = 2 * math.pi
    sweep = (t1 - t0) % two_pi
    if (tv - t0) % two_pi > sweep:  # the via point is not on the counter-clockwise arc: clockwise
        sweep -= two_pi
    return c, r, t0, sweep


def arc_green(seg) -> tuple[float, float, float]:
    (cx, cy), r, a, sweep = arc_param(seg)
    b = a + sweep

    def area(t):  # ∫ (x dy - y dx)
        return cx * r * math.sin(t) - cy * r * math.cos(t) + r * r * t

    def x2dy(t):  # ∫ x² dy
        return (cx * cx * r * math.sin(t) + 2 * cx * r * r * (t / 2 + math.sin(2 * t) / 4)
                + r ** 3 * (math.sin(t) - math.sin(t) ** 3 / 3))

    def y2dx(t):  # ∫ y² dx
        return -(-cy * cy * r * math.cos(t) + 2 * cy * r * r * (t / 2 - math.sin(2 * t) / 4)
                 + r ** 3 * (-math.cos(t) + math.cos(t) ** 3 / 3))

    return (area(b) - area(a)) / 2, (x2dy(b) - x2dy(a)) / 2, -(y2dx(b) - y2dx(a)) / 2
