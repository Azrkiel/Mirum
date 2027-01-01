"""Reverie 0.2 construction designs -> ProgramIR v0.2 (LANGUAGE-0.2.md).

One pass over the items in source order. Every name is defined above its use, so the statements form a
DAG by construction. Nothing is evaluated but literal conversion, exact sketch solving and table lookups:
no I/O, clock (other than the cooperative deadline, which only stops compilation), randomness or
environment. Every failure is one ``ReverieError``; caps are checked before any IR is built, so an over-cap
source never yields partial IR.
"""
from __future__ import annotations

import hashlib
import math
import time
import unicodedata
from dataclasses import dataclass, field, replace
from decimal import Decimal, localcontext
from fractions import Fraction

from .diagnostics import ReverieError, Position, Span, make, snippet
from .kinds import describe, kind_json, kinds_from_json, selector_kinds
from .sketch_solver import Equation, Segment, arc_center, cross, segments_intersect, solve
from .syntax import (AskDecl, Field, ImportDecl, LetDecl, ListV2, NameDecl, ProgramV2, Quantity, Ref, RequireDecl,
                     StepDecl, String, UseDecl)

__all__ = ['CompiledConstruction', 'compile_construction_program', 'UNITS_V0_2', 'convert_quantity',
           'STEP_FIELDS', 'WORK_UNITS', 'MAX_STEPS', 'MAX_PATTERN_INSTANCES', 'MAX_ALIAS_DEPTH',
           'MAX_WORK_UNITS', 'selectors_for']

LANGUAGE_VERSION = '0.2'
COMPILER_VERSION = 'mirum_mel_compiler_v0_2'
LANGUAGE_VERSION_V0_3 = '0.3'  # Reverie R1: 0.2 plus arithmetic (LANGUAGE-0.3.md)
COMPILER_VERSION_V0_3 = 'mirum_mel_compiler_v0_3'
LANGUAGE_VERSION_V0_4 = '0.4'  # Reverie M3: 0.3 plus components (LANGUAGE-0.4.md)
COMPILER_VERSION_V0_4 = 'mirum_mel_compiler_v0_4'
LANGUAGE_VERSION_V0_5 = '0.5'  # Reverie R4: 0.4 plus typed faces and edges (LANGUAGE-0.5.md section 2)
COMPILER_VERSION_V0_5 = 'mirum_mel_compiler_v0_5'
LANGUAGE_VERSION_V0_7 = '0.7'  # joints and solids (LANGUAGE-0.7.md); only assemblies get here
COMPILER_VERSION_V0_7 = 'mirum_mel_compiler_v0_7'
LANGUAGE_VERSION_V0_10 = '0.10'  # LANGUAGE-0.10.md: its new steps are lowered in lower_v0_10
COMPILER_VERSION_V0_10 = 'mirum_mel_compiler_v0_10'
LANGUAGE_VERSION_V0_11 = '0.11'  # LANGUAGE-0.11.md: names for lines, questions and shared names are lowered in lower_v0_11
COMPILER_VERSION_V0_11 = 'mirum_mel_compiler_v0_11'
MAX_CALL_DEPTH = 8  # Reverie 0.4: nested component calls (MEL-R007)
PARAM_TYPES = {'length': (1, 0, 0, 0, 0), 'angle': (0, 0, 0, 0, 1), 'mass': (0, 1, 0, 0, 0),
               'density': (-3, 1, 0, 0, 0), 'temperature': (0, 0, 0, 1, 0), 'number': (0, 0, 0, 0, 0),
               'count': (0, 0, 0, 0, 0), 'solid': None}
REGISTRY_VERSION = 'mirum_operation_registry_v0_8'
OPERATION_VERSION = '0.2.0'
MAX_STEPS = 2000
MAX_PATTERN_INSTANCES = 256
MAX_ALIAS_DEPTH = 8
MAX_WORK_UNITS = 1_000_000

# unit -> (dimension, exact decimal factor to the canonical unit, exact decimal offset)
UNITS_V0_2: dict[str, tuple[str, str, str]] = {
    'mm': ('length', '1', '0'), 'cm': ('length', '10', '0'), 'm': ('length', '1000', '0'),
    'um': ('length', '0.001', '0'), 'in': ('length', '25.4', '0'),
    'deg': ('angle', '1', '0'),
    'kg': ('mass', '1', '0'), 'g': ('mass', '0.001', '0'),
    'kg_per_m3': ('density', '0.000000001', '0'), 'g_per_cm3': ('density', '0.000001', '0'),
    'K': ('temperature', '1', '0'), 'degC': ('temperature', '1', '273.15'),
}
CANONICAL = {'length': 'mm', 'angle': 'deg', 'mass': 'kg', 'density': 'kg_per_mm3', 'temperature': 'K',
             'dimensionless': '1'}
# Dimension vectors over (length, mass, time, temperature, angle) (LANGUAGE-0.2.md section 6).
DIMENSION_VECTORS = {
    'length': (1, 0, 0, 0, 0), 'mass': (0, 1, 0, 0, 0), 'density': (-3, 1, 0, 0, 0),
    'temperature': (0, 0, 0, 1, 0), 'angle': (0, 0, 0, 0, 1), 'dimensionless': (0, 0, 0, 0, 0),
}

PLANES = ('XY', 'YZ', 'XZ')
AXES = ('X', 'Y', 'Z')
# plane -> (u axis, v axis, normal), world unit vectors as integer triples.
PLANE_FRAMES = {
    'XY': ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    'YZ': ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
    'XZ': ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
}
AXIS_VECTORS = {'X': (1, 0, 0), 'Y': (0, 1, 0), 'Z': (0, 0, 1)}

# Field kinds: see _field_value. Every field is required (no defaults).
STEP_FIELDS: dict[str, dict[str, str]] = {
    'sketch': {'plane': 'plane', 'offset': 'length', 'profile': 'profile'},
    'extrude': {'profile': 'sketch_closed', 'distance': 'length_pos'},
    'revolve': {'profile': 'sketch_closed', 'axis': 'axis', 'angle': 'angle_revolve'},
    'boolean': {'operation': 'boolean_op', 'target': 'solid', 'tool': 'solid_or_set'},
    'fillet': {'target': 'solid', 'edges': 'edge_selectors', 'radius': 'length_pos'},
    'chamfer': {'target': 'solid', 'edges': 'edge_selectors', 'distance': 'length_pos'},
    'shell': {'target': 'solid', 'remove': 'face_selectors', 'thickness': 'length_pos'},
    'pattern_linear': {'target': 'solid', 'arrangement': 'arrangement', 'count': 'count',
                       'direction': 'axis', 'spacing': 'length_pos'},
    'pattern_polar': {'target': 'solid', 'arrangement': 'arrangement', 'count': 'count',
                      'axis': 'axis', 'step': 'angle_pos'},
    'sweep': {'profile': 'sketch_closed', 'path': 'sketch_open'},
    'loft': {'profiles': 'sketch_list', 'mode': 'loft_mode'},
    'copy': {'source': 'solid_or_set'},  # Reverie 0.3 only (R2): an explicit duplicate of a solid
}
CHOICES = {'plane': PLANES, 'axis': AXES, 'boolean_op': ('union', 'subtract', 'intersect'),
           'arrangement': ('linear', 'polar'), 'loft_mode': ('ruled', 'smooth', 'fair')}
PRODUCES = {'sketch': None, 'extrude': 'solid', 'revolve': 'solid', 'boolean': 'solid', 'fillet': 'solid',
            'chamfer': 'solid', 'shell': 'solid', 'pattern': 'solid_set', 'sweep': 'solid', 'loft': 'solid'}
REQUIRE_FIELDS = ('mass_max', 'density', 'envelope', 'clearance', 'min_wall', 'safety_factor', 'temperature')
# Work units (LANGUAGE-0.2.md section 8).
WORK_UNITS = {'let': 1, 'name': 1, 'require_field': 10, 'boolean': 1000}
WORK_UNITS['copy'] = 100  # Reverie 0.3 (R2): the copy step
WORK_UNITS['use'] = 10  # Reverie 0.4: each component call, plus its body's own costs
WORK_UNITS['import'] = 10  # Reverie 0.4 (U2): each import; the part's own costs count in its own unit
IMPORT_REGISTRY_VERSION = 'mirum_operation_registry_v0_9'  # U2: v0_8 plus part.import
# Reverie 0.3 (R2): fields that move (consume) a solid; every other read of a solid borrows it.
CONSUMING_FIELDS = {'boolean': ('target', 'tool'), 'fillet': ('target',), 'chamfer': ('target',),
                    'shell': ('target',), 'pattern': ('target',)}


@dataclass(frozen=True)
class CompiledConstruction:
    ir: object  # ProgramIRV0_2
    ir_bytes: bytes
    ir_sha256: str
    source_sha256: str
    fixed_requirements_sha256: str
    work_units: int
    language_version: str = LANGUAGE_VERSION
    compiler_version: str = COMPILER_VERSION
    # Reverie 0.3: every discharged operator obligation (nonzero, nonnegative, finite), by source position
    operator_obligations: tuple = ()
    linear_obligations: tuple = ()  # Reverie 0.3 (R2): one per solid, in source order
    expanded_items: tuple = ()  # Reverie 0.4: steps and require in expansion order, as source-map items
    contract_obligations: tuple = ()  # Reverie 0.4 (R3): one per contract comparison, in expansion order
    kind_obligations: tuple = ()  # Reverie 0.5 (R4): one per selector a kind-checked field names, in source order
    interfaces: tuple = ()  # Reverie 0.4 (R3): (component, interface SHA-256) for every declared component
    # Reverie 0.4 (U2): 'design' or 'part'; a part's interface (name, exports, clauses) and its SHA-256, the
    # export -> {'step', 'selector'} or {'point'} map a build resolves, and each import by hash
    unit_kind: str = 'design'
    interface: dict | None = None
    interface_sha256: str | None = None
    exports: tuple = ()
    imports: tuple = ()
    # Reverie 0.11: every question of the design with its answer, in source order, and the table that gave them
    asked: tuple = ()
    answers: dict | None = None


@dataclass(frozen=True)
class ImportedPart:
    """Reverie 0.4 (U2): what an importer may know of a part: its interface, nothing of its steps."""
    name: str
    content_sha256: str
    interface_sha256: str
    exports: dict  # export -> {'kind': 'selector', 'step_kind', 'selector', 'type', 'count'} | {'kind': 'point', ...}
    unit: str = 'part'  # Reverie 0.5 (U3): or 'assembly'
    leaves: int = 1  # Reverie 0.5 (U3): leaf placements (1 for a part)


# ---------------------------------------------------------------- helpers

def _err(code: str, span: Span, message: str, field_name: str | None = None) -> ReverieError:
    return make(code, span, message, field_name=field_name)


@dataclass
class _Sketch:
    plane: str
    offset: Fraction
    form: str  # 'closed' | 'open' | 'circle' | 'loop' (0.10)
    points: list  # exact (u, v) Fractions of the path points, or [centre] for a circle
    segments: list  # Segment records (closed paths include the closing line)
    radius: Fraction | None = None
    lines: dict = field(default_factory=dict)  # Reverie 0.11: the name of a line -> its number, from 1

    @property
    def segment_count(self) -> int:
        return 1 if self.form == 'circle' else len(self.segments)


class _LetVal:
    """Reverie 0.3: a let whose value is an expression, evaluated once at the let."""

    def __init__(self, val, span: Span):
        self.val, self.span = val, span


@dataclass
class _Symbol:
    kind: str  # 'let' | 'step' | 'name' | 'require'
    span: Span
    value: object = None  # let: the literal syntax value
    step_kind: str | None = None
    produces: str | None = None  # 'sketch_closed' | 'sketch_open' | 'solid' | 'solid_set'
    sketch: _Sketch | None = None
    selectors: dict = field(default_factory=dict)  # selector -> 'face' | 'edge' | 'edges' | 'faces'
    target: tuple | None = None  # name: (step, selector or None)
    depth: int = 0
    alias_of: str | None = None  # Reverie 0.3 copy step: the IR step it duplicates (copies are not IR steps)
    exports: dict | None = None  # Reverie 0.4 instance: body name -> expanded name, for steps and names
    part: ImportedPart | None = None  # Reverie 0.4 (U2): the imported part a part.import step stands for
    body: str | None = None  # Reverie 0.3 name of a whole solid: the body it names, for linearity
    kinds: dict | None = None  # Reverie 0.5 (R4): selector -> kind record (kinds.selector_kinds)
    members: bool = False  # Reverie 0.10: a set of edges or faces is as large as its kind record says (a moved import)
    solids: int = 1  # Reverie 0.10: how many solids a step makes


def selectors_for(step_kind: str, sketch: _Sketch | None, angle_full: bool = True) -> dict[str, str]:
    """The fixed selector set of a step (LANGUAGE-0.2.md section 7.3)."""
    out: dict[str, str] = {}
    n = sketch.segment_count if sketch is not None else 0
    if step_kind == 'extrude':
        out.update({'start_cap': 'face', 'end_cap': 'face', 'start_edges': 'edges', 'end_edges': 'edges'})
        for k in range(1, n + 1):
            out[f'side_{k}'] = 'face'
            out[f'start_edge_{k}'] = 'edge'
            out[f'end_edge_{k}'] = 'edge'
        if sketch.form == 'loop':  # Reverie 0.10: one side all round, so no edge between two sides
            return out
        if sketch.form != 'circle':
            out['side_edges'] = 'edges'
            for k in range(1, n + 1):
                out[f'side_edge_{k}'] = 'edge'
    elif step_kind == 'revolve':
        for k in range(1, n + 1):
            out[f'side_{k}'] = 'face'
        if not angle_full:
            out.update({'start_cap': 'face', 'end_cap': 'face'})
    elif step_kind in ('sweep', 'loft'):
        out.update({'start_cap': 'face', 'end_cap': 'face'})
    return out


