"""Reverie 0.10 construction steps (LANGUAGE-0.10.md sections 2 to 6): move, coil, pipe, group, patterns of sets and free
curves in a sketch. Everything else is lowered as in 0.5."""
from __future__ import annotations

import math
from fractions import Fraction

from .kinds import AXIS_VECTORS, PLANE_FRAMES, kinds_from_json, selector_kinds
from .lower_construct import (AXES, PRODUCES, STEP_FIELDS, _Compiler, _err, _f, _profile_points, _ref, _Sketch, _span, _Symbol,
                              convert_quantity_exact)
from .sketch_solver import Segment, arc_center, cross, segments_intersect
from .syntax import ListV2, Ref, String

__all__ = ['CompilerV0_10', 'MAX_COPIES', 'MAX_TURNS', 'MAX_WORK']

MAX_COPIES = 1000  # of one pattern, of all patterns of a file, and solids of one set
MAX_TURNS = 200  # of a coil
MAX_WORK = 10_000_000  # work units
MAX_PIPE_POINTS = 100
MAX_CURVE_POINTS = 255  # a list holds 256 elements, and one is the word
STRAIGHT = 0.001  # deg: a pipe that turns less at a point goes straight on
BACK = 179.9  # deg: a pipe that turns more would go back into itself
ROUNDED = Fraction(1, 10 ** 9)  # deg: slack of a polar pattern that goes once around
OPERATION_VERSION = '0.10.0'
REGISTRY_VERSION = 'mirum_operation_registry_v0_11'
CHANGED = ('sketch', 'pattern', 'boolean', 'move', 'coil', 'pipe', 'group')  # the operations with a version of their own
CHOICES = {'hand': ('right', 'left')}


