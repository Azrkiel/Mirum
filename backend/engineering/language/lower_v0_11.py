"""What Reverie 0.11 adds to 0.10 (LANGUAGE-0.11.md sections 2 to 4): names for the lines of a sketch, questions, and components that
share a name. All three are gone after this pass: the record holds numbers, values and expanded steps, as before."""
from __future__ import annotations

from .answers import quantity_text
from .diagnostics import Span, snippet
from .lower_construct import (DIMENSION_VECTORS, PARAM_TYPES, UNITS_V0_2, _err, _LetVal, _Symbol, convert_quantity_exact)
from .lower_v0_10 import CompilerV0_10
from .references import LINE_GROUPS
from .syntax import AskDecl, BinOp, ComponentDecl, LetDecl, ListV2, Neg, Paren, Quantity, Ref, Sqrt, StepDecl, String, UseDecl

__all__ = ['CompilerV0_11', 'LINE_GROUPS', 'signature']

_NOTHING_KNOWN = object()  # an argument whose kind cannot be told before it is worked out, because something in it is wrong


def signature(comp: ComponentDecl) -> str:
    return f"{comp.name}({', '.join(f'{p.name}: {p.type}' for p in comp.params)})"


def _alike(a: str, b: str) -> bool:
    """Whether no argument can tell two parameter types apart."""
    return a == b or {a, b} == {'number', 'count'}


def _inside(value) -> tuple:
    """The values that a value is made of."""
    if isinstance(value, ListV2):
        return value.items
    if isinstance(value, BinOp):
        return value.left, value.right
    if isinstance(value, Neg):
        return (value.operand,)
    if isinstance(value, Sqrt):
        return (value.arg,)
    return (value.inner,) if isinstance(value, Paren) else ()


def _first_name(value, entries: bool) -> Span | None:
    """Where a list in ``value`` has a name that it may not have. ``entries``: the elements of ``value`` may have one."""
    if isinstance(value, ListV2) and value.label is not None:
        return value.label_span
    for item in _inside(value):
        if entries and isinstance(item, ListV2) and item.label is not None:
            found = next((s for x in item.items if (s := _first_name(x, False))), None)
        else:
            found = _first_name(item, False)
        if found is not None:
            return found
    return None


