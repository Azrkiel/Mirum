"""Reverie 0.5 (U3): assembly units (LANGUAGE-0.5.md sections 3 to 9).

An assembly places imported parts and assemblies by exact rigid transforms, in arrays or one at a time, exports
transformed points and faces of its placements, and states clearance and interference checks. It builds no
geometry of its own. ``compile_assembly`` lowers a parsed assembly to its record (``mirum_assembly_ir_v0_1``),
its interface and their hashes; it never expands an array.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import permutations, product

from .diagnostics import Span, make, snippet
from .kinds import _dec
from .syntax import CheckDecl, ExportDecl, ImportDecl, JointDecl, LetDecl, ListV2, PlaceDecl, Ref, String

__all__ = ['ASSEMBLY_RECORD_VERSION', 'CompiledAssembly', 'compile_assembly', 'ORIENTATIONS', 'MAX_ARRAY',
           'MAX_LEAVES', 'apply', 'matrix_of']

ASSEMBLY_RECORD_VERSION = 'mirum_assembly_ir_v0_1'
ASSEMBLY_RECORD_VERSION_V0_7 = 'mirum_assembly_ir_v0_2'  # with joints
MAX_JOINTS = 32  # proposed, LANGUAGE-0.7.md section 2
MAX_CHECKED_JOINTS = 6  # proposed, LANGUAGE-0.7.md section 3
MAX_SLIDE = 10_000  # mm; proposed, LANGUAGE-0.7.md section 2
MAX_ARRAY = 1_000_000  # proposed, approved with LANGUAGE-0.5.md section 5
MAX_LEAVES = 100_000_000  # proposed, approved with LANGUAGE-0.5.md section 9
MAX_TURNS = 3
WORK = 10  # per import, place, array, export and check (section 9)
AXIS = {'X': 0, 'Y': 1, 'Z': 2}


def _rotations() -> list[tuple]:
    """The 24 rotation matrices that map the axes onto signed axes, in a fixed order (sorted by their rows)."""
    out = []
    for perm in permutations(range(3)):
        for signs in product((1, -1), repeat=3):
            m = tuple(tuple(signs[i] if j == perm[i] else 0 for j in range(3)) for i in range(3))
            det = (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
                   + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
            if det == 1:
                out.append(m)
    return sorted(out, reverse=True)


ORIENTATIONS = _rotations()  # index 0 is the identity
_INDEX = {m: i for i, m in enumerate(ORIENTATIONS)}


def _quarter(axis: str, quarters: int) -> tuple:
    """The exact rotation by ``quarters`` x 90 deg about a world axis (right-handed)."""
    c, s = ((1, 0), (0, 1), (-1, 0), (0, -1))[quarters % 4]
    a = AXIS[axis]
    m = [[1 if i == j else 0 for j in range(3)] for i in range(3)]
    i, j = (a + 1) % 3, (a + 2) % 3
    m[i][i], m[i][j], m[j][i], m[j][j] = c, -s, s, c
    return tuple(tuple(r) for r in m)


def _mul(a, b) -> tuple:
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))


def apply(m, x) -> tuple:
    return tuple(sum(m[i][k] * x[k] for k in range(3)) for i in range(3))


def matrix_of(transform: dict):
    """The exact rotation matrix of a canonical transform, or None when its turn is not quarter turns."""
    if 'orientation' in transform:
        return ORIENTATIONS[transform['orientation']]
    return None


@dataclass
class _Placement:
    name: str
    kind: str  # 'place' | 'array'
    child: object  # ImportedPart
    rotation: tuple | None  # exact matrix, or None for other angles
    move: tuple  # exact Fractions
    record: dict
    leaves: int
    span: Span = field(repr=False)


@dataclass
class _Design:  # the part of a ProgramIR an assembly has: its name
    design: str


@dataclass(frozen=True)
class CompiledAssembly:
    """What units.py and the certificate need of a compiled assembly (the counterpart of CompiledConstruction)."""
    record: dict
    ir_bytes: bytes
    ir_sha256: str
    interface: dict
    interface_sha256: str
    exports: tuple
    imports: tuple
    obligations: tuple
    work_units: int
    ir: _Design
    unit_kind: str = 'assembly'
    leaves: int = 0


def _canonical(record) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')


class _Assembly:
    def __init__(self, program, source: bytes, source_id, deadline, imports):
        from .lower_construct import _Compiler
        self.program = program
        self.source = source
        self.source_id = source_id
        self.values = _Compiler(program, source, source_id, deadline)  # lets and 0.3 arithmetic, as in a design
        self.import_fn = imports
        self.children: dict = {}  # import name -> ImportedPart
        self.child_decl: dict = {}
        self.placed: dict[str, _Placement] = {}
        self.exports: list = []
        self.internal: list = []
        self.checks: list = []
        self.obligations: list = []
        self.leaves = 0
        self.joints: dict = {}  # 0.7: name -> its record
        self.joint_decl: dict = {}
        self.named_by: dict = {}  # item -> the joint that names it
        self.holds_on: dict = {}  # item -> the placements it is attached to or seated on
        self.moved_by: dict = {}  # item -> the joint that moves it, once the joints are read

    # ------------------------------------------------------------ helpers
    def err(self, code, span, message, field_name=None):
        return make(code, span, message, field_name=field_name)

    def cost(self, span):
        self.values._cost(WORK, span)

    def exact(self, node, dim: str, what: str) -> Fraction:
        from .lower_construct import DIMENSION_VECTORS
        val = self.values._evaluate(node)
        if tuple(val.dims) != DIMENSION_VECTORS[dim]:
            raise self.err('MEL-C010', node.span, f'{what} needs a {dim}')
        if not isinstance(val.exact, Fraction):
            raise self.err('MEL-C034', node.span, f'{what} is not an exact decimal')
        try:
            _dec(val.exact)
        except ValueError:
            raise self.err('MEL-C034', node.span, f'{what} is not an exact decimal') from None
        return val.exact

    def count(self, node, what: str, low: int, high: int) -> int:
        val = self.exact(node, 'dimensionless', what)
        if val.denominator != 1 or not low <= val <= high:
            raise self.err('MEL-R011' if val > high and val.denominator == 1 else 'MEL-C012', node.span,
                           f'{what} must be a whole number from {low:,} to {high:,}')
        return int(val)

    def triple(self, node, what: str) -> tuple:
        if not isinstance(node, ListV2) or len(node.items) != 3:
            raise self.err('MEL-C009', _span(node), f'{what} is three lengths [x, y, z]')
        return tuple(self.exact(n, 'length', what) for n in node.items)

    # ------------------------------------------------------------ program
    def run(self) -> CompiledAssembly:
        from .lower_construct import COMPILER_VERSION_V0_5, COMPILER_VERSION_V0_7, _design_ok
        p = self.program
        if p.components:
            raise self.err('MEL-C035', p.components[0].span, 'an assembly declares no components: it builds no '
                           'geometry of its own')
        if not _design_ok(p.design):
            raise self.err('MEL-S010', p.design_span, 'assembly name must be lower case: a letter, then letters, '
                           'digits or _ (at most 64)')
        phase = 0
        order = {ImportDecl: 0, LetDecl: 1, PlaceDecl: 1, JointDecl: 2, ExportDecl: 3, CheckDecl: 4}
        for item in p.items:
            self.values._check(item.span)
            rank = order.get(type(item))
            if rank is None:
                raise self.err('MEL-C035', item.span, 'an assembly holds imports, lets, place and array items, '
                               'exports and checks only: it builds no geometry of its own')
            if rank < phase and not isinstance(item, LetDecl):
                raise self.err('MEL-C035', item.span, 'in an assembly, imports come first, then place and array '
                               'items, then exports, then checks' if p.version == '0.5' else 'in an assembly, imports come first, then '
                               'place and array items, then joints, then exports, then checks')
            if rank > 2 and phase <= 2:
                self.settle_joints()
            phase = max(phase, rank) if not isinstance(item, LetDecl) else phase
            if isinstance(item, ImportDecl):
                self.import_(item)
            elif isinstance(item, LetDecl):
                self.values._let(item)
            elif isinstance(item, PlaceDecl):
                self.place(item)
            elif isinstance(item, JointDecl):
                self.joint(item)
            elif isinstance(item, ExportDecl):
                self.export(item)
            else:
                self.check(item)
        if not self.placed:
            raise self.err('MEL-C035', p.design_span, 'an assembly places at least one part or assembly')
        if phase <= 2:
            self.settle_joints()
        v7 = p.version == '0.7'
        interface = {'assembly': p.design, 'exports': self.exports, 'checks': [c['text'] for c in self.checks],
                     'leaves': self.leaves}
        iface_sha = hashlib.sha256(_canonical(interface)).hexdigest()
        imports = tuple({'name': n, 'unit': c.unit, 'content_sha256': c.content_sha256,
                         'interface_sha256': c.interface_sha256} for n, c in self.children.items())
        record = {
            'schema_version': ASSEMBLY_RECORD_VERSION_V0_7 if v7 else ASSEMBLY_RECORD_VERSION, 'language_version': p.version,
            'compiler_version': COMPILER_VERSION_V0_7 if v7 else COMPILER_VERSION_V0_5, 'assembly': p.design, 'children': list(imports),
            'placements': [pl.record for pl in self.placed.values() if pl.kind == 'place'],
            'arrays': [pl.record for pl in self.placed.values() if pl.kind == 'array'],
            'exports': self.internal, 'checks': [{k: v for k, v in c.items() if k != 'span'} for c in self.checks],
            'leaves': self.leaves, 'interface_sha256': iface_sha,
            'provenance': {'kind': 'language', 'source_sha256': hashlib.sha256(self.source).hexdigest(),
                           **({'source_id': self.source_id} if self.source_id is not None else {})},
        }
        if v7:
            record['joints'] = list(self.joints.values())
        data = _canonical(record)
        return CompiledAssembly(record, data, hashlib.sha256(data).hexdigest(), interface, iface_sha,
                                tuple(self.internal), imports, tuple(self.obligations), self.values.work,
                                _Design(p.design), leaves=self.leaves)

    # ------------------------------------------------------------ joints (0.7)
    def joint(self, item: JointDecl) -> None:
        self.cost(item.span)
        if item.name in self.children or item.name in self.placed or item.name in self.values.symbols or item.name in self.joints:
            raise self.err('MEL-C005', item.name_span, f'{snippet(item.name)!r} is already defined')
        if item.motion not in ('hinge', 'slide'):
            raise self.err('MEL-C041', item.kind_span, f'a joint is a hinge or a slide, not {snippet(item.motion)!r}')
        if len(self.joints) >= MAX_JOINTS:
            raise self.err('MEL-C041', item.span, f'an assembly has at most {MAX_JOINTS} joints')
        hinge = item.motion == 'hinge'
        allowed = ('moves', 'axis', 'through', 'from', 'to', 'at', 'on') if hinge else ('moves', 'axis', 'from', 'to', 'at', 'on')
        fields: dict = {}
        for f in item.fields:
            if f.name not in allowed:
                raise self.err('MEL-C003', f.name_span, f'a {item.motion} takes ' + ', '.join(allowed), f.name)
            if f.name in fields:
                raise self.err('MEL-C005', f.name_span, f'{f.name} is set twice', f.name)
            fields[f.name] = f
        for want in allowed[:-2]:
            if want not in fields:
                raise self.err('MEL-C004', item.name_span, f'a {item.motion} needs {want}', want)
        moves = fields['moves'].value
        if not (isinstance(moves, ListV2) and moves.items and all(isinstance(r, Ref) and len(r.parts) == 1 for r in moves.items)):
            raise self.err('MEL-C009', _span(moves), 'moves is a list of placed items, such as [lid, screws]', 'moves')
        for r in moves.items:
            if r.parts[0] not in self.placed:
                raise self.err('MEL-C006', r.span, f'{snippet(r.parts[0])!r} is not a place or array of this assembly')
            if (other := self.named_by.get(r.parts[0])) is not None:
                raise self.err('MEL-C041', r.span, f'{r.parts[0]} is moved by {other} already; an item belongs to one joint')
            self.named_by[r.parts[0]] = item.name
        axis = fields['axis'].value
        if not (isinstance(axis, String) and axis.value in AXIS):
            raise self.err('MEL-C009', _span(axis), 'axis is "X", "Y" or "Z"', 'axis')
        rec = {'name': item.name, 'kind': item.motion, 'axis': axis.value}
        rides = None
        if hinge:
            v = fields['through'].value
            if isinstance(v, Ref) and len(v.parts) == 2:
                q = self.other(v)
                p = _point(self.export_of(q.child, v.parts[1], v.span, 'point'))
                rec['through'] = [_dec(a + b) for a, b in zip(apply(q.rotation, p), q.move)]
                rides = v.parts[0]
            elif isinstance(v, ListV2):
                rec['through'] = [_dec(x) for x in self.triple(v, 'through')]
            else:
                raise self.err('MEL-C009', _span(v), 'through is a point of a placement, such as case.hinge_line, or three lengths', 'through')
        dim, most = ('angle', 360) if hinge else ('length', MAX_SLIDE)
        unit = 'deg' if hinge else 'mm'
        span_ = {}
        for k in ('from', 'to', 'at'):
            if k in fields:
                span_[k] = self.exact(fields[k].value, dim, k)
                if abs(span_[k]) > most:
                    raise self.err('MEL-C012', _span(fields[k].value), f'{k} is between -{most:,} and {most:,} {unit}', k)
        low, high = span_['from'], span_['to']
        if low >= high or hinge and high - low > 360:
            raise self.err('MEL-C041', _span(fields['to'].value), 'a joint goes from the smaller to the larger value'
                           + (', and at most once around' if hinge else ''), 'to')
        at = span_.get('at', min(max(Fraction(0), low), high))
        if not low <= at <= high:
            raise self.err('MEL-C041', _span(fields['at'].value), 'at is not between from and to', 'at')
        rec.update({'from': _dec(low), 'to': _dec(high), 'at': _dec(at)})
        if 'on' in fields:
            v = fields['on'].value
            if not (isinstance(v, Ref) and len(v.parts) == 1):
                raise self.err('MEL-C009', _span(v), 'on is a placed item', 'on')
            if v.parts[0] not in self.placed:
                raise self.err('MEL-C006', v.span, f'{snippet(v.parts[0])!r} is not a place or array of this assembly')
            rides = v.parts[0]
        self.joints[item.name] = rec
        self.joint_decl[item.name] = (item, fields, rides)

    def settle_joints(self) -> None:
        """Which joint moves each item, and which joint each joint rides on."""
        if not self.joints:
            return
        for name, pl in self.placed.items():  # what an item is attached to always stands above it
            if name in self.named_by:
                self.moved_by[name] = self.named_by[name]
                continue
            held = {self.moved_by.get(q) for q in self.holds_on[name]}
            if len(held) > 1:
                raise self.err('MEL-C041', pl.span, f'{name} is attached to two things that do not move together')
            if held and (j := held.pop()) is not None:
                self.moved_by[name] = j
        for name, (item, fields, rides) in self.joint_decl.items():
            above = self.moved_by.get(rides) if rides is not None else None
            if above == name:
                if 'on' in fields:
                    raise self.err('MEL-C041', _span(fields['on'].value), f'{name} moves {rides}, so it cannot ride on it', 'on')
                above = None  # the hinge line may be a point of what turns: it stays where it is
            self.joints[name]['on'] = above
        for name, (item, _, _) in self.joint_decl.items():
            chain, j = {name}, self.joints[name]['on']
            while j is not None:
                if j in chain:
                    raise self.err('MEL-C041', item.name_span, f'{name} and {j} ride on each other')
                chain.add(j)
                j = self.joints[j]['on']
            for r in self.joint_decl[name][1]['moves'].value.items:
                for q in self.holds_on[r.parts[0]]:
                    if (by := self.moved_by.get(q)) is not None and by not in chain:
                        raise self.err('MEL-C041', r.span, f'{r.parts[0]} is attached to {q}, which {by} moves, so {name} '
                                       f'would pull them apart; add on = {q}')
            self.joints[name]['moves'] = [n for n in self.placed if self.moved_by.get(n) == name]

    # ------------------------------------------------------------ items
    def import_(self, item: ImportDecl) -> None:
        from .lower_construct import _HASH
        self.cost(item.span)
        if item.target_kind != 'hash':
            raise self.err('MEL-C029', item.target_span, f'an import names a content hash, sha256:<64 hex digits>, '
                           f'not {"a path or URL" if item.target_kind == "string" else "a bare name"}')
        if not _HASH.fullmatch(item.target):
            raise self.err('MEL-C029', item.target_span, 'a content hash is sha256: and 64 lower-case hex digits')
        if item.name in self.children or item.name in self.values.symbols:
            raise self.err('MEL-C005', item.name_span, f'{snippet(item.name)!r} is already defined')
        if self.import_fn is None:
            raise self.err('MEL-C028', item.target_span, f'no store entry for {item.target[:19]}...')
        child = self.import_fn(item)
        if (child.unit == 'assembly') != (item.unit == 'assembly'):
            if item.unit == 'part':
                raise self.err('MEL-C032', item.target_span, f'{item.target[:19]}... is an assembly; import it '
                               'with use assembly')
            raise self.err('MEL-C035', item.target_span, f'{item.target[:19]}... is a part, not an assembly; '
                           'import it with use part')
        self.children[item.name] = child
        self.child_decl[item.name] = item

    def place(self, item: PlaceDecl) -> None:
        self.cost(item.span)
        if item.name in self.children or item.name in self.placed or item.name in self.values.symbols:
            raise self.err('MEL-C005', item.name_span, f'{snippet(item.name)!r} is already defined')
        child = self.children.get(item.child)
        if child is None:
            raise self.err('MEL-C006', item.child_span, f'{snippet(item.child)!r} is not an import of this assembly')
        fields: dict = {}
        allowed = ('turn', 'move', 'attach', 'seat') if item.kind == 'place' else ('turn', 'move', 'grid', 'ring', 'at')
        for f in item.fields:
            if f.name not in allowed:
                raise self.err('MEL-C003', f.name_span, f'{item.kind} takes ' + ', '.join(allowed), f.name)
            if f.name in fields:
                raise self.err('MEL-C005', f.name_span, f'{f.name} is set twice', f.name)
            fields[f.name] = f
        turn, rotation = self.turn(fields.get('turn'))
        if 'attach' in fields and 'move' in fields:
            raise self.err('MEL-C034', fields['attach'].name_span, 'attach solves the translation: give attach or '
                           'move, not both', 'attach')
        move = self.triple(fields['move'].value, 'move') if 'move' in fields else (Fraction(0),) * 3
        if 'attach' in fields:
            move = self.attach(fields['attach'], child, rotation)
        transform = self.canonical(turn, rotation, move)
        leaves = child.leaves
        record = {'name': item.name, 'child': item.child, 'transform': transform}
        if item.kind == 'array':
            patterns = [n for n in ('grid', 'ring', 'at') if n in fields]
            if len(patterns) != 1:
                raise self.err('MEL-C004' if not patterns else 'MEL-C003',
                               item.name_span if not patterns else fields[patterns[1]].name_span,
                               'an array takes exactly one pattern: grid, ring or at')
            pattern, count = self.pattern(patterns[0], fields[patterns[0]])
            if count > MAX_ARRAY:
                raise self.err('MEL-R011', fields[patterns[0]].span, f'the array has {count:,} elements; at most '
                               f'{MAX_ARRAY:,}')
            record.update(pattern=pattern, count=count)
            leaves *= count
        if 'seat' in fields:
            self.seat(fields['seat'], item, child, rotation, move)
        self.holds_on[item.name] = [fields[k].value.items[1].parts[0] for k in ('attach', 'seat') if k in fields]
        self.leaves += leaves
        if self.leaves > MAX_LEAVES:
            raise self.err('MEL-R011', item.span, f'the model holds more than {MAX_LEAVES:,} leaf placements')
        self.placed[item.name] = _Placement(item.name, item.kind, child, rotation, move, record, leaves, item.span)

    def turn(self, f):
        """(the normalized turn list, its exact matrix or None)."""
        if f is None:
            return [], ORIENTATIONS[0]
        v = f.value
        if not isinstance(v, ListV2) or not 1 <= len(v.items) <= MAX_TURNS:
            raise self.err('MEL-C009', _span(v), f'turn is a list of 1 to {MAX_TURNS} rotations [axis, angle]',
                           'turn')
        out: list = []
        for entry in v.items:
            if not (isinstance(entry, ListV2) and len(entry.items) == 2 and isinstance(entry.items[0], String)
                    and entry.items[0].value in AXIS):
                raise self.err('MEL-C009', _span(entry), 'a rotation is ["X" | "Y" | "Z", angle]', 'turn')
            angle = self.exact(entry.items[1], 'angle', 'a rotation angle') % 360
            axis = entry.items[0].value
            if out and out[-1][0] == axis:
                out[-1] = (axis, (out[-1][1] + angle) % 360)
            else:
                out.append((axis, angle))
            out = [r for r in out if r[1] != 0]
        if all(a % 90 == 0 for _, a in out):
            m = ORIENTATIONS[0]
            for axis, a in out:
                m = _mul(_quarter(axis, int(a // 90)), m)
            return out, m
        return out, None

    def canonical(self, turn, rotation, move) -> dict:
        t = {'orientation': _INDEX[rotation]} if rotation is not None else \
            {'turn': [[a, _dec(x)] for a, x in turn]}
        t['move'] = [_dec(x) for x in move]
        return t

    def export_of(self, child, name: str, span: Span, want: str):
        entry = child.exports.get(name)
        if entry is None:
            raise self.err('MEL-C031', span, f'{snippet(name)!r} is not an export of {child.name!r}')
        if want == 'point' and entry['kind'] != 'point':
            raise self.err('MEL-C033', span, f'{child.name}.{name} is not a point; attach joins exported points')
        if want == 'face':
            geometry = entry.get('geometry')
            if entry.get('type', 'face') != 'face' or geometry is None or 'surface' not in geometry:
                raise self.err('MEL-C033', span, f'{child.name}.{name} has no recorded face kind; a seat takes '
                               'planar faces of 0.5 units')
            if geometry['surface'] != 'planar' or 'plane' not in geometry:
                raise self.err('MEL-C033', span, f'{child.name}.{name} is a {geometry["surface"]} face'
                               + (' without an exact plane' if geometry['surface'] == 'planar' else '')
                               + '; a seat takes planar faces with an exact plane')
        return entry

    def ref_pair(self, f, what: str):
        v = f.value
        if not (isinstance(v, ListV2) and len(v.items) == 2 and all(isinstance(x, Ref) for x in v.items)
                and len(v.items[0].parts) == 1 and len(v.items[1].parts) == 2):
            raise self.err('MEL-C009', _span(v), f'{what} is [export, placement.export]', what)
        return v.items

    def other(self, ref: Ref) -> _Placement:
        pl = self.placed.get(ref.parts[0])
        if pl is None:
            raise self.err('MEL-C031', ref.span, f'{snippet(ref.parts[0])!r} is not a placement above this one')
        if pl.kind != 'place':
            raise self.err('MEL-C035', ref.span, f'{ref.parts[0]} is an array; name one placement (an array element '
                           'cannot be named in 0.5)')
        if pl.rotation is None:
            raise self.err('MEL-C034', ref.span, f'{ref.parts[0]} is turned by an angle that is not a quarter turn, '
                           'so its points are not exact')
        return pl

    def attach(self, f, child, rotation) -> tuple:
        mine, theirs = self.ref_pair(f, 'attach')
        if rotation is None:
            raise self.err('MEL-C034', f.name_span, 'attach needs a turn of quarter turns, so the position is exact',
                           'attach')
        p = _point(self.export_of(child, mine.parts[0], mine.span, 'point'))
        q = self.other(theirs)
        r = _point(self.export_of(q.child, theirs.parts[1], theirs.span, 'point'))
        target = tuple(a + b for a, b in zip(apply(q.rotation, r), q.move))
        here = apply(rotation, p)
        move = tuple(a - b for a, b in zip(target, here))
        self.obligations.append({'id': f'attach.{len(self.obligations) + 1}', 'span': f.span, 'kind': 'attach',
                                 'holds': True, 'value': [_dec(x) for x in target]})
        return move

    def seat(self, f, item, child, rotation, move) -> None:
        mine, theirs = self.ref_pair(f, 'seat')
        if rotation is None:
            raise self.err('MEL-C034', f.name_span, 'seat needs a turn of quarter turns, so the faces are exact',
                           'seat')
        a = _plane(self.export_of(child, mine.parts[0], mine.span, 'face'))
        q = self.other(theirs)
        b = _plane(self.export_of(q.child, theirs.parts[1], theirs.span, 'face'))
        pa, na = tuple(x + t for x, t in zip(apply(rotation, a[0]), move)), apply(rotation, a[1])
        pb, nb = tuple(x + t for x, t in zip(apply(q.rotation, b[0]), q.move)), apply(q.rotation, b[1])
        cross = (na[1] * nb[2] - na[2] * nb[1], na[2] * nb[0] - na[0] * nb[2], na[0] * nb[1] - na[1] * nb[0])
        opposed = cross == (0, 0, 0) and sum(x * y for x, y in zip(na, nb)) < 0
        coplanar = sum((x - y) * n for x, y, n in zip(pa, pb, nb)) == 0
        if not (opposed and coplanar):
            raise self.err('MEL-C034', f.span, f'{item.name}.{mine.parts[0]} (point {_pt(pa)}, normal {_pt(na)}) and '
                           f'{theirs.text} (point {_pt(pb)}, normal {_pt(nb)}) are not '
                           + ('coplanar' if opposed else 'opposed') + ', so the seat does not hold', 'seat')
        self.obligations.append({'id': f'seat.{item.name}', 'span': f.span, 'kind': 'seat', 'holds': True,
                                 'value': [_pt(pa), _pt(na)]})

    def pattern(self, name: str, f):
        v = f.value
        if name == 'grid':
            if not isinstance(v, ListV2) or not 1 <= len(v.items) <= 3:
                raise self.err('MEL-C009', _span(v), 'grid is 1 to 3 rows [dx, dy, dz, n]', name)
            rows, count = [], 1
            for row in v.items:
                if not isinstance(row, ListV2) or len(row.items) != 4:
                    raise self.err('MEL-C009', _span(row), 'a grid row is [dx, dy, dz, n]', name)
                step = [self.exact(x, 'length', 'a grid step') for x in row.items[:3]]
                n = self.count(row.items[3], 'a grid count', 1, MAX_ARRAY)
                rows.append([*(_dec(x) for x in step), n])
                count *= n
            return {'grid': rows}, count
        if name == 'ring':
            if not (isinstance(v, ListV2) and len(v.items) == 3 and isinstance(v.items[0], String)
                    and v.items[0].value in AXIS):
                raise self.err('MEL-C009', _span(v), 'ring is [axis, step angle, n]', name)
            step = self.exact(v.items[1], 'angle', 'a ring step')
            n = self.count(v.items[2], 'a ring count', 1, MAX_ARRAY)
            if not step > 0 or step * n > 360:
                raise self.err('MEL-C012', v.items[1].span, 'a ring step is > 0 deg and n x step <= 360 deg', name)
            return {'ring': [v.items[0].value, _dec(step), n]}, n
        if not isinstance(v, ListV2) or not v.items:
            raise self.err('MEL-C009', _span(v), 'at is a list of translations [[x, y, z], ...]', name)
        if len(v.items) > MAX_ARRAY:
            raise self.err('MEL-R011', v.span, f'the array has more than {MAX_ARRAY:,} elements')
        return {'at': [[_dec(x) for x in self.triple(t, 'a translation')] for t in v.items]}, len(v.items)

    def export(self, item: ExportDecl) -> None:
        self.cost(item.span)
        v = item.value
        if item.name in {e['name'] for e in self.exports}:
            raise self.err('MEL-C005', item.name_span, f'export {item.name!r} is declared twice')
        if not (isinstance(v, Ref) and len(v.parts) == 2):
            raise self.err('MEL-C009', _span(v), 'an assembly exports a placement\'s export: placement.export')
        q = self.other(v)
        if (by := self.moved_by.get(q.name)) is not None:
            raise self.err('MEL-C041', v.span, f'{q.name} is moved by {by}, so its points have no fixed place to export')
        entry = q.child.exports.get(v.parts[1])
        if entry is None:
            raise self.err('MEL-C031', v.span, f'{snippet(v.parts[1])!r} is not an export of {q.child.name!r}')
        if entry['kind'] == 'point':
            pt = tuple(a + b for a, b in zip(apply(q.rotation, _point(entry)), q.move))
            out = {'name': item.name, 'kind': 'point', 'point': [_dec(x) for x in pt]}
        else:
            geometry = dict(entry.get('geometry') or {})
            if 'plane' in geometry:
                p0, n0 = _plane(entry)
                pt = tuple(a + b for a, b in zip(apply(q.rotation, p0), q.move))
                geometry['plane'] = {'point': [_dec(x) for x in pt], 'normal': [_dec(x) for x in apply(q.rotation, n0)]}
            out = {'name': item.name, 'kind': 'face' if entry.get('type', 'face') == 'face' else entry.get('type'),
                   'geometry': geometry}
        self.exports.append(out)
        self.internal.append({'name': item.name, 'placement': q.name, 'export': v.parts[1]})

    def check(self, item: CheckDecl) -> None:
        from .formatter import check_text
        self.cost(item.span)
        n = len(self.checks) + 1
        rec = {'id': f'check.{n}', 'kind': item.check, 'text': check_text(item), 'span': item.span}
        if item.check == 'clearance':
            if not 1 <= len(item.subjects) <= 2:
                raise self.err('MEL-C035', item.check_span, 'clearance takes one or two placements')
            for s in item.subjects:
                if s.parts[0] not in self.placed:
                    raise self.err('MEL-C006', s.span, f'{snippet(s.parts[0])!r} is not a place or array of this '
                                   'assembly')
            if len(item.subjects) == 2 and item.subjects[0].parts[0] == item.subjects[1].parts[0]:
                raise self.err('MEL-C005', item.subjects[1].span, 'clearance between a placement and itself is '
                               'clearance(name)')
            if item.op != '>=':
                raise self.err('MEL-C035', item.check_span, 'a clearance check is clearance(...) >= a length')
            limit = self.exact(item.limit, 'length', 'a clearance limit')
            if limit < 0:
                raise self.err('MEL-C012', item.limit.span, 'a clearance limit is at least 0 mm')
            rec.update(subjects=[s.parts[0] for s in item.subjects], limit=_dec(limit))
        elif item.check == 'moves':  # 0.7
            names = [s.parts[0] for s in item.subjects]
            for s in item.subjects:
                if s.parts[0] not in self.joints:
                    raise self.err('MEL-C041' if s.parts[0] in self.placed else 'MEL-C006', s.span,
                                   f'{snippet(s.parts[0])!r} is not a joint of this assembly')
            if len(set(names)) != len(names) or len(names) > MAX_CHECKED_JOINTS:
                raise self.err('MEL-C041', item.check_span, f'check moves takes 1 to {MAX_CHECKED_JOINTS} different joints')
            rec.update(joints=names)
        self.checks.append(rec)


def _point(entry) -> tuple:
    return tuple(Fraction(x) for x in entry['point'])


def _plane(entry) -> tuple:
    plane = entry['geometry']['plane']
    return tuple(Fraction(x) for x in plane['point']), tuple(Fraction(x) for x in plane['normal'])


def _pt(v) -> str:
    return '[' + ', '.join(_dec(Fraction(x)) for x in v) + ']'


def _span(node) -> Span:
    return node.span


def compile_assembly(program, source: bytes, *, source_id=None, deadline, imports) -> CompiledAssembly:
    return _Assembly(program, source, source_id, deadline, imports).run()
