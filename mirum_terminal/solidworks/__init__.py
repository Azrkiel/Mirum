"""A Reverie design as a SolidWorks macro that rebuilds it step by step.

The macro is plain text (``.swb``), so SolidWorks runs it without anything installed. Each Reverie step becomes the
SolidWorks feature of the same kind, with the same name and in the same order, and the named sizes become equations. The
macro checks each step against the volume and centre that Mirum measured in its own build of that step, and says so when
one differs. ``runtime.bas`` holds the routines that every macro shares; this module writes the calls.

``docs/solidworks.md`` explains the method, what ran in SolidWorks itself, what that leaves open and how to add a kind of step.
"""
from __future__ import annotations

import cmath
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import curves, touch
from .formulas import ANGLE, PLAIN, NotAFormula, Sizes, centre, constant, number

RUNTIME = Path(__file__).with_name('runtime.bas')
SUFFIX = '-solidworks.swb'
OLDEST = 'SolidWorks 2017'
AXES = {'X': (3, 2), 'Y': (3, 1), 'Z': (1, 2)}  # the two base planes that meet in each axis
COMBINE = {'union': 15903, 'subtract': 15902, 'intersect': 15901}
NUMBERS = {'X': 1, 'Y': 2, 'Z': 3}
ACROSS = {'X': ('YZ', 1, (1, 2)), 'Y': ('XZ', -1, (0, 2)), 'Z': ('XY', 1, (0, 1))}  # the plane across an axis, and its u and v
# How far off a volume may be, as a share of it. Flat and round shapes came out of SolidWorks 2027 within a millionth. Of
# curves, threads and smooth lofts its quick measurement was up to 0.030 %, 0.024 % and 0.059 % off, and the macro measures
# once more, finely, before it says that one is wrong.
EXACT, CURVED, COILED, SMOOTH = 1e-4, 3e-4, 5e-4, 2e-3
UNKNOWN = (-1, 0, 0, 0, 0, 0)  # for what Mirum did not measure
MANY = 30  # sides of an outline that is held where it is instead of sized corner by corner
LINES = 120  # of one Sub: Basic refuses one that compiles to more than 64 KB
HEADER = """' {title}, rebuilt step by step in SolidWorks. Written by Mirum.
'
' To run it: in SolidWorks, open Tools > Macro > Run, choose this file and press Open.
' It makes a new part and changes nothing else. It needs {oldest} or newer.
' If SolidWorks will not open the file: Tools > Macro > New, give any name, delete what is there, paste all of this
' and press F5.
{lost}
Option Explicit
"""


@dataclass(frozen=True)
class Script:
    text: str
    steps: int
    left_out: tuple  # what the macro cannot do like Mirum, one sentence each
    tips: tuple  # what to know when its sizes are changed
    stops_at: str | None  # the step it has to stop at, when there is one

    def write(self, path: Path) -> None:
        path.write_bytes(self.text.encode('ascii', 'replace').replace(b'\n', b'\r\n'))