def _decimal_of(number: str) -> Decimal:
    return Decimal(number)


def convert_quantity_exact(number_text: str, unit: str | None) -> tuple[str, Fraction]:
    """(dimension, exact canonical value) of a literal: the decimal literal times the exact decimal factor
    (plus the exact offset), as a rational. Raises KeyError for an unknown unit."""
    if unit is None:
        return 'dimensionless', Fraction(_decimal_of(number_text))
    dimension, factor, offset = UNITS_V0_2[unit]
    with localcontext() as ctx:
        ctx.prec = 200  # exact for 32-character literals times the table factors
        exact = _decimal_of(number_text) * Decimal(factor) + Decimal(offset)
    return dimension, Fraction(exact)


def convert_quantity(number_text: str, unit: str | None) -> tuple[str, float]:
    """(dimension, canonical binary64 value): the exact value rounded to binary64 once."""
    dimension, exact = convert_quantity_exact(number_text, unit)
    return dimension, float(exact)


class _Compiler:
    most_work = MAX_WORK_UNITS

    def __init__(self, program: ProgramV2, source: bytes, source_id: str | None, deadline):
        self.program = program
        self.source = source
        self.source_id = source_id
        self.deadline = deadline
        self.symbols: dict[str, _Symbol] = {}
        self.steps: list[dict] = []
        self.names: list[dict] = []
        self.work = 0
        self.pattern_instances = 0
        self.require: RequireDecl | None = None
        self.require_values: dict[str, object] = {}  # field -> resolved syntax value
        self.predicates: list[dict] = []
        self.let_reads: dict[str, dict] = {}
        self._reads: set[str] | None = None  # let names read while lowering a require field
        self.v10 = program.version in (LANGUAGE_VERSION_V0_10, LANGUAGE_VERSION_V0_11)  # 0.11 keeps 0.10's rules
        self.v5 = program.version in (LANGUAGE_VERSION_V0_5, LANGUAGE_VERSION_V0_7) or self.v10  # Reverie 0.5 (R4): selector kinds are checked
        self.v4 = program.version == LANGUAGE_VERSION_V0_4 or self.v5  # 0.5 keeps 0.4's rules
        self.v3 = program.version == LANGUAGE_VERSION_V0_3 or self.v4  # 0.4 keeps 0.3's rules
        self.components: dict = {}  # Reverie 0.4: name -> (index, ComponentDecl)
        self.expanded: list[StepDecl] = []  # Reverie 0.4: every step in expansion order
        self.expanded_items: list[dict] = []  # Reverie 0.4: the same, with require, as source-map items
        self._scope = ''  # Reverie 0.4: the expanded name of the instance being lowered ('' at the design)
        self.contract_obligations: list[dict] = []  # Reverie 0.4 (R3)
        self.kind_obligations: list[dict] = []  # Reverie 0.5 (R4)
        self.interfaces: dict[str, str] = {}  # Reverie 0.4 (R3): component -> interface hash
        self._visible = 0  # Reverie 0.4: components with an index below this may be used here
        self._depth = 0  # Reverie 0.4: nesting of component calls
        self.op_obligations: dict[str, dict] = {}  # Reverie 0.3: id -> discharged operator obligation
        self._folded: dict[int, object] = {}  # Reverie 0.3: expression node -> its folded literal (evaluated once)
        self.moved: dict[str, str] = {}  # Reverie 0.3 (R2): body -> the step that moved it
        self.linear_faults: list | None = None  # migration only: collect every C022/C023 instead of stopping
        self._current: str | None = None  # the step being lowered
        self.answers = None  # Reverie 0.11: the table that questions are answered from (answers.Answers)
        self.import_fn = None  # Reverie 0.4 (U2): ImportDecl -> ImportedPart, or raises the import's diagnostic
        self.imported: list = []  # Reverie 0.4 (U2): (ImportDecl, ImportedPart) in source order

    # ------------------------------------------------------------ resources
    def _cost(self, units: int, span: Span) -> None:
        self.work += units
        if self.work > self.most_work:
            raise _err('MEL-R005', span, f'the design needs more than {self.most_work:,} work units')

    def _check(self, span: Span) -> None:
        self.deadline(span)

    def _span_dict(self, span: Span) -> dict:
        out = {'line': span.start.line, 'column': span.start.column, 'end_line': span.end.line,
               'end_column': span.end.column}
        if self.source_id is not None:
            out['source_id'] = self.source_id
        return out

    # ------------------------------------------------------------ names
    def _declare(self, name: str, span: Span, symbol: _Symbol) -> None:
        if name in self.symbols or name in ('require', 'design'):
            raise _err('MEL-C005', span, f'{snippet(name)!r} is already defined')
        self.symbols[name] = symbol

    def _lookup(self, ref: Ref) -> _Symbol:
        sym = self.symbols.get(ref.parts[0])
        if sym is None:
            if ref.parts[0].startswith('?'):  # Reverie 0.4: a body name that is not a parameter or a body item
                raise _err('MEL-C006', ref.span, f'{snippet(ref.parts[0][1:])!r} is not a parameter or an item '
                           'defined above this use in the component')
            raise _err('MEL-C006', ref.span, f'{snippet(ref.parts[0])!r} is not defined above this use')
        return sym

    def _resolve_target(self, ref: Ref) -> tuple[str, str | None, Span]:
        """(step name, selector or None) after following aliases; checks depth and selector existence."""
        if ref.parts[0] == 'require':
            raise _err('MEL-C007', ref.span, 'a requirement value is not a step or a selector')
        sym = self._lookup(ref)
        if len(ref.parts) > 2 and sym.part is not None:  # U2: b.head.x names a step inside an imported part
            raise _err('MEL-C031', ref.span, f'{snippet(ref.parts[0] + "." + ref.parts[1])!r} would be a step '
                       f'inside the imported part {sym.part.name!r}: its steps are not visible here and are '
                       'edited only in its own source')
        if len(ref.parts) > 2:
            raise _err('MEL-C008', ref.span, f'{snippet(ref.text)!r} has more than one selector')
        if sym.kind == 'name':
            if len(ref.parts) == 2:
                if sym.target[1] is not None:
                    raise _err('MEL-C008', ref.span, f'{ref.parts[0]!r} already names a selector')
                return self._check_selector(sym.target[0], ref.parts[1], ref.span)
            return sym.target[0], sym.target[1], ref.span
        if sym.kind != 'step':
            raise _err('MEL-C007', ref.span, f'{snippet(ref.parts[0])!r} is a {sym.kind}, not a step')
        step = sym.alias_of or ref.parts[0]
        if len(ref.parts) == 1:
            return step, None, ref.span
        return self._check_selector(step, ref.parts[1], ref.span)

    def _body(self, ref: Ref) -> str:
        """Reverie 0.3 (R2): the body a solid reference names, through name aliases but not through copies."""
        sym = self.symbols[ref.parts[0]]
        return sym.body if sym.kind == 'name' and sym.body is not None else ref.parts[0]

    def _move(self, ref: Ref, span: Span, field_name: str) -> None:
        """Reverie 0.3 (R2): a consuming field moves its body; a body moves at most once (MEL-C022)."""
        body = self._body(ref)
        if body in self.moved:
            self._linear_fault(_err('MEL-C022', span, f'solid {snippet(body)!r} was already moved into '
                                    f'{self.moved[body]!r}; use a copy step to use it twice', field_name), body)
            return
        self.moved[body] = self._current

    def _linear_fault(self, error: ReverieError, body: str) -> None:
        if self.linear_faults is None:
            raise error
        self.linear_faults.append({'body': body, 'code': error.diagnostic.code,
                                   'line': error.diagnostic.span.start.line,
                                   'column': error.diagnostic.span.start.column,
                                   'step': self._current, 'message': error.diagnostic.message})

    def _check_selector(self, step: str, selector: str, span: Span):
        sym = self.symbols[step]
        if sym.part is not None and selector not in sym.selectors:  # U2: only exports are visible
            found = sym.part.exports.get(selector)
            what = (f'{step}.{selector} is a point export, not a selector' if found is not None else
                    f'part {sym.part.name!r} (imported as {step!r}) does not export {snippet(selector)!r}; its '
                    'steps are not visible here and are edited only in its own source')
            raise _err('MEL-C031', span, what)
        if selector not in sym.selectors:
            raise _err('MEL-C008', span, f'step {snippet(step)!r} ({sym.step_kind}) has no selector '
                       f'{snippet(selector)!r}')
        return step, selector, span

    # ------------------------------------------------------------ Reverie 0.3 expressions
    def _val_of(self, ref: Ref):
        """The Val of a name read inside an expression: a let or a require value, never a step."""
        from .expressions import literal_val
        if ref.parts[0] == 'require':
            field_name = ref.parts[1]
            if self.require is None or field_name not in self.require_values:
                raise _err('MEL-C006', ref.span, f'require.{snippet(field_name)} is not defined above this use')
            lit = self.require_values[field_name]
            if not isinstance(lit, Quantity):
                raise _err('MEL-C009', ref.span, f'require.{snippet(field_name)} is not a single quantity')
            return literal_val(lit, convert_quantity_exact)
        sym = self._lookup(ref)
        if sym.kind != 'let':
            raise _err('MEL-C009', ref.span, f'{snippet(ref.text)!r} is a {sym.kind}; an expression reads '
                       'quantities only')
        if len(ref.parts) != 1:
            raise _err('MEL-C008', ref.span, 'a let constant has no selectors')
        if self._reads is not None:
            self._reads.add(ref.parts[0])
        if isinstance(sym.value, _LetVal):
            return sym.value.val
        if not isinstance(sym.value, Quantity):
            raise _err('MEL-C009', ref.span, f'{snippet(ref.text)!r} is not a single quantity')
        return literal_val(sym.value, convert_quantity_exact)

    def _evaluate(self, node):
        from .expressions import evaluate
        def record(ob):
            if self._scope:  # Reverie 0.4: one body expression is decided once per instance
                ob = dict(ob, id=f"{ob['id']}.{self._scope}")
            self.op_obligations.setdefault(ob['id'], ob)
        return evaluate(node, resolve=self._val_of, convert=convert_quantity_exact, on_obligation=record,
                        cost=self._cost)

    def _fold(self, node):
        from .expressions import fold
        key = id(node)
        held = self._folded.get(key)
        if held is None or held[0] is not node:  # Reverie 0.4 builds nodes per instance; the cache keeps them alive
            held = self._folded[key] = (node, fold(self._evaluate(node), node.span))
        return held[1]

    def _deref(self, value, span_field: str):
        """Substitute let constants and require reads; leave step references as Ref."""
        if self.v3:
            from .expressions import fold, is_expression
            if is_expression(value):
                return self._fold(value)
            if isinstance(value, Ref) and value.parts[0] != 'require':
                sym = self.symbols.get(value.parts[0])
                if sym is not None and sym.kind == 'let' and isinstance(sym.value, _LetVal):
                    if len(value.parts) != 1:
                        raise _err('MEL-C008', value.span, 'a let constant has no selectors')
                    if self._reads is not None:
                        self._reads.add(value.parts[0])
                    return fold(sym.value.val, sym.value.span)
        if isinstance(value, Ref):
            if value.parts[0] == 'require':
                field_name = value.parts[1]
                if self.require is None or field_name not in self.require_values:
                    raise _err('MEL-C006', value.span, f'require.{snippet(field_name)} is not defined above '
                               'this use')
                return self.require_values[field_name]
            sym = self.symbols.get(value.parts[0])
            if sym is not None and sym.kind == 'let':
                if len(value.parts) != 1:
                    raise _err('MEL-C008', value.span, 'a let constant has no selectors')
                if self._reads is not None:
                    self._reads.add(value.parts[0])
                return sym.value
            return value
        if isinstance(value, ListV2):
            return ListV2(tuple(self._deref(item, span_field) for item in value.items), value.span,
                          label=value.label, label_span=value.label_span)
        return value

    # ------------------------------------------------------------ value kinds
    def _text(self, value, field_name: str) -> str:
        if not isinstance(value, String):
            raise _err('MEL-C009', _span(value), f'{field_name} must be a string', field_name)
        for ch in value.value:
            if unicodedata.category(ch) in ('Cc', 'Cf', 'Zl', 'Zp'):
                raise _err('MEL-C021', value.span, f'{field_name} contains U+{ord(ch):04X}', field_name)
        return value.value

    def _choice(self, value, kind: str, field_name: str) -> str:
        text = self._text(value, field_name)
        if text not in CHOICES[kind]:
            raise _err('MEL-C013', value.span, f'{field_name} must be one of {list(CHOICES[kind])}', field_name)
        return text

    def _quantity(self, value, dimension: str, field_name: str) -> tuple[float, Span]:
        if self.v3:
            from .expressions import Dimensioned
            if isinstance(value, Dimensioned):
                raise _err('MEL-C010', value.span, f'{field_name} needs a {dimension} unit, not {value.text}',
                           field_name)
        if not isinstance(value, Quantity):
            raise _err('MEL-C009', _span(value), f'{field_name} must be a {dimension} quantity', field_name)
        try:
            dim, number = convert_quantity(value.number, value.unit)
        except KeyError:
            raise _err('MEL-C011', value.span, f'unknown unit {snippet(value.unit or "")!r}', field_name) from None
        if dim != dimension:
            if dim == 'dimensionless':
                raise _err('MEL-C010', value.span, f'{field_name} needs a {dimension} unit; a bare number is '
                           'dimensionless', field_name)
            raise _err('MEL-C010', value.span, f'{field_name} needs a {dimension} unit, not {value.unit!r} '
                       f'({dim})', field_name)
        if not math.isfinite(number):
            raise _err('MEL-C012', value.span, f'{field_name} is not finite after conversion', field_name)
        return (0.0 if number == 0 else number), value.span

    def _positive(self, value, dimension: str, field_name: str) -> float:
        number, span = self._quantity(value, dimension, field_name)
        if not number > 0:
            raise _err('MEL-C012', span, f'{field_name} must be greater than zero', field_name)
        return number

    def _q(self, dimension: str, number: float) -> dict:
        return {'kind': 'quantity', 'dimension': dimension, 'value': number, 'unit': CANONICAL[dimension]}

    # ------------------------------------------------------------ program
    def run(self) -> CompiledConstruction:
        from engineering.program.ir_v0_2 import (canonical_ir_bytes, fixed_requirements_sha256,
                                                 ProgramIRV0_2)
        from engineering.program.errors import ProgramError

        program = self.program
        steps = [i for i in program.items if isinstance(i, StepDecl)]
        if self.v4:
            self._declare_components()
            self._visible = len(program.components)
            for item in program.items:
                self._check(item.span)
                self._item(item)
            steps = self.expanded
        if not steps:
            raise _err('MEL-C020', program.design_span, 'a construction design needs at least one step')
        for item in (() if self.v4 else program.items):
            self._check(item.span)
            if isinstance(item, Field):
                raise _err('MEL-C001', item.span, 'a construction design cannot contain capability fields')
            if isinstance(item, LetDecl):
                self._let(item)
            elif isinstance(item, NameDecl):
                self._name(item)
            elif isinstance(item, RequireDecl):
                self._require(item)
            else:
                self._step(item)
        last = steps[-1]
        part = program.unit_kind == 'part'
        if self.symbols[last.name].produces != 'solid':
            raise _err('MEL-C032' if part else 'MEL-C020', last.span, f'the last step {last.name!r} produces '
                       f'{self.symbols[last.name].produces}, not a solid'
                       + ('; a part builds exactly one solid' if part else ''))
        linear = self._linearity(steps) if self.v3 else ()
        if self.imported:
            linear = self._import_linearity() + linear
        interface = exports = None
        if part:
            interface, exports = self._part_header()
        output = self.symbols[last.name].alias_of or last.name
        from engineering.program.ir_v0_2 import LetReadV2, PredicateV2
        reads = [{'name': k, 'value': self.let_reads[k]} for k in sorted(self.let_reads)]
        fixed = fixed_requirements_sha256([PredicateV2.model_validate(p, strict=False) for p in self.predicates],
                                          [LetReadV2.model_validate(r, strict=False) for r in reads])
        from engineering.program.hashing import source_sha256
        record = {
            'schema_version': 'mirum_program_ir_v0_2',
            'language_version': program.version,
            'compiler_version': {LANGUAGE_VERSION: COMPILER_VERSION, LANGUAGE_VERSION_V0_3: COMPILER_VERSION_V0_3,
                                 LANGUAGE_VERSION_V0_4: COMPILER_VERSION_V0_4,
                                 LANGUAGE_VERSION_V0_5: COMPILER_VERSION_V0_5,
                                 LANGUAGE_VERSION_V0_10: COMPILER_VERSION_V0_10,
                                 LANGUAGE_VERSION_V0_11: COMPILER_VERSION_V0_11}[program.version],
            'registry_version': self._registry_version(),
            'design': program.design,
            'construction': {'schema_version': 'mirum_construction_graph_v0_2', 'steps': self.steps},
            'names': self.names, 'output': output,
            'check_plan': {'schema_version': 'mirum_check_plan_v0_2', 'predicates': self.predicates,
                           'reads': reads, 'fixed_requirements_sha256': fixed},
            'provenance': {'kind': 'language', 'source_sha256': source_sha256(self.source),
                           **({'source_id': self.source_id} if self.source_id is not None else {})},
            'span': self._span_dict(program.block_span),
        }
        try:
            ir = ProgramIRV0_2.model_validate(record, strict=False)
        except ProgramError as exc:  # pragma: no cover - the compiler only builds valid records
            raise _err('MEL-S019', program.design_span, f'invalid program record: {exc.message}') from None
        data = canonical_ir_bytes(ir)
        extra = {}
        if self.v3:
            extra = {'language_version': record['language_version'], 'compiler_version': record['compiler_version'],
                     'operator_obligations': tuple(sorted(self.op_obligations.values(), key=_op_order)),
                     'linear_obligations': linear, 'expanded_items': tuple(self.expanded_items),
                     'contract_obligations': tuple(self.contract_obligations),
                     'kind_obligations': tuple(self.kind_obligations),
                     'interfaces': tuple(sorted(self.interfaces.items()))}
        if self.v4 and (part or self.imported):
            extra.update(unit_kind=program.unit_kind, interface=interface,
                         interface_sha256=unit_interface_sha256(interface) if part else None,
                         exports=tuple(exports or ()),
                         imports=tuple({'name': d.name, 'content_sha256': p.content_sha256,
                                        'interface_sha256': p.interface_sha256} for d, p in self.imported))
        extra.update(self._more())
        return CompiledConstruction(ir=ir, ir_bytes=data, ir_sha256=hashlib.sha256(data).hexdigest(),
                                    source_sha256=record['provenance']['source_sha256'],
                                    fixed_requirements_sha256=fixed, work_units=self.work, **extra)

    def _more(self) -> dict:
        return {}  # what a later version adds to the compiled design

    # ------------------------------------------------------------ items
    def _let(self, item: LetDecl) -> None:
        self._cost(WORK_UNITS['let'], item.span)
        if self.v3:
            from .expressions import is_expression
            value = item.value
            if is_expression(value):
                value = _LetVal(self._evaluate(value), value.span)
            elif isinstance(value, Ref):
                sym = self._lookup(value)
                if sym.kind == 'let' and isinstance(sym.value, _LetVal) and len(value.parts) == 1:
                    value = sym.value
                else:
                    value = self._fold_ref(value)
            elif isinstance(value, ListV2):
                value = self._fold_let_list(value)
            else:
                self._literal_check(value)
            self._declare(item.name, item.name_span, _Symbol('let', item.name_span, value=value))
            return
        self._literal_check(item.value)
        self._declare(item.name, item.name_span, _Symbol('let', item.name_span, value=item.value))

    def _fold_let_list(self, value: ListV2) -> ListV2:
        from .expressions import Dimensioned, is_expression
        items = []
        for item in value.items:
            if is_expression(item) or isinstance(item, Ref):
                folded = self._fold(item) if is_expression(item) else self._fold_ref(item)
                if isinstance(folded, Dimensioned):
                    raise _err('MEL-C010', folded.span, f'a list item needs a unit of 0.2, not {folded.text}')
                items.append(folded)
            elif isinstance(item, ListV2):
                items.append(self._fold_let_list(item))
            else:
                self._literal_check(item)
                items.append(item)
        return replace(value, items=tuple(items))

    def _fold_ref(self, ref: Ref):
        """A let that names another let: that let's value (a literal, or the folded value of an expression)."""
        from .expressions import fold
        sym = self._lookup(ref)
        if sym.part is not None and len(ref.parts) == 2:  # U2: a point export reads as a list of three lengths
            found = sym.part.exports.get(ref.parts[1])
            if found is None:
                self._check_selector(ref.parts[0], ref.parts[1], ref.span)
            if found['kind'] == 'point':
                return ListV2(tuple(Quantity(x, 'mm', ref.span) for x in found['point']), ref.span)
            raise _err('MEL-C009', ref.span, f'{snippet(ref.text)!r} is a selector export, not a value')
        if sym.kind != 'let':
            raise _err('MEL-C009', ref.span, f'a let value cannot reference the {sym.kind} {snippet(ref.text)!r}')
        if len(ref.parts) != 1:
            raise _err('MEL-C008', ref.span, 'a let constant has no selectors')
        if isinstance(sym.value, _LetVal):
            return fold(sym.value.val, sym.value.span)
        return sym.value

    def _literal_check(self, value) -> None:
        if isinstance(value, Ref):
            raise _err('MEL-C009', value.span, 'a let value is a literal; it cannot reference a name')
        if isinstance(value, ListV2):
            for item in value.items:
                self._literal_check(item)
        elif isinstance(value, Quantity) and value.unit is not None and value.unit not in UNITS_V0_2:
            raise _err('MEL-C011', value.span, f'unknown unit {snippet(value.unit)!r}')
        elif isinstance(value, String):
            self._text(value, 'let')

    # ------------------------------------------------------------ Reverie 0.4 components (LANGUAGE-0.4.md)
    def _declare_components(self) -> None:
        """Check every component declaration and every written name, in source order, before any item is
        lowered: unique component names, known parameter types, no require or capability field in a body, and
        no '__' in a name (expanded names use it)."""
        for idx, comp in enumerate(self.program.components):
            self._plain_name(comp.name, comp.name_span)
            self._once(comp, idx)
            seen = set()
            for prm in comp.params:
                self._plain_name(prm.name, prm.name_span)
                if prm.name in seen:
                    raise _err('MEL-C005', prm.name_span, f'parameter {prm.name!r} is declared twice')
                seen.add(prm.name)
                if prm.type not in PARAM_TYPES:
                    raise _err('MEL-C027', prm.type_span, f'unknown parameter type {snippet(prm.type)!r}; use '
                               + ', '.join(PARAM_TYPES))
            for it in comp.items:
                if isinstance(it, AskDecl):  # Reverie 0.11
                    raise _err('MEL-C048', it.span, 'a component asks for nothing: give it a parameter, and let the design ask')
                if isinstance(it, (RequireDecl, Field)):
                    raise _err('MEL-C027', it.span, 'a component body holds let, name, steps and use only; '
                               'requirements belong to the design')
                if not isinstance(it, RequireDecl):
                    self._plain_name(it.name, it.name_span)
            self._check_contract(comp)
            self.components[comp.name] = (idx, comp)
        for it in self.program.items:
            if isinstance(it, (LetDecl, AskDecl, NameDecl, StepDecl, UseDecl)):
                self._plain_name(it.name, it.name_span)

    def _once(self, comp, idx: int) -> None:
        if comp.name in self.components:
            raise _err('MEL-C005', comp.name_span, f'component {comp.name!r} is already defined')

    def _interface_name(self, comp) -> str:
        return comp.name

    def _component(self, item: UseDecl) -> tuple:
        """(index, declaration) of the component that a call takes."""
        found = self.components.get(item.component)
        if found is None or found[0] >= self._visible:
            raise _err('MEL-C006', item.component_span, f'component {snippet(item.component)!r} is not declared '
                       'above this use')
        return found

    def _plain_name(self, name: str, span: Span) -> None:
        if '__' in name:
            raise _err('MEL-C027', span, f'{name!r} contains "__", which Reverie 0.4 keeps for expanded names')

    def _item(self, item) -> None:
        """Reverie 0.4: lower one item of the design or of an instance body (already renamed)."""
        if isinstance(item, Field):
            raise _err('MEL-C001', item.span, 'a construction design cannot contain capability fields')
        item = self._canonical(item)
        if isinstance(item, LetDecl):
            self._let(item)
        elif isinstance(item, NameDecl):
            self._name(item)
        elif isinstance(item, RequireDecl):
            if self.program.unit_kind == 'part':
                raise _err('MEL-C032', item.span, 'a part has no require block: it takes no arguments and states '
                           'its contract as ensures measured clauses in its header')
            self._require(item)
            self.expanded_items.append({'item': 'require', 'fields': [{'name': f.name, 'span': _span_map(f.span)}
                                                                      for f in item.fields]})
        elif isinstance(item, UseDecl):
            self._use(item)
        elif isinstance(item, ImportDecl):
            self._import(item)
        else:
            self._step(item)
            self.expanded_items.append({'item': 'step', 'name': item.name, 'kind': item.kind,
                                        'fields': [{'name': f.name, 'span': _span_map(f.span)} for f in item.fields]})

    def _use(self, item: UseDecl) -> None:
        self._cost(WORK_UNITS['use'], item.span)
        if self._depth + 1 > MAX_CALL_DEPTH:
            raise _err('MEL-R007', item.span, f'component calls nested more than {MAX_CALL_DEPTH} deep')
        idx, comp = self._component(item)
        inst = f'{self._scope}__{item.name}' if self._scope else item.name
        if inst in self.symbols or inst in ('require', 'design'):
            raise _err('MEL-C005', item.name_span, f'{snippet(item.name)!r} is already defined')
        if len(inst) > 64:
            raise _err('MEL-R008', item.name_span, f'the expanded name {inst!r} is longer than 64 characters')
        spec = {p.name: p for p in comp.params}
        args: dict[str, Field] = {}
        for f in item.args:
            if f.name in args:
                raise _err('MEL-C005', f.name_span, f'argument {f.name!r} is given more than once', f.name)
            args[f.name] = f
        for f in item.args:
            if f.name not in spec:
                raise _err('MEL-C003', f.name_span, f'component {comp.name!r} has no parameter '
                           f'{snippet(f.name)!r}', f.name)
        for prm in comp.params:
            if prm.name not in args:
                raise _err('MEL-C004', item.name_span, f'use of {comp.name!r} is missing {prm.name!r} '
                           '(no defaults)', prm.name)
        symbol = _Symbol('instance', item.name_span, exports={})
        self.symbols[inst] = symbol
        env: dict[str, str] = {}
        for prm in comp.params:
            env[prm.name] = self._bind(prm, args[prm.name], f'{inst}__{prm.name}')
            if prm.where:  # R3: a refinement is decided at the call, before the body expands
                self._decide(comp, inst, prm.where, env, f'where.{prm.name}', _span(args[prm.name].value),
                             f'{prm.name} where {_where_text(prm)}')
        n = 0
        for clause in comp.clauses:
            if clause.kind == 'requires':
                n += 1
                self._decide(comp, inst, clause.parts, env, f'requires.{n}', item.name_span,
                             _clause_text(clause)[:-1])
        saved = (self._scope, self._visible, self._depth)
        self._scope, self._visible, self._depth = inst, idx, self._depth + 1
        try:
            for it in comp.items:
                self._check(it.span)
                renamed = self._rename(it, env, inst)
                self._item(renamed)
                if not isinstance(it, UseDecl):
                    env[it.name] = renamed.name
                    if isinstance(it, (StepDecl, NameDecl)):
                        symbol.exports[it.name] = renamed.name
                else:
                    env[it.name] = f'{inst}__{it.name}'
        finally:
            self._scope, self._visible, self._depth = saved
        self._ensures(comp, inst, env)

    # ------------------------------------------------------------ Reverie 0.4 (U2): parts and imports
    def _import(self, item: ImportDecl) -> None:
        self._cost(WORK_UNITS['import'], item.span)
        if item.unit == 'assembly':  # Reverie 0.5 (U3): only an assembly places assemblies
            raise _err('MEL-C035', item.span, f'a {self.program.unit_kind} cannot import an assembly; place it in an '
                       'assembly')
        if item.target_kind != 'hash' or not _HASH.fullmatch(item.target):
            what = {'string': 'a path or URL', 'name': 'a bare name'}.get(item.target_kind,
                                                                          'a malformed content hash')
            raise _err('MEL-C029', item.target_span, f'the import names {what}; write sha256: and the part\'s '
                       '64 lower-case hex digit content hash')
        self._plain_name(item.name, item.name_span)
        if item.name in self.symbols or item.name in ('require', 'design'):
            raise _err('MEL-C005', item.name_span, f'{snippet(item.name)!r} is already defined')
        if self.import_fn is None:
            raise _err('MEL-C028', item.target_span, f'no content store to resolve {item.target[:15]}...; compile '
                       'with the store and lock file')
        part = self.import_fn(item)
        if part.unit == 'solid':  # Reverie 0.7: the shape of a file has no steps to go on from
            raise _err('MEL-C032', item.target_span, f'{part.name} is a solid from a file; only an assembly places it')
        selectors = {n: e['type'] for n, e in part.exports.items() if e['kind'] == 'selector'}
        self._declare(item.name, item.name_span, _Symbol('step', item.name_span, step_kind='part.import',
                                                         produces='solid', selectors=selectors, part=part))
        self.steps.append({'id': item.name, 'operation': 'part.import', 'operation_version': OPERATION_VERSION,
                           'args': {'part': {'kind': 'text', 'text': part.name},
                                    'content_sha256': {'kind': 'text', 'text': part.content_sha256},
                                    'interface_sha256': {'kind': 'text', 'text': part.interface_sha256}},
                           'inputs': [], 'produces': 'solid', 'span': self._span_dict(item.span)})
        self.imported.append((item, part))

    def _import_linearity(self) -> tuple:
        """R2's rule for imports: each imported solid is moved exactly once (an import is never the output)."""
        out = []
        for item, _ in self.imported:
            if item.name not in self.moved:
                self._current = item.name
                self._linear_fault(_err('MEL-C023', item.name_span, f'imported part {item.name!r} is never used: '
                                        'move it into a step or delete the import'), item.name)
                continue
            out.append({'id': f'design.linear.{item.name}', 'span': item.name_span, 'value': self.moved[item.name],
                        'unit': 'step', 'rule': 'linear'})
        return tuple(out)

    def _part_header(self) -> tuple[dict, list]:
        """A part's exports and measured clauses, read after its body: the interface (what importers see) and
        the export map a build resolves."""
        from .expressions import dims_text
        program = self.program
        listed, internal, clauses, m = [], [], [], 0
        seen = set()
        for h in program.header:
            self._check(h.span)
            if h.kind != 'export':
                m += 1
                self._part_clause(h, m)
                clauses.append(_clause_text(h))
                continue
            self._plain_name(h.name, h.name_span)
            if h.name in seen:
                raise _err('MEL-C005', h.name_span, f'export {h.name!r} is declared twice')
            seen.add(h.name)
            self._cost(1, h.span)
            if isinstance(h.value, Ref):
                step, selector, span = self._resolve_target(h.value)
                if selector is None:
                    raise _err('MEL-C009', h.value.span, 'an export is a selector such as head.end_cap, or a point '
                               '[x, y, z]')
                sym = self.symbols[step]
                kind = sym.selectors[selector]
                count = 1
                if kind in ('edges', 'faces'):
                    count = sym.sketch.segment_count if sym.sketch is not None else \
                        sym.part.exports[selector]['count'] if sym.part is not None else 1
                entry = {'name': h.name, 'kind': 'selector', 'step_kind': sym.step_kind,
                         'selector': selector, 'type': kind, 'count': count}
                if self.v5:  # Reverie 0.5 (R4): the export's kind, and its plane when exact
                    record = self._kind_of(step, selector, span)
                    if record.get('kind') == 'none':
                        raise _err('MEL-C033', span, f'{step}.{selector} is a {describe(record)}; it cannot be '
                                   'exported')
                    entry['geometry'] = kind_json(record)
                listed.append(entry)
                internal.append({'name': h.name, 'step': step, 'selector': selector})
                continue
            if not (isinstance(h.value, ListV2) and len(h.value.items) == 3):
                raise _err('MEL-C009', _span(h.value), 'an export is a selector such as head.end_cap, or a point '
                           '[x, y, z]')
            point = []
            for node in h.value.items:
                val = self._evaluate(node)
                if tuple(val.dims) != (1, 0, 0, 0, 0):
                    raise _err('MEL-C010', _span(node), f'a point export is three lengths, not {dims_text(val.dims)}')
                point.append(_decimal_text(val.exact, _span(node)))
            listed.append({'name': h.name, 'kind': 'point', 'point': point})
            internal.append({'name': h.name, 'point': point})
        interface = {'part': program.design, 'exports': listed, 'clauses': clauses}
        return interface, internal

    def _part_clause(self, clause, n: int) -> None:
        """A part's ensures measured: R3's rules, on the part's own steps, with a constant limit."""
        spec = MEASURES.get(clause.measure)
        if spec is None:
            raise _err('MEL-C027', clause.measure_span, f'unknown measure {snippet(clause.measure)!r}; use '
                       + ', '.join(MEASURES))
        if len(clause.subjects) != spec[0]:
            raise _err('MEL-C027', clause.measure_span, f'{clause.measure} measures {spec[0]} step'
                       + ('s' if spec[0] > 1 else ''))
        if clause.op not in spec[1]:
            raise _err('MEL-C027', clause.op_span, f'ensures measured {clause.measure} takes ' + ' or '.join(spec[1]))
        _clause_reads(clause.limit, set())
        env = {r.parts[0]: r.parts[0] for r in clause.subjects}
        self._measured(_Named(self.program.design), self.program.design, clause, env, n)

    # ------------------------------------------------------------ Reverie 0.4 (R3): contracts
    def _check_contract(self, comp) -> None:
        """Static rules of one component's contract, and its interface hash: who each clause may read, the
        registered measures, and the comparisons a measured clause may use."""
        values = [p.name for p in comp.params if p.type != 'solid']
        for i, prm in enumerate(comp.params):
            if prm.where:
                if prm.type == 'solid':
                    raise _err('MEL-C027', prm.where[0].span, f'{prm.name} is a solid: a where clause refines a '
                               'value parameter')
                allowed = {p.name for p in comp.params[:i + 1] if p.type != 'solid'}
                for c in prm.where:
                    _clause_reads(c.left, allowed)
                    _clause_reads(c.right, allowed)
        lets = {it.name for it in comp.items if isinstance(it, LetDecl)}
        solids = {it.name for it in comp.items if isinstance(it, (StepDecl, NameDecl))}
        for clause in comp.clauses:
            if clause.kind == 'ensures_measured':
                spec = MEASURES.get(clause.measure)
                if spec is None:
                    raise _err('MEL-C027', clause.measure_span, f'unknown measure {snippet(clause.measure)!r}; use '
                               + ', '.join(MEASURES))
                arity, ops = spec[0], spec[1]
                if len(clause.subjects) != arity:
                    raise _err('MEL-C027', clause.measure_span, f'{clause.measure} measures {arity} step'
                               + ('s' if arity > 1 else ''))
                if clause.op not in ops:
                    raise _err('MEL-C027', clause.op_span, f'ensures measured {clause.measure} takes '
                               + ' or '.join(ops))
                for r in clause.subjects:
                    if r.parts[0] not in solids:
                        raise _err('MEL-C006', r.span, f'{snippet(r.text)!r} is not a step of {comp.name!r}')
                _clause_reads(clause.limit, set(values))
            else:
                allowed = set(values) | (lets if clause.kind == 'ensures_value' else set())
                for c in clause.parts:
                    _clause_reads(c.left, allowed)
                    _clause_reads(c.right, allowed)
        self.interfaces[self._interface_name(comp)] = interface_sha256(comp)

    def _decide(self, comp, inst: str, parts, env: dict, label: str, at: Span, text: str) -> None:
        """Decide each comparison exactly (the sign of right - left); a false one is MEL-C025 at ``at``."""
        from .expressions import _add, _neg, _sign, dims_text
        saved = self._scope
        self._scope = inst
        try:
            for k, c in enumerate(parts, 1):
                self._cost(1, c.span)
                left = self._evaluate(_map_refs(c.left, _env_ref(env), rebuild=True))
                right = self._evaluate(_map_refs(c.right, _env_ref(env), rebuild=True))
                if tuple(left.dims) != tuple(right.dims):
                    raise _err('MEL-C010', c.span, f'{c.op} compares {dims_text(left.dims)} with '
                               f'{dims_text(right.dims)}')
                sign = _sign(_add(right.exact, _neg(left.exact)))
                if sign is None:
                    raise _err('MEL-C026', c.span, f'cannot decide {text}')
                if sign not in CMP_HOLDS[c.op]:
                    raise _err('MEL-C025', at, f'{comp.name} {inst}: {text} fails with '
                               + self._evaluated_args(comp, env, parts))
                self.contract_obligations.append({'id': f'contract.{inst}.{label}.{k}', 'span': c.span,
                                                  'value': sign, 'unit': dims_text(left.dims),
                                                  'rule': f'cmp:{c.op}'})
        finally:
            self._scope = saved

    def _evaluated_args(self, comp, env: dict, parts) -> str:
        """``r = 30 mm, h = 4 mm``: every parameter and let the clause reads, as evaluated for this call."""
        from .expressions import expression_text, fold
        read: list[str] = []
        for c in parts:
            for node in (c.left, c.right):
                _clause_reads(node, None, read)
        out = []
        for name in dict.fromkeys(read):
            sym = self.symbols.get(env.get(name, ''))
            if sym is not None and isinstance(sym.value, _LetVal):
                out.append(f'{name} = {expression_text(fold(sym.value.val, sym.value.span))}')
            elif sym is not None and isinstance(sym.value, Quantity):
                out.append(f'{name} = {expression_text(sym.value)}')
        return ', '.join(out)

    def _ensures(self, comp, inst: str, env: dict) -> None:
        n = m = 0
        for clause in comp.clauses:
            if clause.kind == 'ensures_value':
                n += 1
                self._decide(comp, inst, clause.parts, env, f'ensures.{n}', clause.span, _clause_text(clause)[:-1])
            elif clause.kind == 'ensures_measured':
                m += 1
                self._measured(comp, inst, clause, env, m)

    def _measured(self, comp, inst: str, clause, env: dict, n: int) -> None:
        """A measured ensures: a CheckPlan predicate on the instance's own steps, measured like a require."""
        from .expressions import dims_text
        subjects = []
        for r in clause.subjects:
            step, selector, span = self._resolve_target(Ref((env[r.parts[0]],), r.span))
            if selector is not None or self.symbols[step].produces != 'solid':
                raise _err('MEL-C007', r.span, f'{snippet(r.text)!r} must be a whole solid of {comp.name!r}')
            subjects.append(step)
        saved = self._scope
        self._scope = inst
        try:
            self._cost(1, clause.span)
            val = self._evaluate(_map_refs(clause.limit, _env_ref(env), rebuild=True))
        finally:
            self._scope = saved
        dimension = 'volume' if clause.measure == 'volume' else 'length'
        want = (3, 0, 0, 0, 0) if dimension == 'volume' else (1, 0, 0, 0, 0)
        if tuple(val.dims) != want:
            raise _err('MEL-C010', _span(clause.limit), f'{clause.measure} is compared with a '
                       f'{"volume" if dimension == "volume" else "length"}, not {dims_text(val.dims)}')
        f = 0.0 if val.f == 0 else val.f
        comparison = 'le' if clause.op == '<=' else 'ge'
        kind = {'volume': f'volume_{comparison}', 'distance': 'clearance_ge'}.get(clause.measure,
                                                                                    f'{clause.measure}_le')
        self.predicates.append({'id': f'ensures.{inst}.{n}', 'reads': [], 'span': self._span_dict(clause.span),
                                'kind': kind, 'subjects': subjects,
                                'limit': {'kind': 'quantity', 'dimension': dimension, 'value': f,
                                          'unit': 'mm3' if dimension == 'volume' else 'mm'},
                                'comparison': comparison, 'evaluation': 'measured'})

    def _bind(self, prm, arg: Field, name: str) -> str:
        """Bind one argument (in the caller's scope) to its parameter; returns the name the body reads."""
        if prm.type == 'solid':
            value = arg.value
            if not isinstance(value, Ref):
                raise _err('MEL-C009', _span(value), f'{prm.name} must reference a solid', prm.name)
            step, selector, span = self._resolve_target(value)
            if selector is not None or self.symbols[step].produces != 'solid':
                raise _err('MEL-C007', span, f'{prm.name} must reference a whole solid', prm.name)
            return value.parts[0]  # lent by name: the body's consuming field moves the caller's body
        if len(name) > 64:
            raise _err('MEL-R008', arg.name_span, f'the expanded name {name!r} is longer than 64 characters')
        from .expressions import literal_val
        self._let(LetDecl(name, arg.value, arg.span, arg.name_span))
        sym = self.symbols[name]
        if isinstance(sym.value, _LetVal):
            val = sym.value.val
        elif isinstance(sym.value, Quantity):
            val = literal_val(sym.value, convert_quantity_exact)
        else:
            raise _err('MEL-C009', _span(arg.value), f'{prm.name} must be a single quantity', prm.name)
        if tuple(val.dims) != PARAM_TYPES[prm.type]:
            from .expressions import dims_text
            raise _err('MEL-C010', _span(arg.value), f'{prm.name} is a {prm.type}, not {dims_text(val.dims)}',
                       prm.name)
        if prm.type == 'count':
            exact = val.exact
            if exact is None or not isinstance(exact, Fraction) or exact.denominator != 1 or exact < 0:
                raise _err('MEL-C012', _span(arg.value), f'{prm.name} is a count: a whole number of at least 0',
                           prm.name)
        return name

    def _rename(self, item, env: dict, inst: str):
        """A body item with its declared name expanded and every read mapped to the caller's names."""
        def ref(r: Ref) -> Ref:
            head = env.get(r.parts[0], '?' + r.parts[0])
            return Ref((head,) + tuple(r.parts[1:]), r.span)

        def value(v):
            return _map_refs(v, ref, rebuild=True)
        if isinstance(item, UseDecl):
            return UseDecl(item.component, item.name, tuple(_field_with(f, value(f.value)) for f in item.args),
                           item.span, item.component_span, item.name_span)
        name = f'{inst}__{item.name}'
        if len(name) > 64:
            raise _err('MEL-R008', item.name_span, f'the expanded name {name!r} is longer than 64 characters')
        if isinstance(item, LetDecl):
            return LetDecl(name, value(item.value), item.span, item.name_span)
        if isinstance(item, NameDecl):
            return NameDecl(name, ref(item.target), item.span, item.name_span)
        return StepDecl(item.kind, name, tuple(_field_with(f, value(f.value)) for f in item.fields), item.span,
                        item.kind_span, item.name_span)

    def _canonical(self, item):
        """Rewrite every read of an instance's step or name (inst.x, inst.x.selector) to its expanded name, in
        tree order before the item is lowered: a bare instance is MEL-C007, an unknown export MEL-C008."""
        def ref(r: Ref) -> Ref:
            sym = self.symbols.get(r.parts[0])
            if sym is None or sym.kind != 'instance':
                return r
            if len(r.parts) < 2:
                raise _err('MEL-C007', r.span, f'{snippet(r.parts[0])!r} is a component instance; read one of its '
                           'steps or names, such as inst.body')
            if r.parts[1] not in sym.exports:
                raise _err('MEL-C008', r.span, f'instance {snippet(r.parts[0])!r} has no step or name '
                           f'{snippet(r.parts[1])!r}')
            return Ref((sym.exports[r.parts[1]],) + tuple(r.parts[2:]), r.span)

        def value(v):
            return _map_refs(v, ref, rebuild=False)
        if isinstance(item, LetDecl):
            return LetDecl(item.name, value(item.value), item.span, item.name_span, item.notes)
        if isinstance(item, NameDecl):
            return NameDecl(item.name, ref(item.target), item.span, item.name_span, item.notes)
        if isinstance(item, StepDecl):
            return StepDecl(item.kind, item.name, tuple(_field_with(f, value(f.value)) for f in item.fields),
                            item.span, item.kind_span, item.name_span, item.notes, item.close_notes)
        if isinstance(item, RequireDecl):
            return RequireDecl(tuple(_field_with(f, value(f.value)) for f in item.fields), item.span, item.notes,
                               item.close_notes)
        if isinstance(item, UseDecl):
            return UseDecl(item.component, item.name, tuple(_field_with(f, value(f.value)) for f in item.args),
                           item.span, item.component_span, item.name_span, item.notes, item.close_notes)
        return item

    def _linearity(self, steps: list[StepDecl]) -> tuple:
        """Reverie 0.3 (R2): every solid a step builds is moved exactly once or is the design's output; a body that
        is neither is a dead body (MEL-C023 at its name). Returns one obligation per solid, in source order."""
        out = []
        for item in steps:
            if self.symbols[item.name].produces not in ('solid', 'solid_set'):
                continue
            if item is steps[-1]:
                value = 'output'
            elif item.name in self.moved:
                value = self.moved[item.name]
            else:
                self._current = item.name
                self._linear_fault(_err('MEL-C023', item.name_span, f'solid {item.name!r} is never used: move it '
                                        'into a later step, make it the last step, or delete it'), item.name)
                continue
            out.append({'id': f'design.linear.{item.name}', 'span': item.name_span, 'value': value,
                        'unit': 'step', 'rule': 'linear'})
        return tuple(out)

    def _name(self, item: NameDecl) -> None:
        self._cost(WORK_UNITS['name'], item.span)
        step, selector, _ = self._resolve_target(item.target)
        depth = 1
        sym = self.symbols.get(item.target.parts[0])
        if sym is not None and sym.kind == 'name':
            depth = sym.depth + 1
        if depth > MAX_ALIAS_DEPTH:
            raise _err('MEL-R003', item.target.span, f'alias chain deeper than {MAX_ALIAS_DEPTH}')
        body = self._body(item.target) if self.v3 and selector is None else None
        self._declare(item.name, item.name_span, _Symbol('name', item.name_span, target=(step, selector),
                                                         depth=depth, body=body))
        self.names.append({'id': item.name, 'target': step if selector is None else f'{step}.{selector}',
                           'span': self._span_dict(item.span)})

    # ------------------------------------------------------------ steps
    def _fields(self, item: StepDecl, spec: dict[str, str]) -> dict[str, Field]:
        out: dict[str, Field] = {}
        for f in item.fields:
            if f.name in out:
                raise _err('MEL-C005', f.name_span, f'field {f.name!r} is set more than once', f.name)
            out[f.name] = f
        for f in item.fields:
            if f.name not in spec:
                raise _err('MEL-C003', f.name_span, f'{item.kind} has no field {snippet(f.name)!r}', f.name)
        for name in spec:
            if name not in out:
                raise _err('MEL-C004', item.name_span, f'{item.kind} {item.name!r} is missing {name!r} '
                           '(no defaults)', name)
        return out

    # What a later version may change (LANGUAGE-0.10.md): the steps there are, their fields and their operation versions
    step_fields = STEP_FIELDS
    produces = PRODUCES

    def _operation_version(self, kind: str) -> str:
        return OPERATION_VERSION

    def _registry_version(self) -> str:
        return IMPORT_REGISTRY_VERSION if self.imported else REGISTRY_VERSION

    def _step(self, item: StepDecl) -> None:
        if item.kind not in self.produces and not (self.v3 and item.kind == 'copy'):
            raise _err('MEL-C002', item.kind_span, f'unknown step kind {snippet(item.kind)!r}')
        if len(self.steps) >= MAX_STEPS:
            raise _err('MEL-R001', item.span, f'more than {MAX_STEPS} steps')
        if item.name in self.symbols or item.name in ('require', 'design'):
            raise _err('MEL-C005', item.name_span, f'{snippet(item.name)!r} is already defined')
        spec_key = item.kind
        if item.kind == 'pattern':
            arrangement = next((f for f in item.fields if f.name == 'arrangement'), None)
            if arrangement is None:
                raise _err('MEL-C004', item.name_span, f'pattern {item.name!r} is missing \'arrangement\'',
                           'arrangement')
            spec_key = 'pattern_' + self._choice(self._deref(arrangement.value, 'arrangement'), 'arrangement',
                                                 'arrangement')
        fields = self._fields(item, self.step_fields[spec_key])
        self._current = item.name
        if item.kind == 'copy':
            self._declare(item.name, item.name_span, self._step_copy(item, fields))
            if self.v4:
                self.expanded.append(item)
            return
        args, inputs, symbol = self._handlers()[item.kind](item, fields)
        symbol.step_kind = item.kind
        self._declare(item.name, item.name_span, symbol)
        if self.v4:
            self.expanded.append(item)
        self.steps.append({'id': item.name, 'operation': f'construct.{item.kind}',
                           'operation_version': self._operation_version(item.kind), 'args': args,
                           'inputs': list(dict.fromkeys(inputs)), 'produces': symbol.produces,
                           'span': self._span_dict(item.span)})

    def _value(self, fields, name):
        return self._deref(fields[name].value, name)

    def _sketch_ref(self, fields, name: str, want: str) -> tuple[str, _Sketch]:
        value = self._value(fields, name)
        if not isinstance(value, Ref):
            raise _err('MEL-C009', _span(value), f'{name} must reference a sketch', name)
        step, selector, span = self._resolve_target(value)
        sym = self.symbols[step]
        if selector is not None or sym.step_kind != 'sketch':
            raise _err('MEL-C007', span, f'{name} must reference a sketch', name)
        if sym.produces != want:
            label = 'a closed sketch' if want == 'sketch_closed' else 'an open sketch'
            raise _err('MEL-C007', span, f'{name} must reference {label}', name)
        return step, sym.sketch

    def _solid_ref(self, fields, name: str, allow_set: bool = False, consume: bool = True) -> str:
        value = self._value(fields, name)
        if not isinstance(value, Ref):
            raise _err('MEL-C009', _span(value), f'{name} must reference a solid step', name)
        step, selector, span = self._resolve_target(value)
        produces = self.symbols[step].produces
        ok = produces == 'solid' or (allow_set and produces == 'solid_set')
        if selector is not None or not ok:
            raise _err('MEL-C007', span, f'{name} must reference a solid' + (' or a pattern' if allow_set else ''),
                       name)
        if self.v3 and consume:
            self._move(value, span, name)
        return step

    def _charge_solver(self, equations, n_points: int, profile) -> None:
        self._cost(10 + (2 * n_points) ** 3, profile.span)

    def _handlers(self) -> dict:
        return {'sketch': self._step_sketch, 'extrude': self._step_extrude, 'revolve': self._step_revolve,
                'boolean': self._step_boolean, 'fillet': self._step_fillet, 'chamfer': self._step_chamfer,
                'shell': self._step_shell, 'pattern': self._step_pattern, 'sweep': self._step_sweep,
                'loft': self._step_loft}

    def _step_copy(self, item, fields) -> _Symbol:
        """Reverie 0.3 (R2): ``copy b { source = a; }`` borrows ``a`` and makes a new body ``b`` with the same
        geometry and selectors. It is not an IR step: references to ``b`` lower to ``a``'s step, so the IR and
        the STEP output are those of the same design with ``a`` used twice."""
        ref = self._value(fields, 'source')
        step = self._solid_ref(fields, 'source', allow_set=True, consume=False)
        body = self._body(ref)
        if body in self.moved:
            self._linear_fault(_err('MEL-C022', ref.span, f'solid {snippet(body)!r} was already moved into '
                                    f'{self.moved[body]!r}; copy it before it is moved', 'source'), body)
        self._cost(WORK_UNITS['copy'], item.span)
        src = self.symbols[step]
        return _Symbol('step', item.name_span, step_kind=src.step_kind, produces=src.produces, sketch=src.sketch,
                       selectors=dict(src.selectors), alias_of=step, part=src.part, members=src.members, solids=src.solids)

    def _selector_list(self, fields, name: str, want: tuple[str, ...], target: str) -> tuple[list, list]:
        value = self._value(fields, name)
        items = list(value.items) if isinstance(value, ListV2) else [value]
        if not items:
            raise _err('MEL-C012', _span(value), f'{name} needs at least one selector', name)
        refs, inputs = [], []
        for item in items:
            if not isinstance(item, Ref):
                raise _err('MEL-C009', _span(item), f'{name} must be selectors such as plate.side_edges', name)
            step, selector, span = self._resolve_target(item)
            if selector is None or self.symbols[step].selectors[selector] not in want:
                kind = 'edge' if 'edge' in want else 'face'
                raise _err('MEL-C007', span, f'{name} must select {kind}s', name)
            text = f'{step}.{selector}'
            if text in refs:
                raise _err('MEL-C005', span, f'{text} is selected twice', name)
            if self.v5:
                self._kind_check(step, selector, span, name, len(refs))
            refs.append(text)
            inputs.append(step)
        return refs, inputs

    def _kind_of(self, step: str, selector: str, span: Span) -> dict:
        """Reverie 0.5 (R4): the kind record of a selector, from the step that made it or an import's interface."""
        sym = self.symbols[step]
        if sym.part is not None:
            geometry = sym.part.exports[selector].get('geometry')
            if geometry is None:
                raise _err('MEL-C033', span, f'{step}.{selector} has no recorded kind: {sym.part.name!r} is a 0.4 '
                           'part; rewrite it as a 0.5 part to use its faces and edges here')
            return kinds_from_json(geometry)
        return sym.kinds[selector]

    def _kind_check(self, step: str, selector: str, span: Span, field_name: str, k: int) -> None:
        """Reverie 0.5 (R4): shell.remove takes planar faces; fillet and chamfer edges join faces at a corner
        (LANGUAGE-0.5.md section 2.2). Every check is an evaluated obligation of the certificate."""
        record = self._kind_of(step, selector, span)
        text = f'{step}.{selector}'
        members = record['members'] if 'members' in record else [(selector, record)]
        if field_name == 'remove':
            need, bad = 'planar', next((m for m in members if m[1]['kind'] != 'planar'), None)
            value = bad[1]['kind'] if bad else 'planar'
        else:
            need, bad = 'corner', next((m for m in members if not m[1]['corner']), None)
            value = 'tangent' if bad else 'corner'
        self.kind_obligations.append({'id': f'{self._current}.{field_name}.{k}', 'span': span, 'value': value,
                                      'unit': 'kind', 'rule': 'kind:' + need, 'selector': text})
        if bad is None:
            return
        where = text if bad[0] == selector else f'{text} ({step}.{bad[0]})'
        if field_name == 'remove':
            raise _err('MEL-C033', span, f'{where} is a {describe(bad[1])}; remove takes planar faces only in 0.5',
                       field_name)
        raise _err('MEL-C033', span, f'{where} is a {describe(bad[1])}, so it cannot be rounded or bevelled; '
                   'select edges that join faces at a corner', field_name)

    def _selected_count(self, refs: list[str]) -> int:
        count = 0
        for text in refs:
            step, selector = text.split('.')
            sym = self.symbols[step]
            if sym.selectors[selector] in ('edges', 'faces'):
                n = sym.sketch.segment_count if sym.sketch is not None else \
                    len(sym.kinds[selector]['members']) if sym.members else \
                    sym.part.exports[selector]['count'] if sym.part is not None else 1
                count += n
            else:
                count += 1
        return count

    # --- sketch
    def _step_sketch(self, item, fields):
        plane = self._choice(self._value(fields, 'plane'), 'plane', 'plane')
        offset_value = self._value(fields, 'offset')
        offset, _ = self._quantity(offset_value, 'length', 'offset')
        profile = self._value(fields, 'profile')
        sketch, segments_ir = self._profile(profile, plane, convert_quantity_exact(offset_value.number,
                                                                                    offset_value.unit)[1])
        if sketch.form == 'circle':
            self._cost(10 + 2 ** 3, item.span)
        produces = 'sketch_open' if sketch.form == 'open' else 'sketch_closed'
        args = {'plane': {'kind': 'text', 'text': plane}, 'offset': self._q('length', offset),
                'form': {'kind': 'text', 'text': sketch.form}, 'segments': {'kind': 'list', 'items': segments_ir}}
        return args, [], _Symbol('step', item.name_span, produces=produces, sketch=sketch)

    def _coord(self, value, field_name: str) -> Fraction:
        """A sketch coordinate as the exact rational of its decimal literal: the solver and every exact
        predicate work on the decimals as written; each solved coordinate is rounded to binary64 once."""
        self._quantity(value, 'length', field_name)  # kind, unit and dimension checks
        return convert_quantity_exact(value.number, value.unit)[1]

    def _profile(self, profile, plane: str, offset: Fraction):
        if not isinstance(profile, ListV2) or not profile.items:
            raise _err('MEL-C016', _span(profile), 'profile must be a non-empty list of entries', 'profile')
        entries = []
        for entry in profile.items:
            self._check(_span(entry))
            if not isinstance(entry, ListV2) or not entry.items or not isinstance(entry.items[0], String):
                raise _err('MEL-C016', _span(entry), 'each profile entry is a list starting with a tag such as '
                           '"line"', 'profile')
            entries.append(entry)
        tag0 = entries[0].items[0].value
        if tag0 == 'circle':
            return self._circle(entries, plane, offset)
        if tag0 == 'loop' and self.v10:
            return self._loop(entries, plane, offset)
        if tag0 != 'start':
            raise _err('MEL-C016', entries[0].span, 'a path profile starts with ["start", u, v]', 'profile')
        start = entries[0]
        if len(start.items) != 3:
            raise _err('MEL-C016', start.span, '"start" takes exactly u and v', 'profile')
        u0, v0 = self._coord(start.items[1], 'profile'), self._coord(start.items[2], 'profile')
        equations = [Equation(((0, Fraction(1)),), u0, 0), Equation(((1, Fraction(1)),), v0, 0)]
        segs = []  # (kind, entry index, via (du, dv) or None)
        closed = False
        for idx, entry in enumerate(entries[1:], start=1):
            tag = entry.items[0].value
            if closed:
                raise _err('MEL-C016', entry.span, '"close" must be the last entry', 'profile')
            if tag == 'close':
                if len(entry.items) != 1:
                    raise _err('MEL-C016', entry.span, '"close" takes no values', 'profile')
                closed = True
                continue
            if tag == 'curve' and self.v10:
                through = self._curve_points(entry, 2)
                p = len(segs) + 1
                equations += [Equation(((2 * p + k, Fraction(1)),), through[-1][k], idx) for k in (0, 1)]
                segs.append(('curve', idx, through[:-1]))
                continue
            if tag not in ('line', 'arc'):
                raise _err('MEL-C016', entry.span, f'unknown profile entry {snippet(tag)!r}; use start, line, arc, '
                           + ('curve, close, circle or loop' if self.v10 else 'close or circle'), 'profile')
            rest = list(entry.items[1:])
            via = None
            if tag == 'arc':
                if len(rest) < 3 or not isinstance(rest[0], String) or rest[0].value != 'via':
                    raise _err('MEL-C016', entry.span, 'an arc is ["arc", "via", du, dv, constraints...]',
                               'profile')
                via = (self._coord(rest[1], 'profile'), self._coord(rest[2], 'profile'))
                rest = rest[3:]
            point = len(segs) + 1
            equations += self._constraints(rest, point, idx, entry)
            segs.append((tag, idx, via))
        n_points = len(segs) + 1
        # Charge the solver's work before running it, so an over-cap sketch never starts solving.
        self._charge_solver(equations, n_points, profile)
        result, issue = solve(equations, 2 * n_points, check=lambda: self._check(profile.span))
        if issue is not None:
            if issue.kind == 'free':
                point, coord = divmod(issue.origin, 2)
                entry = entries[segs[point - 1][1]] if point > 0 else start
                raise _err('MEL-C014', entry.span, f'sketch under-constrained: point {point} has a free '
                           f'{"uv"[coord]} coordinate', 'profile')
            entry = entries[issue.origin]
            raise _err('MEL-C015', entry.span, f'sketch over-constrained: a {issue.kind} constraint in entry '
                       f'{issue.origin + 1}', 'profile')
        pts = [(result[2 * i], result[2 * i + 1]) for i in range(n_points)]
        segments = []
        for i, (tag, idx, via) in enumerate(segs):
            a, b = pts[i], pts[i + 1]
            if tag == 'curve':
                segments.append(Segment(tag, a, b, None, idx, tuple(via)))
                continue
            v = None if via is None else (a[0] + via[0], a[1] + via[1])
            segments.append(Segment(tag, a, b, v, idx))
        if closed and pts[-1] != pts[0]:
            # "close" adds a straight segment back to the start unless the path already ends there.
            segments.append(Segment('line', pts[-1], pts[0], None, len(entries) - 1))
        if not closed and pts[-1] == pts[0]:
            raise _err('MEL-C016', entries[-1].span, 'the path returns to its start; end it with ["close"]',
                       'profile')
        self._validate_path(segments, closed, entries)
        if any(s.through for s in segments):
            self._uncrossed(segments, closed, entries)
        segments_ir = []
        for s in segments:
            coords = [s.start, s.via, s.end] if s.kind == 'arc' else [s.start, s.end]
            coords[1:1] = s.through
            items = [{'kind': 'text', 'text': s.kind}]
            for p in coords:
                items += [self._q('length', _f(p[0])), self._q('length', _f(p[1]))]
            segments_ir.append({'kind': 'list', 'items': items})
        sketch = _Sketch(plane, offset, 'closed' if closed else 'open', pts, segments)
        return sketch, segments_ir

    def _constraints(self, rest, point: int, idx: int, entry) -> list[Equation]:
        u, v, pu, pv = 2 * point, 2 * point + 1, 2 * point - 2, 2 * point - 1
        one = Fraction(1)
        out, seen = [], set()
        k = 0
        while k < len(rest):
            tag_value = rest[k]
            if not isinstance(tag_value, String):
                raise _err('MEL-C016', _span(tag_value), 'expected a constraint name such as "du"', 'profile')
            tag = tag_value.value
            if tag in seen:
                raise _err('MEL-C015', tag_value.span, f'constraint {snippet(tag)!r} given twice', 'profile')
            seen.add(tag)
            if tag in ('horizontal', 'vertical'):
                if tag == 'horizontal':
                    out.append(Equation(((v, one), (pv, -one)), Fraction(0), idx))
                else:
                    out.append(Equation(((u, one), (pu, -one)), Fraction(0), idx))
                k += 1
                continue
            if tag not in ('u', 'v', 'du', 'dv'):
                raise _err('MEL-C016', tag_value.span, f'unknown constraint {snippet(tag)!r}; use u, v, du, dv, '
                           'horizontal or vertical', 'profile')
            if k + 1 >= len(rest):
                raise _err('MEL-C016', tag_value.span, f'constraint {tag!r} needs a length', 'profile')
            q = self._coord(rest[k + 1], 'profile')
            if tag == 'u':
                out.append(Equation(((u, one),), q, idx))
            elif tag == 'v':
                out.append(Equation(((v, one),), q, idx))
            elif tag == 'du':
                out.append(Equation(((u, one), (pu, -one)), q, idx))
            else:
                out.append(Equation(((v, one), (pv, -one)), q, idx))
            k += 2
        return out

    def _circle(self, entries, plane: str, offset: Fraction):
        entry = entries[0]
        if len(entries) != 1:
            raise _err('MEL-C016', entries[1].span, 'a circle profile has exactly one entry', 'profile')
        if len(entry.items) != 4:
            raise _err('MEL-C016', entry.span, 'a circle is ["circle", u, v, r]', 'profile')
        cu, cv = self._coord(entry.items[1], 'profile'), self._coord(entry.items[2], 'profile')
        r = self._coord(entry.items[3], 'profile')
        if not r > 0:
            raise _err('MEL-C012', _span(entry.items[3]), 'circle radius must be greater than zero', 'profile')
        sketch = _Sketch(plane, offset, 'circle', [(cu, cv)], [], radius=r)
        items = [{'kind': 'text', 'text': 'circle'}, self._q('length', _f(cu)), self._q('length', _f(cv)),
                 self._q('length', _f(r))]
        return sketch, [{'kind': 'list', 'items': items}]

    def _validate_path(self, segments, closed: bool, entries) -> None:
        def bad(seg, message):
            return _err('MEL-C016', entries[seg.origin].span, message, 'profile')
        if not segments:
            raise _err('MEL-C016', entries[0].span, 'a path needs at least one segment', 'profile')
        for s in segments:
            if s.start == s.end:
                raise bad(s, 'zero-length segment')
            if s.kind == 'arc' and (cross(s.start, s.via, s.end) == 0):
                raise bad(s, 'arc points are collinear')
        if closed:
            has_arc = any(s.kind == 'arc' or s.through for s in segments)  # a free curve bends as an arc does
            if len(segments) < (2 if has_arc else 3):
                raise _err('MEL-C016', entries[-1].span, 'a closed path needs at least three segments '
                           '(two if one is an arc)', 'profile')
        lines = [s for s in segments if s.kind == 'line']
        n = len(segments)
        for i in range(n):
            for j in range(i + 1, n):
                a, b = segments[i], segments[j]
                if a.kind != 'line' or b.kind != 'line':
                    continue
                adjacent = j == i + 1 or (closed and i == 0 and j == n - 1)
                if closed and n == 3 and i == 0 and j == 2:
                    adjacent = True
                if adjacent:
                    # Adjacent lines share one end; they overlap only if collinear and folding back.
                    shared = a.end if j == i + 1 else a.start
                    other_a = a.start if j == i + 1 else a.end
                    other_b = b.end if j == i + 1 else b.start
                    if cross(shared, other_a, other_b) == 0:
                        da = (other_a[0] - shared[0], other_a[1] - shared[1])
                        db = (other_b[0] - shared[0], other_b[1] - shared[1])
                        if da[0] * db[0] + da[1] * db[1] > 0:
                            raise bad(b, 'segment folds back over the previous one')
                    continue
                if segments_intersect(a.start, a.end, b.start, b.end):
                    raise bad(b, f'segment {j + 1} crosses segment {i + 1}')
        del lines

    # --- solids
    def _step_extrude(self, item, fields):
        name, sketch = self._sketch_ref(fields, 'profile', 'sketch_closed')
        distance = self._positive(self._value(fields, 'distance'), 'length', 'distance')
        self._cost(100 + 10 * sketch.segment_count, item.span)
        args = {'profile': _ref(name), 'distance': self._q('length', distance)}
        kinds = None
        if self.v5:
            dv = self._value(fields, 'distance')
            kinds = selector_kinds('extrude', sketch, distance=convert_quantity_exact(dv.number, dv.unit)[1])
        return args, [name], _Symbol('step', item.name_span, produces='solid', sketch=sketch,
                                     selectors=selectors_for('extrude', sketch), kinds=kinds)

    def _step_revolve(self, item, fields):
        name, sketch = self._sketch_ref(fields, 'profile', 'sketch_closed')
        axis = self._choice(self._value(fields, 'axis'), 'axis', 'axis')
        angle, span = self._quantity(self._value(fields, 'angle'), 'angle', 'angle')
        if not 0 < angle <= 360:
            raise _err('MEL-C012', span, 'angle must be in (0, 360] deg', 'angle')
        u_axis, v_axis, _normal = PLANE_FRAMES[sketch.plane]
        axis_vec = AXIS_VECTORS[axis]
        if sketch.offset != 0 or axis_vec not in (u_axis, v_axis):
            raise _err('MEL-C017', fields['axis'].value.span if isinstance(fields['axis'].value, String)
                       else fields['axis'].span, f'axis {axis} must lie in the sketch plane {sketch.plane} '
                       'with offset 0', 'axis')
        perp = 1 if axis_vec == u_axis else 0  # the sketch coordinate measured away from the axis
        values = [p[perp] for p in _profile_points(sketch)]
        if any(x > 0 for x in values) and any(x < 0 for x in values):
            raise _err('MEL-C017', fields['profile'].span, 'the profile lies on both sides of the axis', 'profile')
        self._cost(100 + 10 * sketch.segment_count, item.span)
        args = {'profile': _ref(name), 'axis': {'kind': 'text', 'text': axis}, 'angle': self._q('angle', angle)}
        kinds = selector_kinds('revolve', sketch, axis=axis, angle_full=angle == 360) if self.v5 else None
        return args, [name], _Symbol('step', item.name_span, produces='solid', sketch=sketch,
                                     selectors=selectors_for('revolve', sketch, angle_full=angle == 360),
                                     kinds=kinds)

    def _step_boolean(self, item, fields):
        op = self._choice(self._value(fields, 'operation'), 'boolean_op', 'operation')
        target = self._solid_ref(fields, 'target')
        tool = self._solid_ref(fields, 'tool', allow_set=True)
        if tool == target:
            raise _err('MEL-C012', fields['tool'].span, 'tool and target are the same step', 'tool')
        self._cost(WORK_UNITS['boolean'], item.span)
        args = {'operation': {'kind': 'text', 'text': op}, 'target': _ref(target), 'tool': _ref(tool)}
        return args, [target, tool], _Symbol('step', item.name_span, produces='solid')

    def _edge_step(self, item, fields, size_field: str):
        target = self._solid_ref(fields, 'target')
        refs, inputs = self._selector_list(fields, 'edges', ('edge', 'edges'), target)
        size = self._positive(self._value(fields, size_field), 'length', size_field)
        self._cost(500 + 200 * self._selected_count(refs), item.span)
        args = {'target': _ref(target), 'edges': {'kind': 'list', 'items': [_ref(r) for r in refs]},
                size_field: self._q('length', size)}
        return args, [target, *inputs], _Symbol('step', item.name_span, produces='solid')

    def _step_fillet(self, item, fields):
        return self._edge_step(item, fields, 'radius')

    def _step_chamfer(self, item, fields):
        return self._edge_step(item, fields, 'distance')

    def _step_shell(self, item, fields):
        target = self._solid_ref(fields, 'target')
        refs, inputs = self._selector_list(fields, 'remove', ('face', 'faces'), target)
        thickness = self._positive(self._value(fields, 'thickness'), 'length', 'thickness')
        self._cost(2000 + 200 * self._selected_count(refs), item.span)
        args = {'target': _ref(target), 'remove': {'kind': 'list', 'items': [_ref(r) for r in refs]},
                'thickness': self._q('length', thickness)}
        return args, [target, *inputs], _Symbol('step', item.name_span, produces='solid')

    def _step_pattern(self, item, fields):
        target = self._solid_ref(fields, 'target')
        arrangement = self._choice(self._value(fields, 'arrangement'), 'arrangement', 'arrangement')
        count_value = self._value(fields, 'count')
        if not isinstance(count_value, Quantity):
            raise _err('MEL-C009', _span(count_value), 'count must be a whole number', 'count')
        if count_value.unit is not None:
            raise _err('MEL-C010', count_value.span, 'count is dimensionless; write it without a unit', 'count')
        count = float(Fraction(Decimal(count_value.number)))
        if not count.is_integer() or not 2 <= count <= MAX_PATTERN_INSTANCES:
            raise _err('MEL-C012', count_value.span, f'count must be a whole number from 2 to '
                       f'{MAX_PATTERN_INSTANCES}', 'count')
        count_i = int(count)
        self.pattern_instances += count_i
        if self.pattern_instances > MAX_PATTERN_INSTANCES:
            raise _err('MEL-R002', count_value.span, f'more than {MAX_PATTERN_INSTANCES} pattern instances in total')
        args = {'target': _ref(target), 'arrangement': {'kind': 'text', 'text': arrangement},
                'count': self._q('dimensionless', float(count_i))}
        if arrangement == 'linear':
            direction = self._choice(self._value(fields, 'direction'), 'axis', 'direction')
            spacing = self._positive(self._value(fields, 'spacing'), 'length', 'spacing')
            args['direction'] = {'kind': 'text', 'text': direction}
            args['spacing'] = self._q('length', spacing)
        else:
            axis = self._choice(self._value(fields, 'axis'), 'axis', 'axis')
            step, span = self._quantity(self._value(fields, 'step'), 'angle', 'step')
            if not step > 0 or Fraction(step) * count_i > 360:
                raise _err('MEL-C012', span, 'step must be > 0 deg with count x step <= 360 deg', 'step')
            args['axis'] = {'kind': 'text', 'text': axis}
            args['step'] = self._q('angle', step)
        self._cost(1000 * count_i, item.span)
        return args, [target], _Symbol('step', item.name_span, produces='solid_set')

    def _step_sweep(self, item, fields):
        pname, profile = self._sketch_ref(fields, 'profile', 'sketch_closed')
        tname, path = self._sketch_ref(fields, 'path', 'sketch_open')
        start = _world(path, path.points[0])
        first = path.segments[0]
        if first.kind == 'line':
            tangent2 = (first.end[0] - first.start[0], first.end[1] - first.start[1])
        else:
            c = arc_center(first.start, first.via, first.end)
            radial = (first.start[0] - c[0], first.start[1] - c[1])
            tangent2 = (-radial[1], radial[0])
        tangent = _world_dir(path, tangent2)
        normal = PLANE_FRAMES[profile.plane][2]
        if _cross3(tangent, normal) != (0, 0, 0):
            raise _err('MEL-C017', fields['profile'].span, 'the profile plane must be perpendicular to the '
                       'path at its start', 'profile')
        if _dot3(tuple(s - o for s, o in zip(start, _world(profile, (Fraction(0), Fraction(0))))), normal) != 0:
            raise _err('MEL-C017', fields['profile'].span, 'the profile plane must contain the path start '
                       'point', 'profile')
        self._cost(1000 + 100 * (profile.segment_count + path.segment_count), item.span)
        args = {'profile': _ref(pname), 'path': _ref(tname)}
        return args, [pname, tname], _Symbol('step', item.name_span, produces='solid',
                                             selectors=selectors_for('sweep', None),
                                             kinds=selector_kinds('sweep', None) if self.v5 else None)

    def _step_loft(self, item, fields):
        value = self._value(fields, 'profiles')
        if not isinstance(value, ListV2):
            raise _err('MEL-C009', _span(value), 'profiles must be a list of sketches', 'profiles')
        if len(value.items) < 2:
            raise _err('MEL-C012', value.span, 'a loft needs at least two profiles', 'profiles')
        names, sketches = [], []
        for entry in value.items:
            if not isinstance(entry, Ref):
                raise _err('MEL-C009', _span(entry), 'profiles must reference sketches', 'profiles')
            step, selector, span = self._resolve_target(entry)
            sym = self.symbols[step]
            if selector is not None or sym.step_kind != 'sketch' or sym.produces != 'sketch_closed':
                raise _err('MEL-C007', span, 'profiles must reference closed sketches', 'profiles')
            if step in names:
                raise _err('MEL-C005', span, f'{step} is listed twice', 'profiles')
            names.append(step)
            sketches.append(sym.sketch)
        mode = self._choice(self._value(fields, 'mode'), 'loft_mode', 'mode')
        first = sketches[0]
        for k, s in enumerate(sketches[1:], start=1):
            if s.plane != first.plane or not s.offset > sketches[k - 1].offset:
                raise _err('MEL-C017', _span(value.items[k]), 'loft profiles must share the plane kind and have '
                           'strictly increasing offsets', 'profiles')
            if s.segment_count != first.segment_count:
                raise _err('MEL-C017', _span(value.items[k]), 'loft profiles must have the same number of '
                           'segments', 'profiles')
        self._cost(1000 + 100 * sum(s.segment_count for s in sketches), item.span)
        args = {'profiles': {'kind': 'list', 'items': [_ref(n) for n in names]},
                'mode': {'kind': 'text', 'text': mode}}
        kinds = selector_kinds('loft', None, profiles=sketches) if self.v5 else None
        return args, names, _Symbol('step', item.name_span, produces='solid', selectors=selectors_for('loft', None),
                                    kinds=kinds)

    # ------------------------------------------------------------ require
    def _require(self, item: RequireDecl) -> None:
        if self.require is not None:
            raise _err('MEL-C005', item.span, 'a design has at most one require block')
        self.require = item
        seen: dict[str, Field] = {}
        for f in item.fields:
            self._check(f.span)
            self._cost(WORK_UNITS['require_field'], f.span)
            if f.name in seen:
                raise _err('MEL-C005', f.name_span, f'requirement {f.name!r} is set more than once', f.name)
            if f.name not in REQUIRE_FIELDS:
                raise _err('MEL-C018', f.name_span, f'unknown requirement {snippet(f.name)!r}; use one of '
                           f'{list(REQUIRE_FIELDS)}', f.name)
            seen[f.name] = f
        if ('mass_max' in seen) != ('density' in seen):
            missing = 'density' if 'mass_max' in seen else 'mass_max'
            present = seen['mass_max' if 'mass_max' in seen else 'density']
            raise _err('MEL-C018', present.span, f'{present.name} needs {missing} in the same require block',
                       missing)
        density = None
        for f in item.fields:
            reads: set[str] = set()
            self._reads = reads
            value = self._require_value(f)
            self._reads = None
            if f.name == 'density':
                density = value
            self.require_values[f.name] = self._deref_lets_only(f.value)
            for name in reads:
                lit = self.symbols[name].value
                if isinstance(lit, _LetVal):
                    from .expressions import Dimensioned, fold
                    lit = fold(lit.val, lit.span)
                    if isinstance(lit, Dimensioned):
                        raise _err('MEL-C010', lit.span, f'requirement {f.name} reads let {name!r} of dimension '
                                   f'{lit.text}; a requirement may read lets with a unit of 0.2', f.name)
                self.let_reads[name] = _literal_ir(lit)
            self._predicate(f, value, sorted(reads))
        if density is not None:
            for p in self.predicates:
                if p['kind'] == 'mass_le':
                    p['inputs'] = {'density': density}

    def _deref_lets_only(self, value):
        if self.v3:
            from .expressions import fold, is_expression
            if is_expression(value):
                return self._fold(value)
            if isinstance(value, Ref) and value.parts[0] in self.symbols and \
                    isinstance(self.symbols[value.parts[0]].value, _LetVal):
                lv = self.symbols[value.parts[0]].value
                return fold(lv.val, lv.span)
        if isinstance(value, Ref) and value.parts[0] in self.symbols and self.symbols[value.parts[0]].kind == 'let':
            return self.symbols[value.parts[0]].value
        if isinstance(value, ListV2):
            return ListV2(tuple(self._deref_lets_only(v) for v in value.items), value.span)
        return value

    def _no_construction(self, value, field_name: str) -> None:
        """One-way flow: a requirement value may read let constants only (LANGUAGE-0.2.md section 9)."""
        from .syntax import BinOp, Neg, Paren, Sqrt
        if isinstance(value, BinOp):
            self._no_construction(value.left, field_name)
            self._no_construction(value.right, field_name)
            return
        if isinstance(value, (Neg, Paren, Sqrt)):
            inner = value.operand if isinstance(value, Neg) else value.inner if isinstance(value, Paren) else value.arg
            self._no_construction(inner, field_name)
            return
        if isinstance(value, Ref):
            sym = self.symbols.get(value.parts[0])
            if value.parts[0] == 'require' or sym is None:
                raise _err('MEL-C006', value.span, f'{snippet(value.text)!r} is not defined above this use',
                           field_name)
            if sym.kind != 'let':
                raise _err('MEL-C019', value.span, f'requirement {field_name} reads {snippet(value.text)!r}; '
                           'requirements may read let constants only', field_name)
        if isinstance(value, ListV2):
            for v in value.items:
                self._no_construction(v, field_name)

    def _require_value(self, f: Field):
        name = f.name
        if name == 'clearance':
            value = f.value
            if not isinstance(value, ListV2) or len(value.items) != 3:
                raise _err('MEL-C018', _span(value), 'clearance is [step_a, step_b, distance]', name)
            subjects = []
            for item in value.items[:2]:
                if not isinstance(item, Ref) or len(item.parts) != 1:
                    raise _err('MEL-C018', _span(item), 'clearance subjects are step names', name)
                sym = self._lookup(item)
                if sym.kind != 'step' or sym.produces not in ('solid', 'solid_set'):
                    raise _err('MEL-C018', item.span, 'clearance subjects must be solid steps', name)
                subjects.append(item.parts[0])
            if subjects[0] == subjects[1]:
                raise _err('MEL-C018', value.span, 'clearance needs two different steps', name)
            self._no_construction(value.items[2], name)
            distance = self._req_positive(self._deref(value.items[2], name), 'length', name)
            return {'subjects': subjects, 'limit': self._q('length', distance)}
        self._no_construction(f.value, name)
        value = self._deref(f.value, name)
        if name in ('mass_max', 'density', 'min_wall'):
            dim = {'mass_max': 'mass', 'density': 'density', 'min_wall': 'length'}[name]
            return self._q(dim, self._req_positive(value, dim, name))
        if name == 'safety_factor':
            return self._q('dimensionless', self._req_positive(value, 'dimensionless', name))
        if name == 'envelope':
            if not isinstance(value, ListV2) or len(value.items) != 3:
                raise _err('MEL-C018', _span(value), 'envelope is [x, y, z] lengths', name)
            return [self._q('length', self._req_positive(v, 'length', name)) for v in value.items]
        # temperature
        if not isinstance(value, ListV2) or len(value.items) != 2:
            raise _err('MEL-C018', _span(value), 'temperature is [low, high]', name)
        lo, hi = (self._req_quantity(v, 'temperature', name) for v in value.items)
        if not 0 <= lo < hi:
            raise _err('MEL-C018', value.span, 'temperature needs 0 K <= low < high', name)
        return [self._q('temperature', lo), self._q('temperature', hi)]

    def _req_quantity(self, value, dim: str, name: str) -> float:
        try:
            number, _ = self._quantity(value, dim, name)
        except ReverieError as exc:
            if exc.diagnostic.code in ('MEL-C009', 'MEL-C010', 'MEL-C011', 'MEL-C012'):
                raise _err('MEL-C018', exc.diagnostic.span, exc.diagnostic.message, name) from None
            raise
        return number

    def _req_positive(self, value, dim: str, name: str) -> float:
        number = self._req_quantity(value, dim, name)
        if not number > 0:
            raise _err('MEL-C018', _span(value), f'{name} must be greater than zero', name)
        return number

    def _predicate(self, f: Field, value, reads: list[str]) -> None:
        span = self._span_dict(f.span)
        base = {'id': f'require.{f.name}', 'reads': reads, 'span': span}
        if f.name == 'density':
            return
        if f.name == 'mass_max':
            p = {**base, 'kind': 'mass_le', 'subjects': [], 'limit': value, 'comparison': 'le',
                 'evaluation': 'measured'}
        elif f.name == 'envelope':
            p = {**base, 'kind': 'envelope_le', 'subjects': [], 'limit': {'kind': 'list', 'items': value},
                 'comparison': 'le', 'evaluation': 'measured'}
        elif f.name == 'clearance':
            p = {**base, 'kind': 'clearance_ge', 'subjects': value['subjects'], 'limit': value['limit'],
                 'comparison': 'ge', 'evaluation': 'measured'}
        elif f.name == 'min_wall':
            p = {**base, 'kind': 'min_wall_ge', 'subjects': [], 'limit': value, 'comparison': 'ge',
                 'evaluation': 'registered_analysis'}
        elif f.name == 'safety_factor':
            p = {**base, 'kind': 'safety_factor_ge', 'subjects': [], 'limit': value, 'comparison': 'ge',
                 'evaluation': 'registered_analysis'}
        else:
            p = {**base, 'kind': 'temperature_range', 'subjects': [], 'limit': {'kind': 'list', 'items': value},
                 'comparison': 'within', 'evaluation': 'registered_analysis'}
        self.predicates.append(p)


