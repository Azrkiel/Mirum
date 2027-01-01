"""Reverie v0.1 recursive-descent parser (F04).

    program    = "language" "mirum" string ";" "design" identifier "{" { assignment } "}" EOF
    assignment = identifier "=" value ";"
    value      = quantity | string | list
    quantity   = number [ identifier on the same line ]
    list       = "[" [ value { "," value } ] "]"

Budgets (FRAMEWORK.md v0.1): syntax depth 16 (program 1, assignment 2, value 3, each list level +1),
2,000 syntax nodes (program, assignments and every value), 256 elements per list. Depth is checked
before descending, so recursion is bounded at 16 levels whatever the input. The first error stops.
"""
from __future__ import annotations

from dataclasses import replace

from .diagnostics import ReverieError, Span, make, snippet
from .lexer import Token, tokenize
from .syntax import Assignment, ListValue, Program, Quantity, String, Value

SUPPORTED_VERSIONS = frozenset({'0.1'})
MAX_DEPTH = 16
MAX_NODES = 2000
MAX_LIST = 256


def parse(source: bytes | str) -> Program:
    return _Parser(tokenize(source)).program()


def _describe(token: Token) -> str:
    if token.kind == 'eof':
        return 'end of input'
    if token.kind == 'string':
        return 'a string'
    if token.kind == 'number':
        return f'number {snippet(token.text)}'
    return repr(snippet(token.text))


class _Parser:
    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.i = 0
        self.nodes = 0

    # ------------------------------------------------------------ helpers
    @property
    def tok(self) -> Token:
        return self.tokens[self.i]

    def _advance(self) -> Token:
        token = self.tokens[self.i]
        if token.kind != 'eof':
            self.i += 1
        return token

    def _node(self, token: Token) -> None:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise make('MEL-P009', token.span)

    def _unexpected(self, expected: str):
        token = self.tok
        if token.kind == 'eof':
            return make('MEL-P011', token.span, f'Unexpected end of input; expected {expected}')
        if token.kind == 'keyword' and expected.startswith('a name'):
            return make('MEL-L008', token.span, f'{token.text!r} is reserved')
        return make('MEL-P004', token.span, f'Expected {expected}, found {_describe(token)}')

    def _punct(self, ch: str, expected: str | None = None) -> Token:
        if self.tok.kind == 'punct' and self.tok.text == ch:
            return self._advance()
        if ch == ';' and self.tok.kind != 'eof':
            previous = self.tokens[self.i - 1]
            raise make('MEL-P005', previous.span, f'Missing ; after {_describe(previous)}')
        raise self._unexpected(expected or repr(ch))

    def _keyword(self, word: str) -> Token:
        if self.tok.kind == 'keyword' and self.tok.text == word:
            return self._advance()
        raise self._unexpected(repr(word))

    def _name(self) -> Token:
        if self.tok.kind == 'ident':
            return self._advance()
        raise self._unexpected('a name')

    # ------------------------------------------------------------ grammar
    def program(self) -> Program:
        first = self.tok
        if first.kind == 'eof':
            raise make('MEL-P001', first.span)
        if not (first.kind == 'keyword' and first.text == 'language'):
            raise make('MEL-P002', first.span, f'Expected language mirum "0.1"; found {_describe(first)}')
        self._advance()
        if not (self.tok.kind == 'keyword' and self.tok.text == 'mirum'):
            raise make('MEL-P002', self.tok.span, f'Expected mirum after language; found {_describe(self.tok)}')
        self._advance()
        if self.tok.kind != 'string':
            raise self._unexpected('the language version string')
        version = self._advance()
        if version.text not in SUPPORTED_VERSIONS:
            raise make('MEL-P003', version.span, f'Unsupported language version {snippet(version.text)!r}; '
                       'supported: "0.1"')
        self._punct(';')
        self._node(first)
        design = self._keyword('design')
        name = self._name()
        self._punct('{')
        assignments: list[Assignment] = []
        seen: set[str] = set()
        while not (self.tok.kind == 'punct' and self.tok.text == '}'):
            if self.tok.kind == 'eof':
                raise make('MEL-P011', self.tok.span, 'Unexpected end of input; expected } to close the design')
            assignment = self._assignment()
            if assignment.name in seen:
                raise make('MEL-P006', assignment.name_span, f'{assignment.name!r} is assigned more than once')
            seen.add(assignment.name)
            assignments.append(assignment)
        close = self._advance()
        if self.tok.kind != 'eof':
            raise make('MEL-P007', self.tok.span)
        return Program(version.text, name.text, tuple(assignments), Span(first.span.start, close.span.end),
                       name.span, Span(design.span.start, close.span.end))

    def _assignment(self) -> Assignment:
        name = self._name()
        self._node(name)
        self._punct('=', "'='")
        value = self._value(depth=3)
        end = self._punct(';')
        return Assignment(name.text, value, Span(name.span.start, end.span.end), name.span)

    def _value(self, depth: int) -> Value:
        token = self.tok
        if depth > MAX_DEPTH:
            raise make('MEL-P008', token.span)
        if token.kind == 'number':
            self._advance()
            self._node(token)
            unit = None
            end = token.span.end
            if self.tok.kind == 'ident' and self.tok.span.start.line == token.span.end.line:
                unit_token = self._advance()
                unit, end = unit_token.text, unit_token.span.end
            return Quantity(token.text, unit, Span(token.span.start, end))
        if token.kind == 'string':
            self._advance()
            self._node(token)
            return String(token.text, token.span)
        if token.kind == 'punct' and token.text == '[':
            return self._list(depth)
        raise self._unexpected('a number, string or list')

    def _list(self, depth: int) -> ListValue:
        open_ = self._advance()
        self._node(open_)
        items: list[Value] = []
        if not (self.tok.kind == 'punct' and self.tok.text == ']'):
            while True:
                if len(items) >= MAX_LIST:
                    raise make('MEL-P010', self.tok.span)
                items.append(self._value(depth + 1))
                if self.tok.kind == 'punct' and self.tok.text == ',':
                    self._advance()
                    continue
                break
        close = self._punct(']', "',' or ']'")
        return ListValue(tuple(items), Span(open_.span.start, close.span.end))


