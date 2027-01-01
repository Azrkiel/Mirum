"""A Reverie design as the steps that build it, and the changes a person can make to them. Pure: no CAD kernel.

``Design.record()`` is what the editor shows: the sizes, every step with its fields, and the tree they make. ``change()``
turns one edit into a new source and compiles it, so an edit either gives a design that Mirum can build or an
``EditError`` and no change at all. The source stays the only truth: nothing about a step is kept anywhere else.
"""
from __future__ import annotations

import dataclasses
import json
import math
import re
from dataclasses import dataclass, replace

from . import reverie, use_backend
from .shapes import SizeError, plain, words

MAX_TEXT = 400  # of one value a person types
AXES = {'XY': 'XY', 'YZ': 'YZ', 'XZ': 'XZ'}  # what a plane's two directions are called
# plane -> (across, up, out), as (axis, sign): out is the way an extrude goes
FRAMES = {'XY': ((0, 1), (1, 1), (2, 1)), 'YZ': ((1, 1), (2, 1), (0, 1)), 'XZ': ((0, 1), (2, 1), (1, -1))}
_ACROSS = {0: 'YZ', 1: 'XZ', 2: 'XY'}  # the plane that a flat face facing along X, Y or Z lies in

# kind -> its fields: (name, label, type). A type is a dimension, a list of choices, or what the field refers to.
_XYZ = ('X', 'Y', 'Z')
FIELDS = {
    'sketch': (('plane', 'Plane', ('XY', 'YZ', 'XZ')), ('offset', 'Distance from the origin', 'length'),
               ('profile', 'Outline', 'outline')),
    'extrude': (('profile', 'Sketch', 'sketch'), ('distance', 'Distance', 'length')),
    'revolve': (('profile', 'Sketch', 'sketch'), ('axis', 'Around', _XYZ), ('angle', 'Angle', 'angle')),
    'boolean': (('operation', 'What it does', ('union', 'subtract', 'intersect')), ('target', 'Body', 'body'),
                ('tool', 'With', 'body')),
    'fillet': (('target', 'Body', 'body'), ('edges', 'Edges', 'edges'), ('radius', 'Radius', 'length')),
    'chamfer': (('target', 'Body', 'body'), ('edges', 'Edges', 'edges'), ('distance', 'Distance', 'length')),
    'shell': (('target', 'Body', 'body'), ('remove', 'Open faces', 'faces'), ('thickness', 'Wall', 'length')),
    'pattern': (('target', 'Body', 'body'), ('arrangement', 'Layout', ('linear', 'polar')), ('count', 'Copies', 'count'),
                ('direction', 'Along', _XYZ), ('spacing', 'Spacing', 'length'), ('axis', 'Around', _XYZ),
                ('step', 'Angle between copies', 'angle')),
    'sweep': (('profile', 'Sketch', 'sketch'), ('path', 'Path', 'sketch')),
    'loft': (('profiles', 'Sketches', 'sketches'), ('mode', 'Sides', ('fair', 'smooth', 'ruled'))),
    'copy': (('source', 'Copy of', 'body'),),
    # Reverie 0.10
    'move': (('target', 'Body', 'body'),),  # its turns and its way are lists, which the code edits
    'coil': (('profile', 'Sketch', 'sketch'), ('axis', 'Around', _XYZ), ('pitch', 'Pitch', 'length'), ('turns', 'Turns', 'count'), ('hand', 'Hand', ('right', 'left'))),
    'pipe': (('bend', 'Bend radius', 'length'), ('radius', 'Radius', 'length'), ('hole', 'Radius of the hole', 'length')),
    'group': (('solids', 'Bodies', 'body'),),
}
TAKES = ('target', 'tool', 'profile', 'path', 'profiles', 'source', 'solids')  # fields that name a whole step
KINDS = {'sketch': 'Sketch', 'extrude': 'Extrude', 'revolve': 'Revolve', 'fillet': 'Fillet', 'chamfer': 'Chamfer',
         'shell': 'Shell', 'pattern': 'Pattern', 'sweep': 'Sweep', 'loft': 'Loft', 'copy': 'Copy',
         'move': 'Move', 'coil': 'Coil', 'pipe': 'Pipe', 'group': 'Group'}
OPERATIONS = {'union': 'Join', 'subtract': 'Cut', 'intersect': 'Keep the overlap'}
UNIT = {'length': 'mm', 'angle': 'deg', 'count': ''}
FULL_TURN = '(360 deg - 0.000001 deg)'  # copies all the way round, a hair short so that rounding never passes 360


class EditError(SizeError):
    """An edit that was not made, in words for the person. ``at`` is the field or line it is about."""

    def __init__(self, message: str, at: str | None = None):
        super().__init__(message)
        self.at = at


@dataclass(frozen=True)
class Change:
    source: bytes
    what: str  # for the undo list, such as 'Changed the distance of Plate'
    show: str | None = None  # the step to look at now


def label(name: str) -> str:
    return words(name)[0]


def number(value: float) -> str:
    """A number as a person writes it: no exponent, and no digits below a nanometre."""
    text = format(round(value, 6) + 0.0, 'f').rstrip('0').rstrip('.')
    return '0' if text in ('', '-0') else text


def mm(value: float) -> str:
    return f'{number(value)} mm'


def nice(value: float) -> float:
    """The nearest of 1, 2, 5, 10, 20, 50, ... below ``value``: a first size nobody has to round."""
    if not value > 0:
        return 1.0
    power = 10.0 ** math.floor(math.log10(value))
    return power * max(m for m in (1, 2, 5) if m * power <= value * (1 + 1e-9))


def _lines(text: bytes) -> str:
    return text.decode('utf-8')


# ------------------------------------------------------------------ reading a design

class Values:
    """What the sizes and formulas of one source are written as, and what they come to. Needs ``source``, ``lets`` and
    ``_values``, the language's own compiler with those sizes in it."""

    def _value(self, node):
        """(number, unit) of a quantity, whatever it is written as; None for anything else."""
        from engineering.language.diagnostics import ReverieError
        from engineering.language.expressions import dims_text
        from engineering.language.syntax import ListV2, String
        if isinstance(node, (ListV2, String)):
            return None
        try:
            val = self._values._evaluate(node)
        except ReverieError:
            return None
        unit = dims_text(val.dims)
        return val.f, '' if unit == '1' else unit

    def worth(self, node) -> str:
        found = self._value(node)
        return '' if found is None else f'{number(round(found[0], 4))} {found[1]}'.strip()

    def _let_of(self, node) -> str | None:
        """The size that a field is, when it is written as just that size."""
        from engineering.language.syntax import Quantity, Ref
        if isinstance(node, Ref) and len(node.parts) == 1 and node.parts[0] in self.lets:
            let = self.lets[node.parts[0]]
            return self._let_of(let.value) or (let.name if isinstance(let.value, Quantity) else None)
        return None

    def _amount(self, node) -> dict:
        let = self._let_of(node)
        text = _text(self.lets[let].value if let else node)
        return {'text': text, 'worth': self.worth(node), 'let': let,
                'reads': sorted({r.parts[0] for r in _refs(node) if r.parts[0] in self.lets} - {let})}

    def _uses(self) -> dict:
        """How many places read each size, directly or through another size."""
        from engineering.language.patch import _readers, _Source
        source = _Source(self.source)
        return {name: len(_readers(source, name)) for name in self.lets}

    def _string(self, node) -> str:
        from engineering.language.syntax import Ref, String
        if isinstance(node, Ref) and node.parts[0] in self.lets:
            node = self.lets[node.parts[0]].value
        return node.value if isinstance(node, String) else ''

    def _sizes(self) -> list:
        from engineering.language.syntax import Quantity
        uses = self._uses()
        return [{'name': n, 'label': label(n), 'text': _text(let.value), 'worth': self.worth(let.value),
                 'plain': isinstance(let.value, Quantity), 'uses': uses[n]} for n, let in self.lets.items()]