# ---------------------------------------------------------------- small pure helpers

def _span_map(span: Span) -> dict:
    return {'line': span.start.line, 'column': span.start.column, 'end_line': span.end.line,
            'end_column': span.end.column}


def _field_with(f: Field, value) -> Field:
    return Field(f.name, value, f.span, f.name_span, f.notes)


def _map_refs(v, fn, rebuild: bool):
    """A value with ``fn`` applied to every Ref. With ``rebuild``, every expression and list node is a new
    object, so an expression expanded twice is evaluated (and its obligations recorded) once per instance."""
    from .syntax import BinOp, Neg, Paren, Sqrt
    if isinstance(v, Ref):
        return fn(v)
    if isinstance(v, ListV2):
        items = tuple(_map_refs(x, fn, rebuild) for x in v.items)
        if not rebuild and all(a is b for a, b in zip(items, v.items)):
            return v
        return replace(v, items=items)
    if isinstance(v, BinOp):
        return BinOp(v.op, _map_refs(v.left, fn, rebuild), _map_refs(v.right, fn, rebuild), v.span, v.op_span)
    if isinstance(v, Neg):
        return Neg(_map_refs(v.operand, fn, rebuild), v.span)
    if isinstance(v, Sqrt):
        return Sqrt(_map_refs(v.arg, fn, rebuild), v.span, v.op_span)
    if isinstance(v, Paren):
        return Paren(_map_refs(v.inner, fn, rebuild), v.span)
    return v