# ---------------------------------------------------------------- Reverie 0.2 (LANGUAGE-0.2.md)

import re as _re

from .lexer import Comment, decode, tokenize_v0_2
from .syntax import (Field, LetDecl, ListV2, NameDecl, Notes, ProgramV2, Ref, RequireDecl, StepDecl,
                     ValueV2)

V0_2 = '0.2'
MAX_VALUE_DEPTH_V0_2 = 32  # LANGUAGE-0.2.md section 8: expression depth
_HEADER = _re.compile(r'(?:[ \t\r\n]|//[^\n]*(?:\n|$))*language[ \t\r\n]+mirum[ \t\r\n]+"([^"\\\n]*)"')


def sniff_version(source: bytes | str) -> str | None:
    """The header version string of a source, or None (then the v0.1 frontend reports the error).

    Never raises: a source that fails the whole-input checks goes to the v0.1 path, which reports
    them in the frozen order."""
    try:
        text = decode(source)
    except ReverieError:
        return None
    match = _HEADER.match(text)
    return match.group(1) if match else None


def parse_v0_2(source: bytes | str) -> ProgramV2:
    tokens, comments = tokenize_v0_2(source)
    return _ParserV2(tokens, comments).program()


class _ParserV2(_Parser):
    VERSION = V0_2
    MOST = MAX_LIST  # elements of a list

    def __init__(self, tokens: list[Token], comments: list[Comment]):
        super().__init__(tokens)
        self.comments = comments
        self.ci = 0

    # ------------------------------------------------------------ comments
    def _take_before(self, offset: int) -> tuple[str, ...]:
        out = []
        while self.ci < len(self.comments) and self.comments[self.ci].span.start.offset < offset:
            out.append(self.comments[self.ci].text)
            self.ci += 1
        return tuple(out)

    def _take_trailing(self, line: int) -> str | None:
        if self.ci < len(self.comments):
            c = self.comments[self.ci]
            if (not c.own_line and c.span.start.line == line
                    and c.span.start.offset < self.tok.span.start.offset):
                self.ci += 1
                return c.text
        return None

    def _leading(self) -> tuple[str, ...]:
        return self._take_before(self.tok.span.start.offset)

    def _close_notes(self, leading: tuple[str, ...], close: Token) -> Notes:
        return Notes(leading, self._take_trailing(close.span.end.line))

    def _node(self, token: Token) -> None:  # 0.2 has no syntax-node budget beyond the token cap
        return None

    # ------------------------------------------------------------ grammar
    def program(self) -> ProgramV2:
        first = self.tok
        if first.kind == 'eof':
            raise make('MEL-P001', first.span)
        header_lead = self._leading()
        self._keyword('language')
        self._keyword('mirum')
        if self.tok.kind != 'string':
            raise self._unexpected('the language version string')
        version = self._advance()
        if version.text != self.VERSION:
            raise make('MEL-P003', version.span, f'Unsupported language version {snippet(version.text)!r}; '
                       'supported: "0.1", "0.2"')
        semi = self._punct(';')
        header_notes = Notes(header_lead, self._take_trailing(semi.span.end.line))
        components = self._components()
        design_lead = self._leading()
        design = self._block_keyword()
        name = self._name()
        header, design_notes = self._unit_open(design_lead, name)
        items = []
        while True:
            lead = self._leading()
            if self.tok.kind == 'punct' and self.tok.text == '}':
                close = self._advance()
                close_notes = self._close_notes(lead, close)
                break
            if self.tok.kind == 'eof':
                raise make('MEL-P011', self.tok.span, 'Unexpected end of input; expected } to close the design')
            items.append(self._item(lead))
        if self.tok.kind != 'eof':
            raise make('MEL-P007', self.tok.span)
        end_comments = self._take_before(1 << 62)
        return ProgramV2(version.text, name.text, tuple(items), Span(first.span.start, close.span.end),
                         name.span, Span(design.span.start, close.span.end), header_notes, design_notes,
                         close_notes, end_comments, components, design.text, header)

    def _components(self) -> tuple:
        return ()  # Reverie 0.4 declares components here

    def _block_keyword(self) -> Token:
        return self._keyword('design')  # Reverie 0.4 (U2) also takes 'part'

    def _unit_open(self, lead: tuple[str, ...], name: Token) -> tuple[tuple, Notes]:
        """The block's '{' and its notes; Reverie 0.4 (U2) reads a part's exports and clauses before it."""
        brace = self._punct('{')
        return (), Notes(lead, self._take_trailing(brace.span.end.line))

    def _item(self, lead: tuple[str, ...]):
        tok = self.tok
        if tok.kind == 'keyword' and tok.text == 'let':
            self._advance()
            name = self._name()
            self._punct('=', "'='")
            value = self._value(3)
            end = self._punct(';')
            return LetDecl(name.text, value, Span(tok.span.start, end.span.end), name.span,
                           self._notes(lead, end))
        if tok.kind == 'keyword' and tok.text == 'name':
            self._advance()
            name = self._name()
            self._punct('=', "'='")
            if self.tok.kind != 'ident':
                raise self._unexpected('a reference such as plate.start_cap')
            target = self._ref()
            end = self._punct(';')
            return NameDecl(name.text, target, Span(tok.span.start, end.span.end), name.span,
                            self._notes(lead, end))
        if tok.kind == 'keyword' and tok.text == 'require':
            self._advance()
            brace = self._punct('{')
            notes = Notes(lead, self._take_trailing(brace.span.end.line))
            fields, close, close_notes = self._block()
            return RequireDecl(fields, Span(tok.span.start, close.span.end), notes, close_notes)
        if tok.kind != 'ident':
            raise self._unexpected('a name')
        nxt = self.tokens[self.i + 1]
        if nxt.kind == 'ident':  # step: kind name {
            kind = self._advance()
            name = self._advance()
            brace = self._punct('{', "'{'")
            notes = Notes(lead, self._take_trailing(brace.span.end.line))
            fields, close, close_notes = self._block()
            return StepDecl(kind.text, name.text, fields, Span(kind.span.start, close.span.end), kind.span,
                            name.span, notes, close_notes)
        return self._field(lead)

    def _notes(self, lead: tuple[str, ...], end: Token) -> Notes:
        extra = ()  # comments inside the statement were collected by its values or stay leading
        return Notes(lead + extra, self._take_trailing(end.span.end.line))

    def _block(self):
        fields = []
        while True:
            lead = self._leading()
            if self.tok.kind == 'punct' and self.tok.text == '}':
                close = self._advance()
                return tuple(fields), close, self._close_notes(lead, close)
            if self.tok.kind == 'eof':
                raise make('MEL-P011', self.tok.span, 'Unexpected end of input; expected } to close the block')
            fields.append(self._field(lead))

    def _field(self, lead: tuple[str, ...]) -> Field:
        name = self._name()
        self._punct('=', "'='")
        value = self._value(3)
        mid = self._take_before(self.tok.span.start.offset)  # e.g. a comment between the value and ';'
        end = self._punct(';')
        return Field(name.text, value, Span(name.span.start, end.span.end), name.span,
                     Notes(lead + mid, self._take_trailing(end.span.end.line)))

    def _ref(self) -> Ref:
        first = self._advance()
        parts = [first.text]
        end = first.span.end
        while self.tok.kind == 'punct' and self.tok.text == '.':
            self._advance()
            if self.tok.kind != 'ident':
                raise self._unexpected('a name after .')
            part = self._advance()
            parts.append(part.text)
            end = part.span.end
        return Ref(tuple(parts), Span(first.span.start, end))

    def _value(self, depth: int) -> ValueV2:
        token = self.tok
        if depth - 2 > MAX_VALUE_DEPTH_V0_2:
            raise make('MEL-R004', token.span, f'values nested deeper than {MAX_VALUE_DEPTH_V0_2}')
        if token.kind == 'ident' or (token.kind == 'keyword' and token.text == 'require'):
            if token.kind == 'keyword':
                self._advance()
                if not (self.tok.kind == 'punct' and self.tok.text == '.'):
                    raise self._unexpected("'.' after require")
                self._advance()
                if self.tok.kind != 'ident':
                    raise self._unexpected('a requirement name after require.')
                field_tok = self._advance()
                return Ref(('require', field_tok.text), Span(token.span.start, field_tok.span.end))
            return self._ref()
        if token.kind == 'punct' and token.text == '[':
            return self._list_v2(depth)
        return super()._value(depth if depth <= MAX_DEPTH else MAX_DEPTH)

    def _element(self, depth: int) -> ValueV2:
        return self._value(depth)  # Reverie 0.11 lets a line of a sketch have a name

    def _list_v2(self, depth: int) -> ListV2:
        open_ = self._advance()
        items, notes = [], []
        while True:
            lead = self._leading()
            if self.tok.kind == 'punct' and self.tok.text == ']':
                close = self._advance()
                return ListV2(tuple(items), Span(open_.span.start, close.span.end), tuple(notes), lead)
            if len(items) >= self.MOST:
                raise make('MEL-P010', self.tok.span, None if self.MOST == MAX_LIST else f'List longer than {self.MOST:,} elements')
            if items:
                raise self._unexpected("',' or ']'")
            while True:
                item = self._element(depth + 1)
                items.append(item)
                last = self.tokens[self.i - 1]
                if self.tok.kind == 'punct' and self.tok.text == ',':
                    last = self._advance()
                    trailing = self._take_trailing(last.span.end.line)
                    notes.append(Notes(lead, trailing))
                    lead = self._leading()
                    if self.tok.kind == 'punct' and self.tok.text == ']':
                        raise self._unexpected('a value after ,')
                    if len(items) >= self.MOST:
                        raise make('MEL-P010', self.tok.span, None if self.MOST == MAX_LIST else f'List longer than {self.MOST:,} elements')
                    continue
                trailing = self._take_trailing(last.span.end.line)
                notes.append(Notes(lead, trailing))
                break