def _shown_points(design) -> list:
    return [{'name': e.name, 'label': label(e.name), 'at': [design._amount(v) for v in e.value.items]} for e in _points(design.program)]


class Solid(Values):
    """A bought part: a STEP file with points, and nothing to change in its shape. ``DesignError`` when it does not compile."""

    def __init__(self, source: bytes):
        use_backend()
        self.compiled = reverie.compile_solid(source)
        from engineering.language.lower_construct import _Compiler
        from engineering.language.parser import parse_construction
        from engineering.language.syntax import LetDecl
        self.source, self.program = source, parse_construction(source)
        self.lets = {i.name: i for i in self.program.items if isinstance(i, LetDecl)}
        self.names, self.steps, self.asks = set(self.lets), {}, set()
        self._values = _Compiler(self.program, source, None, lambda span: None)
        for let in self.lets.values():
            self._values._let(let)

    def record(self) -> dict:
        from . import solids
        found = solids.known(self.compiled.file_sha256)
        low, high = (found['bbox'][:3], found['bbox'][3:]) if found else ([0] * 3, [0] * 3)
        return {'points': _shown_points(self), 'sizes': self._sizes(), 'tree': [], 'unused': [], 'steps': {}, 'source': _lines(self.source),
                'bought': {'maker': self.compiled.maker or '', 'number': self.compiled.number or '', 'bodies': found['bodies'] if found else None,
                           'size': ' x '.join(number(round(b - a, 2)) for a, b in zip(low, high)) + ' mm' if found else None}}