def _text(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _call(name: str, *args) -> str:
    def one(a):
        if isinstance(a, bool):
            return str(a)
        return _text(a) if isinstance(a, str) else number(a)
    return f'{name} {", ".join(map(one, args))}'


def _tidy(value: float) -> float:
    """Without the dust of binary arithmetic, which would only make the macro hard to read."""
    return round(value, 9) + 0.0


class Measures(dict):
    """{step: (volume, centre)}. ``apart`` has the cuts that have to move by a hair: {step: (x, y, z)}."""
    apart: dict = {}


def measures(ir: dict) -> Measures:
    """What every solid step measures in Mirum's own build of it. Needs the CAD kernel."""
    from engineering.program.adapters import _occt_construct_worker as occt
    occt._load_occ()
    shapes, _ = occt.build(ir)
    out = Measures()
    out.apart = touch.apart(ir, shapes)
    for step, shape in shapes.items():
        props = occt.volume_properties(shape)
        c = props.CentreOfMass()
        out[step] = (props.Mass(), (c.X(), c.Y(), c.Z()))
    return out


def _independent(sizes: list, arcs: list, corners: list, head) -> set:
    """Which sizes set an outline fully and nothing twice, when arcs round one place share their centre. Each arc keeps both
    its ends at one distance from there, so some of the sizes follow from the others. The ones that say most come first, so
    that what follows from them is not left to a tiny angle."""
    places: dict = {}

    def spot(what, axis, k):
        key = head((axis, k)) if what == 'corner' else (what, axis, k)
        return places.setdefault(key, len(places))
    rows = []
    for (_, k), middle, a, b in arcs:
        row: dict = {}
        for end, way in ((a, 1), (b, -1)):
            for axis in (0, 1):
                by = way * (corners[end][axis] - middle[axis])
                for at, share in ((spot('corner', axis, end), by), (spot('middle', axis, k), -by)):
                    row[at] = row.get(at, 0.0) + share
        rows.append(row)
    wanted = [spot(*key) for *_, key in sizes]
    known: list = []  # directions that are set, at right angles to each other

    def left(line):
        for other in (*known, *known):
            line = line - (line @ other) * other
        return line

    def take(line):
        line = left(line)
        if np.linalg.norm(line) > 1e-6:
            known.append(line / np.linalg.norm(line))
    for row in rows:
        line = np.zeros(len(places))
        for at, share in row.items():
            line[at] = share
        take(line / np.linalg.norm(line))
    lines, needed = np.eye(len(places)), set()
    while True:
        open_ = {k: round(float(np.linalg.norm(left(lines[at]))), 6) for k, at in enumerate(wanted) if k not in needed}
        best = max(open_, key=lambda k: (open_[k], not sizes[k][3].fixed), default=None)
        if best is None or open_[best] <= 1e-5:
            return needed
        needed.add(best)
        take(lines[wanted[best]])


class _Writer:
    def __init__(self, ir: dict, source: bytes, measured: dict):
        from engineering.program import construct_geometry
        self.g = construct_geometry
        self.ir, self.measured = ir, measured
        self.apart = getattr(measured, 'apart', {})
        self.steps = ir['construction']['steps']
        self.sizes = Sizes(source)
        self.sketches: dict = {}
        self.signatures: dict = {}
        self.taken = {s['id'].lower() for s in self.steps}
        self.names: dict = {}  # step -> what its body goes by when it is next used
        self.uses: dict = {}  # step -> how many later steps still use its body up
        self.left_out: list = []
        self.tips: list = []
        self.stops_at = None
        self.linked: list = []
        self.held: list = []  # sketches that are fixed in place
        self.lines: list = []
        for s in self.steps:
            for used in self._uses(s):
                self.uses[used] = self.uses.get(used, 0) + 1
        self.dense = self._alike()
        self.long: dict = {}  # step -> how long the longest thread in it is
        self.wide: dict = {}  # step -> how far off it may be, when a curve, a thread or a smooth loft is in it
        for s in self.steps:
            self.wide[s['id']] = max([self._kind(s), *(self.wide[used] for used in self._uses(s))])
            self.long[s['id']] = max([0.0, *(self.long[used] for used in self._uses(s))])
            if s['operation'].endswith('.coil'):
                self.long[s['id']] = s['args']['pitch']['value'] * s['args']['turns']['value']

    def _kind(self, step: dict) -> float:
        args, how = step['args'], step['operation'].rpartition('.')[2]
        outlines = [args['profile']] if 'profile' in args else args.get('profiles', {}).get('items', [])
        if how == 'loft' and args['mode']['text'] != 'ruled' and len(outlines) > 2:
            return SMOOTH
        if how == 'coil':
            return COILED
        return CURVED if any(self.curved.get(r['target']) for r in outlines) else 0.0

    def _alike(self) -> dict:
        """{(sketch, side): how close together its points are}, for the outlines of a loft. Their curves get the same number
        of points, because a loft goes from each point to the one in the same place."""
        sketches = {s['id']: self.g.sketch_from_args(s['args']) for s in self.steps if s['operation'].endswith('.sketch')}
        self.curved = {name: any('points' in side for side in s['segments']) for name, s in sketches.items()}
        out: dict = {}
        for s in self.steps:
            names = [r['target'] for r in s['args'].get('profiles', {}).get('items', ())]
            for k in range(max((len(sketches[n]['segments']) for n in names), default=0)):
                rows = [(n, k) for n in names if k < len(sketches[n]['segments']) and 'points' in sketches[n]['segments'][k]]
                sides = [sketches[n]['segments'][k] for n, k in rows]
                ways = [curves.dense(side['points'], side['kind'] == 'loop') for side in sides]
                out |= dict.fromkeys(rows, tuple(map(max, zip(*ways))) if ways else None)
        return out

    @staticmethod
    def _uses(step: dict) -> list:
        args = step['args']
        return [args[k]['target'] for k in ('target', 'tool') if k in args] + [
            r['target'] for r in args.get('solids', {}).get('items', ())]

    def _free(self, name: str) -> str:
        while name.lower() in self.taken:
            name += '_'
        self.taken.add(name.lower())
        return name

    def say(self, name: str, *args) -> None:
        self.lines.append((name, *args))

    def link(self, formula, *, turn: bool = False) -> str:
        """The formula as text for an equation, or nothing when it is only a number."""
        if formula.fixed:
            return ''
        text = (-formula if turn else formula).text()
        self.linked.append(text)
        return text

    def fit(self, step: str, *, change: str | None = None) -> tuple:
        """What the step must measure, and how far off it may be. A small rounding on a big part is judged by what it
        takes away, or its absence would pass."""
        volume, middle = self.measured[step]
        less = None if change is None else .05 * abs(volume - self.measured[change][0])
        return self._as(volume, middle, less=less, loose=self.wide[step], long=self.long[step])

    @staticmethod
    def _as(volume: float, middle: tuple, *, less: float | None = None, loose: float = 0.0, long: float = 0.0) -> tuple:
        size = max(abs(volume) ** (1 / 3), long)
        slack = (loose or EXACT) * abs(volume)
        if less is not None:
            slack = max(2e-6 * abs(volume), min(slack, less))
        reach = 1e-4 + (loose or 3e-4) * size
        return (round(volume, 6), *(round(c, 6) + 0.0 for c in middle), round(slack, 6), round(reach, 6))

    def body(self, step: str) -> str:
        """The name of the body of ``step`` for a feature that uses it up. SolidWorks spends a body, so a design that
        uses one again needs a copy first."""
        self.uses[step] -= 1
        if self.uses[step] == 0:
            return self.names.get(step, step)
        copy = self._free(f'{step}_copy')
        self.say('CopyBody', copy, step)
        return copy

    # -------------------------------------------------------------- one method for each kind of step

    def sketch(self, sid: str, a: dict) -> None:
        sketch = self.sketches[sid] = self.g.sketch_from_args(a)
        offset = self.sizes.field(sid, 'offset', sketch['offset'])
        self.say('SketchOn', sid, sketch['plane'], _tidy(sketch['offset']),
                 self._free(f'{sid}_plane') if sketch['offset'] else '', self.link(offset, turn=sketch['offset'] < 0))
        sides = sketch['segments']
        if sides[0]['kind'] == 'circle':
            self._circle(sid, sides[0])
        elif len(sides) > MANY or any('points' in side for side in sides):
            self._held(sid, sides, sketch['form'] == 'closed')
        else:
            self._path(sid, sides, sketch['form'] == 'closed')
        self.say('EndSketch', 0)

    def _circle(self, sid: str, side: dict) -> None:
        (u, v), radius = side['center'], side['radius']
        try:
            nodes = self.sizes._list(self.sizes.steps[sid]['profile']).items[0].items[1:]
        except (KeyError, AttributeError, IndexError):
            nodes = (None, None, None)
        fu, fv, fr = (self.sizes.of(n, value) for n, value in zip(nodes, (u, v, radius)))
        u, v = _tidy(u), _tidy(v)
        self.say('CircleSide', u, v, _tidy(radius))
        self.say('JoinCorners', 0)
        self.say('Place', u, v, True, 1, self.link(fu, turn=u < 0))
        self.say('Place', u, v, False, 1, self.link(fv, turn=v < 0))
        self.say('CircleSize', u, v, _tidy(2 * radius), self.link(constant(2.0, PLAIN) * fr))

    def _held(self, sid: str, sides: list, closed: bool) -> None:
        """An outline that stays where it is drawn. Free curves get more points than the design gives them, so that the
        spline of SolidWorks has no room to go another way than Mirum's."""
        corners, rows = [], []
        for k, side in enumerate(sides):
            stretches = curves.through(side['points'], side['kind'] == 'loop', self.dense.get((sid, k))) if 'points' in side else [[side['start'], side['end']]]
            for stretch in stretches:
                corners.append(stretch[0])
                rows.append((side, stretch))
        if not closed:
            corners.append(sides[-1]['end'])
        for u, v in corners:
            self.say('Corner', _tidy(u), _tidy(v))
        for k, (side, stretch) in enumerate(rows):
            ends = k + 1, (k + 1) % len(corners) + 1
            if 'points' in side:
                for u, v in stretch[1:-1]:
                    self.say('CurvePoint', _tidy(u), _tidy(v))
                self.say('CurveSide', *ends)
            elif side['kind'] == 'line':
                self.say('LineSide', *ends)
            else:
                self.say('ArcSide', ends[0], *map(_tidy, side['via']), ends[1])
        self.say('JoinCorners', 0)
        self.say('FixSketch', 0)
        self.held.append(sid)

    def _path(self, sid: str, sides: list, closed: bool) -> None:
        corners = [s['start'] for s in sides] + ([] if closed else [sides[-1]['end']])
        ends = [(k, (k + 1) % len(corners)) for k in range(len(sides))]
        found = self.sizes.profile(sid, corners, [s.get('via') for s in sides])
        if found is None:
            found = [tuple(map(constant, c)) for c in corners], [
                tuple(map(constant, s['via'])) if s['kind'] == 'arc' else None for s in sides]
        places, bends = found
        for u, v in corners:
            self.say('Corner', _tidy(u), _tidy(v))
        for side, (a, b) in zip(sides, ends):
            if side['kind'] == 'line':
                self.say('LineSide', a + 1, b + 1)
            else:
                self.say('ArcSide', a + 1, *map(_tidy, side['via']), b + 1)
        self.say('JoinCorners', 0)

        middles = [self.g.circle_center(s['start'], s['via'], s['end']) if s['kind'] == 'arc' else None for s in sides]
        spots: dict = {}
        for k, m in enumerate(middles):
            if m is None:
                continue
            at = tuple(round(c, 4) for c in m)
            spots.setdefault(at, []).append(k)
            if any(math.hypot(m[0] - c[0], m[1] - c[1]) < 1e-3 for c in corners):
                self.left_out.append(f'The outline of "{sid}" is drawn in the right place but without sizes, because an '
                                     'arc has its centre on a corner. Its corners do not follow the named sizes.')
                return

        # Each corner has a u and a v. Level and upright sides tie some of them together, and each group that is left
        # takes one size from the origin, so that the outline is fully set and nothing is set twice.
        group = {(axis, k): (axis, k) for axis in (0, 1) for k in range(len(corners))}

        def head(x):
            while group[x] != x:
                x = group[x]
            return x
        for k, (side, (a, b)) in enumerate(zip(sides, ends)):
            if side['kind'] != 'line':
                continue
            for axis in (1, 0):
                if places[a][axis].text() == places[b][axis].text() and head((axis, a)) != head((axis, b)):
                    group[head((axis, b))] = head((axis, a))
                    self.say('KeepStraight', k + 1, axis == 1)
                    break
        sizes = [(corner, axis, 1, places[k][axis], ('corner', axis, k)) for k, corner in enumerate(corners) for axis in (0, 1)
                 if head((axis, k)) == (axis, k)]
        for ks in spots.values():
            for which, k in enumerate(ks, 1):
                (a, b), m = ends[k], middles[k]
                chord = corners[b][0] - corners[a][0], corners[b][1] - corners[a][1]
                axis = 0 if abs(chord[1]) > abs(chord[0]) else 1  # the way the centre is still free to move
                try:
                    formula = centre(places[a], bends[k], places[b])[axis]
                    formula.text()
                except (NotAFormula, ZeroDivisionError):
                    formula = constant(m[axis])
                sizes.append((m, axis, which, formula, ('middle', axis, ks[0])))
        shared = [(middles[ks[0]], len(ks)) for ks in spots.values() if len(ks) > 1]
        needed = range(len(sizes))
        if shared:
            first = {k: ks[0] for ks in spots.values() for k in ks}
            arcs = [(('middle', first[k]), middles[k], a, b) for k, (a, b) in enumerate(ends) if middles[k]]
            needed = _independent(sizes, arcs, corners, head)
        for k, (at, axis, which, formula, _) in enumerate(sizes):
            if k in needed:
                self._place('Place', at, axis, which, formula)
        for k, (at, axis, which, formula, _) in enumerate(sizes):
            if k not in needed:
                (u, v), many = shared[0]
                self._place('PlaceApart', at, axis, which, formula, _tidy(u), _tidy(v), many)

    def _place(self, how: str, at: tuple, axis: int, which: int, formula, *before) -> None:
        self.say(how, *before, _tidy(at[0]), _tidy(at[1]), axis == 0, which, self.link(formula, turn=_tidy(at[axis]) < 0))

    def extrude(self, sid: str, a: dict) -> None:
        profile, distance = a['profile']['target'], a['distance']['value']
        self.signatures[sid] = self.g.extrude_signatures(self.sketches[profile], distance)
        self.say('Extrude', sid, profile, _tidy(distance), self.link(self.sizes.field(sid, 'distance', distance)),
                 *self.fit(sid))

    def revolve(self, sid: str, a: dict) -> None:
        profile, axis, angle = a['profile']['target'], a['axis']['text'], a['angle']['value']
        self.signatures[sid] = self.g.revolve_signatures(self.sketches[profile], axis, angle)
        self.say('Revolve', sid, profile, self.axes[axis], angle, self.link(self.sizes.field(sid, 'angle', angle, ANGLE)),
                 *self.fit(sid))

    def pattern(self, sid: str, a: dict) -> None:
        target, count = self.body(a['target']['target']), int(a['count']['value'])
        many = self.link(self.sizes.field(sid, 'count', float(count), PLAIN))
        if many:
            joins = [s['id'] for s in self.steps if s['args'].get('tool', {}).get('target') == sid]
            if joins:
                self.tips.append(f'If you change the number of copies in "{sid}", also open "{joins[0]}" and pick the copies '
                                     'again. SolidWorks keeps a list of bodies there and does not add new ones to it.')
        if a['arrangement']['text'] == 'linear':
            by = a['spacing']['value']
            self.say('PatternAlong', sid, target, self.axes[a['direction']['text']], count, _tidy(by), many,
                     self.link(self.sizes.field(sid, 'spacing', by)), *self.fit(sid))
        else:
            by = a['step']['value']
            self.say('PatternAround', sid, target, self.axes[a['axis']['text']], count, by, many,
                     self.link(self.sizes.field(sid, 'step', by, ANGLE)), *self.fit(sid))

    def boolean(self, sid: str, a: dict) -> None:
        how = a['operation']['text']
        kinds = {s['id']: s['produces'] for s in self.steps}
        if how == 'intersect' and kinds[a['tool']['target']] == 'solid_set':
            self._stop(sid, 'it keeps what a part shares with any copy of a pattern, and SolidWorks can only keep what it '
                            'shares with all of them')
            return
        target = self.body(a['target']['target'])
        self.say('Combine', sid, COMBINE[how], target, self.body(a['tool']['target']), *self.fit(sid))

    # The steps of Reverie 0.10
    def move(self, sid: str, a: dict) -> None:
        source = a['target']['target']
        turns = [(r['items'][0]['text'], r['items'][1]['value']) for r in a['turn']['items']]
        by = tuple(q['value'] for q in a['by']['items'])
        if source in self.signatures:
            self.signatures[sid] = self.g.move_signatures(self.signatures[source], turns, by)
        self.uses[source] -= 1
        copies = self.uses[source] > 0  # the design uses it again, so the one that moves is a copy
        turns = [(axis, angle) for axis, angle in turns if angle % 360]
        far = any(abs(x) > 1e-9 for x in by)
        if not turns and not far:
            if copies:
                self.say('CopyBody', sid, source)
            else:
                self.say('GroupBodies', sid, source)
            return
        # SolidWorks turns or moves in one step, not both. Each turn is a step of its own, in the order of the design.
        volume, middle = self.measured[source]
        for k, (axis, angle) in enumerate(turns, 1):
            last = k == len(turns) and not far
            name = sid if last else self._free(f'{sid}_turn' + (f'_{k}' if len(turns) > 1 else ''))
            middle = self.g.rotate(middle, axis, angle)
            self.say('TurnBody', name, source, copies, NUMBERS[axis], angle, *(self.fit(sid) if last else self._as(volume, middle, loose=self.wide[sid], long=self.long[sid])))
            source, copies = name, False
        if far:
            self.say('ShiftBody', sid, source, copies, *map(_tidy, by), *self.fit(sid))

    def coil(self, sid: str, a: dict) -> None:
        profile, axis = a['profile']['target'], a['axis']['text']
        pitch, turns, right = a['pitch']['value'], a['turns']['value'], a['hand']['text'] == 'right'
        sketch = self.sketches[profile]
        self.signatures[sid] = self.g.coil_signatures(sketch, axis, pitch, turns, a['hand']['text'])
        n = NUMBERS[axis] - 1
        start = self.g.world(sketch, self._middle(sketch))
        radius = math.hypot(*(c for k, c in enumerate(start) if k != n))
        plane, sign, flat = ACROSS[axis]
        ring, helix = self._free(f'{sid}_circle'), self._free(f'{sid}_helix')
        height = _tidy(sign * start[n])
        self.say('SketchOn', ring, plane, height, self._free(f'{sid}_plane') if height else '', '')
        self.say('CircleSide', 0.0, 0.0, _tidy(radius))
        self.say('JoinCorners', 0)
        self.say('Place', 0.0, 0.0, True, 1, '')
        self.say('Place', 0.0, 0.0, False, 1, '')
        self.say('CircleSize', 0.0, 0.0, _tidy(2 * radius), '')
        self.say('EndSketch', 0)

        def crest(quarter):  # the middle of the first and the last time that the coil is a quarter turn on
            return _tidy(start[n] + pitch * (quarter + math.floor(turns - quarter) / 2)) if turns >= .75 else 0.0
        mine, other = (.25, .75) if right else (.75, .25)
        self.say('Coil', sid, profile, ring, helix, n + 1, pitch, turns, right, *map(_tidy, start), crest(mine), crest(other),
                 *self._as(*self.measured[sid], loose=COILED))  # the macro gives it more room along its axis

    def _middle(self, sketch: dict) -> tuple:
        if any('points' in s for s in sketch['segments']):
            spots = np.array([p for s in sketch['segments'] for p in s.get('points', [s['start']])])
            return tuple(map(float, (spots.min(axis=0) + spots.max(axis=0)) / 2))
        return self.g.profile_area_centroid(sketch)[1]

    def pipe(self, sid: str, a: dict) -> None:
        points = [tuple(q['value'] for q in p['items']) for p in a['points']['items']]
        bend, radius, hole = a['bend']['value'], a['radius']['value'], a['hole']['value']
        self.signatures[sid] = self.g.pipe_signatures(points)
        pieces, length = self.g.pipe_way(points, bend)
        way = self._free(f'{sid}_way')
        for p in self._corners(points):
            self.say('WayPoint', *map(_tidy, p))
        for piece in pieces:
            middle = piece[2] if piece[0] == 'arc' else piece[1]
            self.say('WayPiece', piece[0] == 'arc', *map(_tidy, piece[1]), *map(_tidy, middle), *map(_tidy, piece[-1]))
        self.say('PipeWay', way, _tidy(bend), _tidy(length))
        if not hole:
            self.say('Tube', sid, way, _tidy(2 * radius), *self.fit(sid))
            return
        outer, inner = self._free(f'{sid}_outer'), self._free(f'{sid}_inner')
        for name, size in ((outer, radius), (inner, hole)):
            self.say('Tube', name, way, _tidy(2 * size), *UNKNOWN)  # the pipe itself is checked, just below
        self.say('Combine', sid, COMBINE['subtract'], outer, inner, *self.fit(sid))

    def _corners(self, points: list) -> list:
        """The ends of a pipe and the points where it does turn."""
        out = [points[0]]
        for p, q in zip(points[1:], points[2:]):
            a, b = (tuple(y - x for x, y in zip(*ends)) for ends in ((out[-1], p), (p, q)))
            cross = math.hypot(a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
            if math.atan2(cross, sum(x * y for x, y in zip(a, b))) >= math.radians(.001):
                out.append(p)
        return [*out, points[-1]]

    def group(self, sid: str, a: dict) -> None:
        names = [self.body(r['target']) for r in a['solids']['items']]
        pieces, piece = [], ''
        for name in names:  # a line of Basic has room for 1,023 letters
            if len(piece) + len(name) > 800:
                pieces.append(piece)
                piece = ''
            piece += ('|' if piece else '') + name
        pieces.append(piece)
        so_far = []
        for k, piece in enumerate(pieces[:-1], 1):
            so_far.append(self._free(f'{sid}_{k}'))
            self.say('GroupBodies', so_far[-1], piece)
        self.say('GroupBodies', sid, '|'.join([*so_far, pieces[-1]]))

    def _stop(self, sid: str, why: str) -> None:
        self.stops_at = sid
        self.left_out.append(f'The macro stops at step "{sid}": {why}. That step and the ones after it are not made.')
        self.say('Unsupported', sid, f'{why}.')

    def _want(self, refs: list) -> None:
        for ref in refs:
            owner, selector = ref['target'].split('.')
            for mark in self.signatures[owner][selector]:
                if mark[0] == 'edge':
                    kind, point, way = 'edge', mark[1], mark[2]
                elif mark[0] == 'face_point':
                    kind, point, way = 'point', mark[1], (0.0, 0.0, 0.0)
                else:
                    kind = 'plane' if mark[2] is not None else 'either'
                    point, way = mark[1], mark[2] if mark[2] is not None else mark[3]
                self.say('Want', kind, *map(_tidy, point), *map(_tidy, way))

    def _dress(self, sid: str, a: dict, what: str, on: str, size: str) -> None:
        source = a['target']['target']
        target, value = self.body(source), a[size]['value']
        self._want(a[on]['items'])
        self.say('Dress', sid, what, target, _tidy(value), self.link(self.sizes.field(sid, size, value)),
                 *self.fit(sid, change=source))

    def fillet(self, sid: str, a: dict) -> None:
        self._dress(sid, a, 'fillet', 'edges', 'radius')

    def chamfer(self, sid: str, a: dict) -> None:
        self._dress(sid, a, 'chamfer', 'edges', 'distance')

    def shell(self, sid: str, a: dict) -> None:
        self._dress(sid, a, 'shell', 'remove', 'thickness')

    def sweep(self, sid: str, a: dict) -> None:
        profile, path = a['profile']['target'], a['path']['target']
        self.signatures[sid] = self.g.sweep_signatures(self.sketches[profile], self.sketches[path])
        self.say('Sweep', sid, profile, path, *self.fit(sid))

    def loft(self, sid: str, a: dict) -> None:
        names = [r['target'] for r in a['profiles']['items']]
        self.signatures[sid] = self.g.loft_signatures(self.sketches[names[0]], self.sketches[names[-1]])
        if a['mode']['text'] != 'ruled' or len(names) == 2:
            if len(names) > 2:
                self.left_out.append(f'The smooth loft "{sid}" goes through the same outlines, but SolidWorks curves it in '
                                     'its own way between them, so its surface differs a little from Mirum\'s.')
            self._loft(sid, names, self.fit(sid))
            return
        # Straight walls from each outline to the next: SolidWorks would bend them, so each stretch is a loft of its own.
        so_far = self._free(f'{sid}_1')
        self._loft(so_far, names[:2], UNKNOWN)
        for k in range(1, len(names) - 1):
            stretch = self._free(f'{sid}_{k + 1}')
            self._loft(stretch, names[k:k + 2], UNKNOWN)
            last = k == len(names) - 2
            joined = sid if last else self._free(f'{sid}_joined_{k}')
            self.say('Combine', joined, COMBINE['union'], so_far, stretch, *(self.fit(sid) if last else UNKNOWN))
            so_far = joined

    def _part(self, sid: str) -> None:
        """Moves a cut by a hair, where it would leave a wall of no thickness. SolidWorks refuses those."""
        by, (volume, middle) = self.apart[sid], self.measured[sid]
        self.names[sid] = self._free(f'{sid}_apart')
        self.say('ShiftBody', self.names[sid], sid, False, *by, *self._as(
            volume, tuple(c + d for c, d in zip(middle, by)), loose=self.wide[sid], long=self.long[sid]))
        self.left_out.append(f'The cut "{sid}" is moved by {touch.HAIR:g} mm, because it only just touches another one or the '
                             'outside, and SolidWorks refuses a wall of no thickness.')

    def _spare(self, outline: str) -> tuple | None:
        """What ``Spare`` takes, for an outline of an arc, a side, an arc and a side."""
        sketch = self.sketches[outline]
        sides = sketch['segments']
        if [side['kind'] for side in sides] != ['arc', 'line', 'arc', 'line']:
            return None
        corners = [side['start'] for side in sides]
        a, via, b = (complex(*p) for p in (sides[0]['start'], sides[0]['via'], sides[0]['end']))
        w = (b - a) / (via - a)
        middle = (a - via) * (w - abs(w) ** 2) / (2j * w.imag) - a  # the centre of the arc, the other way round
        turn = cmath.phase((via + middle) / (a + middle))
        near = (a + middle) * cmath.exp(.25j * turn) - middle
        return (sketch['plane'], _tidy(sketch['offset']), *map(_tidy, self.g.world(sketch, (near.real, near.imag))),
                *(_tidy(c) for p in (*corners, sides[0]['via'], sides[2]['via']) for c in p))

    def _loft(self, name: str, outlines: list, fit: tuple) -> None:
        self.say('BeginLoft', name)
        spares = [self._spare(outline) for outline in outlines]
        flats = [math.dist(s['start'], s['end']) for o in outlines if None not in spares for s in self.sketches[o]['segments'][1::2]]
        # SolidWorks refused a loft from sides of 29 mm to sides of 0.8 mm.
        spares = spares if len(spares) == 2 and flats and min(flats) < .05 * max(flats) else [None] * len(outlines)
        for outline, spare in zip(outlines, spares):
            sketch = self.sketches[outline]
            side = sketch['segments'][0]
            corner = side['start'] if 'start' in side else (side['center'][0] + side['radius'], side['center'][1])
            self.say('Through', outline, *map(_tidy, self.g.world(sketch, corner)))
            if spare:
                self.say('Spare', *spare)
        self.say('Loft', name, *fit)

    # -------------------------------------------------------------- the whole macro

    def blocks(self) -> list:
        """[(what it is, its calls)] in order: the axes first, and then one for each step."""
        used = sorted({s['args'][k]['text'] for s in self.steps for k in ('axis', 'direction') if k in s['args']})
        self.axes = {axis: self._free(f'axis_{axis.lower()}') for axis in used}
        blocks = [('The axes that the steps turn about or run along.',
                   [('MakeAxis', name, *AXES[axis]) for axis, name in self.axes.items()])] if used else []
        for step in self.steps:
            kind = step['operation'].split('.')[1]
            self.lines = []
            getattr(self, kind)(step['id'], step['args'])
            if self.stops_at is None:
                if step['id'] in self.apart:
                    self._part(step['id'])
                self.say('Done', 0)
            blocks.append((f'{kind} {step["id"]}', self.lines))
            if self.stops_at is not None:
                break
        return blocks

    def subs(self) -> tuple[list, list]:
        """(Subs, the calls that run them in order)."""
        subs, calls = [], []
        for n, (what, lines) in enumerate(self.blocks(), 1):
            lines = [_call(*line) for line in lines]
            pieces = [lines[k:k + LINES] for k in range(0, len(lines), LINES)]
            for m, piece in enumerate(pieces, 1):
                name = f'Step{n}' + (f'_{m}' if len(pieces) > 1 else '')
                subs.append(_sub(name, what, piece))
                calls.append(f'{name} 0')
        return subs, calls

    def script(self, title: str) -> Script:
        subs, calls = self.subs()
        named = self.sizes.used(self.linked)
        tail = [_call('NamedSize', name, formula.text()) for name, formula in named]
        for k in range(0, len(tail), LINES):
            subs.append(_sub(f'Sizes{k // LINES + 1}', 'the named sizes, for Tools > Equations', tail[k:k + LINES]))
            calls.append(f'Sizes{k // LINES + 1} 0')
        calls.append(_call('LinkSizes', self.ir['output'], len(named)))
        for k in range(0, len(calls), LINES):
            subs.append(_sub(f'Part{k // LINES + 1}', 'everything, in order', calls[k:k + LINES], stop=True))
        title = ''.join(c for c in title if c.isascii() and c.isprintable() and c != '"').strip() or 'Part'
        main = ['Sub main()', '    On Error GoTo Broken', f'    Start {len(self.steps)}']
        main += [f'    Part{k + 1} 0' for k in range(math.ceil(len(calls) / LINES))]
        end = f'    {_call("Report", title, self.ir["output"])}'
        main += [end, '    Exit Sub', 'Broken:', '    Broke Err.Description', end, 'End Sub']
        lost = ''.join(f"'\n' Not the same as in Mirum: {line}\n" for line in self.left_out)
        lost += ''.join(f"'\n' {line}\n" for line in self.tips)
        parts = [HEADER.format(title=title, oldest=OLDEST, lost=lost), RUNTIME.read_text(encoding='ascii'),
                 "' " + '-' * 64 + ' the steps of this part\n', *subs, '\n'.join(main) + '\n']
        return Script('\n'.join(parts), len(self.steps), tuple(self.left_out), tuple(self.tips), self.stops_at)


def _sub(name: str, what: str, lines: list, *, stop: bool = False) -> str:
    body = []
    for line in lines:
        body.append(f'    If Not Halted Then {line}' if stop else f'    {line}')
    if not stop:
        body.insert(0, '    If Halted Then Exit Sub')
    return '\n'.join([f'Sub {name}(ByVal n As Long)', f"    ' {what}", *body, 'End Sub', ''])


def script(compiled, source: bytes, measured: dict, *, title: str) -> Script:
    """The macro for ``source``. ``compiled`` is what ``reverie.compile_design`` gave for it and ``measured`` what
    ``measures`` found in Mirum's build of it."""
    ir = compiled.ir.model_dump(mode='json', exclude_none=True)
    return _Writer(ir, source, measured).script(title)


def make(compiled, source: bytes, name: str, out: Path) -> Script:
    """Writes ``<name>-solidworks.swb`` into ``out``. Needs the CAD kernel, and takes about as long as the part itself."""
    from engineering.program.ir_v0_2 import canonical_json_v2
    measured = measures(json.loads(canonical_json_v2(compiled.ir)))
    made = script(compiled, source, measured, title=name.replace('-', ' ').capitalize())
    made.write(out / f'{name}{SUFFIX}')
    return made