# ---------------------------------------------------------------- Reverie 0.3 (LANGUAGE-0.3.md): arithmetic

from .lexer import tokenize_v0_3  # noqa: E402
from .syntax import BinOp, Neg, Paren, Sqrt  # noqa: E402

V0_3 = '0.3'
CONSTRUCTION_VERSIONS = (V0_2, V0_3)


def parse_v0_3(source: bytes | str) -> ProgramV2:
    tokens, comments = tokenize_v0_3(source)
    return _ParserV3(tokens, comments).program()


def parse_construction(source: bytes | str) -> ProgramV2:
    """Parse a 0.2 or 0.3 source with its own frontend (the header picks it)."""
    return parse_v0_3(source) if sniff_version(source) == V0_3 else parse_v0_2(source)


class _ParserV3(_ParserV2):
    """0.2 grammar with expressions wherever a value may stand:

        expr  = term { ("+" | "-") term }
        term  = unary { ("*" | "/") unary }
        unary = "-" unary | primary
        primary = quantity | reference | string | list | "(" expr ")" | "sqrt" "(" expr ")"

    Each nesting level (operator, unary minus, parentheses, sqrt, list) counts toward the depth cap of 32
    (MEL-R004). A unary minus directly on a number literal is folded into the literal, so ``-5 mm`` is the same
    tree as in 0.2."""

    VERSION = V0_3

    def _is(self, text: str) -> bool:
        return self.tok.kind == 'punct' and self.tok.text == text

    def _depth(self, depth: int) -> None:
        if depth - 2 > MAX_VALUE_DEPTH_V0_2:
            raise make('MEL-R004', self.tok.span, f'values nested deeper than {MAX_VALUE_DEPTH_V0_2}')

    def _value(self, depth: int) -> ValueV2:
        self._depth(depth)
        left = self._term(depth)
        while self._is('+') or self._is('-'):
            op = self._advance()
            self._depth(depth + 1)
            right = self._term(depth + 1)
            left = BinOp(op.text, left, right, Span(left.span.start, right.span.end), op.span)
        return left

    def _term(self, depth: int) -> ValueV2:
        left = self._unary(depth)
        while self._is('*') or self._is('/'):
            op = self._advance()
            self._depth(depth + 1)
            right = self._unary(depth + 1)
            left = BinOp(op.text, left, right, Span(left.span.start, right.span.end), op.span)
        return left

    def _unary(self, depth: int) -> ValueV2:
        if self._is('-'):
            minus = self._advance()
            self._depth(depth + 1)
            operand = self._unary(depth + 1)
            span = Span(minus.span.start, operand.span.end)
            if isinstance(operand, Quantity) and not operand.number.startswith('-'):
                return Quantity('-' + operand.number, operand.unit, span)
            return Neg(operand, span)
        return self._primary(depth)

    def _primary(self, depth: int) -> ValueV2:
        token = self.tok
        if self._is('('):
            self._advance()
            self._depth(depth + 1)
            inner = self._value(depth + 1)
            close = self._punct(')', "')'")
            return Paren(inner, Span(token.span.start, close.span.end))
        if token.kind == 'keyword' and token.text == 'sqrt':
            self._advance()
            self._punct('(', "'(' after sqrt")
            self._depth(depth + 1)
            arg = self._value(depth + 1)
            close = self._punct(')', "')'")
            return Sqrt(arg, Span(token.span.start, close.span.end), token.span)
        if token.kind == 'number' or token.kind == 'string':
            return _Parser._value(self, depth if depth <= MAX_DEPTH else MAX_DEPTH)
        return _ParserV2._value(self, depth)


