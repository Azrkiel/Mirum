"""What a component is, and the list of them.

A component is a Reverie design that Mirum writes from a few sizes, with what a circuit needs to know: where its terminals are, which way a
wire leaves them, a model for the simulation, and what it stands. The design says in its first comment which component it is and with which
sizes, so a design that was saved, renamed or placed somewhere still leads back here (``of_source``).
"""
from __future__ import annotations

import contextlib
import json
import math
import re
from dataclasses import dataclass, field
from functools import cache
from typing import Callable

from ..shapes import Shape, Size, SizeError, plain
from .draft import Piece, num

MARK = '// mirum component '
_MARKED = re.compile(rb'(?m)^// mirum component (\{.*\})[ \t]*\r?$')
_COLOR = re.compile(rb'(?m)^// color #([0-9a-f]{6})\b')
UP, DOWN, LEFT, RIGHT, FRONT, BACK = (0, 0, 1), (0, 0, -1), (-1, 0, 0), (1, 0, 0), (0, -1, 0), (0, 1, 0)


@dataclass(frozen=True)
class Terminal:
    at: tuple  # mm, in the component's own coordinates
    way: tuple  # the direction in which a wire leaves


@dataclass(frozen=True)
class Component:
    id: str
    title: str
    kind: str  # what it is to a circuit: battery, fan, resistor, ...
    values: dict
    name: str  # what its design is called
    sources: tuple  # Reverie designs, the one that places the others first
    terminals: dict  # name -> Terminal
    model: Callable[[dict], str] = field(repr=False)  # the lines of a sub-circuit between ``pins``; the argument says how it is used
    pins: tuple = ()  # the terminals that the model has, in order
    uses: dict = field(default_factory=dict)  # what can be said about its use: name -> (usual value, least, most)
    limits: dict = field(default_factory=dict)  # volts, amps, watts, supply (least, most), gives (amps)
    rated: dict = field(default_factory=dict)  # {'volts': 12, 'amps': 0.2}: what the model draws there
    facts: tuple = ()  # (what, value as text)
    typical: tuple = ()  # numbers that differ from maker to maker, in words
    basis: tuple = ()  # (what it rests on, address or '')
    size: tuple = ()  # the box it was asked to fill, mm

    def lines(self, name: str, use: dict | None = None) -> str:
        """The sub-circuit ``name`` for the simulation."""
        said = {k: v[0] for k, v in self.uses.items()}
        for k, v in (use or {}).items():
            if k not in said:
                raise SizeError(f'A {self.kind} has no {plain(k, 40)}' + (f'. It has {", ".join(said)}' if said else ''))
            _, low, high = self.uses[k]
            if not low <= v <= high:
                raise SizeError(f'{k} of a {self.kind} is from {low:g} to {high:g}, not {v:g}')
            said[k] = v
        return f'.subckt {name} {" ".join(self.pins)}\n{self.model(said).strip()}\n.ends {name}\n'


@dataclass(frozen=True)
class Family:
    id: str
    title: str
    about: str
    group: str
    sizes: tuple
    ranges: dict  # size -> (least, most)
    draw: Callable = field(repr=False)

    def make(self, values: dict | None = None) -> Component:
        said = {s.key: s.default for s in self.sizes}
        for key, value in (values or {}).items():
            size = next((s for s in self.sizes if s.key == key), None)
            if size is None:
                raise SizeError(f'{self.title} has no size called {plain(key, 40)}. It has {", ".join(said) or "none"}')
            said[key] = value = _choice(size, value) if size.choices else size.parse(value if isinstance(value, str) else str(value))
            low, high = self.ranges.get(key, (None, None))
            if low is not None and not low <= value <= high:
                raise SizeError(f'{size.label} is from {low:g} to {high:g}{" " + size.unit if size.unit else ""}, not {value:g}')
        return self.draw(Drawing(self, said, self.called(said)), **said)

    def called(self, values: dict) -> str:
        """The name of its design: fan in its usual sizes, and otherwise fan_40, with the sizes in their order up to the last that is not
        the usual one. So two of different sizes can be in one assembly."""
        words = [_word(values[s.key]) for s in self.sizes]
        last = max((n for n, s in enumerate(self.sizes, 1) if values[s.key] != s.default), default=0)
        return '_'.join([self.id.replace('-', '_'), *words[:last]])

    def said_by(self, name: str) -> dict | None:
        """The sizes that such a name gives, or None when it is not one."""
        words = name.split('_')[self.id.count('-') + 1:]
        if len(words) > len(self.sizes):
            return None
        out = {}
        for s, word in zip(self.sizes, words):
            if s.choices:
                value = next((c for c in s.choices if _word(c) == word), None)
            else:
                value = float(word.replace('p', '.')) if re.fullmatch(r'\d+(p\d+)?', word) else None
            if value is None:
                return None
            out[s.key] = value
        return out


