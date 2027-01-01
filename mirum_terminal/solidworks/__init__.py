"""A Reverie design as a SolidWorks macro that rebuilds it step by step.

The macro is plain text (``.swb``), so SolidWorks runs it without anything installed. Each Reverie step becomes the
SolidWorks feature of the same kind, with the same name and in the same order, and the named sizes become equations. The
macro checks each step against the volume and centre that Mirum measured in its own build of that step, and says so when
one differs. ``runtime.bas`` holds the routines that every macro shares; this module writes the calls.

``docs/solidworks.md`` explains the method, what ran in SolidWorks itself, what that leaves open and how to add a kind of step.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

from .formulas import ANGLE, PLAIN, NotAFormula, Sizes, centre, constant, number

RUNTIME = Path(__file__).with_name('runtime.bas')
SUFFIX = '-solidworks.swb'
OLDEST = 'SolidWorks 2017'
AXES = {'X': (3, 2), 'Y': (3, 1), 'Z': (1, 2)}  # the two base planes that meet in each axis
COMBINE = {'union': 15903, 'subtract': 15902, 'intersect': 15901}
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


def measures(ir: dict) -> dict:
    """{step: (volume, centre)} of every solid step, from Mirum's own build of it. Needs the CAD kernel."""
    from engineering.program.adapters import _occt_construct_worker as occt
    occt._load_occ()
    shapes, _ = occt.build(ir)
    out = {}
    for step, shape in shapes.items():
        props = occt.O['GProp_GProps']()
        occt.O['BRepGProp'].VolumeProperties_s(shape, props, occt.VOLUME_EPS, False)
        c = props.CentreOfMass()
        out[step] = (props.Mass(), (c.X(), c.Y(), c.Z()))
    return out