# ---------------------------------------------------------------- Reverie 0.4 (LANGUAGE-0.4.md)

from .lexer import tokenize_v0_4, tokenize_v0_5, tokenize_v0_6, tokenize_v0_7, tokenize_v0_8, tokenize_v0_11  # noqa: E402
from .syntax import (AskDecl, BoardDecl, CheckDecl, Clause, Compare, ComponentDecl, ContentHash, ExportDecl, ImportDecl,  # noqa: E402
                     JointDecl, Measured, Param, PlaceDecl, Ref, UseDecl)

V0_4 = '0.4'
V0_5 = '0.5'  # Reverie 0.5 (LANGUAGE-0.5.md): 0.4 plus typed faces and edges (R4)
V0_6 = '0.6'  # Reverie 0.6 (LANGUAGE-0.6.md): boards. Not a construction version: a circuit engine makes them
V0_7 = '0.7'  # Reverie 0.7 (LANGUAGE-0.7.md): assemblies with joints, and solids
V0_8 = '0.8'  # Reverie 0.8 (LANGUAGE-0.8.md): devices. Not a construction version either: a device wires what an assembly holds
V0_10 = '0.10'  # Reverie 0.10 (LANGUAGE-0.10.md): designs, parts and assemblies with coils, moves, free curves and joints that follow
V0_11 = '0.11'  # Reverie 0.11 (LANGUAGE-0.11.md): designs and parts with named lines, questions and components that share a name
CONSTRUCTION_VERSIONS = (V0_2, V0_3, V0_4, V0_5, V0_7, V0_10, V0_11)


def parse_v0_4(source: bytes | str) -> ProgramV2:
    tokens, comments = tokenize_v0_4(source)
    return _ParserV4(tokens, comments).program()


def parse_v0_5(source: bytes | str) -> ProgramV2:
    tokens, comments = tokenize_v0_5(source)
    return _ParserV5(tokens, comments).program()


def parse_v0_6(source: bytes | str) -> ProgramV2:
    tokens, comments = tokenize_v0_6(source)
    return _ParserV6(tokens, comments).program()


def parse_v0_8(source: bytes | str) -> ProgramV2:
    tokens, comments = tokenize_v0_8(source)
    return _ParserV8(tokens, comments).program()


def parse_v0_7(source: bytes | str) -> ProgramV2:
    tokens, comments = tokenize_v0_7(source)
    return _ParserV7(tokens, comments).program()


def parse_v0_10(source: bytes | str) -> ProgramV2:
    tokens, comments = tokenize_v0_7(source)  # the words of 0.7
    return _ParserV10(tokens, comments).program()


def parse_v0_11(source: bytes | str) -> ProgramV2:
    tokens, comments = tokenize_v0_11(source)
    return _ParserV11(tokens, comments).program()


def parse_construction(source: bytes | str) -> ProgramV2:  # noqa: F811 - 0.4 joins the 0.2 and 0.3 frontends
    """Parse a 0.2, 0.3 or 0.4 source with its own frontend (the header picks it)."""
    version = sniff_version(source)
    if version == V0_4:
        return parse_v0_4(source)
    if version == V0_5:
        return parse_v0_5(source)
    if version == V0_7:
        return parse_v0_7(source)
    if version == V0_10:
        return parse_v0_10(source)
    if version == V0_11:
        return parse_v0_11(source)
    return parse_v0_3(source) if version == V0_3 else parse_v0_2(source)