class CompilerV0_11(CompilerV0_10):
    def __init__(self, *args):
        super().__init__(*args)
        self.asked: list[dict] = []
        self.shared: dict[str, list] = {}  # component name -> [(index, declaration)]

    # ------------------------------------------------------------ names for lines (section 2)
    def _item(self, item) -> None:
        for value, entries in self._written(item):
            if (at := _first_name(value, entries)) is not None:
                raise _err('MEL-C046', at, 'only a line of a sketch has a name; this list is none')
        if isinstance(item, AskDecl):
            self._ask(item)
            return
        super()._item(item)

    @staticmethod
    def _written(item) -> list:
        """(value, whether its elements may have names) of everything that an item says."""
        if isinstance(item, LetDecl):
            return [(item.value, True)]  # a whole outline may be a size; where it is used, _value looks again
        fields = item.args if isinstance(item, UseDecl) else item.__dict__.get('fields', ())
        outline = isinstance(item, StepDecl) and item.kind == 'sketch'
        return [(f.value, outline and f.name == 'profile') for f in fields]

    def _value(self, fields, name):
        value = super()._value(fields, name)
        if (at := _first_name(value, name == 'profile')) is not None:
            raise _err('MEL-C046', at, f'only a line of a sketch has a name; {name} takes none', name)
        return value

    def _step_sketch(self, item, fields):
        args, inputs, symbol = super()._step_sketch(item, fields)
        sketch, lines = symbol.sketch, {}
        for k, entry in enumerate(self._value(fields, 'profile').items):
            if entry.label is None:
                continue
            if entry.label in lines:
                raise _err('MEL-C005', entry.label_span, f'two lines of this sketch are called {entry.label!r}', 'profile')
            number = 1 if sketch.form in ('circle', 'loop') else next((n for n, s in enumerate(sketch.segments, 1) if s.origin == k), None)
            if number is None:
                raise _err('MEL-C046', entry.label_span, f'{entry.label!r} names an entry that draws no line', 'profile')
            lines[entry.label] = number
        sketch.lines = lines
        return args, inputs, symbol

    def _resolve_target(self, ref: Ref):
        if len(ref.parts) == 3 and ref.parts[1] in LINE_GROUPS and ref.parts[0] != 'require':
            head = self._lookup(ref)
            if head.kind in ('step', 'name') and head.part is None:
                step, selector, _ = super()._resolve_target(Ref(ref.parts[:1], ref.span))
                sketch = self.symbols[step].sketch
                if selector is None and sketch is not None and self.symbols[step].step_kind != 'sketch':
                    number = sketch.lines.get(ref.parts[2])
                    if number is None:
                        known = ', '.join(sketch.lines) or 'no line with a name'
                        raise _err('MEL-C008', ref.span, f'the sketch of {snippet(step)!r} has no line {snippet(ref.parts[2])!r}; it has {known}')
                    ref = Ref((ref.parts[0], f'{ref.parts[1]}_{number}'), ref.span)
        return super()._resolve_target(ref)

    # ------------------------------------------------------------ questions (section 3)
    def _ask(self, item: AskDecl) -> None:
        if self.program.unit_kind != 'design':
            raise _err('MEL-C048', item.span, 'a part asks for nothing: it is the same for everyone who names its hash')
        if item.type not in PARAM_TYPES or item.type == 'solid':
            raise _err('MEL-C027', item.type_span, f'unknown type {snippet(item.type)!r}; use '
                       + ', '.join(t for t in PARAM_TYPES if t != 'solid'))
        self._cost(1, item.span)
        what = self._text(item.value, item.name)
        table = self.answers
        said = None if table is None else table.answer(item.type, what)
        if said is None:
            near = table.close(item.type, what) if table is not None else []
            where = 'nobody gave a table of answers' if table is None else f'{table.name!r} has no {item.type} for it'
            raise _err('MEL-C047', item.value.span, f'{item.type} "{snippet(what)}": {where}'
                       + (f'; it has {", ".join(near)}' if near else ''), item.name)
        number, unit = quantity_text(said)

        def unfit(why: str):
            return _err('MEL-C047', item.value.span, f'{table.name!r} answers {item.type} "{snippet(what)}" with {said}: {why}', item.name)
        if unit is not None and unit not in UNITS_V0_2:
            raise unfit(f'{snippet(unit)!r} is no unit')
        dimension, exact = convert_quantity_exact(number, unit)
        if DIMENSION_VECTORS[dimension] != PARAM_TYPES[item.type]:
            raise unfit(f'that is no {item.type}')
        if item.type == 'count' and (exact.denominator != 1 or exact < 0):
            raise unfit('a count is a whole number of at least 0')
        value = Quantity(number, unit, item.value.span)
        self._quantity(value, dimension, item.name)  # finite in binary64
        self._declare(item.name, item.name_span, _Symbol('let', item.name_span, value=value))
        self.asked.append({'name': item.name, 'type': item.type, 'what': what, 'answer': said})

    def _more(self) -> dict:
        if not self.asked:
            return {}
        return {'asked': tuple(self.asked), 'answers': {'name': self.answers.name, 'sha256': self.answers.sha256}}

    # ------------------------------------------------------------ components that share a name (section 4)
    def _once(self, comp: ComponentDecl, idx: int) -> None:
        mine = {p.name: p.type for p in comp.params}
        for _, other in self.shared.get(comp.name, ()):
            theirs = {p.name: p.type for p in other.params}
            if set(mine) == set(theirs) and all(_alike(mine[n], theirs[n]) for n in mine):
                raise _err('MEL-C005', comp.name_span, f'component {comp.name!r} is already defined with parameters that no call can tell '
                           f'from these: {signature(other)}')
        self.shared.setdefault(comp.name, []).append((idx, comp))

    def _interface_name(self, comp: ComponentDecl) -> str:
        return comp.name if sum(c.name == comp.name for c in self.program.components) == 1 else signature(comp)

    def _component(self, item: UseDecl) -> tuple:
        seen = [c for c in self.shared.get(item.component, ()) if c[0] < self._visible]
        if len(seen) < 2:
            if not seen:
                raise _err('MEL-C006', item.component_span, f'component {snippet(item.component)!r} is not declared above this use')
            return seen[0]
        given = {a.name: self._kind_of_value(a.value) for a in item.args}
        fits = [c for c in seen if {p.name for p in c[1].params} == set(given) and len(item.args) == len(given)
                and all(self._takes(p.type, given[p.name]) for p in c[1].params)]
        if not fits:
            raise _err('MEL-C049', item.component_span, f'no {item.component!r} takes these arguments; there is '
                       + ' and '.join(signature(c) for _, c in seen))
        return fits[0]  # more than one only when an argument is wrong in itself, which is said when it is worked out

    @staticmethod
    def _takes(kind: str, given) -> bool:
        return given is _NOTHING_KNOWN or given == ('solid' if kind == 'solid' else PARAM_TYPES[kind])

    def _kind_of_value(self, node):
        """'solid', a vector of dimensions, None for what no parameter takes, or _NOTHING_KNOWN. Nothing is worked out and nothing
        is charged: that happens once, when the argument is bound."""
        if isinstance(node, Quantity):
            if node.unit is not None and node.unit not in UNITS_V0_2:
                return _NOTHING_KNOWN
            return DIMENSION_VECTORS['dimensionless' if node.unit is None else UNITS_V0_2[node.unit][0]]
        if isinstance(node, (String, ListV2)):
            return None
        if isinstance(node, Paren):
            return self._kind_of_value(node.inner)
        if isinstance(node, Ref):
            return self._kind_of_name(node)
        if isinstance(node, (Neg, Sqrt)):
            inner = self._kind_of_value(node.operand if isinstance(node, Neg) else node.arg)
            if not isinstance(inner, tuple):
                return _NOTHING_KNOWN
            return inner if isinstance(node, Neg) else \
                tuple(d // 2 for d in inner) if all(d % 2 == 0 for d in inner) else _NOTHING_KNOWN
        left, right = self._kind_of_value(node.left), self._kind_of_value(node.right)
        if not isinstance(left, tuple) or not isinstance(right, tuple) or (node.op in '+-' and left != right):
            return _NOTHING_KNOWN
        return left if node.op in '+-' else tuple(a + b if node.op == '*' else a - b for a, b in zip(left, right))

    def _kind_of_name(self, ref: Ref):
        if ref.parts[0] == 'require':
            held = self.require_values.get(ref.parts[1])
            return _NOTHING_KNOWN if held is None else self._kind_of_value(held)
        symbol = self.symbols.get(ref.parts[0])
        if symbol is None:
            return _NOTHING_KNOWN
        if symbol.kind == 'let':
            if isinstance(symbol.value, _LetVal):
                return tuple(symbol.value.val.dims)
            return self._kind_of_value(symbol.value)
        if symbol.kind == 'name':
            step, selector = symbol.target
        else:
            step, selector = symbol.alias_of or ref.parts[0], None
        whole = selector is None and len(ref.parts) == 1 and symbol.kind in ('step', 'name') and self.symbols[step].produces == 'solid'
        return 'solid' if whole else None
