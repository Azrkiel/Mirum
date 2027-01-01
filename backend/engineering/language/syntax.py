"""Reverie v0.1 syntax tree (F04). Spans never take part in equality: two trees are equal when they
mean the same source text modulo layout and comments (used by the formatter round trip)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Union

from .diagnostics import Span


@dataclass(frozen=True)
class Quantity:
    number: str  # exactly as written; converted to binary64 only by the lowering
    unit: str | None
    span: Span = field(compare=False, repr=False)


@dataclass(frozen=True)
class String:
    value: str  # decoded
    span: Span = field(compare=False, repr=False)


@dataclass(frozen=True)
class ListValue:
    items: tuple['Value', ...]
    span: Span = field(compare=False, repr=False)


Value = Union[Quantity, String, ListValue]


@dataclass(frozen=True)
class Assignment:
    name: str
    value: Value
    span: Span = field(compare=False, repr=False)  # name through the closing ';'
    name_span: Span = field(compare=False, repr=False)


@dataclass(frozen=True)
class Program:
    version: str
    design: str
    assignments: tuple[Assignment, ...]
    span: Span = field(compare=False, repr=False)  # the whole program
    design_span: Span = field(compare=False, repr=False)  # the design name
    block_span: Span = field(compare=False, repr=False)  # 'design' through the closing '}'

    def get(self, name: str) -> Assignment | None:
        return next((a for a in self.assignments if a.name == name), None)


# ---------------------------------------------------------------- Reverie 0.2 (LANGUAGE-0.2.md)
# Comments never take part in equality either: a tree is equal to the tree of its formatted source.

@dataclass(frozen=True)
class Notes:
    """Comments attached to a statement or list item: own-line comments above it, one after it."""
    leading: tuple[str, ...] = ()
    trailing: str | None = None


_NO_NOTES = Notes()


@dataclass(frozen=True)
class Ref:
    parts: tuple[str, ...]
    span: Span = field(compare=False, repr=False)

    @property
    def text(self) -> str:
        return '.'.join(self.parts)


@dataclass(frozen=True)
class ContentHash:
    """Reverie 0.7: ``sha256:<64 hex digits>`` as the value of a solid's ``file``."""
    text: str
    span: Span = field(compare=False, repr=False)


@dataclass(frozen=True)
class ListV2:
    items: tuple['ValueV2', ...]
    span: Span = field(compare=False, repr=False)
    item_notes: tuple[Notes, ...] = field(default=(), compare=False, repr=False)
    closing: tuple[str, ...] = field(default=(), compare=False, repr=False)  # own-line comments before ]
    label: str | None = None  # Reverie 0.11: ``back: ["line", ...]``, the name of a line of a sketch
    label_span: Span | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class BinOp:
    """Reverie 0.3: ``left op right`` with op one of + - * /. ``op_span`` is the operator token."""
    op: str
    left: 'ValueV2'
    right: 'ValueV2'
    span: Span = field(compare=False, repr=False)
    op_span: Span = field(compare=False, repr=False)


@dataclass(frozen=True)
class Neg:
    """Reverie 0.3: unary minus on anything but a number literal (``-5 mm`` stays a Quantity)."""
    operand: 'ValueV2'
    span: Span = field(compare=False, repr=False)


@dataclass(frozen=True)
class Sqrt:
    """Reverie 0.3: ``sqrt(arg)``. ``op_span`` is the ``sqrt`` keyword."""
    arg: 'ValueV2'
    span: Span = field(compare=False, repr=False)
    op_span: Span = field(compare=False, repr=False)


@dataclass(frozen=True)
class Paren:
    """Reverie 0.3: ``( inner )``, kept so the formatter writes the source's grouping back."""
    inner: 'ValueV2'
    span: Span = field(compare=False, repr=False)


EXPRESSION_NODES = (BinOp, Neg, Sqrt, Paren)
ValueV2 = Union[Quantity, String, ListV2, Ref, BinOp, Neg, Sqrt, Paren, ContentHash]