class _ParserV4(_ParserV3):
    """0.3 plus components, declared between the header and the design:

        component = "component" name "(" [param {"," param}] ")" "{" {item} "}"
        param     = name ":" type
        use       = "use" name name "{" {name "=" value ";"} "}"      (an item of a design or a body)
    """

    VERSION = V0_4
    pending_lead: tuple[str, ...] | None = None  # comments read before the design header, kept for it

    def _components(self) -> tuple:
        out = []
        while True:
            lead = self._leading()
            if not (self.tok.kind == 'keyword' and self.tok.text == 'component'):
                self.pending_lead = lead
                return tuple(out)
            out.append(self._component(lead))

    def _leading(self) -> tuple[str, ...]:
        pending = self.pending_lead
        if pending is not None:
            self.pending_lead = None
            return pending + super()._leading()
        return super()._leading()

    def _component(self, lead) -> ComponentDecl:
        tok = self._advance()
        name = self._name()
        self._punct('(', "'('")
        params = []
        if not self._is(')'):
            while True:
                pname = self._name()
                self._punct(':', "':'")
                ptype = self._param_type()
                where, end = (), ptype.span.end
                if self.tok.kind == 'keyword' and self.tok.text == 'where':
                    self._advance()
                    where = self._compares()
                    end = where[-1].span.end
                params.append(Param(pname.text, ptype.text, Span(pname.span.start, end), pname.span,
                                    ptype.span, where))
                if self._is(','):
                    self._advance()
                    continue
                break
        close_paren = self._punct(')', "')'")
        clauses = []
        trailing = self._take_trailing(close_paren.span.end.line)
        while True:
            clead = self._leading()
            if not (self.tok.kind == 'keyword' and self.tok.text in ('requires', 'ensures')):
                break
            clauses.append(self._clause(clead))
        brace = self._punct('{', "'{'")
        if trailing is None:
            trailing = self._take_trailing(brace.span.end.line)
            after_brace = ()
        else:  # a comment after the clauses' brace moves to its own line above the first item
            extra = self._take_trailing(brace.span.end.line)
            after_brace = (extra,) if extra is not None else ()
        if clead or after_brace:
            self.pending_lead = clead + after_brace
        notes = Notes(lead, trailing)
        items = []
        self.in_component = True
        while True:
            ilead = self._leading()
            if self._is('}'):
                close = self._advance()
                close_notes = self._close_notes(ilead, close)
                break
            if self.tok.kind == 'eof':
                raise make('MEL-P011', self.tok.span, 'Unexpected end of input; expected } to close the component')
            items.append(self._item(ilead))
        self.in_component = False
        return ComponentDecl(name.text, tuple(params), tuple(items), Span(tok.span.start, close.span.end),
                             name.span, notes, close_notes, tuple(clauses))

    def _param_type(self) -> Token:
        return self._name()

    # R3: contract clauses
    COMPARISONS = ('<', '<=', '>', '>=', '==', '!=')

    def _compares(self) -> tuple:
        parts = [self._compare()]
        while self.tok.kind == 'keyword' and self.tok.text == 'and':
            self._advance()
            parts.append(self._compare())
        return tuple(parts)

    def _compare(self) -> Compare:
        left = self._value(1)
        if not (self.tok.kind == 'punct' and self.tok.text in self.COMPARISONS):
            raise self._unexpected('a comparison (< <= > >= == !=)')
        op = self._advance()
        right = self._value(1)
        return Compare(op.text, left, right, Span(left.span.start, right.span.end), op.span)

    def _clause(self, lead):
        tok = self._advance()
        if tok.text == 'requires':
            parts = self._compares()
            end = self._punct(';', "';'")
            return Clause('requires', parts, Span(tok.span.start, end.span.end),
                          Notes(lead, self._take_trailing(end.span.end.line)))
        mode = self._name()
        if mode.text == 'value':
            parts = self._compares()
            end = self._punct(';', "';'")
            return Clause('ensures_value', parts, Span(tok.span.start, end.span.end),
                          Notes(lead, self._take_trailing(end.span.end.line)))
        if mode.text != 'measured':
            raise make('MEL-P004', mode.span, f'Expected value or measured after ensures, found {_describe(mode)}')
        measure = self._name()
        self._punct('(', "'('")
        subjects = []
        while True:
            subj = self._name()
            subjects.append(Ref((subj.text,), subj.span))
            if self._is(','):
                self._advance()
                continue
            break
        self._punct(')', "')'")
        if not (self.tok.kind == 'punct' and self.tok.text in self.COMPARISONS):
            raise self._unexpected('a comparison (< <= > >= == !=)')
        op = self._advance()
        limit = self._value(1)
        end = self._punct(';', "';'")
        return Measured(measure.text, tuple(subjects), op.text, limit, Span(tok.span.start, end.span.end),
                        measure.span, op.span, Notes(lead, self._take_trailing(end.span.end.line)))

    # U2: parts and imports (section 13)
    in_component: bool = False
    items_seen: bool = False  # a design or part body item other than an import was read

    unit_kind: str = 'design'

    def _block_keyword(self) -> Token:
        if self.tok.kind == 'keyword' and self.tok.text == 'part':
            self.unit_kind = 'part'
            return self._advance()
        return self._keyword('design')

    def _unit_open(self, lead, name):
        if self.unit_kind not in ('part', 'solid'):
            return super()._unit_open(lead, name)
        trailing = self._take_trailing(name.span.end.line)
        header = []
        hlead: tuple[str, ...] = ()
        while True:
            hlead = self._leading()
            tok = self.tok
            if tok.kind == 'keyword' and tok.text == 'export':
                self._advance()
                ename = self._name()
                self._punct('=', "'='")
                value = self._value(3)
                end = self._punct(';', "';'")
                header.append(ExportDecl(ename.text, value, Span(tok.span.start, end.span.end), ename.span,
                                         Notes(hlead, self._take_trailing(end.span.end.line))))
            elif tok.kind == 'keyword' and tok.text == 'ensures':
                clause = self._clause(hlead)
                if clause.kind != 'ensures_measured':
                    raise make('MEL-P004', clause.span, 'A part states ensures measured clauses only; value '
                               'clauses belong to components')
                header.append(clause)
            else:
                break
        brace = self._punct('{', "'{'")
        if trailing is None:
            trailing = self._take_trailing(brace.span.end.line)
            after_brace = ()
        else:
            extra = self._take_trailing(brace.span.end.line)
            after_brace = (extra,) if extra is not None else ()
        if hlead or after_brace:
            self.pending_lead = hlead + after_brace
        return tuple(header), Notes(lead, trailing)

    def _import(self, lead, tok) -> ImportDecl:
        self._advance()  # part
        name = self._name()
        self._punct('=', "'='")
        target = self.tok
        if target.kind == 'hash':
            kind = 'hash'
        elif target.kind == 'string':
            kind = 'string'
        elif target.kind == 'ident':
            kind = 'name'
        else:
            raise self._unexpected('sha256: and the part\'s content hash')
        self._advance()
        end = self._punct(';', "';'")
        return ImportDecl(name.text, target.text, kind, Span(tok.span.start, end.span.end), name.span,
                          target.span, Notes(lead, self._take_trailing(end.span.end.line)))

    def _item(self, lead: tuple[str, ...]):
        tok = self.tok
        if tok.kind == 'keyword' and tok.text == 'use' and self.tokens[self.i + 1].kind == 'keyword' \
                and self.tokens[self.i + 1].text == 'part':
            if self.in_component:
                raise make('MEL-P004', tok.span, 'A component cannot import a part; imports belong to a design '
                           'or part body')
            if self.items_seen:
                raise make('MEL-P004', tok.span, 'Imports come first in a design or part body')
            self._advance()
            return self._import(lead, tok)
        if not self.in_component:
            self.items_seen = True
        if tok.kind == 'keyword' and tok.text == 'use':
            self._advance()
            comp = self._name()
            name = self._name()
            brace = self._punct('{', "'{'")
            notes = Notes(lead, self._take_trailing(brace.span.end.line))
            args, close, close_notes = self._block()
            return UseDecl(comp.text, name.text, args, Span(tok.span.start, close.span.end), comp.span, name.span,
                           notes, close_notes)
        return super()._item(lead)