# Reverie 0.4 (R3): registered measures for ensures measured: (subjects, comparisons allowed)
MEASURES = {'volume': (1, ('<=', '>=')), 'extent_x': (1, ('<=',)), 'extent_y': (1, ('<=',)),
            'extent_z': (1, ('<=',)), 'distance': (2, ('>=',))}
CMP_HOLDS = {'<': (1,), '<=': (0, 1), '>': (-1,), '>=': (-1, 0), '==': (0,), '!=': (-1, 1)}


def _clause_text(clause) -> str:
    from .formatter import clause_text
    return clause_text(clause)


def _where_text(prm) -> str:
    from .formatter import where_text
    return where_text(prm)


class _Named:
    def __init__(self, name: str):
        self.name = name


import re as _re  # noqa: E402

_HASH = _re.compile('sha256:[0-9a-f]{64}')


def _decimal_text(exact, span: Span) -> str:
    """An exact length as a decimal number text in mm (a point export), or MEL-C012 if it does not terminate."""
    if not isinstance(exact, Fraction):
        raise _err('MEL-C012', span, 'a point export coordinate must be an exact decimal length')
    num, den = exact.numerator, exact.denominator
    k = 0
    while den % 2 == 0 or den % 5 == 0:
        by = 10 if den % 10 == 0 else 2 if den % 2 == 0 else 5
        num, den, k = num * (10 // by), den // by, k + 1
    if den != 1:
        raise _err('MEL-C012', span, 'a point export coordinate must be an exact decimal length')
    sign = '-' if num < 0 else ''
    digits = str(abs(num)).rjust(k + 1, '0')
    text = digits if k == 0 else digits[:-k] + '.' + digits[-k:]
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return sign + text


def unit_interface_sha256(interface: dict) -> str:
    """U2: SHA-256 of a part's interface (its name, exports and clauses), canonical JSON."""
    import json
    data = json.dumps(interface, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')
    return hashlib.sha256(data).hexdigest()


def interface_sha256(comp) -> str:
    """SHA-256 of a component's interface: its name, its parameters (name, type, refinement) and its clauses in
    order, each as the formatter writes it. A body edit never changes it."""
    import json
    payload = {'component': comp.name,
               'params': [{'name': p.name, 'type': p.type, 'where': _where_text(p) if p.where else None}
                          for p in comp.params],
               'clauses': [_clause_text(c) for c in comp.clauses]}
    data = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')
    return hashlib.sha256(data).hexdigest()


def _clause_reads(node, allowed, found: list | None = None) -> None:
    """Every name a clause expression reads must be in ``allowed`` (MEL-C006); with ``found``, collect them."""
    from .syntax import BinOp, Neg, Paren, Sqrt
    if isinstance(node, Ref):
        if found is not None:
            found.append(node.parts[0])
            return
        if len(node.parts) != 1 or node.parts[0] not in allowed:
            raise _err('MEL-C006', node.span, f'a contract clause cannot read {snippet(node.text)!r} here')
    elif isinstance(node, BinOp):
        _clause_reads(node.left, allowed, found)
        _clause_reads(node.right, allowed, found)
    elif isinstance(node, Neg):
        _clause_reads(node.operand, allowed, found)
    elif isinstance(node, Sqrt):
        _clause_reads(node.arg, allowed, found)
    elif isinstance(node, Paren):
        _clause_reads(node.inner, allowed, found)
    elif not isinstance(node, Quantity) and found is None:
        raise _err('MEL-C009', _span(node), 'a contract clause compares quantities only')


def _env_ref(env: dict):
    def ref(r: Ref) -> Ref:
        return Ref((env.get(r.parts[0], '?' + r.parts[0]),) + tuple(r.parts[1:]), r.span)
    return ref


def _op_order(ob: dict):
    _, line, column, rule, *scope = ob['id'].split('.')
    return int(line), int(column), rule, scope


def _f(x: Fraction) -> float:
    v = float(x)
    return 0.0 if v == 0 else v


def _ref(target: str) -> dict:
    return {'kind': 'ref', 'target': target}


def _span(value) -> Span:
    return value.span


def _literal_ir(value) -> dict:
    if isinstance(value, Quantity):
        dim, number = convert_quantity(value.number, value.unit)
        return {'kind': 'quantity', 'dimension': dim, 'value': 0.0 if number == 0 else number,
                'unit': CANONICAL[dim]}
    if isinstance(value, String):
        return {'kind': 'text', 'text': value.value}
    return {'kind': 'list', 'items': [_literal_ir(v) for v in value.items]}


def _profile_points(sketch: _Sketch):
    if sketch.form == 'circle':
        (cu, cv), r = sketch.points[0], sketch.radius
        return [(cu - r, cv), (cu + r, cv), (cu, cv - r), (cu, cv + r)]
    pts = list(sketch.points)
    pts += [s.via for s in sketch.segments if s.via is not None]
    pts += [p for s in sketch.segments for p in s.through]
    return pts


def _world(sketch: _Sketch, p) -> tuple:
    u_axis, v_axis, normal = PLANE_FRAMES[sketch.plane]
    return tuple(sketch.offset * n + p[0] * a + p[1] * b for a, b, n in zip(u_axis, v_axis, normal))


def _world_dir(sketch: _Sketch, d) -> tuple:
    u_axis, v_axis, _ = PLANE_FRAMES[sketch.plane]
    return tuple(d[0] * a + d[1] * b for a, b in zip(u_axis, v_axis))


def _cross3(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot3(a, b):
    return sum(x * y for x, y in zip(a, b))


def compiler_for(program: ProgramV2, source: bytes, source_id: str | None, deadline) -> _Compiler:
    """The compiler of a program's own version."""
    if program.version == LANGUAGE_VERSION_V0_11:
        from .lower_v0_11 import CompilerV0_11
        return CompilerV0_11(program, source, source_id, deadline)
    if program.version == LANGUAGE_VERSION_V0_10:
        from .lower_v0_10 import CompilerV0_10
        return CompilerV0_10(program, source, source_id, deadline)
    return _Compiler(program, source, source_id, deadline)


def compile_construction_program(program: ProgramV2, source: bytes, *, source_id: str | None = None,
                                 deadline_s: float = 2.0, clock=time.monotonic,
                                 linear_faults: list | None = None, imports=None, answers=None) -> CompiledConstruction:
    """``linear_faults`` (Reverie 0.3 migration only): a list that collects every double use and dead body
    (MEL-C022, C023) instead of stopping at the first; the caller must refuse the program when it is not empty.
    ``answers`` (Reverie 0.11): the table (``answers.Answers``) that the design's questions are looked up in."""
    start = clock()

    def deadline(span: Span) -> None:
        if clock() - start > deadline_s:
            raise _err('MEL-R006', span, f'compile deadline of {deadline_s:g} s exceeded')
    deadline(program.design_span)
    if not _design_ok(program.design):
        raise _err('MEL-S010', program.design_span, 'design name must be lower case: a letter, then letters, '
                   'digits or _ (at most 64)', 'design')
    if program.unit_kind == 'assembly':  # Reverie 0.5 (U3): LANGUAGE-0.5.md sections 3 to 9
        from .assembly import compile_assembly
        return compile_assembly(program, source, source_id=source_id, deadline=deadline, imports=imports)
    if program.unit_kind == 'solid':  # Reverie 0.7: LANGUAGE-0.7.md section 6
        from .solid import compile_solid
        return compile_solid(program, source, source_id=source_id, deadline=deadline)
    compiler = compiler_for(program, source, source_id, deadline)
    compiler.linear_faults = linear_faults
    compiler.import_fn = imports
    compiler.answers = answers
    return compiler.run()


def _design_ok(name: str) -> bool:
    import re
    return re.fullmatch('[a-z][a-z0-9_]{0,63}', name) is not None


_ZERO = Span(Position(0, 1, 1), Position(0, 1, 1))