class Design(Values):
    """A design that compiles, read as steps. ``DesignError`` when it does not."""

    def __init__(self, source: bytes):
        use_backend()
        compiled = reverie.compile_design(source)
        if reverie.has_components(source):
            raise EditError('This design uses components, and the editor does not show those yet. Change the .mir file itself, then run "mirum build" with it')
        from engineering.language.lower_construct import compiler_for
        from engineering.language.parser import parse_construction
        from engineering.language.syntax import AskDecl, LetDecl, NameDecl, StepDecl
        self.source, self.ir = source, compiled.ir
        self.program = parse_construction(source)
        items = self.program.items
        self.steps = {i.name: i for i in items if isinstance(i, StepDecl)}
        self.lets = {i.name: i for i in items if isinstance(i, LetDecl)}
        self.aliases = {i.name: i.target for i in items if isinstance(i, NameDecl)}
        self.names = {i.name for i in items if hasattr(i, 'name')}
        self.asks = {i.name for i in items if isinstance(i, AskDecl)}
        self.last = list(self.steps)[-1]
        self._values = compiler_for(self.program, source, None, lambda span: None)
        self._values.answers = reverie.answers()
        self._values.run()  # the same compiler again, kept for what each name is worth

    # -------------------------------------------------------------- how the steps hang together
    def resolve(self, ref) -> tuple[str, str | None]:
        """(step, selector) of a reference, through aliases."""
        name, selector = ref.parts[0], '.'.join(ref.parts[1:]) or None
        while name in self.aliases:
            target = self.aliases[name]
            name, selector = target.parts[0], '.'.join(target.parts[1:]) or selector
        return name, selector

    def _lines_of(self, name: str) -> dict:
        """{name: number} of the lines that were given a name in the sketch behind step ``name`` (Reverie 0.11)."""
        sketch = self._values.symbols[name].sketch if name in self.steps else None
        return {} if sketch is None else sketch.lines

    def picked(self, ref) -> str:
        """A reference as the page and the CAD kernel know it: a face or edge by the number of its line."""
        name, selector = self.resolve(ref)
        group, dot, line = (selector or '').partition('.')
        number = self._lines_of(name).get(line) if dot else None
        return '.'.join(p for p in (name, selector if number is None else f'{group}_{number}') if p)

    def written(self, picked: str) -> str:
        """The other way around: by the name of its line, where that has one."""
        name, _, selector = picked.partition('.')
        found = re.fullmatch(r'(side|start_edge|end_edge|side_edge)_([1-9][0-9]*)', selector)
        line = next((n for n, k in self._lines_of(name).items() if k == int(found[2])), None) if found else None
        return picked if line is None else f'{name}.{found[1]}.{line}'

    def takes(self, name: str, field: str) -> list[str]:
        """The steps that ``field`` of ``name`` takes whole."""
        f = self.steps[name].get(field)
        named = [] if f is None else [self.resolve(r)[0] for r in _refs(f.value)]
        return [n for n in named if n in self.steps]  # the outline of a sketch is called "profile" too, and reads sizes

    def picks(self, name: str) -> set[str]:
        """The steps whose faces or edges ``name`` refers to."""
        return {self.resolve(r)[0] for key in ('edges', 'remove') if (f := self.steps[name].get(key))
                for r in _refs(f.value)}

    def inputs(self, name: str) -> list[str]:
        return [s for key in TAKES for s in self.takes(name, key)]

    def chain(self, name: str) -> list[str]:
        """The steps that shape one body, first to last: what it starts as, then each step that changes it."""
        out = [name]
        while target := self.takes(out[0], 'target'):
            out.insert(0, target[0])
        return out

    def needs(self, name: str) -> set[str]:
        """``name`` and every step it is built from."""
        out, todo = set(), [name]
        while todo:
            step = todo.pop()
            if step not in out:
                out.add(step)
                todo += [*self.inputs(step), *self.picks(step)]
        return out

    def parent(self, name: str) -> str | None:
        """The step that takes ``name`` in as something else than its body: a cut its tool, an extrude its sketch."""
        return next((s for s in self.steps if name in (n for key in TAKES if key not in ('target', 'source')
                                                       for n in self.takes(s, key))), None)

    def home(self, name: str) -> str:
        """The last step of the chain that ``name`` is in."""
        while True:
            after = next((s for s in self.steps if name in self.takes(s, 'target')), None)
            if after is None:
                return name
            name = after

    def tree(self) -> tuple[list, list]:
        """(the tree, the steps that nothing uses). A node is [name, children]."""
        seen = set()

        def nodes(name):
            return [node(s) for s in self.chain(name)]

        def node(name):
            seen.add(name)
            under = [n for s in self.takes(name, 'tool') for n in nodes(s)]
            for key in ('profile', 'path', 'profiles'):
                for s in self.takes(name, key):
                    seen.add(s)
                    under.append([s, []])
            return [name, under]
        tree = nodes(self.last)
        for name in list(self.steps):  # what a copy was made of is a body of its own
            if name not in seen and self.steps[name].kind != 'sketch' and self.home(name) == name:
                tree = [*nodes(name), *tree]
        return tree, [s for s in self.steps if s not in seen]

    def measure(self, name: str, field: str) -> float | None:
        f = self.steps[name].get(field)
        found = None if f is None else self._value(f.value)
        return None if found is None else found[0]

    # -------------------------------------------------------------- for the page
    def record(self) -> dict:
        tree, unused = self.tree()
        solid = {s.id: s.produces for s in self.ir.construction.steps}
        return {'points': self.points(), 'sizes': self._sizes(), 'tree': tree, 'unused': unused, 'source': _lines(self.source),
                'steps': {name: {**self._step(step), 'solid': solid.get(name, 'solid') == 'solid'}
                          for name, step in self.steps.items()}}

    def points(self) -> list | None:
        """The points that an assembly attaches things to. None for a design that is no part, which cannot have any."""
        return _shown_points(self) if self.program.unit_kind == 'part' else None

    def _step(self, step) -> dict:
        chosen = {f.name: f.value for f in step.fields}
        fields = []
        for name, text, kind in FIELDS[step.kind]:
            if name not in chosen:
                continue  # a pattern has the fields of its own layout only
            value = chosen[name]
            entry = {'name': name, 'label': text}
            if isinstance(kind, tuple):
                entry.update(type='choice', value=self._string(value), choices=[[c, _choice(name, c)] for c in kind])
            elif kind in UNIT:
                entry.update(type='amount', unit=UNIT[kind], **self._amount(value))
            elif kind == 'outline':
                entry.update(type='outline', **self._outline(step))
            else:
                entry.update(type=kind, refs=[self.picked(r) for r in _refs(value)])
            fields.append(entry)
        kind = KINDS.get(step.kind) or OPERATIONS[self._string(chosen['operation'])]
        note = ' '.join(t.strip() for t in step.notes.leading)
        return {'name': step.name, 'label': label(step.name), 'kind': step.kind, 'does': kind, 'note': plain(note, 300),
                'about': self._about(step), 'fields': fields}

    def _about(self, step) -> str:
        """The number a person looks for in the tree."""
        def worth(field):
            return self.worth(step.get(field).value)
        if step.kind in ('extrude', 'chamfer'):
            return worth('distance')
        if step.kind == 'revolve':
            return worth('angle')
        if step.kind == 'fillet':
            return worth('radius')
        if step.kind == 'shell':
            return worth('thickness')
        if step.kind == 'pattern':
            return f'{worth("count")} copies'
        if step.kind == 'sketch':
            return self._string(step.get('plane').value)
        if step.kind == 'coil':
            return f'{worth("turns")} turns'
        if step.kind == 'pipe':
            return worth('radius')
        return ''

    def _outline(self, step) -> dict:
        """The rows of a sketch as a person edits them, and its lines as numbers for the picture."""
        from engineering.language.syntax import ListV2, String
        plane = self._string(step.get('plane').value)
        profile = step.get('profile').value
        rows = []
        for entry in profile.items if isinstance(profile, ListV2) else ():
            items = entry.items if isinstance(entry, ListV2) else ()
            tag = items[0].value if items and isinstance(items[0], String) else None
            if tag == 'start':
                rows.append({'kind': 'start', 'u': {'how': 'to', **self._amount(items[1])},
                             'v': {'how': 'to', **self._amount(items[2])}})
            elif tag == 'circle':
                rows.append({'kind': 'circle', 'u': {'how': 'to', **self._amount(items[1])},
                             'v': {'how': 'to', **self._amount(items[2])}, 'r': self._amount(items[3])})
            elif tag == 'close':
                rows.append({'kind': 'close'})
            elif tag in ('line', 'arc'):
                row, k = {'kind': tag}, 1
                while k < len(items):
                    key = items[k].value if isinstance(items[k], String) else None
                    if key == 'via':
                        row['du'], row['dv'] = self._amount(items[k + 1]), self._amount(items[k + 2])
                        k += 3
                    elif key in ('horizontal', 'vertical'):
                        row['v' if key == 'horizontal' else 'u'] = {'how': 'same'}
                        k += 1
                    else:
                        row[key[-1]] = {'how': 'by' if key[0] == 'd' else 'to', **self._amount(items[k + 1])}
                        k += 2
                rows.append(row)
            else:
                rows = []  # written another way, such as a size that is a whole outline: the code still edits it
                break
        for k, row in enumerate(rows):  # which line this is, whatever is put in before it
            row.update(was=k, name=profile.items[k].label)
        record = next(s for s in self.ir.construction.steps if s.id == step.name).model_dump()
        lines = []
        for segment in record['args']['segments']['items']:
            tag, *values = segment['items']
            values = [round(v['value'], 6) for v in values]
            if tag['text'] in ('curve', 'loop'):  # Reverie 0.10: drawn from point to point
                points = [values[k:k + 2] for k in range(0, len(values), 2)]
                ends = zip(points, [*points[1:], points[0]] if tag['text'] == 'loop' else points[1:])
                lines += [['line', *a, *b] for a, b in ends]
                continue
            lines.append([tag['text'], *values])
        return {'rows': rows, 'lines': lines, 'plane': plane, 'offset': record['args']['offset']['value'],
                'axes': list(AXES[plane]), 'closed': not rows or rows[-1]['kind'] in ('close', 'circle')}

    # -------------------------------------------------------------- a part of the design
    def upto(self, name: str) -> bytes:
        """The design of the body as it is right after step ``name``, for looking at."""
        from engineering.language.syntax import NameDecl, RequireDecl, StepDecl
        keep = self.needs(name)
        items = [i for i in self.program.items if not isinstance(i, RequireDecl)
                 and not (isinstance(i, StepDecl) and i.name not in keep)
                 and not (isinstance(i, NameDecl) and self.resolve(i.target)[0] not in keep)]
        return _write(replace(self.program, header=()), items)  # what a part exports may be on a later step


def _points(program) -> list:
    from engineering.language.syntax import ExportDecl, ListV2
    return [e for e in program.header if isinstance(e, ExportDecl) and isinstance(e.value, ListV2)]


def listed(source: bytes) -> list:
    """The steps as lines for the saved 3D view: [how deep, name, what it is, its number]."""
    if reverie.has_components(source):
        return _listed_with_components(source)
    design, out = Design(source), []

    def add(nodes, depth):
        for name, inside in nodes:
            step = design._step(design.steps[name])
            out.append([depth, step['label'], step['does'], step['about']])
            add(inside, depth + 1)
    add(design.tree()[0], 0)
    return out


def _listed_with_components(source: bytes) -> list:
    """In the order they are written, a component as one line."""
    from engineering.language.parser import parse_construction
    from engineering.language.syntax import StepDecl, UseDecl
    return [[0, label(i.name), label(i.component), ''] if isinstance(i, UseDecl) else [0, label(i.name), KINDS.get(i.kind, 'Body'), '']
            for i in parse_construction(source).items if isinstance(i, (StepDecl, UseDecl))]


