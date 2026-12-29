"""Reverie 0.6: boards (LANGUAGE-0.6.md).

A board is a circuit, the copper that carries it and what both have to stand. ``compile_board`` checks names, units and
limits and lowers the source to its record (``mirum_board_ir_v0_1``): the plain description that the circuit engine takes
(``morpheus_make_v1``), and the checks. It asks no engine: which packages there are, and whether a check holds, is the
engine's to say. ``places`` leads from a part, a net or a check back to its place in the source.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from .diagnostics import Span, make, snippet
from .expressions import Interval, Val, _Evaluator
from .parser import V0_6, parse_v0_6, sniff_version
from .syntax import BoardDecl, CheckDecl, LetDecl, ListV2, Quantity, Ref, String

__all__ = ['BOARD_RECORD_VERSION', 'COMPILER_VERSION', 'CompiledBoard', 'compile_board', 'engine_refusal']

BOARD_RECORD_VERSION = 'mirum_board_ir_v0_1'
COMPILER_VERSION = 'mirum_mel_compiler_v0_6'
DEADLINE_S = 2.0
MAX_WORK = 1_000_000
WORK = 10  # each item
MAX_SIZE = 2000  # mm
AREA_SPOKE, AREA_LEAST = 0.5, 0.25  # mm: what the engine takes where the source is silent

# Over (length, mass, time, temperature, angle, current), in mm, kg, s, K, deg and A. A volt is a million kg mm2 / (s3 A).
_D = {
    'length': (1, 0, 0, 0, 0, 0), 'angle': (0, 0, 0, 0, 1, 0), 'dimensionless': (0, 0, 0, 0, 0, 0),
    'time': (0, 0, 1, 0, 0, 0), 'frequency': (0, 0, -1, 0, 0, 0), 'current': (0, 0, 0, 0, 0, 1),
    'voltage': (2, 1, -3, 0, 0, -1), 'resistance': (2, 1, -3, 0, 0, -2), 'capacitance': (-2, -1, 4, 0, 0, 2),
    'inductance': (2, 1, -2, 0, 0, -2), 'power': (2, 1, -3, 0, 0, 0), 'mass': (0, 1, 0, 0, 0, 0),
    'density': (-3, 1, 0, 0, 0, 0), 'temperature': (0, 0, 0, 1, 0, 0),
}
_NAME = {v: k for k, v in _D.items()}
# One of the unit that the record uses, in the units above.
_ONE = {'voltage': Fraction(10**6), 'resistance': Fraction(10**6), 'inductance': Fraction(10**6), 'power': Fraction(10**6),
        'capacitance': Fraction(1, 10**6)}
_UNIT = {'length': 'mm', 'angle': 'deg', 'dimensionless': '1', 'time': 's', 'frequency': 'Hz', 'current': 'A', 'voltage': 'V',
         'resistance': 'ohm', 'capacitance': 'F', 'inductance': 'H', 'power': 'W', 'mass': 'kg', 'density': 'kg_per_mm3',
         'temperature': 'K'}
_BASE = ('mm', 'kg', 's', 'K', 'deg', 'A')
UNITS = {
    'uV': ('voltage', -6), 'mV': ('voltage', -3), 'V': ('voltage', 0), 'kV': ('voltage', 3),
    'uA': ('current', -6), 'mA': ('current', -3), 'A': ('current', 0),
    'mohm': ('resistance', -3), 'ohm': ('resistance', 0), 'kohm': ('resistance', 3), 'Mohm': ('resistance', 6),
    'pF': ('capacitance', -12), 'nF': ('capacitance', -9), 'uF': ('capacitance', -6), 'mF': ('capacitance', -3),
    'F': ('capacitance', 0),
    'nH': ('inductance', -9), 'uH': ('inductance', -6), 'mH': ('inductance', -3), 'H': ('inductance', 0),
    'mW': ('power', -3), 'W': ('power', 0), 'Hz': ('frequency', 0), 'kHz': ('frequency', 3), 'MHz': ('frequency', 6),
    'ns': ('time', -9), 'us': ('time', -6), 'ms': ('time', -3), 's': ('time', 0),
}

KINDS = {
    'resistor': 'resistance', 'capacitor': 'capacitance', 'polarized_capacitor': 'capacitance', 'inductor': 'inductance',
    **dict.fromkeys(('diode', 'zener', 'led', 'npn', 'pnp', 'nmos', 'pmos', 'potentiometer', 'crystal', 'fuse', 'button',
                     'connector', 'chip'), 'text'),
}
MODELLED = ('diode', 'zener', 'led', 'npn', 'pnp', 'nmos', 'pmos')
TWO_PINS = ('resistor', 'capacitor', 'polarized_capacitor', 'inductor', 'diode', 'zener', 'led')
DOES = ('input', 'output', 'bidirectional', 'tri_state', 'passive', 'free', 'unspecified', 'power_in', 'power_out', 'open_collector',
        'open_emitter', 'no_connect')
LAYERS = {1: ('bottom',), 2: ('top', 'bottom'), 4: ('top', 'inner1', 'inner2', 'bottom')}

# The fields of each item: how each is read, and whether it has to be there.
_STACK = {'layers': 'layers', 'thickness': 'above', 'copper': 'above', 'inner_copper': 'above', 'material': 'text'}
_LIMITS = dict.fromkeys(('clearance', 'track_width', 'edge', 'hole', 'hole_to_hole', 'via', 'ring', 'drill'), 'length')
FIELDS = {
    'stack': (_STACK, ()), 'limits': (_LIMITS, ()),
    'outline': ({'size': 'size', 'corner': 'length', 'points': 'places'}, ()),
    'hole': ({'at': 'place', 'drill': 'above'}, ('at', 'drill')),
    'part': ({'package': 'text', 'at': 'place', 'turn': 'angle', 'side': 'side', 'value': 'value', 'model': 'model', 'pins': 'pins'},
             ('package',)),
    'dc': ({'plus': 'net', 'minus': 'net', 'voltage': 'voltage'}, ('plus', 'minus', 'voltage')),
    'sine': ({'plus': 'net', 'minus': 'net', 'peak': 'voltage', 'frequency': 'frequency', 'offset': 'voltage'},
             ('plus', 'minus', 'peak', 'frequency')),
    'load': ({'from': 'connector', 'current': 'current', 'resistance': 'resistance', 'inductance': 'inductance'}, ()),
    'track': ({'width': 'above', 'points': 'way', 'layer': 'layer', 'bend': 'bend'}, ('width', 'points')),
    'via': ({'at': 'place', 'size': 'above', 'drill': 'above'}, ('at', 'size', 'drill')),
    'area': ({'layer': 'layer', 'points': 'places', 'clearance': 'length', 'least_width': 'above', 'pads': 'pads', 'gap': 'length',
              'spoke': 'above'}, ()),
    'automatic': ({'width': 'above', 'widths': 'widths', 'via': 'bore'}, ()),
    'op': ({}, ()),
    'transient': ({'step': 'time', 'stop': 'time'}, ('step', 'stop')),
    'ac': ({'from': 'frequency', 'to': 'frequency', 'points': 'points'}, ('from', 'to', 'points')),
}
ORDER = {'stack': 0, 'outline': 0, 'limits': 0, 'hole': 0, 'part': 1, 'net': 2, 'source': 3, 'load': 3, 'track': 4, 'via': 4, 'area': 4, 'automatic': 4, 'simulate': 5}
CHECKS = {'voltage': 'voltage', 'current': 'current', 'power': 'power', 'swing': 'voltage', 'frequency': 'frequency', 'pulse': 'time',
          'rules': None, 'works': None}
MOVING = ('swing', 'frequency', 'pulse')  # what only a simulation over time can tell
_UNIT_NAME = re.compile(r'[a-z][a-z0-9_]{0,63}')
_PART_NAME = re.compile(r'[A-Za-z][A-Za-z_0-9]{0,27}[0-9]')


def _dims_text(dims: tuple) -> str:
    if dims in _NAME:
        return _UNIT[_NAME[dims]]
    return '*'.join(u if p == 1 else f'{u}^{p}' for u, p in zip(_BASE, dims) if p)


def _convert(number: str, unit: str | None) -> tuple[str, Fraction]:
    """The exact value of a literal, in the units of ``_D``."""
    if unit in UNITS:
        dim, power = UNITS[unit]
        return dim, Fraction(Decimal(number)) * Fraction(10) ** power * _ONE.get(dim, 1)
    from .lower_construct import convert_quantity_exact
    return convert_quantity_exact(number, unit)


class _Arith(_Evaluator):
    """The arithmetic of 0.3 with electric current as one more dimension."""

    def run(self, node) -> Val:
        if isinstance(node, Quantity):
            try:
                dim, exact = self.convert(node.number, node.unit)
            except KeyError:
                raise make('MEL-C011', node.span, f'unknown unit {snippet(node.unit or "")!r}') from None
            try:
                return Val(_D[dim], exact, float(exact))
            except OverflowError:
                raise make('MEL-C012', node.span, 'the value is too large') from None
        return super().run(node)


@dataclass(frozen=True)
class CompiledBoard:
    name: str
    record: dict
    ir_bytes: bytes
    ir_sha256: str
    work_units: int
    places: dict  # ('part', 'R1') and the like -> Span
    unit_kind: str = 'board'

    @property
    def description(self) -> dict:
        """What the engine makes the board from."""
        return self.record['board']

    @property
    def checks(self) -> list:
        return self.record['checks']

    @property
    def loads(self) -> list:
        """What is plugged into the board: ``{on, from, current, flows}``, a flow being ``{from, to, amps}`` between two pins, or
        ``{on, resistance, inductance, between}`` with the two pins."""
        return self.record.get('loads', [])


def _number(val: Val, dim: str) -> float | int:
    """The value in the record's unit: exact, then rounded once."""
    one = _ONE.get(dim, Fraction(1))
    x = float(val.exact / one) if isinstance(val.exact, Fraction) else val.f / float(one)
    return int(x) if x == int(x) and abs(x) < 1e15 else x