@dataclass(frozen=True)
class Field:
    name: str
    value: ValueV2
    span: Span = field(compare=False, repr=False)  # name through ';'
    name_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)


@dataclass(frozen=True)
class LetDecl:
    name: str
    value: ValueV2
    span: Span = field(compare=False, repr=False)
    name_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)


@dataclass(frozen=True)
class AskDecl:
    """Reverie 0.11: ``ask name: type = "what";``, a value that the design needs from outside (LANGUAGE-0.11.md section 3)."""
    name: str
    type: str
    value: String  # what is asked for
    span: Span = field(compare=False, repr=False)  # 'ask' through ';'
    name_span: Span = field(compare=False, repr=False)
    type_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)


@dataclass(frozen=True)
class NameDecl:
    name: str
    target: Ref
    span: Span = field(compare=False, repr=False)
    name_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)


@dataclass(frozen=True)
class StepDecl:
    kind: str
    name: str
    fields: tuple[Field, ...]
    span: Span = field(compare=False, repr=False)  # kind through '}'
    kind_span: Span = field(compare=False, repr=False)
    name_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)  # header line
    close_notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)  # the closing brace

    def get(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)


@dataclass(frozen=True)
class RequireDecl:
    fields: tuple[Field, ...]
    span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    close_notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)

    def get(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)


@dataclass(frozen=True)
class UseDecl:
    """Reverie 0.4: ``use component instance { p = value; ... }``, an item of a design or a component body."""
    component: str
    name: str
    args: tuple[Field, ...]
    span: Span = field(compare=False, repr=False)  # 'use' through '}'
    component_span: Span = field(compare=False, repr=False)
    name_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    close_notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)


@dataclass(frozen=True)
class ImportDecl:
    """Reverie 0.4 (U2): ``use part name = sha256:<hex>;``, first in a design or part body. ``target_kind`` is
    ``hash`` for a ``sha256:`` token, ``string`` for a quoted path or URL and ``name`` for a bare name; the
    compiler refuses the last two (MEL-C029) and checks the hash form."""
    name: str
    target: str
    target_kind: str
    span: Span = field(compare=False, repr=False)  # 'use' through ';'
    name_span: Span = field(compare=False, repr=False)
    target_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    unit: str = 'part'  # Reverie 0.5 (U3): 'part' or 'assembly' (``use assembly``)


@dataclass(frozen=True)
class PlaceDecl:
    """Reverie 0.5 (U3): ``place name = child;``, ``place name = child { fields }`` or ``array name = child { fields }``
    in an assembly body (LANGUAGE-0.5.md sections 4 and 5)."""
    kind: str  # 'place' | 'array'
    name: str
    child: str
    fields: tuple[Field, ...]
    span: Span = field(compare=False, repr=False)
    name_span: Span = field(compare=False, repr=False)
    child_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    close_notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)

    def get(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)


@dataclass(frozen=True)
class CheckDecl:
    """Reverie 0.5 (U3): ``check clearance(a) >= d;``, ``check clearance(a, b) >= d;`` or ``check no_interference;``
    in an assembly body (LANGUAGE-0.5.md section 7)."""
    check: str  # 'clearance' | 'no_interference' | 'moves' (0.7, with joints as subjects and no limit)
    subjects: tuple  # Refs
    op: str | None
    limit: object  # ValueV2 or None
    span: Span = field(compare=False, repr=False)
    check_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)


@dataclass(frozen=True)
class JointDecl:
    """Reverie 0.7: ``joint name = hinge { fields }`` or ``joint name = slide { fields }`` in an assembly (LANGUAGE-0.7.md)."""
    name: str
    motion: str  # 'hinge' | 'slide', or whatever stands there
    fields: tuple[Field, ...]
    span: Span = field(compare=False, repr=False)
    name_span: Span = field(compare=False, repr=False)
    kind_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    close_notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    kind: str = 'joint'

    def get(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)


