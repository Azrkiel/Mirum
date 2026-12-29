"""Reverie 0.8: devices (LANGUAGE-0.8.md).

A device is an assembly whose components are wired: which placed thing is which part of the circuit, the nets that join their terminals, and what
the whole has to stand. ``compile_device`` checks names, units and limits and lowers the source to its record (``mirum_device_ir_v0_1``). It
looks at nothing outside the source: whether the assembly holds what a part names, which terminals that has and where the wires go is for whoever
builds it, and ``places`` leads back from there.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from fractions import Fraction

from .board import _D, _Arith, _Board, _convert, _UNIT_NAME, DEADLINE_S, WORK
from .diagnostics import make, snippet
from .parser import V0_8, parse_v0_8, sniff_version
from .syntax import BoardDecl, CheckDecl, ImportDecl, LetDecl, ListV2, Ref

__all__ = ['COMPILER_VERSION', 'DEVICE_RECORD_VERSION', 'CompiledDevice', 'compile_device']

DEVICE_RECORD_VERSION = 'mirum_device_ir_v0_1'
COMPILER_VERSION = 'mirum_mel_compiler_v0_8'
LONGER = {'min': 60, 'h': 3600}  # s
SIZES = tuple(f'{n} AWG' for n in range(10, 32, 2))
COLORS = ('black', 'red', 'blue', 'yellow', 'green', 'white', 'orange', 'brown', 'purple', 'gray')
GROUND = 'GND'
_PART = {'resistance': 'resistance', 'inductance': 'inductance', 'voltage': 'voltage', 'gives': 'current', 'charge': 'share', 'closed': 'share', 'load': 'number',
         'held': 'share', 'set': 'share', 'bright': 'share', 'volts': 'voltage'}
FIELDS = {
    'part': (_PART, ()), 'wire': ({'size': 'awg', 'color': 'color', 'spare': 'length'}, ()), 'op': ({}, ()),
    'transient': ({'step': 'time', 'stop': 'time'}, ('step', 'stop')),
}
ORDER = {'use': 0, 'part': 1, 'net': 2, 'wire': 3, 'simulate': 4}
# What each check is given: how many names, of what, and the dimension of its limit.
CHECKS = {'voltage': ((1, 2), 'net', 'voltage'), 'current': ((1, 1), 'part', 'current'), 'power': ((1, 1), 'part', 'power'), 'lost': ((0, 1), 'net', 'voltage'),
          'runtime': ((0, 0), None, 'time'), 'wiring': ((0, 0), None, None)}
_WAYS = {'power': ('<=',), 'lost': ('<=',)}


@dataclass(frozen=True)
class CompiledDevice:
    name: str
    record: dict
    ir_bytes: bytes
    ir_sha256: str
    work_units: int
    places: dict  # ('part', 'M1') and the like -> Span
    unit_kind: str = 'device'


def _longer(number: str, unit: str | None):
    if unit in LONGER:
        return 'time', Fraction(number) * LONGER[unit]
    return _convert(number, unit)


class _Device(_Board):
    FIELDS, KINDS_OF_NAMES = FIELDS, {'part': 'M1'}

    def __init__(self, *args):
        super().__init__(*args)
        self.arith = _Arith(self.read, _longer, lambda ob: None, self.cost)
        self.body = None
        self.wires: dict = {}

    def pin(self, ref: Ref) -> str:
        """A terminal as written: M1.plus, or J1 of a board as PCB1.J1.2."""
        if len(ref.parts) < 2:
            raise self.err('MEL-C009', ref.span, 'a terminal is a part and its terminal, like M1.plus')
        if ref.parts[0] not in self.parts:
            raise self.err('MEL-C006', ref.span, f'{snippet(ref.parts[0])!r} is not a part of this device')
        return ref.text

    def net(self, name, span):
        if name not in self.nets:
            raise self.err('MEL-C006', span, f'{snippet(name)!r} is not a net of this device')
        return name

    def field(self, how: str, f, item: BoardDecl):
        if how not in ('share', 'number', 'awg', 'color') and how != 'length':
            x = super().field(how, f, item)
            if how != 'voltage' and not x > 0:
                raise self.err('MEL-C012', f.value.span, f'{f.name} is above zero', f.name)
            return x
        value, span = self.value(f.value), f.value.span
        if how == 'length':
            return self.length(value, span, f.name, 0, 1000)
        if how in ('awg', 'color'):
            return self.choice(value, span, f.name, SIZES if how == 'awg' else COLORS)
        x = self.of_dim(value, span, 'dimensionless', f.name)
        if not 0 <= x <= (1 if how == 'share' else 1e6):
            raise self.err('MEL-C012', span, f'{f.name} is from 0 to 1' if how == 'share' else f'{f.name} is 0 or more', f.name)
        return x

    def item(self, item) -> None:
        if isinstance(item, ImportDecl):
            if self.body is not None:
                raise self.err('MEL-C043', item.span, 'a device wires one assembly. Put everything into that one')
            if item.target_kind == 'string':
                raise self.err('MEL-C029', item.target_span, 'an assembly is named by its name or by its hash')
            self.fresh(item)
            self.body = {'name': item.name, 'unit': item.unit, 'target': item.target, 'by': item.target_kind}
            return
        word = item.item
        if word == 'part':
            self.named(item, self.parts)
            if self.body is None:
                raise self.err('MEL-C043', item.span, 'a device starts with the assembly that it wires: use assembly body = NAME;')
            where = item.value.parts
            if where[0] != self.body['name'] or len(where) < 2 and self.body['unit'] == 'assembly':
                raise self.err('MEL-C006', item.value.span, f'say where {item.name} is in {self.body["name"]}, like {self.body["name"]}.motor')
            got = self.fields(item, 'part')
            if 'voltage' in got and got['voltage'] == 0:
                raise self.err('MEL-C012', self.places[('part', item.name, 'voltage')], 'the voltage of a supply is not zero', 'voltage')
            self.parts[item.name] = 'part', {'at': list(where[1:]), 'says': got}
        elif word == 'net':
            self.fresh(item)
            self.connect(item)
        elif word == 'wire':
            self.net(item.name, item.name_span)
            if item.name in self.wires:
                raise self.err('MEL-C005', item.name_span, f'wire {item.name} stands twice')
            self.wires[item.name] = self.fields(item, 'wire')
        else:
            if item.kind not in ('op', 'transient'):
                raise self.err('MEL-C002', item.kind_span, 'simulate op or transient')
            if item.kind in self.simulations:
                raise self.err('MEL-C036', item.kind_span, f'simulate {item.kind} stands twice')
            got = self.fields(item, item.kind)
            if item.kind == 'transient' and got['step'] >= got['stop']:
                raise self.err('MEL-C012', item.span, 'step is shorter than stop')
            self.simulations[item.kind] = got

    def check(self, item: CheckDecl) -> None:
        from .formatter import check_text
        if item.check not in CHECKS:
            raise self.err('MEL-C002', item.check_span, f'{snippet(item.check)!r} is not a check of a device. Known are ' + ', '.join(CHECKS))
        (least, most), of, dim = CHECKS[item.check]
        rec = {'id': f'check.{len(self.checks) + 1}', 'kind': item.check, 'text': check_text(item)}
        example = _EXAMPLE[item.check]
        if (dim is None) != (item.op is None) or not least <= len(item.subjects) <= most:
            raise self.err('MEL-C039', item.check_span, f'write it like {example}')
        if item.check != 'wiring' and not self.simulations:
            raise self.err('MEL-C039', item.check_span, f'check {item.check} needs simulate op or simulate transient')
        if dim is not None:
            if item.op not in (ways := _WAYS.get(item.check, ('<=', '>='))):
                raise self.err('MEL-C039', item.check_span, f'this check is {" or ".join(ways)} a limit, like {example}')
            names = []
            for ref in item.subjects:
                if len(ref.parts) != 1:
                    raise self.err('MEL-C009', ref.span, f'{item.check} takes the name of a {of}')
                if of == 'net':
                    names.append(self.net(ref.text, ref.span))
                elif ref.text in self.parts:
                    names.append(ref.text)
                else:
                    raise self.err('MEL-C006', ref.span, f'{snippet(ref.text)!r} is not a part of this device')
            if len(set(names)) != len(names):
                raise self.err('MEL-C005', item.subjects[1].span, 'a voltage is between two different nets')
            limit = self.of_dim(self.value(item.limit), item.limit.span, dim, 'the limit')
            if item.check != 'voltage' and limit < 0:
                raise self.err('MEL-C012', item.limit.span, 'the limit is at least 0')
            rec.update(subjects=names, op=item.op, limit=limit)
        self.places[('check', rec['id'])] = item.span
        self.checks.append(rec)

    def run(self) -> CompiledDevice:
        p = self.program
        if not _UNIT_NAME.fullmatch(p.design):
            raise self.err('MEL-S010', p.design_span, 'the name of a device is lower case: a letter, then letters, digits or _ (at most 64)')
        phase = 0
        for item in p.items:
            if isinstance(item, LetDecl):
                self.cost(1, item.span)
                self.fresh(item)
                self.lets[item.name] = self.value(item.value)
                continue
            self.cost(WORK, item.span)
            rank = 5 if isinstance(item, CheckDecl) else ORDER['use' if isinstance(item, ImportDecl) else item.item]
            if rank < phase:
                raise self.err('MEL-C043', item.span, 'in a device the assembly comes first, then parts, nets, wires, simulations, and checks last')
            phase = rank
            if isinstance(item, CheckDecl):
                self.check(item)
            else:
                self.item(item)
                if not isinstance(item, ImportDecl) and item.name:
                    self.places.setdefault((item.item, item.name), item.span)
        if self.body is None:
            raise self.err('MEL-C043', p.design_span, 'a device wires an assembly: use assembly body = NAME;')
        if not self.nets:
            raise self.err('MEL-C043', p.design_span, 'a device without nets has nothing to wire: net PLUS = [BT1.plus, M1.plus];')
        if GROUND not in self.nets:
            raise self.err('MEL-C039', p.design_span, f'a device needs a net called {GROUND}, which every voltage is measured from')
        for name, pins in self.nets.items():
            if len(pins) < 2:
                raise self.err('MEL-C038', self.places[('net', name)], f'the net {name} joins one terminal to nothing')
        record = {'schema_version': DEVICE_RECORD_VERSION, 'language_version': p.version, 'compiler_version': COMPILER_VERSION, 'device': p.design, 'body': self.body,
                  'parts': [{'name': n, **got} for n, (_, got) in self.parts.items()], 'nets': self.nets, 'wires': self.wires,
                  'simulate': self.simulations, 'checks': self.checks,
                  'provenance': {'kind': 'language', 'source_sha256': hashlib.sha256(self.source).hexdigest(),
                                 **({'source_id': self.source_id} if self.source_id is not None else {})}}
        data = json.dumps(record, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')
        return CompiledDevice(p.design, record, data, hashlib.sha256(data).hexdigest(), self.work, self.places)

    def connect(self, item: BoardDecl) -> None:
        if not isinstance(item.value, ListV2) or not item.value.items or not all(isinstance(n, Ref) for n in item.value.items):
            raise self.err('MEL-C009', item.value.span, 'a net is a list of terminals, like [BT1.plus, M1.plus]')
        super().connect(item)


_EXAMPLE = {'voltage': 'check voltage(PLUS) >= 11 V;', 'current': 'check current(M1) <= 300 mA;', 'power': 'check power(M1) <= 3 W;', 'lost': 'check lost <= 200 mV;',
            'runtime': 'check runtime >= 6 h;', 'wiring': 'check wiring;'}
assert set(_EXAMPLE) == set(CHECKS) and 'time' in _D


def compile_device(source: bytes | str, *, source_id: str | None = None, deadline_s: float = DEADLINE_S, clock=time.monotonic) -> CompiledDevice:
    """The record of a 0.8 source. Raises ReverieError with one diagnostic, and never returns half a record."""
    from .lexer import decode
    decode(source)
    data = source.encode('utf-8') if isinstance(source, str) else bytes(source)
    if sniff_version(data) != V0_8:
        from .semantic import _ZERO
        raise make('MEL-P003', _ZERO, 'a device needs language mirum "0.8"')
    return _Device(parse_v0_8(data), data, source_id, deadline_s, clock).run()