def _choice(field: str, value: str) -> str:
    named = {'linear': 'In a row', 'polar': 'Around an axis', 'fair': 'Smooth, held to the outlines', 'smooth': 'Smooth, free', 'ruled': 'Straight', **OPERATIONS}
    return named.get(value, value)


def _refs(node) -> list:
    from engineering.language.patch import _refs as refs
    return refs(node, [])


def _text(node) -> str:
    from engineering.language.expressions import expression_text
    return expression_text(node)


def _write(program, items) -> bytes:
    from engineering.language.formatter import format_program_v0_2
    return format_program_v0_2(replace(program, items=tuple(items))).encode('utf-8')


def newest(source: bytes) -> bytes:
    """A 0.2 design as 0.3, which adds arithmetic, when that means the same. Anything else as it is."""
    use_backend()
    from engineering.language.diagnostics import ReverieError
    from engineering.language.parser import V0_2, sniff_version
    try:
        if sniff_version(source) != V0_2:
            return source
    except ReverieError:
        return source
    later = source.replace(b'"0.2"', b'"0.3"', 1)
    try:
        before, after = (reverie.compile_design(s).ir.model_dump()['construction'] for s in (source, later))
    except SizeError:
        return source
    return later if before == after else source


# ------------------------------------------------------------------ changing it

def _amount_text(design: Design, text, unit: str) -> str:
    """What someone typed as a value of the language: '12' is 12 mm where a length goes, and '12mm' is fine too."""
    if not isinstance(text, str) or len(text) > MAX_TEXT:
        raise EditError('Type a number or a formula')
    text = ' '.join(text.split())
    if not text:
        raise EditError('Type a number or a formula')
    text = re.sub(r'(?<![A-Za-z_0-9])(\d+(?:\.\d+)?|\.\d+)(mm|cm|um|m|in|deg)\b', r'\1 \2', text)
    text = re.sub(r'(?<![\w.])\.(?=\d)', '0.', text)
    if unit and re.fullmatch(r'-?\d+(?:\.\d+)?', text):
        text = f'{text} {unit}'
    if re.search(r'[;{}\[\]"]|//|/\*', text):
        raise EditError('Type a number or a formula, such as 12 mm or wall * 2')
    for name in re.findall(r'[A-Za-z_]\w*', re.sub(r'\d\s*[A-Za-z]\w*|require\s*\.\s*\w+|\bsqrt\s*\(', ' ', text)):
        if name not in design.lets and name not in design.asks:
            raise EditError(f'There is no size called {name}. Type a number or a formula, such as 12 mm or wall * 2')
    return text


def _name_text(text, taken) -> str:
    if not isinstance(text, str):
        raise EditError('Type a name')
    name = re.sub(r'[^a-z0-9]+', '_', text.lower()).strip('_')[:64].strip('_')
    if not re.match(r'[a-z]', name):
        raise EditError('Start the name with a letter')
    if name in ('language', 'mirum', 'design', 'let', 'name', 'require', 'true', 'false', 'null', 'sqrt', 'use', 'part', 'component', 'where', 'requires',
                'ensures', 'and', 'export', 'assembly', 'place', 'array', 'check', 'joint', 'solid', 'ask'):
        raise EditError(f'"{name}" means something in the language already. Choose another name')
    if name in taken:
        raise EditError(f'Something else is called {label(name)} already')
    return name


def _patched(source: bytes, *ops, lines: dict | None = None) -> bytes:
    """``source`` after the language's own patch layer, which keeps comments and leaves requirements alone. ``lines``: which line of a
    sketch is which now, so that whatever names one by its number still names the same one."""
    from engineering.language.patch import PATCH_VERSION, apply_patch, sha256
    done = apply_patch(source, {'schema': PATCH_VERSION, 'base_source_sha256': sha256(source), 'ops': list(ops)}, lines=lines)
    if done['ok']:
        return done['source']
    error = done['error']
    if error['code'] == 'MEL-E004':
        raise EditError('A requirement of this design reads that size, so change it in the code')
    if error['code'] == 'MEL-E003':
        raise EditError('That step is not in the design any more')
    if error['code'] == 'MEL-E008':
        raise _in_use(error['stale'][0]['path'].split('.')[-2:][0])
    if error['code'].startswith(('MEL-E', 'MEL-P', 'MEL-L')):
        raise EditError('Type one value: a number or a formula, such as 12 mm or wall * 2')
    raise EditError(plain(error['message'], 300))


def _in_use(name: str) -> EditError:
    return EditError(f'{label(name)} uses a face or an edge of a line that this takes away or changes for another. Change {label(name)} first')


def change(source: bytes, edit: dict, *, bought: bool = False) -> Change:
    """The design after one edit, compiled. ``EditError`` when it cannot be made; ``source`` is then still right. ``bought``: it is
    the STEP file of a bought part."""
    Read, edits = (Solid, _BOUGHT_EDITS) if bought else (Design, _EDITS)
    design = Read(source)
    do = edit.get('do')
    make = edits.get(do) if isinstance(do, str) else None
    if make is None:
        raise EditError('Mirum does not know that change')
    try:
        made = make(design, edit)
        if made.source != source:
            Read(made.source)
    except reverie.DesignError as exc:
        facts = exc.facts
        at = str(facts['line']) if do == 'code' and 'line' in facts else None
        raise EditError(_plainer(facts['message']) + (f' (line {at})' if at else ''), at) from None
    except EditError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        if isinstance(exc, SizeError):
            raise EditError(str(exc)) from None
        raise EditError('Mirum could not read that change') from None
    return made


def _plainer(message: str) -> str:
    if message.lower().startswith('a ring step'):
        return 'The copies would go around more than once. Take fewer of them, or a smaller angle'
    message = plain(message, 300)
    return message[:1].upper() + message[1:]


def _step_field(design: Design, edit: dict) -> tuple:
    step = design.steps.get(edit['step'])
    if step is None:
        raise EditError('That step is not in the design any more')
    kind = next((k for n, _, k in FIELDS[step.kind] if n == edit['field']), None)
    if kind is None or step.get(edit['field']) is None:
        raise EditError(f'{label(step.name)} has no such field')
    return step, kind


def _set(design: Design, edit: dict) -> Change:
    step, kind = _step_field(design, edit)
    field, text = edit['field'], edit['text']
    named = next(t for n, t, _ in FIELDS[step.kind] if n == field).lower()
    what = f'Changed the {named} of {label(step.name)}'
    if field == 'arrangement':
        return _arrange(design, step, text, what)
    if isinstance(kind, tuple):
        if text not in kind:
            raise EditError('Choose one of the list')
        return Change(_patched(design.source, _op(f'{step.name}.{field}', json.dumps(text))), what, step.name)
    if kind in ('edges', 'faces'):
        return Change(_patched(design.source, _op(f'{step.name}.{field}', _selectors(text, kind, design))), what, step.name)
    if kind == 'sketch':
        if text not in design.steps or design.steps[text].kind != 'sketch':
            raise EditError('Choose a sketch')
        return Change(_patched(design.source, _op(f'{step.name}.{field}', text)), what, step.name)
    if kind not in UNIT:
        raise EditError('Delete or move the step instead')
    let = None if edit.get('own') else design._let_of(step.get(field).value)
    path = let or f'{step.name}.{field}'
    return Change(_patched(design.source, _op(path, _amount_text(design, text, UNIT[kind]))), what, step.name)