def bends(points: list, bend: float) -> tuple[list, float]:
    """What a pipe does at each inner point, as (angle that it turns in rad, length of straight that the bend takes on each side),
    and the length of its centre line."""
    legs = [[b - a for a, b in zip(p, q)] for p, q in zip(points, points[1:])]
    sizes = [math.hypot(*leg) for leg in legs]
    out = []
    for a, b, la, lb in zip(legs, legs[1:], sizes, sizes[1:]):
        x = (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
        turn = math.atan2(math.hypot(*x), sum(p * q for p, q in zip(a, b)))
        out.append((0.0, 0.0) if turn < math.radians(STRAIGHT) else (turn, bend * math.tan(turn / 2)))
    return out, sum(sizes) + sum(bend * t - 2 * s for t, s in out)


def _extent(sketch: _Sketch, k: int) -> tuple[float, float]:
    """The smallest and the largest coordinate ``k`` of a closed profile. A free curve counts with its points."""
    values = [float(p[k]) for p in _profile_points(sketch)]
    for s in sketch.segments:
        if s.kind != 'arc':
            continue
        c = [float(x) for x in arc_center(s.start, s.via, s.end)]
        r = math.hypot(float(s.start[0]) - c[0], float(s.start[1]) - c[1])
        a, v, b = (math.atan2(float(p[1]) - c[1], float(p[0]) - c[0]) for p in (s.start, s.via, s.end))
        if (v - a) % math.tau > (b - a) % math.tau:
            a, b = b, a
        for sign in (0.0, math.pi):
            if (sign + k * math.pi / 2 - a) % math.tau <= (b - a) % math.tau:
                values.append(c[k] + (r if sign == 0.0 else -r))
    return min(values), max(values)


class CompilerV0_10(_Compiler):
    most_work = MAX_WORK
    step_fields = {**STEP_FIELDS,
                   'move': {'target': 'solid_or_set', 'turn': 'turns', 'by': 'lengths'},
                   'coil': {'profile': 'sketch_closed', 'axis': 'axis', 'pitch': 'length_pos', 'turns': 'number', 'hand': 'hand'},
                   'pipe': {'points': 'points', 'bend': 'length_pos', 'radius': 'length_pos', 'hole': 'length'},
                   'group': {'solids': 'solid_list'}}
    produces = {**PRODUCES, 'move': None, 'coil': 'solid', 'pipe': 'solid', 'group': 'solid_set'}

    def _operation_version(self, kind: str) -> str:
        return OPERATION_VERSION if kind in CHANGED else super()._operation_version(kind)

    def _registry_version(self) -> str:
        return REGISTRY_VERSION

    def _exact_length(self, value, what: str) -> Fraction:
        self._quantity(value, 'length', what)
        return convert_quantity_exact(value.number, value.unit)[1]

    def _lengths(self, value, what: str) -> tuple:
        if not isinstance(value, ListV2) or len(value.items) != 3:
            raise _err('MEL-C009', _span(value), f'{what} is three lengths [x, y, z]', what)
        return tuple(self._exact_length(v, what) for v in value.items)

    # ------------------------------------------------------------ sketches (section 6)
    def _curve_points(self, entry, least: int) -> list:
        rest = entry.items[1:]
        if not least <= len(rest) <= MAX_CURVE_POINTS:
            raise _err('MEL-C016', entry.span, f'a {entry.items[0].value} takes {least} to {MAX_CURVE_POINTS:,} points [u, v]', 'profile')
        out = []
        for p in rest:
            if not isinstance(p, ListV2) or len(p.items) != 2:
                raise _err('MEL-C016', _span(p), 'a point of a curve is [u, v]', 'profile')
            out.append((self._coord(p.items[0], 'profile'), self._coord(p.items[1], 'profile')))
        self._cost(10 * len(out), entry.span)
        return out

    def _loop(self, entries, plane: str, offset: Fraction):
        entry = entries[0]
        if len(entries) != 1:
            raise _err('MEL-C016', entries[1].span, 'a loop is the only entry of its profile', 'profile')
        points = self._curve_points(entry, 4)
        if points[0] == points[-1]:
            raise _err('MEL-C016', _span(entry.items[-1]), 'a loop closes by itself; leave out the first point at its end', 'profile')
        loop = Segment('loop', points[0], points[0], None, 0, tuple(points[1:]))
        self._uncrossed([loop], True, entries)
        items = [{'kind': 'text', 'text': 'loop'}]
        for p in points:
            items += [self._q('length', _f(p[0])), self._q('length', _f(p[1]))]
        return _Sketch(plane, offset, 'loop', points, [loop]), [{'kind': 'list', 'items': items}]

    def _uncrossed(self, segments, closed: bool, entries) -> None:
        """The straight lines through the points of the curves cross neither each other nor a line of the path. Neighbours are found
        by their boxes, so that a curve of a thousand points takes no longer than its points."""
        rows = []
        for s in segments:
            if s.kind == 'arc':
                continue
            points = [s.start, *s.through, s.end]
            for a, b in zip(points, points[1:]):
                if a == b:
                    raise _err('MEL-C016', entries[s.origin].span, 'two points that follow each other are the same', 'profile')
                rows.append((a, b, s.origin))
        order = sorted(range(len(rows)), key=lambda i: min(rows[i][0][0], rows[i][1][0]))
        for at, i in enumerate(order):
            if at % 64 == 0:
                self._check(entries[0].span)
            a, b, origin = rows[i]
            high = max(a[0], b[0])
            low_v, high_v = min(a[1], b[1]), max(a[1], b[1])
            for j in order[at + 1:]:
                c, d, other = rows[j]
                if min(c[0], d[0]) > high:
                    break
                if max(c[1], d[1]) < low_v or min(c[1], d[1]) > high_v:
                    continue
                shared = [p for p in (a, b) if p in (c, d)]
                if len(shared) == 1:  # neighbours: only folding back is wrong
                    p = shared[0]
                    q, r = b if p == a else a, d if p == c else c
                    if cross(p, q, r) != 0 or (q[0] - p[0]) * (r[0] - p[0]) + (q[1] - p[1]) * (r[1] - p[1]) < 0:
                        continue
                elif not shared and not segments_intersect(a, b, c, d):
                    continue
                raise _err('MEL-C016', entries[max(origin, other)].span, 'the outline crosses itself', 'profile')

    def _charge_solver(self, equations, n_points: int, profile) -> None:
        """A point whose own entry gives both of its coordinates costs the solver nothing to speak of; the cube is for the others."""
        own: dict = {}
        for eq in equations:
            own.setdefault(max(v for v, _ in eq.coeffs) // 2, []).append(max(v for v, _ in eq.coeffs))
        loose = sum(sorted(own.get(p, ())) != [2 * p, 2 * p + 1] for p in range(n_points))
        self._cost(10 + 10 * n_points + (2 * loose) ** 3, profile.span)

    def _handlers(self) -> dict:
        return {**super()._handlers(), 'move': self._step_move, 'coil': self._step_coil, 'pipe': self._step_pipe,
                'group': self._step_group}

    def _step_sweep(self, item, fields):
        tname, path = self._sketch_ref(fields, 'path', 'sketch_open')
        if any(s.through for s in path.segments):
            raise _err('MEL-C017', fields['path'].span, 'the path of a sweep is of lines and arcs; use a pipe for a way through points', 'path')
        return super()._step_sweep(item, fields)

    def _step_loft(self, item, fields):
        args, names, symbol = super()._step_loft(item, fields)
        if args['mode']['text'] == 'fair' and any(s.through for n in names for s in self.symbols[n].sketch.segments):
            raise _err('MEL-C017', fields['mode'].span, 'a fair loft takes outlines of lines and arcs', 'mode')
        return args, names, symbol

    # ------------------------------------------------------------ sets (section 5)
    def _step_group(self, item, fields):
        value = self._value(fields, 'solids')
        if not isinstance(value, ListV2) or len(value.items) < 2:
            raise _err('MEL-C009', _span(value), 'solids is a list of 2 or more solids', 'solids')
        names, count = [], 0
        for entry in value.items:
            if not isinstance(entry, Ref):
                raise _err('MEL-C009', _span(entry), 'solids lists solid steps', 'solids')
            step, selector, span = self._resolve_target(entry)
            if selector is not None or self.symbols[step].produces not in ('solid', 'solid_set'):
                raise _err('MEL-C007', span, 'solids lists solids and sets of solids', 'solids')
            self._move(entry, span, 'solids')
            names.append(step)
            count += self.symbols[step].solids
        if count > MAX_COPIES:
            raise _err('MEL-R002', value.span, f'a set holds at most {MAX_COPIES:,} solids, not {count:,}', 'solids')
        self._cost(10 * count, item.span)
        return {'solids': {'kind': 'list', 'items': [_ref(n) for n in names]}}, names, \
            _Symbol('step', item.name_span, produces='solid_set', solids=count)

    def _step_pattern(self, item, fields):
        target = self._solid_ref(fields, 'target', allow_set=True)
        arrangement = self._choice(self._value(fields, 'arrangement'), 'arrangement', 'arrangement')
        count, span = self._quantity(self._value(fields, 'count'), 'dimensionless', 'count')
        if not count.is_integer() or not 2 <= count <= MAX_COPIES:
            raise _err('MEL-C012', span, f'count must be a whole number from 2 to {MAX_COPIES:,}', 'count')
        n = int(count)
        made = n * self.symbols[target].solids
        self.pattern_instances += made
        if self.pattern_instances > MAX_COPIES:
            raise _err('MEL-R002', span, f'the patterns of a file make at most {MAX_COPIES:,} solids', 'count')
        args = {'target': _ref(target), 'arrangement': {'kind': 'text', 'text': arrangement}, 'count': self._q('dimensionless', count)}
        if arrangement == 'linear':
            args['direction'] = {'kind': 'text', 'text': self._choice(self._value(fields, 'direction'), 'axis', 'direction')}
            args['spacing'] = self._q('length', self._positive(self._value(fields, 'spacing'), 'length', 'spacing'))
        else:
            args['axis'] = {'kind': 'text', 'text': self._choice(self._value(fields, 'axis'), 'axis', 'axis')}
            step, at = self._quantity(self._value(fields, 'step'), 'angle', 'step')
            if not step > 0 or Fraction(step) * n > 360 + ROUNDED:
                raise _err('MEL-C012', at, 'step must be > 0 deg with count x step <= 360 deg', 'step')
            args['step'] = self._q('angle', step)
        self._cost(1000 * made, item.span)
        return args, [target], _Symbol('step', item.name_span, produces='solid_set', solids=made)

    # ------------------------------------------------------------ move (section 2)
    def _step_move(self, item, fields):
        target = self._solid_ref(fields, 'target', allow_set=True)
        value = self._value(fields, 'turn')
        if not isinstance(value, ListV2) or len(value.items) > 3:
            raise _err('MEL-C009', _span(value), 'turn is a list of 0 to 3 rotations [axis, angle]', 'turn')
        turns = []
        for entry in value.items:
            if not (isinstance(entry, ListV2) and len(entry.items) == 2 and isinstance(entry.items[0], String)
                    and entry.items[0].value in AXES):
                raise _err('MEL-C009', _span(entry), 'a rotation is ["X" | "Y" | "Z", angle]', 'turn')
            angle, _ = self._quantity(entry.items[1], 'angle', 'turn')
            turns.append((entry.items[0].value, angle))
        by = self._lengths(self._value(fields, 'by'), 'by')
        if not any(by) and all(a % 360 == 0 for _, a in turns):
            raise _err('MEL-C012', item.name_span, 'this move changes nothing', 'by')
        src = self.symbols[target]
        self._cost(100 * src.solids, item.span)
        args = {'target': _ref(target),
                'turn': {'kind': 'list', 'items': [{'kind': 'list', 'items': [{'kind': 'text', 'text': a}, self._q('angle', x)]} for a, x in turns]},
                'by': {'kind': 'list', 'items': [self._q('length', _f(x)) for x in by]}}
        kinds = src.kinds
        if src.part is not None:
            kinds = {n: kinds_from_json(e['geometry']) for n, e in src.part.exports.items() if e['kind'] == 'selector' and 'geometry' in e}
        selectors = {n: k for n, k in src.selectors.items() if kinds is not None and n in kinds}
        return args, [target], _Symbol('step', item.name_span, produces=src.produces, sketch=src.sketch, selectors=selectors, solids=src.solids,
                                       kinds=None if kinds is None else {n: _moved(k, turns, by) for n, k in kinds.items()},
                                       members=src.sketch is None)

    # ------------------------------------------------------------ coil (section 3)
    def _step_coil(self, item, fields):
        name, sketch = self._sketch_ref(fields, 'profile', 'sketch_closed')
        axis = self._choice(self._value(fields, 'axis'), 'axis', 'axis')
        pitch = self._positive(self._value(fields, 'pitch'), 'length', 'pitch')
        turns, at = self._quantity(self._value(fields, 'turns'), 'dimensionless', 'turns')
        if not 0 < turns <= MAX_TURNS:
            raise _err('MEL-C012', at, f'turns must be more than 0 and at most {MAX_TURNS}', 'turns')
        value = self._value(fields, 'hand')
        hand = self._text(value, 'hand')
        if hand not in CHOICES['hand']:
            raise _err('MEL-C013', value.span, 'hand must be "right" or "left"', 'hand')
        u_axis, v_axis, _ = PLANE_FRAMES[sketch.plane]
        if sketch.offset != 0 or AXIS_VECTORS[axis] not in (u_axis, v_axis):
            raise _err('MEL-C017', fields['axis'].span, f'axis {axis} must lie in the sketch plane {sketch.plane} with offset 0', 'axis')
        away = 1 if AXIS_VECTORS[axis] == u_axis else 0
        low, high = _extent(sketch, away)
        if low <= 0 <= high:
            raise _err('MEL-C017', fields['profile'].span, 'the profile of a coil lies on one side of its axis and does not touch it', 'profile')
        low, high = _extent(sketch, 1 - away)
        if turns > 1 and high - low >= pitch:
            raise _err('MEL-C017', fields['pitch'].span, f'the profile is {high - low:g} mm along the axis, so with a pitch of {pitch:g} mm one turn '
                       'would run into the next', 'pitch')
        self._cost(1000 + 500 * math.ceil(turns), item.span)
        args = {'profile': _ref(name), 'axis': {'kind': 'text', 'text': axis}, 'pitch': self._q('length', pitch),
                'turns': self._q('dimensionless', turns), 'hand': {'kind': 'text', 'text': hand}}
        return args, [name], _Symbol('step', item.name_span, produces='solid', selectors={'start_cap': 'face', 'end_cap': 'face'},
                                     kinds=selector_kinds('coil', None))

    # ------------------------------------------------------------ pipe (section 4)
    def _step_pipe(self, item, fields):
        value = self._value(fields, 'points')
        if not isinstance(value, ListV2) or not 2 <= len(value.items) <= MAX_PIPE_POINTS:
            raise _err('MEL-C009', _span(value), f'points is a list of 2 to {MAX_PIPE_POINTS} points [x, y, z]', 'points')
        points = [self._lengths(p, 'points') for p in value.items]
        for k, (a, b) in enumerate(zip(points, points[1:]), 1):
            if a == b:
                raise _err('MEL-C017', _span(value.items[k]), 'two points that follow each other are the same', 'points')
        bend = self._positive(self._value(fields, 'bend'), 'length', 'bend')
        radius = self._positive(self._value(fields, 'radius'), 'length', 'radius')
        hole, at = self._quantity(self._value(fields, 'hole'), 'length', 'hole')
        if not 0 <= hole < radius:
            raise _err('MEL-C012', at, 'hole is at least 0 mm and smaller than the radius', 'hole')
        if bend <= radius:
            raise _err('MEL-C012', fields['bend'].span, 'the bend is larger than the radius of the pipe', 'bend')
        places = [[_f(x) for x in p] for p in points]
        turned, _ = bends(places, bend)
        for k, (turn, _way) in enumerate(turned, 1):
            if turn > math.radians(BACK):
                raise _err('MEL-C017', _span(value.items[k]), 'the pipe goes back into itself at this point', 'points')
        ways = [0.0, *(s for _, s in turned), 0.0]
        for k, (a, b) in enumerate(zip(places, places[1:])):
            if ways[k] + ways[k + 1] > math.dist(a, b) + 1e-9:
                raise _err('MEL-C017', _span(value.items[k + 1]), f'the bends need {ways[k] + ways[k + 1]:g} mm of the {math.dist(a, b):g} mm to '
                           'this point; use a smaller bend or fewer points', 'points')
        self._cost(1000 + 100 * len(points), item.span)
        args = {'points': {'kind': 'list', 'items': [{'kind': 'list', 'items': [self._q('length', x) for x in p]} for p in places]},
                'bend': self._q('length', bend), 'radius': self._q('length', radius), 'hole': self._q('length', hole)}
        return args, [], _Symbol('step', item.name_span, produces='solid', selectors={'start_cap': 'face', 'end_cap': 'face'},
                                 kinds=selector_kinds('pipe', None))


def _turned(p: tuple, turns: list) -> tuple:
    """An exact point after turns that are all quarter turns."""
    for axis, angle in turns:
        a = AXES.index(axis)
        i, j = (a + 1) % 3, (a + 2) % 3
        c, s = ((1, 0), (0, 1), (-1, 0), (0, -1))[int(angle // 90) % 4]
        q = list(p)
        q[i], q[j] = c * p[i] - s * p[j], s * p[i] + c * p[j]
        p = tuple(q)
    return p


def _moved(record: dict, turns: list, by: tuple) -> dict:
    """A kind record after a move: an exact plane stays exact through quarter turns only."""
    if 'members' in record:
        return {'members': [(n, _moved(k, turns, by)) for n, k in record['members']]}
    if record.get('plane') is None:
        return record
    if any(a % 90 != 0 for _, a in turns):
        return {**record, 'plane': None}
    point, normal = record['plane']
    return {**record, 'plane': (tuple(x + d for x, d in zip(_turned(point, turns), by)), _turned(normal, turns))}