FAMILIES: dict = {}


def _word(value) -> str:
    """A size inside a name: 0.25 as 0p25, SOT-23 as sot23."""
    if isinstance(value, (int, float)):
        return num(value).replace('.', 'p')
    return re.sub(r'[^a-z0-9]+', '', str(value).lower())


def _choice(size: Size, value):
    """One of its choices, where 5 is the same as 5.0."""
    if isinstance(size.choices[0], (int, float)):
        with contextlib.suppress(ValueError):
            for c in size.choices:
                if float(value) == c:
                    return c
    return size.parse(str(value))


def size(key: str, default, label: str, unit: str = '', *, choices: tuple = (), low: float | None = None, high: float | None = None) -> tuple:
    return Size(key, label, unit, default, tuple(choices)), (low, high)


def family(id: str, title: str, about: str, group: str, *sizes):
    def keep(draw):
        FAMILIES[id] = Family(id, title, about, group, tuple(s for s, _ in sizes), {s.key: r for s, r in sizes if r[0] is not None}, draw)
        return draw
    return keep


def placed(word: str, p: Piece) -> list:
    """The lines of an assembly that put a piece where it stands."""
    if p.spots is None:
        return [f'  place {word} = {p.name}' + (f' {{ move = [0 mm, 0 mm, {num(p.rise)} mm]; }}' if p.rise else ';')]
    out = []
    for n, (turn, spots) in enumerate(p.spots, 1):
        turned = f'turn = [["Z", {num(turn)} deg]]; ' if turn else ''
        out.append(f'  array {word}{"s" if len(p.spots) == 1 else f"s_{n}"} = {p.name} {{ {turned}at = [{", ".join("[" + ", ".join(f"{num(x)} mm" for x in spot) + "]" for spot in spots)}]; }}')
    return out