def _op(path: str, value: str) -> dict:
    return {'op': 'set', 'path': path, 'value': value}


def _selectors(refs, kind: str, design: Design) -> str:
    if not isinstance(refs, list) or not refs:
        raise EditError(f'Pick at least one {"edge" if kind == "edges" else "face"}')
    if len(refs) > 256 or not all(isinstance(r, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,63}\.[a-z][a-z0-9_]{0,63}', r) for r in refs):
        raise EditError('Mirum could not read that selection')
    refs = [design.written(r) for r in dict.fromkeys(refs)]
    return refs[0] if len(refs) == 1 else f'[{", ".join(refs)}]'


def _arrange(design: Design, step, layout: str, what: str) -> Change:
    """A row of copies as copies around an axis, or back: the two have different fields."""
    if layout not in ('linear', 'polar'):
        raise EditError('Choose one of the list')
    if design._string(step.get('arrangement').value) == layout:
        return Change(design.source, what, step.name)
    count = _text(step.get('count').value)
    rest = (f'axis = "Z"; step = {FULL_TURN} / {count if re.fullmatch(r"[a-z0-9_]+", count) else f"({count})"};' if layout == 'polar'
            else 'direction = "X"; spacing = 10 mm;')
    text = (f'pattern {step.name} {{ target = {_text(step.get("target").value)}; arrangement = "{layout}"; '
            f'count = {count}; {rest} }}')
    items = [replace(_parsed(design, text)[0], notes=step.notes, close_notes=step.close_notes) if i is step else i
             for i in design.program.items]
    return Change(_write(design.program, items), what, step.name)


def _parsed(design: Design, text: str) -> list:
    """Items written in the language, as its syntax tree."""
    from engineering.language.parser import parse_construction
    head = f'language mirum "{design.program.version}";\ndesign d {{\n'
    return list(parse_construction(f'{head}{text}\n}}\n'.encode()).items)


# ---- the outline of a sketch

def _outline(design: Design, edit: dict) -> Change:
    """The rows as the page sends them back. Rows that did not change keep their own text, comments included."""
    step, _ = _step_field(design, {**edit, 'field': 'profile'})
    before = design._outline(step)['rows']
    rows = edit['rows']
    if not isinstance(rows, list) or not rows or len(rows) > 500:
        raise EditError('A sketch needs an outline')
    lets = []

    def amount(value):
        text = _amount_text(design, value['text'], 'mm')
        if let := value.get('let'):
            if let not in design.lets:
                raise EditError('That size is not in the design any more')
            if text != _text(design.lets[let].value):
                lets.append(_op(let, text))
            return let
        return text

    def ends(row):
        out = []
        for key, same in (('u', 'vertical'), ('v', 'horizontal')):
            how = row[key]['how']
            if how not in ('to', 'by', 'same'):
                raise EditError('Mirum could not read that outline')
            out += [f'"{same}"'] if how == 'same' else [f'"{"d" if how == "by" else ""}{key}"', amount(row[key])]
        return out

    def written(row):
        kind = row['kind']
        if kind == 'start':
            return ['"start"', amount(row['u']), amount(row['v'])]
        if kind == 'circle':
            return ['"circle"', amount(row['u']), amount(row['v']), amount(row['r'])]
        if kind == 'line':
            return ['"line"', *ends(row)]
        if kind == 'arc':
            return ['"arc"', '"via"', amount(row['du']), amount(row['dv']), *ends(row)]
        if kind == 'close':
            return ['"close"']
        raise EditError('Mirum could not read that outline')

    def text(row):
        k = row.get('was')
        return (f'{line}: ' if k is not None and (line := before[k]['name']) else '') + f'[{", ".join(written(row))}]'
    was = [row.get('was') for row in rows]
    kept = [k for k in was if k is not None]
    if len(set(kept)) != len(kept) or not all(type(k) is int and 0 <= k < len(before) for k in kept):
        raise EditError('Mirum could not read that outline')
    texts = [text(row) for row in rows]
    name = step.name
    same = was == list(range(len(before)))
    ops = ([_op(f'{name}.profile[{k}]', new) for k, (new, row) in enumerate(zip(texts, before)) if new != text(row)] if same
           else [_op(f'{name}.profile', f'[{", ".join(texts)}]')])
    ops += {op['path']: op for op in lets}.values()
    if not ops:
        return Change(design.source, '', name)
    if len(rows) > 1000:
        raise EditError('That outline is too long')
    gone = {row['name'] for k, row in enumerate(before) if k not in kept} - {None}
    for user, held in design.steps.items():
        for ref in (r for key in ('edges', 'remove') if (f := held.get(key)) for r in _refs(f.value)):
            made, selector = design.resolve(ref)
            if (selector or '').partition('.')[2] in gone and name in design.takes(made, 'profile'):
                raise _in_use(user)
    # line 1 is what comes after the start; a circle, which has no start, is line 1 itself
    first, now = int(before[:1] != [] and before[0]['kind'] == 'start'), int(rows[0]['kind'] == 'start')
    lines = {k - first + 1: was.index(k) - now + 1 if k in kept else None for k in range(first, len(before))}
    return Change(_patched(design.source, *ops, lines={name: lines} if before else None), f'Changed the outline of {label(name)}', name)


# ---- sizes, names and the code itself

def _size(design: Design, edit: dict) -> Change:
    name = edit['name']
    if name not in design.lets:
        raise EditError('That size is not in the design any more')
    found = design._value(design.lets[name].value)
    unit = found[1] if found and found[1] in ('mm', 'deg') else ''
    return Change(_patched(design.source, _op(name, _amount_text(design, edit['text'], unit))), f'Changed {label(name)}')


def _new_size(design: Design, edit: dict) -> Change:
    name = _name_text(edit['name'], design.names)
    let = _parsed(design, f'let {name} = {_amount_text(design, edit["text"], "")};')
    return Change(_write(design.program, _with_lets(design, let)), f'Added the size {label(name)}')


def _with_lets(design: Design, new: list) -> list:
    """The design's items with new sizes after its other ones at the top."""
    from engineering.language.syntax import AskDecl, LetDecl
    items = list(design.program.items)
    at = next((k for k, i in enumerate(items) if not isinstance(i, (AskDecl, LetDecl))), len(items))
    return [*items[:at], *new, *items[at:]]


def _rename(design: Design, edit: dict) -> Change:
    old = edit['name']
    if old not in design.steps and old not in design.lets:
        raise EditError('That is not in the design any more')
    new = _name_text(edit['to'], design.names - {old})
    if new == old:
        return Change(design.source, '', old)
    return Change(_patched(design.source, {'op': 'rename', 'from': old, 'to': new}),
                  f'Renamed {label(old)} to {label(new)}', new if old in design.steps else None)


def _point(design: Design, edit: dict) -> Change:
    """One point of a part for an assembly to attach things to: a new one ``at`` three numbers, or another place or name for one."""
    from engineering.language.syntax import ExportDecl
    if design.program.unit_kind not in ('part', 'solid'):
        raise EditError('Only a part of an assembly has points')
    header, at = list(design.program.header), {e.name: e for e in _points(design.program)}
    taken = design.names | {e.name for e in header if isinstance(e, ExportDecl)}
    if (name := edit.get('name')) is None:
        spot = edit['at']
        if not isinstance(spot, list) or len(spot) != 3 or not all(isinstance(v, (int, float)) and abs(v) < 1e6 for v in spot):
            raise EditError('Mirum could not read that place')
        n = 1
        while (name := f'point_{n}') in taken:
            n += 1
        new, what = [_as_written(design, float(v)) for v in spot], f'Added {label(name)}'
        k = len(header)
    else:
        if name not in at:
            raise EditError('That point is not in the part any more')
        k = header.index(at[name])
        if edit.get('drop') is True:
            return Change(_write(replace(design.program, header=(*header[:k], *header[k + 1:])), design.program.items), f'Deleted {label(name)}')
        new, what = [_text(v) for v in at[name].value.items], f'Changed {label(name)}'
        if 'to' in edit:
            old, name = name, _name_text(edit['to'], taken - {name})
            what = f'Renamed {label(old)} to {label(name)}'
        else:
            along = edit['along']
            if along not in (0, 1, 2) or isinstance(along, bool):
                raise EditError('Mirum could not read that change')
            new[along] = _amount_text(design, edit['text'], 'mm')
    from engineering.language.parser import parse_construction
    made = _points(parse_construction(f'language mirum "0.5";\npart a\n  export {name} = [{", ".join(new)}];\n{{ let x = 1 mm; }}\n'.encode()))[0]
    if k < len(header):
        made = replace(made, notes=header[k].notes)
    return Change(_write(replace(design.program, header=(*header[:k], made, *header[k + 1:])), design.program.items), what)


def _as_written(design: Design, value: float) -> str:
    """A coordinate that was pointed at, as the one size it is, or half of it, so that it moves with the size. A number when no
    size fits, or several do."""
    from engineering.language.syntax import Quantity
    if abs(value) < 1e-6:
        return '0 mm'
    known = {n: found[0] for n, let in design.lets.items() if isinstance(let.value, Quantity) and (found := design._value(let.value)) and found[1] == 'mm'}
    for part, text in ((1, '{}'), (2, '{} / 2')):
        fits = [n for n, v in known.items() if abs(v / part - value) < 1e-6]
        if fits:
            return text.format(fits[0]) if len(fits) == 1 else mm(round(value, 6))
    return mm(round(value, 6))


def _said(design: Solid, edit: dict) -> Change:
    """Who makes a bought part, or under what number."""
    from engineering.language.formatter import _value
    from engineering.language.syntax import Field, String
    what, text = edit['what'], edit['text']
    if what not in ('maker', 'number') or not isinstance(text, str):
        raise EditError('Mirum could not read that change')
    text = ' '.join(plain(text, 400).split())
    if len(text) > 200:
        raise EditError('Use up to 200 characters')
    items, at = list(design.program.items), next((k for k, i in enumerate(design.program.items) if isinstance(i, Field) and i.name == what), None)
    if not text:
        items = [i for k, i in enumerate(items) if k != at]
    else:
        from engineering.language.parser import parse_construction
        made = parse_construction(f'language mirum "0.7";\nsolid a {{\n  {what} = {_value(String(text, None))};\n}}\n'.encode()).items[0]
        items = [*items, made] if at is None else [replace(made, notes=i.notes) if k == at else i for k, i in enumerate(items)]
    return Change(_write(design.program, items), f'Changed the {what} of {label(design.program.design)}')


def _code(design: Design, edit: dict) -> Change:
    text = edit['text']
    if not isinstance(text, str):
        raise EditError('Mirum could not read that code')
    return Change(text.replace('\r\n', '\n').encode('utf-8', 'replace'), 'Changed the code')


# ---- taking steps away, and moving them

def _rewired(node, mapping: dict):
    """The syntax tree with whole-step references replaced: {old name: reference to use instead}."""
    from engineering.language.diagnostics import Span
    from engineering.language.syntax import Ref
    if isinstance(node, Ref):
        return mapping.get(node.parts[0], node) if len(node.parts) == 1 else node
    if isinstance(node, tuple):
        return tuple(_rewired(n, mapping) for n in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, Span):
        return replace(node, **{f.name: _rewired(getattr(node, f.name), mapping) for f in dataclasses.fields(node)
                                if f.name in ('fields', 'value', 'items', 'left', 'right', 'operand', 'inner', 'arg', 'target')})
    return node


def _delete(design: Design, edit: dict) -> Change:
    from engineering.language.syntax import NameDecl, StepDecl
    name = edit['name']
    if name in design.lets:
        if design._uses()[name]:
            raise EditError(f'{label(name)} is still used, so it cannot be deleted')
        return Change(_patched(design.source, {'op': 'remove', 'name': name}), f'Deleted {label(name)}')
    if name not in design.steps:
        raise EditError('That step is not in the design any more')
    what = f'Deleted {label(name)}'
    while design.steps[name].get('target') is None:  # the start of a body goes with what the body is for
        sketch = design.steps[name].kind == 'sketch'
        parent = design.parent(name if sketch else design.home(name))
        if sketch:
            if parent:
                raise EditError(f'{label(parent)} is made from this sketch. Delete {label(parent)} instead, or change the sketch')
            break
        if parent is None:
            raise EditError(f'Every other step builds on {label(name)}, so it cannot be deleted. Change it instead')
        name = parent
    target = design.steps[name].get('target')
    gone, after = {name}, [s for s in design.steps if s != name]
    if target:
        body = design.resolve(target.value)[0]
        todo = [s for s in design.inputs(name) if s != body]
        while todo:  # what only this step used goes with it
            s = todo.pop()
            if s not in gone and not any(s in design.inputs(o) for o in after if o not in gone):
                gone.add(s)
                todo += design.inputs(s)
        for s in after:
            if s not in gone and (lost := design.picks(s) & gone):
                raise EditError(f'{label(s)} uses edges or faces of {label(min(lost))}. Delete or change {label(s)} first')
    for export in design.program.header:
        if used := gone & {design.resolve(x)[0] for x in _refs(getattr(export, 'value', ()))}:
            raise EditError(f'The assembly places things by {label(export.name)}, which is on {label(min(used))}. Take that out of the '
                            'code of this part first')
    # an alias of the deleted step now names its body, and one of anything that went with it goes too
    items = [i for i in design.program.items if not (isinstance(i, StepDecl) and i.name in gone)
             and not (isinstance(i, NameDecl) and design.resolve(i.target)[0] in gone - ({name} if len(i.target.parts) == 1 else set()))]
    if target:
        items = [_rewired(i, {name: target.value}) for i in items]
    source = _write(design.program, items)
    return Change(_without_idle_sizes(source, design), what, design.resolve(target.value)[0] if target else None)


def _without_idle_sizes(source: bytes, before: Design) -> bytes:
    """Takes away the sizes that something still read before the deletion and nothing reads after it."""
    was = before._uses()
    while True:
        now = Design(source)
        uses = now._uses()
        idle = next((n for n in now.lets if not uses[n] and was.get(n)), None)
        if idle is None:
            return source
        source = _patched(source, {'op': 'remove', 'name': idle})


def _move(design: Design, edit: dict) -> Change:
    """Step ``name`` right after step ``after``, both of one body."""
    name, after = edit['name'], edit['after']
    if name not in design.steps or after not in design.steps:
        raise EditError('That step is not in the design any more')
    chain = design.chain(design.home(name))
    if after not in chain:
        raise EditError('A step can move only among the steps of its own body')
    if name == chain[0]:
        raise EditError(f'Every other step builds on {label(name)}, so it stays first')
    if name == after:
        return Change(design.source, '', name)
    order = [s for s in chain if s != name]
    order.insert(order.index(after) + 1, name)
    return Change(_reordered(design, chain, order), f'Moved {label(name)}', name)


def _reordered(design: Design, chain: list, order: list) -> bytes:
    """The design with the steps of one body in another order. Every step takes the body from the one before it, and
    each brings along what only it needs; anything else stays above whatever reads it."""
    from engineering.language.parser import parse_construction
    from engineering.language.syntax import AskDecl, LetDecl, NameDecl, RequireDecl, StepDecl
    end = chain[-1]
    ref = {s: _parsed(design, f'name x = {s};')[0].target for s in chain}
    items = []
    for i in design.program.items:
        if isinstance(i, StepDecl) and i.name in order and i.name != order[0]:
            before = ref[order[order.index(i.name) - 1]]
            i = replace(i, fields=tuple(replace(f, value=before) if f.name == 'target' else f for f in i.fields))
        elif order[-1] != end:  # what took the finished body in still does
            i = _rewired(i, {end: ref[order[-1]]})
        items.append(i)
    named = {i.name: i for i in items if isinstance(i, (AskDecl, LetDecl, NameDecl, StepDecl))}
    moved, brought = iter(order), set().union(*map(design.needs, order)) - set(order)  # these come along with their step
    wanted = [named[next(moved)] if isinstance(i, StepDecl) and i.name in order else i for i in items
              if not (isinstance(i, StepDecl) and i.name in brought)]
    out, done = [], set()

    def put(item):
        if id(item) in done:
            return
        done.add(id(item))
        for r in _refs(item):
            if r.parts[0] in named:
                put(named[r.parts[0]])
            elif r.parts[0] == 'require':
                put(next(x for x in items if isinstance(x, RequireDecl)))
        out.append(item)
    for item in wanted:
        put(item)
    source = _write(design.program, out)
    parse_construction(source)
    return source


# ---- new steps

@dataclass(frozen=True)
class _Spot:
    """Where a new feature goes: a point on a flat face, as the page picked it."""
    plane: str
    u: float
    v: float
    out: float  # how far along the plane's own direction the face is
    way: int  # 1 when the face looks along that direction, -1 when it looks the other way

    @property
    def point(self) -> tuple:
        p = [0.0, 0.0, 0.0]
        for (axis, sign), value in zip(FRAMES[self.plane], (self.u, self.v, self.out)):
            p[axis] = sign * value
        return tuple(p)


def _spot(edit: dict) -> _Spot:
    """From {'at': [x, y, z], 'normal': [x, y, z]} in part coordinates."""
    at, normal = ([float(v) for v in edit[key]] for key in ('at', 'normal'))
    if len(at) != 3 or len(normal) != 3 or not all(math.isfinite(v) and abs(v) < 1e6 for v in at + normal):
        raise EditError('Pick a spot on the part')
    axis = max(range(3), key=lambda k: abs(normal[k]))
    if abs(normal[axis]) < 0.9999 * math.hypot(*normal) or normal[axis] == 0:
        raise EditError('Pick a flat face that looks straight along X, Y or Z')
    plane = _ACROSS[axis]
    across, up, out = FRAMES[plane]
    # the face keeps its exact place; the spot on it goes to the nearest whole millimetre
    return _Spot(plane, round(at[across[0]]) * across[1], round(at[up[0]]) * up[1], round(at[axis] * out[1], 6),
                 1 if normal[axis] * out[1] > 0 else -1)


def _positive(edit: dict, key: str, otherwise: float) -> float:
    value = edit.get(key)
    return float(value) if isinstance(value, (int, float)) and 1e-3 < value < 1e6 else otherwise


def _add(design: Design, edit: dict) -> Change:
    kind = edit['kind']
    after = edit.get('after') or design.last
    if after not in design.steps or design.home(after) != design.last:
        raise EditError('Pick a step of the part itself to add after')
    if kind == 'pattern':
        return _add_pattern(design, edit)
    names = {'extrude': 'boss', 'loft': 'taper', 'sweep': 'tube', 'revolve': 'turned'}
    n = 1
    while any(x == f'{names.get(kind, kind)}_{n}' or x.startswith(f'{names.get(kind, kind)}_{n}_') for x in design.names):
        n += 1
    name = f'{names.get(kind, kind)}_{n}'
    size = nice(_positive(edit, 'size', 100.0) / 12)
    if kind in ('fillet', 'chamfer'):
        text = (f'{kind} {name} {{ target = {after}; edges = {_selectors(edit["edges"], "edges", design)}; '
                f'{"radius" if kind == "fillet" else "distance"} = {mm(nice(size / 3))}; }}')
        lets, steps = '', text
    elif kind == 'shell':
        lets = ''
        steps = (f'shell {name} {{ target = {after}; remove = {_selectors(edit["faces"], "faces", design)}; '
                 f'thickness = {mm(nice(size / 3))}; }}')
    else:
        lets, steps, operation = _shapes(kind, name, size, edit)
        steps += f'\nboolean {name} {{ operation = "{operation}"; target = {after}; tool = {name}_shape; }}'
    return Change(_inserted(design, after, name, lets, steps), f'Added {label(name)}', name)


def _inserted(design: Design, after: str, name: str, lets: str, steps: str) -> bytes:
    """New sizes at the top, new steps right after ``after``, and the step that took ``after`` in now takes ``name``."""
    items = _with_lets(design, _parsed(design, lets)) if lets else list(design.program.items)
    new = _parsed(design, steps)
    behind = next((s for s in design.steps if after in design.takes(s, 'target')), None)
    if behind is None:
        return _write(design.program, [*items, *new])
    ref = _parsed(design, f'name x = {name};')[0].target
    items = [replace(i, fields=tuple(replace(f, value=ref) if f.name == 'target' else f for f in i.fields))
             if i is design.steps[behind] else i for i in items]
    at = next(k for k, i in enumerate(items) if i is design.steps[after]) + 1
    return _write(design.program, [*items[:at], *new, *items[at:]])


def _shapes(kind: str, name: str, size: float, edit: dict) -> tuple[str, str, str]:
    """(sizes, steps, what is done with them) of a feature that starts from a sketch, at a first size that fits."""
    if kind == 'revolve':
        top = float(edit.get('top', 0.0))
        if not math.isfinite(top) or abs(top) > 1e6:
            raise EditError('Mirum could not read that change')
        return '', (f'sketch {name}_sketch {{ plane = "XZ"; offset = 0 mm; profile = [["start", 0 mm, {mm(top - size)}], '
                    f'["line", "u", {mm(2 * size)}, "horizontal"], ["line", "vertical", "v", {mm(top + size)}], '
                    f'["line", "u", 0 mm, "horizontal"], ["close"]]; }}\n'
                    f'revolve {name}_shape {{ profile = {name}_sketch; axis = "Z"; angle = 360 deg; }}'), 'union'
    spot = _spot(edit)
    u, v, half = spot.u, spot.v, size
    deep = f'{name}_depth' if kind in ('cut', 'hole') else f'{name}_height'
    inward = kind in ('cut', 'hole')
    # an extrude only goes along the plane's own direction, so where the sketch lies depends on where the face looks
    behind = (spot.way > 0) == inward
    offset = f'{mm(spot.out)} - {deep}' if behind else mm(spot.out)
    box = (f'[["start", {mm(u - half)}, {mm(v - half)}], ["line", "du", {mm(2 * half)}, "horizontal"], '
           f'["line", "vertical", "dv", {mm(2 * half)}], ["line", "du", {mm(-2 * half)}, "horizontal"], ["close"]]')
    if kind in ('extrude', 'cut'):
        lets = f'let {deep} = {mm(size)};'
        return lets, (f'sketch {name}_sketch {{ plane = "{spot.plane}"; offset = {offset}; profile = {box}; }}\n'
                      f'extrude {name}_shape {{ profile = {name}_sketch; distance = {deep}; }}'), 'subtract' if inward else 'union'
    if kind == 'hole':
        through = _positive(edit, 'through', size)
        lets = f'let {name}_diameter = {mm(size)};\nlet {deep} = {mm(through)};'
        return lets, (f'sketch {name}_sketch {{ plane = "{spot.plane}"; offset = {offset}; '
                      f'profile = [["circle", {mm(u)}, {mm(v)}, {name}_diameter / 2]]; }}\n'
                      f'extrude {name}_shape {{ profile = {name}_sketch; distance = {deep}; }}'), 'subtract'
    if kind == 'loft':
        lets = f'let {deep} = {mm(2 * size)};'
        first, second = (offset, mm(spot.out)) if behind else (offset, f'{mm(spot.out)} + {deep}')
        wide, narrow = (half / 2, half) if behind else (half, half / 2)
        return lets, (f'sketch {name}_sketch {{ plane = "{spot.plane}"; offset = {first}; profile = [["circle", {mm(u)}, {mm(v)}, {mm(wide)}]]; }}\n'
                      f'sketch {name}_end {{ plane = "{spot.plane}"; offset = {second}; profile = [["circle", {mm(u)}, {mm(v)}, {mm(narrow)}]]; }}\n'
                      f'loft {name}_shape {{ profiles = [{name}_sketch, {name}_end]; mode = "ruled"; }}'), 'union'
    if kind == 'sweep':
        return '', _tube(name, spot, size), 'union'
    raise EditError('Mirum does not know that kind of step')


def _tube(name: str, spot: _Spot, size: float) -> str:
    """A round tube that leaves the face straight and turns a quarter: a path to change into the one that is wanted."""
    out_axis, sign = FRAMES[spot.plane][2]
    out = [0.0, 0.0, 0.0]
    out[out_axis] = float(sign * spot.way)
    side_axis = next(a for a, _ in (FRAMES[spot.plane][0], FRAMES[spot.plane][1]))
    side = [1.0 if k == side_axis else 0.0 for k in range(3)]
    plane = next(p for p, (a, b, _) in FRAMES.items() if {a[0], b[0]} == {out_axis, side_axis})
    across, up, normal = FRAMES[plane]
    start, bend = spot.point, 2 * size

    def flat(p):
        return across[1] * p[across[0]], up[1] * p[up[0]]
    (a, b), (ou, ov), (su, sv) = flat(start), flat(out), flat(side)
    root = math.sqrt(0.5)
    via = [bend * ((1 - root) * s + root * o) for s, o in ((su, ou), (sv, ov))]
    end = [bend * (s + o) for s, o in ((su, ou), (sv, ov))]
    straight = ', '.join(['"du"', mm(size * ou), '"dv"', mm(size * ov)])
    return (f'sketch {name}_sketch {{ plane = "{spot.plane}"; offset = {mm(spot.out)}; profile = [["circle", {mm(spot.u)}, {mm(spot.v)}, {mm(size / 2)}]]; }}\n'
            f'sketch {name}_path {{ plane = "{plane}"; offset = {mm(normal[1] * start[normal[0]])}; profile = [["start", {mm(a)}, {mm(b)}], '
            f'["line", {straight}], ["arc", "via", {mm(via[0])}, {mm(via[1])}, "du", {mm(end[0])}, "dv", {mm(end[1])}]]; }}\n'
            f'sweep {name}_shape {{ profile = {name}_sketch; path = {name}_path; }}')


def _add_pattern(design: Design, edit: dict) -> Change:
    """Copies of what a join or a cut works with: more holes, more ribs."""
    name = edit.get('of')
    if name not in design.steps:
        raise EditError('Pick the step to repeat first, such as a hole')
    while design.steps[name].kind != 'boolean':
        name = design.parent(design.home(name))
        if name is None:
            raise EditError('Only something that is joined to the part or cut from it can be repeated. Pick a hole, a cut or a boss')
    tool = design.takes(name, 'tool')[0]
    if design.steps[tool].kind == 'pattern':
        raise EditError(f'{label(name)} is repeated already. Change the number of copies in {label(tool)}')
    made, n = f'{name}_pattern'[:60], 1
    while made in design.names:
        n += 1
        made = f'{name}_pattern'[:60] + f'_{n}'
    spacing = nice(_positive(edit, 'size', 100.0) / 6)
    new = _parsed(design, f'pattern {made} {{ target = {tool}; arrangement = "linear"; count = 2; direction = "X"; spacing = {mm(spacing)}; }}')
    ref = _parsed(design, f'name x = {made};')[0].target
    items = []
    for i in design.program.items:
        if i is design.steps[name]:
            items += new
            i = replace(i, fields=tuple(replace(f, value=ref) if f.name == 'tool' else f for f in i.fields))
        items.append(i)
    return Change(_write(design.program, items), f'Repeated {label(name)}', made)


_EDITS = {'set': _set, 'outline': _outline, 'size': _size, 'new size': _new_size, 'rename': _rename, 'point': _point, 'code': _code,
          'delete': _delete, 'move': _move, 'add': _add}
_BOUGHT_EDITS = {'size': _size, 'new size': _new_size, 'rename': _rename, 'point': _point, 'code': _code, 'said': _said, 'delete': _delete}