class _ParserV5(_ParserV4):
    """Reverie 0.5: the 0.4 grammar (R4's kinds are checked by the compiler) plus assembly units (U3):

        assembly = "assembly" name "{" {import} {let | place | export | check} "}"
        import   = "use" ("part" | "assembly") name "=" hash ";"
        place    = ("place" | "array") name "=" name (";" | "{" {name "=" value ";"} "}")
        export   = "export" name "=" ref ";"
        check    = "check" "clearance" "(" name ["," name] ")" comparison value ";" | "check" "no_interference" ";"
    """

    VERSION = V0_5

    def _block_keyword(self) -> Token:
        if self.tok.kind == 'keyword' and self.tok.text == 'assembly':
            self.unit_kind = 'assembly'
            return self._advance()
        return super()._block_keyword()

    def _item(self, lead: tuple[str, ...]):
        tok = self.tok
        nxt = self.tokens[self.i + 1]
        if tok.kind == 'keyword' and tok.text == 'use' and nxt.kind == 'keyword' and nxt.text == 'assembly':
            if self.in_component:
                raise make('MEL-P004', tok.span, 'A component cannot import an assembly')
            if self.items_seen:
                raise make('MEL-P004', tok.span, 'Imports come first in a body')
            self._advance()
            item = self._import(lead, tok)
            return ImportDecl(item.name, item.target, item.target_kind, item.span, item.name_span, item.target_span,
                              item.notes, 'assembly')
        if self.unit_kind == 'assembly' and tok.kind == 'keyword' and not self.in_component:
            if tok.text in ('place', 'array'):
                self.items_seen = True
                return self._place(lead)
            if tok.text == 'export':
                self.items_seen = True
                self._advance()
                name = self._name()
                self._punct('=', "'='")
                value = self._value(3)
                end = self._punct(';', "';'")
                return ExportDecl(name.text, value, Span(tok.span.start, end.span.end), name.span,
                                  Notes(lead, self._take_trailing(end.span.end.line)))
            if tok.text == 'check':
                self.items_seen = True
                return self._check(lead)
        return super()._item(lead)

    def _place(self, lead):
        tok = self._advance()
        name = self._name()
        self._punct('=', "'='")
        child = self._name()
        if self._is(';'):
            end = self._advance()
            return PlaceDecl(tok.text, name.text, child.text, (), Span(tok.span.start, end.span.end), name.span,
                             child.span, Notes(lead, self._take_trailing(end.span.end.line)))
        brace = self._punct('{', "'{' or ';'")
        notes = Notes(lead, self._take_trailing(brace.span.end.line))
        fields, close, close_notes = self._block()
        return PlaceDecl(tok.text, name.text, child.text, fields, Span(tok.span.start, close.span.end), name.span,
                         child.span, notes, close_notes)

    def _other_check(self, tok, what, lead):
        """A check that only a later version has."""
        return None

    def _check(self, lead):
        tok = self._advance()
        what = self._name()
        if what.text == 'no_interference':
            end = self._punct(';', "';'")
            return CheckDecl('no_interference', (), None, None, Span(tok.span.start, end.span.end), what.span,
                             Notes(lead, self._take_trailing(end.span.end.line)))
        if what.text != 'clearance':
            if (other := self._other_check(tok, what, lead)) is not None:
                return other
            raise make('MEL-P004', what.span, f'Expected clearance or no_interference after check, found '
                       f'{_describe(what)}')
        self._punct('(', "'('")
        subjects = []
        while True:
            subj = self._name()
            subjects.append(Ref((subj.text,), subj.span))
            if self._is(','):
                self._advance()
                continue
            break
        self._punct(')', "')'")
        if not (self.tok.kind == 'punct' and self.tok.text in self.COMPARISONS):
            raise self._unexpected('a comparison (>=)')
        op = self._advance()
        limit = self._value(1)
        end = self._punct(';', "';'")
        return CheckDecl('clearance', tuple(subjects), op.text, limit, Span(tok.span.start, end.span.end), what.span,
                         Notes(lead, self._take_trailing(end.span.end.line)))