class _Writer:
    def __init__(self, ir: dict, source: bytes, measured: dict):
        from engineering.program import construct_geometry
        self.g = construct_geometry
        self.ir, self.measured = ir, measured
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
        self.lines: list = []
        for s in self.steps:
            for used in self._uses(s):
                self.uses[used] = self.uses.get(used, 0) + 1

    @staticmethod
    def _uses(step: dict) -> list:
        return [step['args'][k]['target'] for k in ('target', 'tool') if k in step['args']]

    def _free(self, name: str) -> str:
        while name.lower() in self.taken:
            name += '_'
        self.taken.add(name.lower())
        return name

    def say(self, name: str, *args) -> None:
        self.lines.append(_call(name, *args))

    def link(self, formula, *, turn: bool = False) -> str:
        """The formula as text for an equation, or nothing when it is only a number."""
        if formula.fixed:
            return ''
        text = (-formula if turn else formula).text()
        self.linked.append(text)
        return text

    def fit(self, step: str, *, change: str | None = None, loose: float = 0.0) -> tuple:
        """What the step must measure, and how far off it may be. A small rounding on a big part is judged by what it
        takes away, or its absence would pass."""
        volume, middle = self.measured[step]
        size = abs(volume) ** (1 / 3)
        slack = (loose or 1e-4) * abs(volume)
        if change is not None:
            slack = max(2e-6 * abs(volume), min(slack, .05 * abs(volume - self.measured[change][0])))
        reach = 1e-4 + (loose or 3e-4) * size
        return (round(volume, 6), *(round(c, 6) + 0.0 for c in middle), round(slack, 6), round(reach, 6))

    def body(self, step: str) -> str:
        """The name of the body of ``step`` for a feature that uses it up. SolidWorks spends a body, so a design that
        uses one again needs a copy first."""
        self.uses[step] -= 1
        if self.uses[step] == 0:
            return step
        copy = self._free(f'{step}_copy')
        self.say('CopyBody', copy, step)
        return copy

    # -------------------------------------------------------------- one method for each kind of step

    def sketch(self, sid: str, a: dict) -> None:
        sketch = self.sketches[sid] = self.g.sketch_from_args(a)
        if any('points' in side for side in sketch['segments']):
            self._stop(sid, 'it has a free curve, which this macro cannot draw yet')
            return
        offset = self.sizes.field(sid, 'offset', sketch['offset'])
        self.say('SketchOn', sid, sketch['plane'], _tidy(sketch['offset']),
                 self._free(f'{sid}_plane') if sketch['offset'] else '', self.link(offset, turn=sketch['offset'] < 0))
        sides = sketch['segments']
        if sides[0]['kind'] == 'circle':
            self._circle(sid, sides[0])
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
        for k, corner in enumerate(corners):
            for axis in (0, 1):
                if head((axis, k)) == (axis, k):
                    self._place(corner, axis, 1, places[k][axis])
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
                self._place(m, axis, which, formula)

    def _place(self, at: tuple, axis: int, which: int, formula) -> None:
        self.say('Place', _tidy(at[0]), _tidy(at[1]), axis == 0, which, self.link(formula, turn=_tidy(at[axis]) < 0))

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
        if next(s['produces'] for s in self.steps if s['id'] == a['target']['target']) == 'solid_set':
            self._stop(sid, 'it repeats a set of bodies, which this macro cannot do yet')
            return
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
        self._stop(sid, 'it turns or moves a body, which this macro cannot do yet')

    def coil(self, sid: str, a: dict) -> None:
        self._stop(sid, 'it winds a sketch round an axis, which this macro cannot do yet')

    def pipe(self, sid: str, a: dict) -> None:
        self._stop(sid, 'it runs a tube through points in space, which this macro cannot do yet')

    def group(self, sid: str, a: dict) -> None:
        self._stop(sid, 'it takes several bodies as one, which this macro cannot do yet')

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
            self._loft(sid, names, self.fit(sid, loose=.02 if len(names) > 2 else 0.0))
            return
        # Straight walls from each outline to the next: SolidWorks would bend them, so each stretch is a loft of its own.
        unknown = (-1, 0, 0, 0, 0, 0)
        so_far = self._free(f'{sid}_1')
        self._loft(so_far, names[:2], unknown)
        for k in range(1, len(names) - 1):
            stretch = self._free(f'{sid}_{k + 1}')
            self._loft(stretch, names[k:k + 2], unknown)
            last = k == len(names) - 2
            joined = sid if last else self._free(f'{sid}_joined_{k}')
            self.say('Combine', joined, COMBINE['union'], so_far, stretch, *(self.fit(sid) if last else unknown))
            so_far = joined

    def _loft(self, name: str, outlines: list, fit: tuple) -> None:
        self.say('BeginLoft', name)
        for outline in outlines:
            sketch = self.sketches[outline]
            side = sketch['segments'][0]
            corner = side['start'] if 'start' in side else (side['center'][0] + side['radius'], side['center'][1])
            self.say('Through', outline, *map(_tidy, self.g.world(sketch, corner)))
        self.say('Loft', name, *fit)

    # -------------------------------------------------------------- the whole macro

    def subs(self) -> tuple[list, list]:
        """(Subs, the calls that run them in order)."""
        subs, calls = [], []
        used = sorted({s['args'][k]['text'] for s in self.steps for k in ('axis', 'direction') if k in s['args']})
        self.axes = {axis: self._free(f'axis_{axis.lower()}') for axis in used}
        blocks = [('The axes that the steps turn about or run along.',
                   [_call('MakeAxis', name, *AXES[axis]) for axis, name in self.axes.items()])] if used else []
        for step in self.steps:
            kind = step['operation'].split('.')[1]
            self.lines = []
            getattr(self, kind)(step['id'], step['args'])
            if self.stops_at is None:
                self.say('Done', 0)
            blocks.append((f'{kind} {step["id"]}', self.lines))
            if self.stops_at is not None:
                break
        for n, (what, lines) in enumerate(blocks, 1):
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