@dataclass(frozen=True)
class BoardDecl:
    """Reverie 0.6: one item of a board (LANGUAGE-0.6.md): ``stack { }``, ``hole H1 { }``, ``part R1 = resistor { }``,
    ``net VCC = [..];``, ``track VCC { }``, ``simulate op;``. A name or a kind that the form does not have is None."""
    item: str  # 'stack' | 'outline' | 'limits' | 'hole' | 'part' | 'net' | 'source' | 'load' | 'track' | 'via' | 'area' | 'automatic' | 'simulate'
    name: str | None
    kind: str | None  # of a part, a source or a simulation
    fields: tuple[Field, ...]
    value: object  # the pins of a net
    span: Span = field(compare=False, repr=False)
    name_span: Span = field(compare=False, repr=False)
    kind_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    close_notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)


ItemV2 = Union[Field, LetDecl, AskDecl, NameDecl, StepDecl, RequireDecl, UseDecl, ImportDecl, PlaceDecl, CheckDecl, JointDecl, BoardDecl]


@dataclass(frozen=True)
class ExportDecl:
    """Reverie 0.4 (U2): ``export name = step.selector;`` or ``export name = [x, y, z];`` in a part's header."""
    name: str
    value: 'ValueV2'
    span: Span = field(compare=False, repr=False)
    name_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    kind: str = 'export'


@dataclass(frozen=True)
class Compare:
    """Reverie 0.4 (R3): ``left op right`` in a contract clause, op one of < <= > >= == !=."""
    op: str
    left: 'ValueV2'
    right: 'ValueV2'
    span: Span = field(compare=False, repr=False)
    op_span: Span = field(compare=False, repr=False)


@dataclass(frozen=True)
class Clause:
    """Reverie 0.4 (R3): ``requires c and ...;`` (kind ``requires``) or ``ensures value c and ...;`` (``ensures_value``)."""
    kind: str
    parts: tuple[Compare, ...]
    span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)


@dataclass(frozen=True)
class Measured:
    """Reverie 0.4 (R3): ``ensures measured measure(s[, t]) op limit;``."""
    measure: str
    subjects: tuple['Ref', ...]
    op: str
    limit: 'ValueV2'
    span: Span = field(compare=False, repr=False)
    measure_span: Span = field(compare=False, repr=False)
    op_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    kind: str = 'ensures_measured'


@dataclass(frozen=True)
class Param:
    """Reverie 0.4: one component parameter ``name: type`` with an optional ``where`` refinement (R3)."""
    name: str
    type: str
    span: Span = field(compare=False, repr=False)
    name_span: Span = field(compare=False, repr=False)
    type_span: Span = field(compare=False, repr=False)
    where: tuple[Compare, ...] = ()


@dataclass(frozen=True)
class ComponentDecl:
    """Reverie 0.4: ``component name(p: type, ...) { items }``, declared between the header and the design."""
    name: str
    params: tuple[Param, ...]
    items: tuple[ItemV2, ...]
    span: Span = field(compare=False, repr=False)
    name_span: Span = field(compare=False, repr=False)
    notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    close_notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    clauses: tuple = ()  # R3: Clause and Measured, in source order, between the parameters and the body


@dataclass(frozen=True)
class ProgramV2:
    version: str
    design: str
    items: tuple[ItemV2, ...]
    span: Span = field(compare=False, repr=False)
    design_span: Span = field(compare=False, repr=False)
    block_span: Span = field(compare=False, repr=False)
    header_notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    design_notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    close_notes: Notes = field(default=_NO_NOTES, compare=False, repr=False)
    end_comments: tuple[str, ...] = field(default=(), compare=False, repr=False)
    components: tuple[ComponentDecl, ...] = ()  # Reverie 0.4: in source order, before the design
    unit_kind: str = 'design'  # Reverie 0.4 (U2): 'design' or 'part'; 0.5 (U3): or 'assembly'; 0.6: 'board'; 0.7: or 'solid'
    header: tuple = ()  # Reverie 0.4 (U2): a part's ExportDecl and Measured clauses, in source order