class _ParserV6(_ParserV5):
    """Reverie 0.6: one board (LANGUAGE-0.6.md). Its words are the 0.5 words; its items are its own:

        board    = "board" name "{" {let | item | check} "}"
        item     = ("stack" | "outline" | "limits") block | "automatic" (";" | block)
                 | "hole" name block | ("track" | "via" | "area" | "load") name block
                 | ("part" | "source") name "=" name block
                 | "net" name "=" list ";"
                 | "simulate" name (";" | block)
        check    = "check" name ["(" ref {"," ref} ")" comparison value] ";"
        block    = "{" {name "=" value ";"} "}"
        ref      = name {"." (name | digits)}
    """

    VERSION = V0_6
    BARE = ('stack', 'outline', 'limits', 'automatic')
    NAMED = ('hole', 'part', 'net', 'source', 'track', 'via', 'simulate')
    LATER = ('area', 'load')

    def _components(self) -> tuple:
        return ()

    def _block_keyword(self) -> Token:
        if self.tok.kind == 'keyword' and self.tok.text == 'board':
            self.unit_kind = 'board'
            return self._advance()
        if self.tok.kind == 'keyword' and self.tok.text in ('design', 'part', 'assembly', 'component'):
            raise make('MEL-C036', self.tok.span, f'A 0.6 file is a board. A {self.tok.text} is written in 0.5')
        return self._keyword('board')

    def _name(self) -> Token:
        # Inside a block and as the name of a pin, a word such as via or hole is only a name.
        if self.in_block and self.tok.kind == 'keyword':
            return self._advance()
        return super()._name()

    in_block: bool = False

    def _fields(self, lead):
        brace = self._punct('{', "'{'")
        notes = Notes(lead, self._take_trailing(brace.span.end.line))
        self.in_block = True
        fields, close, close_notes = self._block()
        self.in_block = False
        return fields, close, notes, close_notes

    def _field(self, lead):
        name = self._name()
        self.in_block = False  # a value reads names as everywhere
        self._punct('=', "'='")
        value = self._value(3)
        mid = self._take_before(self.tok.span.start.offset)
        end = self._punct(';')
        self.in_block = True
        return Field(name.text, value, Span(name.span.start, end.span.end), name.span,
                     Notes(lead + mid, self._take_trailing(end.span.end.line)))

    def _item(self, lead: tuple[str, ...]):
        tok = self.tok
        word = tok.text if tok.kind in ('ident', 'keyword') else ''
        if tok.kind == 'keyword' and word == 'let':
            return super()._item(lead)
        if tok.kind == 'keyword' and word == 'check':
            return self._check(lead)
        if tok.kind == 'ident' and word in self.BARE:
            self._advance()
            if word == 'automatic' and self._is(';'):
                end = self._advance()
                return BoardDecl(word, None, None, (), None, Span(tok.span.start, end.span.end), tok.span, tok.span,
                                 Notes(lead, self._take_trailing(end.span.end.line)))
            fields, close, notes, close_notes = self._fields(lead)
            return BoardDecl(word, None, None, fields, None, Span(tok.span.start, close.span.end), tok.span, tok.span,
                             notes, close_notes)
        # area and load came later than the keywords. They are words only where an item starts, so they stay free as names.
        if not (tok.kind == 'keyword' and word in self.NAMED or tok.kind == 'ident' and word in self.LATER):
            if tok.kind == 'eof' or tok.kind == 'punct':
                raise self._unexpected('an item of a board')
            raise make('MEL-C036', tok.span, f'A board cannot hold {snippet(tok.text)!r}. It holds let, stack, outline, '
                       'limits, hole, part, net, source, load, track, via, area, automatic, simulate and check')
        self._advance()
        name = self._name()
        kind = None
        if word in ('part', 'net', 'source'):
            self._punct('=', "'='")
            if word == 'net':
                value = self._value(3)
                end = self._punct(';', "';'")
                return BoardDecl(word, name.text, None, (), value, Span(tok.span.start, end.span.end), name.span,
                                 name.span, Notes(lead, self._take_trailing(end.span.end.line)))
            kind = self._name()
        elif word == 'simulate':
            kind = name
            if self._is(';'):
                end = self._advance()
                return BoardDecl(word, None, kind.text, (), None, Span(tok.span.start, end.span.end), kind.span,
                                 kind.span, Notes(lead, self._take_trailing(end.span.end.line)))
        fields, close, notes, close_notes = self._fields(lead)
        return BoardDecl(word, None if word == 'simulate' else name.text, kind.text if kind else None, fields, None,
                         Span(tok.span.start, close.span.end), name.span, (kind or name).span, notes, close_notes)

    def _ref(self) -> Ref:
        first = self._advance()
        parts, end = [first.text], first.span.end
        while self._is('.'):
            self._advance()
            if self.tok.kind not in ('ident', 'keyword'):
                raise self._unexpected('a name after .')
            part = self._advance()
            parts.append(part.text)
            end = part.span.end
        return Ref(tuple(parts), Span(first.span.start, end))

    def _check(self, lead):
        tok = self._advance()
        what = self._name()
        subjects, op, limit = [], None, None
        if self._is('('):
            self._advance()
            while True:
                if self.tok.kind != 'ident':
                    raise self._unexpected('a name')
                subjects.append(self._ref())
                if not self._is(','):
                    break
                self._advance()
            self._punct(')', "')'")
            if not (self.tok.kind == 'punct' and self.tok.text in self.COMPARISONS):
                raise self._unexpected('a comparison (<= or >=)')
            op = self._advance().text
            limit = self._value(3)
        end = self._punct(';', "';'")
        return CheckDecl(what.text, tuple(subjects), op, limit, Span(tok.span.start, end.span.end), what.span,
                         Notes(lead, self._take_trailing(end.span.end.line)))


class _ParserV7(_ParserV5):
    """An assembly of 0.5 with joints, or a solid (LANGUAGE-0.7.md):

        joint = "joint" name "=" name "{" {name "=" value ";"} "}"
        check = ... | "check" "moves" "(" name {"," name} ")" ";"
        solid = "solid" name {"export" name "=" value ";"} "{" {let | name "=" (hash | value) ";"} "}"
    """

    VERSION = V0_7

    def _block_keyword(self) -> Token:
        tok = self.tok
        if tok.kind == 'keyword' and tok.text == 'solid':
            self.unit_kind = 'solid'
            return self._advance()
        if not (tok.kind == 'keyword' and tok.text == 'assembly'):
            raise make('MEL-C040', tok.span, 'a 0.7 file is an assembly or a solid; designs and parts are 0.5, and boards are 0.6')
        return super()._block_keyword()

    def _field(self, lead):
        if self.unit_kind != 'solid' or self.tok.kind != 'ident' or self.tokens[min(self.i + 2, len(self.tokens) - 1)].kind != 'hash':
            return super()._field(lead)
        name = self._name()
        self._punct('=', "'='")
        value = self._advance()
        end = self._punct(';')
        return Field(name.text, ContentHash(value.text, value.span), Span(name.span.start, end.span.end), name.span,
                     Notes(lead, self._take_trailing(end.span.end.line)))

    def _item(self, lead: tuple[str, ...]):
        tok = self.tok
        if not (tok.kind == 'keyword' and tok.text == 'joint'):
            return super()._item(lead)
        self.items_seen = True
        self._advance()
        name = self._name()
        self._punct('=', "'='")
        motion = self._name()
        brace = self._punct('{', "'{'")
        notes = Notes(lead, self._take_trailing(brace.span.end.line))
        fields, close, close_notes = self._block()
        return JointDecl(name.text, motion.text, fields, Span(tok.span.start, close.span.end), name.span, motion.span, notes, close_notes)

    def _other_check(self, tok, what, lead):
        if what.text != 'moves':
            return None
        self._punct('(', "'('")
        subjects = []
        while True:
            subj = self._name()
            subjects.append(Ref((subj.text,), subj.span))
            if not self._is(','):
                break
            self._advance()
        self._punct(')', "')'")
        end = self._punct(';', "';'")
        return CheckDecl('moves', tuple(subjects), None, None, Span(tok.span.start, end.span.end), what.span,
                         Notes(lead, self._take_trailing(end.span.end.line)))