class Drawing:
    """Collects the pieces of one component and where they go."""

    def __init__(self, family: Family, values: dict, root: str):
        self.family, self.values, self.root = family, values, root
        self.pieces: list = []
        self.items: list = []  # lines that place them
        self.uses: list = []  # other components inside
        self.held: dict = {}  # terminal -> (item, Terminal)
        self.names: dict = {}

    def piece(self, name: str, color: str) -> Piece:
        """A piece that stands where it is drawn."""
        p = Piece(f'{self.root}_{name}', color)
        self.pieces.append(p)
        self.names[p.name] = name
        self.items.append(f'  place {name} = {p.name};')
        return p

    def dressed(self, body) -> dict:
        """The pieces of a part as it stands on a board (``forms.py``), by their words."""
        from . import forms
        out = {}
        for word, p in forms.dress(self.root, body):
            p.name, word = f'{self.root}_{word or "body"}', word or 'body'
            self.pieces.append(p)
            self.names[p.name], out[word] = word, p
            self.items += placed(word, p)
        return out

    def many(self, piece: Piece, name: str, moves: list, turn: str = '') -> None:
        """``piece`` at several places instead of the one where it is drawn."""
        own = f'  place {self.names[piece.name]} = {piece.name};'
        if own in self.items:
            self.items.remove(own)
        turned = f'turn = {turn}; ' if turn else ''
        self.items.append(f'  array {name} = {piece.name} {{ {turned}at = [{", ".join("[" + ", ".join(f"{num(x)} mm" for x in m) + "]" for m in moves)}]; }}')

    def inside(self, other: Component, name: str, moves: list, turn: str = '') -> None:
        """Another component inside this one, at several places."""
        if other not in self.uses:
            self.uses.append(other)
        turned = f'turn = {turn}; ' if turn else ''
        self.items.append(f'  array {name} = {other.name} {{ {turned}at = [{", ".join("[" + ", ".join(f"{num(x)} mm" for x in m) + "]" for m in moves)}]; }}')

    def terminal(self, name: str, piece: Piece, at: tuple, way: tuple) -> None:
        """A place on ``piece``, which stands where it is drawn, for a wire."""
        self.held[name] = (self.names[piece.name], piece, Terminal(tuple(float(num(x)) for x in at), way))

    def point(self, name: str, piece: Piece, at: tuple) -> None:
        """A place where another part is attached, such as a screw hole."""
        self.held[name] = (self.names[piece.name], piece, at)

    def done(self, kind: str, model, pins: tuple, **more) -> Component:
        mark = MARK + json.dumps({'id': self.family.id, 'values': self.values}, sort_keys=True)
        for name, (_, piece, spot) in self.held.items():
            piece.points[name] = spot.at if isinstance(spot, Terminal) else spot
        self.items.sort(key=lambda line: line.startswith('  array '))  # places first, as the language wants
        if len(self.pieces) == 1 and len(self.items) == 1 and not self.uses:
            only = self.pieces[0]
            only.name = self.root
            sources = [only.source(first=mark)]
        else:
            used = [f'  use part {p.name} = {p.name};' for p in self.pieces]
            for c in self.uses:
                used.append(f'  use {"assembly" if len(c.sources) > 1 else "part"} {c.name} = {c.name};')
            given = [f'  export {n} = {item}.{n};' for n, (item, _, _) in self.held.items()]
            sources = ['\n'.join(['language mirum "0.5";', mark, f'assembly {self.root} {{', *used, *self.items, *given, '}', '']),
                       *(p.source() for p in self.pieces), *(s for c in self.uses for s in c.sources)]
        terminals = {n: t for n, (_, _, t) in self.held.items() if isinstance(t, Terminal)}
        return Component(self.family.id, more.pop('title', self.family.title), kind, dict(self.values), self.root, tuple(sources), terminals, model, pins, **more)


@cache
def families() -> dict:
    """Every component by its id."""
    from . import batteries, joints, movers, packages, passives, screens
    order = {m.__name__: n for n, m in enumerate((batteries, screens, movers, joints, packages, passives))}  # as they are listed
    return dict(sorted(FAMILIES.items(), key=lambda f: order[f[1].draw.__module__]))


def make(id: str, values: dict | None = None) -> Component:
    found = families().get(id.replace('_', '-'))
    if found is None:
        raise SizeError(f'There is no component called {plain(id, 60)}. "mirum list components" shows them')
    return found.make(values)


def shape(id: str) -> Shape | None:
    """A component as a shape: its sizes can be changed and it is built like any other."""
    found = families().get(id.replace('_', '-'))
    if found is None:
        return None

    def spec(values):
        from .. import assembly
        sources = [s.encode() for s in found.make(values).sources]
        return sources[0] if len(sources) == 1 else assembly.make_model(sources)
    return Shape(found.id, found.title, found.about, 'STEP', 'under 1 min', found.sizes, spec, timeout_s=600)


def by_name(name: str) -> Component | None:
    """The component that a design calls by ``name``: battery_cylindrical in its usual sizes, battery_cylindrical_21700 in another."""
    for id in sorted(families(), key=len, reverse=True):
        if f'{name}_'.startswith(id.replace('-', '_') + '_') and (values := families()[id].said_by(name)) is not None:
            return families()[id].make(values)
    return None


def designs(name: str) -> tuple:
    """The designs of the component of that name. Empty when there is none."""
    found = by_name(name)
    return tuple(s.encode() for s in found.sources) if found else ()


def within(units) -> dict:
    """Of those designs, [(name, source)], the ones that are a component of Mirum or a piece of one: {name: what the component is called}."""
    units, out = dict(units), {}
    for name in units:
        if name not in out and (found := by_name(name)):
            pieces = {_named(s): s.encode() for s in found.sources}
            if all(units.get(n) == s for n, s in pieces.items()):
                out |= {n: out.get(n, found.title) for n in pieces}
    return out


def in_model(model, name: str) -> Component | None:
    """The component that the design ``name`` of a model is, unless someone changed it."""
    found = of_source(model.sources[name])
    return found if found is not None and all(model.sources.get(_named(s)) == s.encode() for s in found.sources) else None