def _engineering(x: float) -> str:
    """4700 as 4.7k: how a value stands on a drawing."""
    if x == 0:
        return '0'
    d = Decimal(repr(float(x))).normalize()
    power = min(max((d.adjusted() // 3) * 3, -12), 9)
    letter = {-12: 'p', -9: 'n', -6: 'u', -3: 'm', 0: '', 3: 'k', 6: 'M', 9: 'G'}[power]
    return format(d.scaleb(-power).normalize(), 'f') + letter


class _Board:
    FIELDS, KINDS_OF_NAMES = FIELDS, {'part': 'R1', 'source': 'V1', 'hole': 'H1'}
    UNITS = UNITS

    def __init__(self, program, source: bytes, source_id, deadline_s: float, clock):
        self.program, self.source, self.source_id = program, source, source_id
        self.clock, self.until = clock, clock() + deadline_s
        self.work = 0
        self.lets: dict = {}  # name -> Val, String or a list of them
        self.once: dict = {}
        self.layers = 2
        self.holes: dict = {}
        self.parts: dict = {}  # name -> kind
        self.homeless: list = []  # parts without a place
        self.nets: dict = {}  # name -> the pins as written
        self.of: dict = {}  # pin as written -> net
        self.sources: dict = {}
        self.loads: dict = {}
        self.tracks: list = []
        self.vias: list = []
        self.areas: list = []
        self.simulations: dict = {}
        self.checks: list = []
        self.places: dict = {}
        self.arith = _Arith(self.read, _convert, lambda ob: None, self.cost)

    def err(self, code, span, message, field=None):
        return make(code, span, message, field_name=field)

    def cost(self, units: int, span: Span) -> None:
        self.work += units
        if self.work > MAX_WORK:
            raise self.err('MEL-R005', span, f'the board needs more than {MAX_WORK:,} work units')
        if self.clock() > self.until:
            raise self.err('MEL-R006', span, 'compile deadline exceeded')

    # ------------------------------------------------------------ values
    def read(self, ref: Ref) -> Val:
        """A let inside arithmetic."""
        val = self.let(ref)
        if not isinstance(val, Val):
            raise self.err('MEL-C009', ref.span, f'{snippet(ref.text)!r} is not a number')
        return val

    def let(self, ref: Ref):
        if len(ref.parts) != 1 or ref.parts[0] not in self.lets:
            raise self.err('MEL-C006', ref.span, f'{snippet(ref.text)!r} is not defined above this use')
        return self.lets[ref.parts[0]]

    def value(self, node):
        """A Val, a str, or a list of (value, span)."""
        if isinstance(node, Ref):
            return self.let(node)
        if isinstance(node, String):
            self.text_ok(node)
            return node.value
        if isinstance(node, ListV2):
            return [(self.value(n), n.span) for n in node.items]
        return self.arith.run(node)

    def text_ok(self, node: String) -> None:
        if len(node.value) > 2000 or any(ord(c) < 32 or 127 <= ord(c) < 160 or c in '\u2028\u2029' for c in node.value):
            raise self.err('MEL-C021', node.span, 'text is one line of at most 2,000 characters')

    def of_dim(self, value, span, dim: str, what: str):
        if not isinstance(value, Val):
            raise self.err('MEL-C009', span, f'{what} is a {dim if dim != "dimensionless" else "number"}', what)
        if value.dims != _D[dim]:
            hint = '' if dim == 'dimensionless' else f', for example {_EXAMPLE[dim]}'
            raise self.err('MEL-C010', span, f'{what} needs a {dim if dim != "dimensionless" else "plain number"}{hint}, not '
                           f'{_dims_text(value.dims) if any(value.dims) else "a plain number"}', what)
        x = _number(value, dim)
        if isinstance(value.exact, Interval) or abs(x) < 1e300:
            return x
        raise self.err('MEL-C012', span, f'{what} is too large', what)  # pragma: no cover - literals are bounded

    def length(self, value, span, what: str, low=-MAX_SIZE, high=MAX_SIZE, open_low=False):
        x = self.of_dim(value, span, 'length', what)
        if not (low < x if open_low else low <= x) or x > high:
            raise self.err('MEL-C012', span, f'{what} is {"above" if open_low else "from"} {low} mm {"and at most" if open_low else "to"} '
                           f'{high} mm, not {x} mm', what)
        return x

    def place(self, value, span, what: str) -> list:
        if not isinstance(value, list) or len(value) != 2:
            raise self.err('MEL-C009', span, f'{what} is a place [x, y] of two lengths', what)
        return [self.length(v, s, what) for v, s in value]

    def text(self, value, span, what: str) -> str:
        if not isinstance(value, str):
            raise self.err('MEL-C009', span, f'{what} is a text in quotes', what)
        return value

    def choice(self, value, span, what: str, choices) -> str:
        if self.text(value, span, what) not in choices:
            raise self.err('MEL-C013', span, f'{what} is one of ' + ', '.join(f'"{c}"' for c in choices), what)
        return value

    def pin(self, ref: Ref) -> str:
        """A pin as written, of a part that is there."""
        if len(ref.parts) != 2:
            raise self.err('MEL-C009', ref.span, 'a pin is a part and its pin, like R1.1')
        if ref.parts[0] not in self.parts:
            raise self.err('MEL-C006', ref.span, f'{snippet(ref.parts[0])!r} is not a part of this board')
        return ref.text

    def net(self, name: str, span: Span) -> str:
        if name not in self.nets:
            raise self.err('MEL-C006', span, f'{snippet(name)!r} is not a net of this board')
        return name

    def connector(self, name: str, span: Span) -> str:
        if name not in self.parts:
            raise self.err('MEL-C006', span, f'{snippet(name)!r} is not a part of this board')
        if self.parts[name][0] != 'connector':
            raise self.err('MEL-C039', span, f'{name} is a {self.parts[name][0]}, and a load is plugged into a connector')
        return name

    def field(self, how: str, f, item: BoardDecl):
        what, node, span = f.name, f.value, f.value.span
        if how == 'net':
            if not isinstance(node, Ref) or len(node.parts) != 1:
                raise self.err('MEL-C009', span, f'{what} is the name of a net', what)
            return self.net(node.text, span)
        if how == 'connector':
            if not isinstance(node, Ref) or len(node.parts) != 1:
                raise self.err('MEL-C009', span, f'{what} is the name of a connector', what)
            return self.connector(node.text, span)
        if how == 'way':
            if not isinstance(node, ListV2) or len(node.items) < 2:
                raise self.err('MEL-C009', span, 'points is a list of at least two places or pins', what)
            return [self.end(n, item) for n in node.items]
        if how == 'widths':
            return self.widths(node, span)
        value = self.value(node)
        if how == 'bore':
            if not isinstance(value, list) or len(value) != 2:
                raise self.err('MEL-C009', span, 'via is the size and the drill, [0.6 mm, 0.3 mm]', what)
            size, drill = (self.length(v, s, what, 0, open_low=True) for v, s in value)
            if drill >= size:
                raise self.err('MEL-C012', span, 'the drill of a via is smaller than its size', what)
            return [size, drill]
        if how in ('length', 'above'):
            return self.length(value, span, what, 0, open_low=how == 'above')
        if how == 'place':
            return self.place(value, span, what)
        if how == 'size':
            if not isinstance(value, list) or len(value) != 2:
                raise self.err('MEL-C009', span, 'size is two lengths [x, y]', what)
            return [self.length(v, s, what, 1) for v, s in value]
        if how == 'places':
            if not isinstance(value, list) or len(value) < 3:
                raise self.err('MEL-C009', span, 'points is a list of at least three places [x, y]', what)
            return [self.place(v, s, 'a corner') for v, s in value]
        if how == 'text':
            return self.text(value, span, what)
        if how == 'model':
            if not re.match(r'(?i)\.model\s+\S', self.text(value, span, what)):
                raise self.err('MEL-C009', span, 'model is one line of SPICE, .model NAME TYPE (...)', what)
            if item.kind not in MODELLED:
                raise self.err('MEL-C003', f.name_span, f'a {item.kind} takes no model', what)
            return value
        if how == 'value':
            dim = KINDS[item.kind]
            if dim == 'text':
                return self.text(value, span, what)
            x = self.of_dim(value, span, dim, what)
            if not x > 0:
                raise self.err('MEL-C012', span, f'the {dim} of {item.name} is above zero', what)
            return _engineering(x)
        if how == 'pins':
            return self.pins(value, span)
        if how == 'side':
            return self.choice(value, span, what, ('top', 'bottom'))
        if how == 'layer':
            return self.choice(value, span, what, LAYERS[self.layers])
        if how == 'bend':
            return self.choice(value, span, what, ('none', 'x_first', 'y_first', 'diagonal'))
        if how == 'pads':
            return self.choice(value, span, what, ('spokes', 'solid'))
        if how == 'layers':
            x = self.of_dim(value, span, 'dimensionless', what)
            if x not in LAYERS:
                raise self.err('MEL-C012', span, 'a board has 1, 2 or 4 layers of copper', what)
            return x
        if how == 'points':
            x = self.of_dim(value, span, 'dimensionless', what)
            if not isinstance(x, int) or not 1 <= x <= 1000:
                raise self.err('MEL-C012', span, 'points is a whole number from 1 to 1,000', what)
            return x
        x = self.of_dim(value, span, how, what)
        if how in ('time', 'frequency') and not x > 0:
            raise self.err('MEL-C012', span, f'{what} is above zero', what)
        return x

    def widths(self, node, span) -> dict:
        out = {}
        for row in node.items if isinstance(node, ListV2) else [node]:
            if not isinstance(row, ListV2) or len(row.items) != 2 or not isinstance(row.items[0], Ref) or len(row.items[0].parts) != 1:
                raise self.err('MEL-C009', row.span, 'widths is a list of nets with their widths, [[GND, 0.5 mm]]', 'widths')
            name = self.net(row.items[0].text, row.items[0].span)
            if name in out:
                raise self.err('MEL-C005', row.items[0].span, f'the width of {name} stands twice', 'widths')
            out[name] = self.length(self.value(row.items[1]), row.items[1].span, f'the width of {name}', 0, open_low=True)
        return out

    def pins(self, value, span) -> list:
        out, met = [], set()
        for row, at in value if isinstance(value, list) else [(None, span)]:
            texts = [v for v, _ in row] if isinstance(row, list) else []
            if len(texts) not in (2, 3) or not all(isinstance(t, str) for t in texts):
                raise self.err('MEL-C009', at, 'a pin is ["number", "name"] or ["number", "name", "does"]', 'pins')
            if len(texts) == 3 and texts[2] not in DOES:
                raise self.err('MEL-C013', row[2][1], 'a pin does one of ' + ', '.join(f'"{d}"' for d in DOES), 'pins')
            if texts[0] in met:
                raise self.err('MEL-C005', at, f'pin {snippet(texts[0])} stands twice', 'pins')
            met.add(texts[0])
            out.append(dict(zip(('number', 'name', 'does'), texts)))
        return out

    def end(self, node, item: BoardDecl):
        """Where a track goes: a place or a pin of its own net."""
        self.cost(1, node.span)
        if isinstance(node, Ref) and len(node.parts) > 1:
            pin = self.pin(node)
            if self.of.get(pin, item.name) != item.name:
                raise self.err('MEL-C038', node.span, f'{pin} belongs to the net {self.of[pin]}, and this track to {item.name}')
            return pin
        return self.place(self.value(node), node.span, 'a place of the track')

    # ------------------------------------------------------------ items
    def fields(self, item: BoardDecl, table: str) -> dict:
        known, needed = self.FIELDS[table]
        out = {}
        for f in item.fields:
            if f.name not in known:
                raise self.err('MEL-C003', f.name_span, f'{table} takes ' + (', '.join(known) or 'no fields'), f.name)
            if f.name in out:
                raise self.err('MEL-C005', f.name_span, f'{f.name} is set twice', f.name)
            out[f.name] = self.field(known[f.name], f, item)
            self.places[(item.item, item.name or item.kind, f.name)] = f.value.span
        for name in needed:
            if name not in out:
                raise self.err('MEL-C004', item.name_span, f'{item.item} {item.name or item.kind} needs {name}', name)
        return out

    def named(self, item: BoardDecl, held: dict) -> None:
        if not _PART_NAME.fullmatch(item.name):
            raise self.err('MEL-C037', item.name_span, f'{snippet(item.name)!r} is not a name for a {item.item}: it needs letters and '
                           'then a number, like ' + self.KINDS_OF_NAMES[item.item])
        self.fresh(item)
        held[item.name] = None

    def fresh(self, item) -> None:
        if any(item.name in held for held in (self.lets, self.holes, self.parts, self.nets, self.sources)):
            raise self.err('MEL-C005', item.name_span, f'{snippet(item.name)!r} is already defined')

    def item(self, item: BoardDecl) -> None:
        word = item.item
        if word in ('stack', 'outline', 'limits', 'automatic'):
            if word in self.once:
                raise self.err('MEL-C036', item.name_span, f'{word} stands twice')
            self.once[word] = got = self.fields(item, word)
            if word == 'stack':
                self.layers = got.get('layers', 2)
                copper = 2 * (got.get('copper', 0.035) + (got.get('inner_copper', 0.0175) if self.layers == 4 else 0))
                if got.get('thickness', 1.6) <= copper + 0.02:
                    raise self.err('MEL-C012', item.span, 'the copper is thicker than the whole board')
            if word == 'automatic' and 'via' in got and self.layers == 1:
                raise self.err('MEL-C038', self.places[('automatic', None, 'via')], 'a board with one layer of copper has no vias', 'via')
            if word == 'outline':
                if ('size' in got) == ('points' in got):
                    raise self.err('MEL-C004' if not got else 'MEL-C003', item.name_span, 'an outline has a size or points')
                if 'corner' in got and ('points' in got or got['corner'] > min(got['size']) / 2):
                    raise self.err('MEL-C012', item.span, 'corner is a radius of at most half the smaller side, for an outline with a '
                                   'size', 'corner')
        elif word == 'hole':
            self.named(item, self.holes)
            self.holes[item.name] = self.fields(item, 'hole')
        elif word == 'part':
            if item.kind not in KINDS:
                raise self.err('MEL-C002', item.kind_span, f'{snippet(item.kind)!r} is not a kind of part. Known are ' + ', '.join(KINDS))
            self.named(item, self.parts)
            self.parts[item.name] = item.kind, (got := self.fields(item, 'part'))
            if 'at' not in got:
                if 'turn' in got:
                    raise self.err('MEL-C003', self.places[('part', item.name, 'turn')], 'a part without a place is turned as it fits: '
                                   'turn goes with at', 'turn')
                self.homeless.append(item)
        elif word == 'net':
            self.fresh(item)
            self.connect(item)
        elif word == 'source':
            if item.kind not in ('dc', 'sine'):
                raise self.err('MEL-C002', item.kind_span, 'a source is dc or sine')
            if not item.name.startswith('V'):
                raise self.err('MEL-C037', item.name_span, 'the name of a source starts with V, like V1')
            self.named(item, self.sources)
            got = self.fields(item, item.kind)
            if got['plus'] == got['minus']:
                raise self.err('MEL-C038', item.name_span, f'both ends of {item.name} are on {got["plus"]}')
            if 'GND' not in self.nets:
                raise self.err('MEL-C039', item.name_span, 'a board with a source needs a net called GND, which every voltage is '
                               'measured from')
            self.sources[item.name] = got
        elif word == 'load':
            self.connector(item.name, item.name_span)
            if item.name in self.loads:
                raise self.err('MEL-C005', item.name_span, f'the load on {item.name} stands twice')
            self.loads[item.name] = self.load(item)
        elif word == 'area':
            self.net(item.name, item.name_span)
            self.areas.append({'net': item.name, **self.area(item)})
        elif word in ('track', 'via'):
            self.net(item.name, item.name_span)
            got = self.fields(item, word)
            if word == 'via':
                if self.layers == 1:
                    raise self.err('MEL-C038', item.span, 'a board with one layer of copper has no vias')
                if got['drill'] >= got['size']:
                    raise self.err('MEL-C012', item.span, 'the drill of a via is smaller than its size', 'drill')
            elif 'layer' not in got and self.layers == 1:
                got['layer'] = 'bottom'
            (self.tracks if word == 'track' else self.vias).append({'net': item.name, **got})
        else:
            if item.kind not in ('op', 'transient', 'ac'):
                raise self.err('MEL-C002', item.kind_span, 'simulate op, transient or ac')
            if item.kind in self.simulations:
                raise self.err('MEL-C036', item.kind_span, f'simulate {item.kind} stands twice')
            if not self.sources:
                raise self.err('MEL-C039', item.span, 'nothing drives this board: a simulation needs a source')
            got = self.fields(item, item.kind)
            if item.kind == 'transient' and got['step'] >= got['stop'] or item.kind == 'ac' and got['from'] >= got['to']:
                raise self.err('MEL-C012', item.span, 'step is shorter than stop' if item.kind == 'transient' else 'from is below to')
            self.simulations[item.kind] = got

    def load(self, item: BoardDecl) -> dict:
        """What is plugged into a connector. Either it draws a current from the supply, and this gives the way of that: out of the connector of the
        supply, and back into it. Or it is a resistance, with an inductance if it is wound, that the simulation has between the two pins."""
        got, ends = self.fields(item, 'load'), []
        if 'resistance' in got or 'inductance' in got:
            return self.wound(item, got)
        for name in ('from', 'current'):
            if name not in got:
                raise self.err('MEL-C004', item.name_span, f'load {item.name} needs {name}, or a resistance', name)
        amps = got['current']
        if not amps > 0:
            raise self.err('MEL-C012', self.places[('load', item.name, 'current')], 'the current of a load is above zero', 'current')
        if got['from'] == item.name:
            raise self.err('MEL-C038', self.places[('load', item.name, 'from')], f'{item.name} cannot feed itself. from is the connector of the '
                           'supply', 'from')
        for s in self.sources.values():
            ends = [[self.pad(part, s[end]) for part in (got['from'], item.name)] for end in ('plus', 'minus')]
            if 'voltage' in s and all(all(pads) for pads in ends):
                (out, there), (back, home) = ends
                return {**got, 'flows': [{'from': out, 'to': there, 'amps': amps}, {'from': home, 'to': back, 'amps': amps}]}
        raise self.err('MEL-C039', item.name_span, f'{got["from"]} and {item.name} need a pin each on both ends of the same dc source, or no '
                       'current can get from one to the other')

    def wound(self, item: BoardDecl, got: dict) -> dict:
        for name in ('from', 'current'):
            if name in got:
                raise self.err('MEL-C003', self.places[('load', item.name, name)], f'{name} is for a load that draws what it needs from the supply. The current of a '
                               'resistance comes out of the simulation', name)
        for name in ('resistance', 'inductance'):
            if name not in got and name == 'resistance':
                raise self.err('MEL-C004', item.name_span, f'load {item.name} needs a resistance beside its inductance', name)
            if name in got and not got[name] > 0:
                raise self.err('MEL-C012', self.places[('load', item.name, name)], f'the {name} of a load is above zero', name)
        ends = [pin for pins in self.nets.values() for pin in pins if pin.partition('.')[0] == item.name]
        if len(ends) != 2 or self.of[ends[0]] == self.of[ends[1]]:
            raise self.err('MEL-C039', item.name_span, f'a resistance is plugged into two pins on different nets, and {item.name} has {len(ends)} '
                           + ('on the same net' if len(ends) == 2 else 'pins that are in a net'))
        return {**got, 'between': sorted(ends, key=lambda pin: (len(pin), pin))}

    def pad(self, part: str, net: str) -> str | None:
        """The first pin of a part in a net, by its number."""
        numbers = {p['name']: p['number'] for p in self.parts[part][1].get('pins', ())}
        return next((f'{part}.{numbers.get(n, n)}' for p, _, n in (pin.partition('.') for pin in self.nets[net]) if p == part), None)

    def area(self, item: BoardDecl) -> dict:
        got = self.fields(item, 'area')
        span = lambda name: self.places[('area', item.name, name)]
        if got.get('pads') == 'solid':
            for name in ('gap', 'spoke'):
                if name in got:
                    raise self.err('MEL-C003', span(name), f'{name} is for pads = "spokes": a solid area leaves no gap around its pads', name)
        if got.get('spoke', AREA_SPOKE) < got.get('least_width', AREA_LEAST):
            name = 'spoke' if 'spoke' in got else 'least_width'
            raise self.err('MEL-C012', span(name), f'a spoke is at least as wide as least_width: {got.get("spoke", AREA_SPOKE)} mm is less than '
                           f'{got.get("least_width", AREA_LEAST)} mm', name)
        if self.layers == 1:
            got.setdefault('layer', 'bottom')
        return got

    def connect(self, item: BoardDecl) -> None:
        if not isinstance(item.value, ListV2) or not item.value.items:
            raise self.err('MEL-C009', item.value.span, 'a net is a list of pins, like [R1.1, C1.2]')
        pins = []
        for node in item.value.items:
            self.cost(1, node.span)
            if not isinstance(node, Ref):
                raise self.err('MEL-C009', node.span, 'a pin is a part and its pin, like R1.1')
            pin = self.pin(node)
            if pin in self.of or pin in pins:
                raise self.err('MEL-C038', node.span, f'{pin} is already in the net {self.of.get(pin, item.name)}')
            pins.append(pin)
        self.nets[item.name] = pins
        self.of.update(dict.fromkeys(pins, item.name))
        self.places[('net', item.name)] = item.span

    def check(self, item: CheckDecl) -> None:
        from .formatter import check_text
        if item.check not in CHECKS:
            raise self.err('MEL-C002', item.check_span, f'{snippet(item.check)!r} is not a check of a board. Known are ' + ', '.join(CHECKS))
        rec = {'id': f'check.{len(self.checks) + 1}', 'kind': item.check, 'text': check_text(item)}
        dim = CHECKS[item.check]
        if (dim is None) != (item.op is None):
            raise self.err('MEL-C039', item.check_span, f'check {item.check} ' + ('takes nothing' if dim is None else
                           f'needs what to measure and a limit, like check {_CHECK_EXAMPLE[item.check]}'))
        if item.check != 'rules' and not {'op', 'transient'} & set(self.simulations):
            raise self.err('MEL-C039', item.check_span, f'check {item.check} needs simulate op or simulate transient')
        if item.check in MOVING and 'transient' not in self.simulations:
            raise self.err('MEL-C039', item.check_span, f'check {item.check} needs simulate transient: at rest nothing moves')
        if dim is not None:
            if item.op not in (('<=',) if dim == 'power' else ('<=', '>=')):
                raise self.err('MEL-C039', item.check_span, f'a check of a {item.check if item.check in MOVING else dim} is ' + ('<= a limit' if dim == 'power' else '<= or >= a limit'))
            most, nets = 2 if item.check == 'voltage' else 1, item.check == 'voltage' or item.check in MOVING
            if len(item.subjects) > most:
                raise self.err('MEL-C039', item.subjects[most].span, f'{item.check} takes ' + ('one or two nets' if most == 2 else 'one net' if nets else 'one part'))
            names = []
            for ref in item.subjects:
                if len(ref.parts) != 1:
                    raise self.err('MEL-C009', ref.span, f'{item.check} takes the name of a {"net" if nets else "part"}')
                if nets:
                    names.append(self.net(ref.text, ref.span))
                    continue
                if ref.text not in self.parts and not (ref.text in self.sources and dim == 'current'):
                    raise self.err('MEL-C006', ref.span, f'{snippet(ref.text)!r} is not a part of this board')
                if dim == 'current' and 'between' in self.loads.get(ref.text, ()):
                    names.append(ref.text)
                    continue
                if ref.text in self.parts and self.parts[ref.text][0] not in TWO_PINS:
                    raise self.err('MEL-C039', ref.span, f'{ref.text} is a {self.parts[ref.text][0]}. A {dim} is measured in a part with '
                                   'two pins, such as a resistor beside it')
                names.append(ref.text)
            if len(set(names)) != len(names):
                raise self.err('MEL-C005', item.subjects[1].span, 'a voltage is between two different nets')
            limit = self.of_dim(self.value(item.limit), item.limit.span, dim, 'the limit')
            if item.check != 'voltage' and limit < 0:
                raise self.err('MEL-C012', item.limit.span, f'the limit of a {item.check if item.check in MOVING else dim} is at least 0')
            rec.update(subjects=names, op=item.op, limit=limit)
        self.places[('check', rec['id'])] = item.span
        self.checks.append(rec)

    # ------------------------------------------------------------ the whole
    def run(self) -> CompiledBoard:
        p = self.program
        if not _UNIT_NAME.fullmatch(p.design):
            raise self.err('MEL-S010', p.design_span, 'the name of a board is lower case: a letter, then letters, digits or _ (at '
                           'most 64)')
        phase = 0
        for item in p.items:
            if isinstance(item, LetDecl):
                self.cost(1, item.span)
                self.fresh(item)
                self.lets[item.name] = self.value(item.value)
                continue
            self.cost(WORK, item.span)
            rank = 6 if isinstance(item, CheckDecl) else ORDER[item.item]
            if rank < phase:
                raise self.err('MEL-C036', item.span, 'in a board, stack, outline, limits and holes come first, then parts, nets, '
                               'sources and loads, tracks, vias, areas and automatic, simulations, and checks last')
            phase = rank
            if isinstance(item, CheckDecl):
                self.check(item)
            else:
                self.item(item)
                if item.name:
                    self.places.setdefault((item.item, item.name), item.span)
        if 'outline' not in self.once:
            raise self.err('MEL-C004', p.design_span, 'a board needs an outline', 'outline')
        if self.homeless and 'automatic' not in self.once:
            part = self.homeless[0]
            raise self.err('MEL-C004', part.name_span, f'part {part.name} needs at, its place. With automatic; in the board the engine '
                           'finds one', 'at')
        fed = {n for s in self.sources.values() for n in (s['plus'], s['minus'])}
        for name, pins in self.nets.items():
            if len(pins) < 2 and name not in fed:
                raise self.err('MEL-C038', self.places[('net', name)], f'the net {name} joins one pin to nothing. A pin that stays free is '
                               'left out of every net')
        board = {'name': p.design, **self.once, 'holes': list(self.holes.values()),
                 'parts': [{'name': n, 'kind': kind, **got} for n, (kind, got) in self.parts.items()], 'nets': self.nets,
                 'sources': [self.source_of(n, s) for n, s in self.sources.items()], 'tracks': self.tracks, 'vias': self.vias,
                 **({'areas': self.areas} if self.areas else {}),
                 'analyses': [self.analysis(k, s) for k, s in self.simulations.items()]}
        record = {'schema_version': BOARD_RECORD_VERSION, 'language_version': p.version, 'compiler_version': COMPILER_VERSION,
                  'board': board, 'checks': self.checks, **({'loads': [{'on': n, **got} for n, got in self.loads.items()]} if self.loads else {}),
                  'provenance': {'kind': 'language', 'source_sha256': hashlib.sha256(self.source).hexdigest(),
                                 **({'source_id': self.source_id} if self.source_id is not None else {})}}
        data = json.dumps(record, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')
        return CompiledBoard(p.design, record, data, hashlib.sha256(data).hexdigest(), self.work, self.places)

    @staticmethod
    def source_of(name: str, s: dict) -> dict:
        out = {'name': name, 'plus': s['plus'], 'minus': s['minus'], 'dc': s.get('voltage', s.get('offset', 0))}
        return out | ({'sine': {'peak': s['peak'], 'hertz': s['frequency']}} if 'peak' in s else {})

    @staticmethod
    def analysis(kind: str, s: dict) -> str:
        if kind == 'op':
            return '.op'
        if kind == 'transient':
            return f'.tran {s["step"]!r} {s["stop"]!r}'
        return f'.ac dec {s["points"]} {s["from"]!r} {s["to"]!r}'


_EXAMPLE = {'length': '10 mm', 'angle': '90 deg', 'time': '10 us', 'frequency': '1 kHz', 'current': '20 mA', 'voltage': '5 V',
            'resistance': '330 ohm', 'capacitance': '100 nF', 'inductance': '10 uH', 'power': '250 mW'}
_CHECK_EXAMPLE = {'voltage': 'voltage(OUT) <= 3 V', 'current': 'current(D1) <= 20 mA', 'power': 'power(R1) <= 100 mW',
                  'swing': 'swing(OUT) >= 3 V', 'frequency': 'frequency(OUT) >= 45 Hz', 'pulse': 'pulse(OUT) >= 1 ms'}


def compile_board(source: bytes | str, *, source_id: str | None = None, deadline_s: float = DEADLINE_S,
                  clock=time.monotonic) -> CompiledBoard:
    """The record of a 0.6 source. Raises ReverieError with one diagnostic, and never returns half a record."""
    from .lexer import decode
    decode(source)
    data = source.encode('utf-8') if isinstance(source, str) else bytes(source)
    if sniff_version(data) != V0_6:
        from .semantic import _ZERO
        raise make('MEL-P003', _ZERO, 'a board needs language mirum "0.6"')
    return _Board(parse_v0_6(data), data, source_id, deadline_s, clock).run()


def engine_refusal(board: CompiledBoard, message: str):
    """MEL-X006: what the engine says against a board that compiles, at the place in the source that it is about."""
    fields = [('part', 'package', 'package'), ('part', 'pins', 'pin'), ('part', 'value', 'value'), ('part', 'model', 'model'), ('part', 'at', 'place')]
    for word in re.findall(r'[A-Za-z_]\w*', message):
        for kind in ('part', 'source', 'net', 'track', 'via', 'area', 'load'):
            if (kind, word) in board.places:
                field = next((f for k, f, said in fields if k == kind and said in message and (kind, word, f) in board.places), None)
                return make('MEL-X006', board.places[(kind, word, field) if field else (kind, word)], message, field_name=field).diagnostic
    whole = next(iter(board.places.values()))
    return make('MEL-X006', whole, message).diagnostic