class _ParserV10(_ParserV7):
    """A design, a part or an assembly of LANGUAGE-0.10.md. The grammar is that of 0.7: the new steps are step kinds and the new laws
    are fields of a joint."""

    VERSION = V0_10
    MOST = 2000  # a gear of 60 teeth is an outline of 360 entries

    def _block_keyword(self) -> Token:
        if self.tok.kind == 'keyword' and self.tok.text == 'solid':
            raise make('MEL-C040', self.tok.span, 'a 0.10 file is a design, a part or an assembly; solids are 0.7')
        return _ParserV5._block_keyword(self)

    def _param_type(self) -> Token:
        """``solid`` is a word since 0.7, and still what a component calls a body that it is given."""
        return self._advance() if self.tok.kind == 'keyword' and self.tok.text == 'solid' else super()._param_type()


class _ParserV11(_ParserV10):
    """Reverie 0.11: the 0.10 grammar of a design or a part, plus

        entry = [name ":"] list                       (an element of a list; the compiler says where a name may stand)
        ask   = "ask" name ":" type "=" string ";"    (an item)
    """

    VERSION = V0_11

    def _block_keyword(self) -> Token:
        if self.tok.kind == 'keyword' and self.tok.text in ('solid', 'assembly'):
            raise make('MEL-C040', self.tok.span, 'a 0.11 file is a design or a part; an assembly is 0.10 or older and places '
                       'parts of every version, and solids are 0.7')
        return super()._block_keyword()

    def _element(self, depth: int):
        nxt = self.tokens[self.i + 1] if self.i + 1 < len(self.tokens) else self.tok
        if self.tok.kind == 'ident' and nxt.kind == 'punct' and nxt.text == ':':
            name = self._advance()
            self._advance()
            if not self._is('['):
                raise self._unexpected('the line that the name is for, such as ["line", ...]')
            entry = self._value(depth)
            return replace(entry, label=name.text, label_span=name.span)
        return super()._element(depth)

    def _item(self, lead: tuple[str, ...]):
        tok = self.tok
        if tok.kind == 'keyword' and tok.text == 'ask':
            if not self.in_component:
                self.items_seen = True
            self._advance()
            name = self._name()
            self._punct(':', "':'")
            kind = self._name()
            self._punct('=', "'='")
            if self.tok.kind != 'string':
                raise self._unexpected('what is asked for, in quotes')
            what = self._advance()
            end = self._punct(';')
            return AskDecl(name.text, kind.text, String(what.text, what.span), Span(tok.span.start, end.span.end), name.span,
                           kind.span, self._notes(lead, end))
        return super()._item(lead)


class _ParserV8(_ParserV6):
    """Reverie 0.8: one device (LANGUAGE-0.8.md). Its words are the 0.5 words; its items are like those of a board:

        device   = "device" name "{" {let | use | item | check} "}"
        use      = "use" ("part" | "assembly") name "=" (hash | name) ";"
        item     = "part" name "=" ref (";" | block)
                 | "net" name "=" list ";" | "wire" name block
                 | "simulate" name (";" | block)
        check    = "check" name ["(" ref {"," ref} ")"] [comparison value] ";"
    """

    VERSION = V0_8
    HOLDS = 'It holds let, use, part, net, wire, simulate and check'

    def _block_keyword(self) -> Token:
        if self.tok.kind == 'keyword' and self.tok.text == 'device':
            self.unit_kind = 'device'
            return self._advance()
        if self.tok.kind == 'keyword' and self.tok.text in ('design', 'part', 'assembly', 'component'):
            raise make('MEL-C043', self.tok.span, f'A 0.8 file is a device. A {self.tok.text} is written in 0.5')
        return self._keyword('device')

    def _item(self, lead: tuple[str, ...]):
        tok = self.tok
        word = tok.text if tok.kind in ('ident', 'keyword') else ''
        if tok.kind == 'keyword' and word in ('let', 'check', 'net', 'simulate'):
            return super()._item(lead)
        if tok.kind == 'keyword' and word == 'use':
            self._advance()
            unit = self.tok
            if not (unit.kind == 'keyword' and unit.text in ('part', 'assembly')):
                raise self._unexpected('part or assembly')
            item = self._import(lead, tok)
            return ImportDecl(item.name, item.target, item.target_kind, item.span, item.name_span, item.target_span, item.notes, unit.text)
        if tok.kind == 'keyword' and word == 'part':
            self._advance()
            name = self._name()
            self._punct('=', "'='")
            if self.tok.kind not in ('ident', 'keyword'):
                raise self._unexpected('where the part is, like body.motor')
            where = self._ref()
            if self._is(';'):
                end = self._advance()
                return BoardDecl('part', name.text, where.text, (), where, Span(tok.span.start, end.span.end), name.span, where.span,
                                 Notes(lead, self._take_trailing(end.span.end.line)))
            fields, close, notes, close_notes = self._fields(lead)
            return BoardDecl('part', name.text, where.text, fields, where, Span(tok.span.start, close.span.end), name.span, where.span, notes, close_notes)
        if tok.kind == 'ident' and word == 'wire':  # a word only where an item starts, so it stays free as a name
            self._advance()
            name = self._name()
            fields, close, notes, close_notes = self._fields(lead)
            return BoardDecl('wire', name.text, None, fields, None, Span(tok.span.start, close.span.end), name.span, name.span, notes, close_notes)
        if tok.kind in ('eof', 'punct'):
            raise self._unexpected('an item of a device')
        raise make('MEL-C043', tok.span, f'A device cannot hold {snippet(tok.text)!r}. {self.HOLDS}')

    def _check(self, lead):
        """Also a limit on the whole device, which names nothing: ``check runtime >= 6 h;``."""
        nxt = self.tokens[self.i + 2]
        if not (nxt.kind == 'punct' and nxt.text in self.COMPARISONS):
            return super()._check(lead)
        tok, what, op = self._advance(), self._name(), self._advance()
        limit = self._value(3)
        end = self._punct(';', "';'")
        return CheckDecl(what.text, (), op.text, limit, Span(tok.span.start, end.span.end), what.span, Notes(lead, self._take_trailing(end.span.end.line)))