def _named(source: str) -> str:
    return re.search(r'(?m)^(?:part|assembly) (\w+)', source)[1]


def of_design(design) -> Component | None:
    """The component that a source or a model is, and None when someone changed it since: what Mirum knows about it may not hold then."""
    single = isinstance(design, bytes)
    found = of_source(design if single else dict(design.units).get(design.root, b''))
    if found is None:
        return None
    if single:
        return found if [s.encode() for s in found.sources] == [design.replace(b'\r\n', b'\n')] else None
    from .. import assembly
    return found if dict(assembly.make_model([s.encode() for s in found.sources]).units) == dict(design.units) else None


def guide() -> str:
    """What ChatGPT is told about them."""
    from .boxes import BOXES
    lines = []
    for id, found in families().items():
        c = found.make()
        sizes = ', '.join(f'{s.key} ({"/".join(_word(v) for v in s.choices) if s.choices else s.unit or "number"}, usual {_word(s.default)})' for s in found.sizes)
        low, high = BOXES[id][:3], BOXES[id][3:]
        points = [n for source in c.sources[:1] for n in re.findall(r'(?m)^\s*export (\w+)\b', source)]
        lines.append(f'- {"assembly" if len(c.sources) > 1 else "part"} {c.name}: {found.about.lower()}. From {list(low)} to {list(high)} mm. '
                     + (f'Points {", ".join(points[:10])}{", ..." if len(points) > 10 else ""}. ' if points else '') + (f'Sizes in this order: {sizes}.' if sizes else 'One size.'))
    return GUIDE + '\n'.join(lines)


GUIDE = '''Electrical components that Mirum has. They look like the real ones, so in an assembly use one of these for a battery, screen, fan, motor, speaker, switch,
socket or other component wherever one fits, and write no design for it:
  use part cell = battery_cylindrical;             in its usual sizes
  use assembly blower = fan_40;                    in others: the sizes follow the name in their order, joined by _, and 0.5 is written 0p5
  place cooler = blower { move = [0 mm, 0 mm, 3 mm]; }
"use" says part or assembly as the list does. Each keeps its own coordinates, and its points can be attached to. Give what holds it 0.2 mm of room. When the
user asks for one component alone, reply with kind "shape" and its name with - in place of _.
'''


def record(c: Component) -> dict:
    """What a circuit needs to know about a component, as it is saved beside its solid."""
    return {'component': c.id, 'title': c.title, 'kind': c.kind, 'sizes': c.values,
            'terminals': {n: {'at_mm': list(t.at), 'way': list(t.way)} for n, t in c.terminals.items()},
            'model': c.lines(c.name) if c.pins else None, 'use': {k: {'usual': u, 'least': a, 'most': b} for k, (u, a, b) in c.uses.items()},
            'limits': c.limits, 'rated': c.rated, 'facts': [list(f) for f in c.facts if f[0] != 'ah'],
            'differs_between_makers': list(c.typical), 'rests_on': [list(b) for b in c.basis]}


def of_source(source: bytes) -> Component | None:
    """The component that a design was written for, or None."""
    marked = _MARKED.search(source[:4000])
    if not marked:
        return None
    try:
        said = json.loads(marked[1])
        return make(said['id'], said['values'])
    except (ValueError, KeyError, TypeError, AttributeError, SizeError, RecursionError):
        return None


def color_of(source: bytes) -> list | None:
    """The color that a design asks for in the 3D view, as three numbers up to 1."""
    found = _COLOR.search(source[:4000])
    return [round(int(found[1][k:k + 2], 16) / 255, 3) for k in (0, 2, 4)] if found else None


def resistance(ohms: float) -> str:
    """4700 as 4.7 kohm, for a person."""
    return engineering(ohms, 'ohm')


def engineering(value: float, unit: str) -> str:
    if value == 0:
        return f'0 {unit}'
    power = max(-12, min(9, 3 * math.floor(math.log10(abs(value)) / 3 + 1e-9)))
    letter = {-12: 'p', -9: 'n', -6: 'u', -3: 'm', 0: '', 3: 'k', 6: 'M', 9: 'G'}[power]
    return f'{float(f"{value / 10 ** power:.4g}"):g} {letter}{unit}'
