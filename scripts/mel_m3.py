"""MEL 0.4, phase M3 (components): build and freeze the corpus, run the gate, write evidence.

    PYTHONPATH=.:backend python scripts/mel_m3.py freeze             # once, before any scored run
    PYTHONPATH=.:backend python scripts/mel_m3.py all --out M3.json  # the gate (no CAD needed)

Every accepted program is written twice by this script: with components (MEL 0.4) and in longhand (MEL 0.3, each
instance's items written out under their expanded names). The longhand is produced by this script's own text
expansion, not by the compiler. Every seeded fault records the code and the line and column where it must be
reported. ``freeze`` writes ``backend/tests/fixtures/m3/corpus.json``; its SHA-256 is pinned in
FROZEN_CORPUS_SHA256 before the first scored run, and every run refuses to start if the file changed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / 'backend/tests/fixtures/m3'
R1 = ROOT / 'backend/tests/fixtures/r1/corpus.json'
R2 = ROOT / 'backend/tests/fixtures/r2/corpus.json'
FROZEN_CORPUS_SHA256 = "24fe676958d27ca751c43244c29268a9490975995eac7af11c15c3431d110559"
SEED = 20261223
POSITIVES = 120

RECT = ('[["start", 0 mm, 0 mm], ["line", "du", 40 mm, "horizontal"], ["line", "vertical", "dv", 20 mm], '
        '["line", "horizontal", "u", 0 mm], ["close"]]')
PH = re.compile(r'<([a-z][a-z0-9_]*)(?:\.([a-z][a-z0-9_]*))?>')

# Component templates: parameters, then body entries ('line', text) or ('use', component, instance, {param: arg}).
# <x> names a parameter or a body item; <a.e> names export e of the nested instance a.
T = {
    'boss': ([('r', 'length'), ('h', 'length'), ('at', 'length')], [
        ('line', 'let <d> = <r> * 2;'),
        ('line', 'sketch <c> { plane = "XY"; offset = <at>; profile = [["circle", 0 mm, 0 mm, <d> / 2]]; }'),
        ('line', 'extrude <body> { profile = <c>; distance = <h>; }')]),
    'slab': ([('w', 'length'), ('dd', 'length'), ('t', 'length')], [
        ('line', 'sketch <s> { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", <w>, '
                 '"horizontal"], ["line", "vertical", "dv", <dd>], ["line", "horizontal", "u", 0 mm], ["close"]]; }'),
        ('line', 'extrude <body> { profile = <s>; distance = <t>; }')]),
    'rounded': ([('base', 'solid'), ('rr', 'length')], [
        ('line', 'fillet <body> { target = <base>; edges = [<base>.side_edges]; radius = <rr>; }')]),
    'holed': ([('plate', 'solid'), ('r', 'length'), ('h', 'length')], [
        ('use', 'boss', 'pin', {'r': '<r>', 'h': '<h>', 'at': '0 mm'}),
        ('line', 'boolean <body> { operation = "subtract"; target = <plate>; tool = <pin.body>; }')]),
    'pair': ([('r', 'length'), ('gap', 'length')], [
        ('use', 'boss', 'a', {'r': '<r>', 'h': '4 mm', 'at': '10 mm'}),
        ('use', 'boss', 'b', {'r': '<r>', 'h': '<gap>', 'at': '10 mm'}),
        ('line', 'boolean <body> { operation = "union"; target = <a.body>; tool = <b.body>; }')]),
    'arr': ([('n', 'count'), ('src', 'solid')], [
        ('line', 'pattern <p> { target = <src>; arrangement = "linear"; count = <n>; direction = "X"; '
                 'spacing = 50 mm; }')]),
    'scaled': ([('w', 'length'), ('k', 'number')], [
        ('line', 'sketch <c> { plane = "XY"; offset = 10 mm; profile = [["circle", 0 mm, 0 mm, <w> * <k>]]; }'),
        ('line', 'extrude <body> { profile = <c>; distance = <w> / <k>; }')]),
    'typed': ([('m', 'mass'), ('rho', 'density'), ('temp', 'temperature'), ('a', 'angle'), ('n', 'count'),
               ('x', 'number')], [
        ('line', 'sketch <c> { plane = "XY"; offset = 10 mm; profile = [["circle", 0 mm, 0 mm, 2 mm]]; }'),
        ('line', 'extrude <body> { profile = <c>; distance = 3 mm * <x>; }')]),
    'deep2': ([('r', 'length')], [
        ('use', 'pair', 'q', {'r': '<r>', 'gap': '3 mm'}),
        ('line', 'name <body> = <q.body>;')]),
    'deep3': ([('r', 'length'), ('base', 'solid')], [
        ('use', 'holed', 'hh', {'plate': '<base>', 'r': '<r>', 'h': '6 mm'}),
        ('use', 'deep2', 'dd', {'r': '<r>'}),
        ('line', 'boolean <body> { operation = "union"; target = <hh.body>; tool = <dd.body>; }')]),
    'polar': ([('n', 'count'), ('a', 'angle'), ('src', 'solid')], [
        ('line', 'pattern <p> { target = <src>; arrangement = "polar"; count = <n>; axis = "Z"; step = <a>; }')]),
}
ORDER = list(T)
DEPS = {'holed': ['boss'], 'pair': ['boss'], 'deep2': ['pair'], 'deep3': ['holed', 'deep2']}


def _items(comp: str) -> list[str]:
    out = []
    for e in T[comp][1]:
        if e[0] == 'use':
            out.append(e[2])
        else:
            out.append(e[1].split()[1].strip('<>'))
    return out


def component_text(comp: str) -> list[str]:
    params, body = T[comp]
    lines = [f'component {comp}(' + ', '.join(f'{n}: {t}' for n, t in params) + ') {']
    for e in body:
        if e[0] == 'line':
            lines.append('  ' + PH.sub(lambda m: m.group(1) + (f'.{m.group(2)}' if m.group(2) else ''), e[1]))
        else:
            args = ' '.join(f'{k} = {PH.sub(lambda m: m.group(1), v)};' for k, v in e[3].items())
            lines.append(f'  use {e[1]} {e[2]} {{ {args} }}')
    lines.append('}')
    return lines


def expand(comp: str, inst: str, args: dict[str, str]) -> list[str]:
    """Longhand lines of one instance: a let per value parameter, then the body with expanded names. ``args`` are
    already in longhand names."""
    params, body = T[comp]
    kinds = dict(params)
    local = set(_items(comp))
    lines = [f'  let {inst}__{p} = {args[p]};' for p, t in params if t != 'solid']

    def name(m):
        x, e = m.group(1), m.group(2)
        if e is not None:
            return f'{inst}__{x}__{e}'
        if x in kinds:
            return args[x] if kinds[x] == 'solid' else f'{inst}__{x}'
        assert x in local, x
        return f'{inst}__{x}'
    for e in body:
        if e[0] == 'line':
            lines.append('  ' + PH.sub(name, e[1]))
        else:
            sub = {k: PH.sub(name, v) for k, v in e[3].items()}
            lines += expand(e[1], f'{inst}__{e[2]}', sub)
    return lines


class Design:
    def __init__(self, rng: random.Random, n: int):
        self.rng, self.n = rng, n
        self.comps: set[str] = set()
        self.short: list[str] = []  # design items, MEL 0.4
        self.long: list[str] = []   # design items, longhand
        self.main = 'plate'
        self.k = 0
        self.first_use: tuple[int, str, str, str] | None = None  # (short index, instance, old arg, new arg)

    def plain(self, short: str, long: str | None = None):
        self.short.append('  ' + short)
        self.long.append('  ' + (long if long is not None else short))

    def use(self, comp: str, inst: str, args: dict[str, str], solids=()):
        for c in [*DEPS.get(comp, []), comp]:
            self._need(c)
        text = ' '.join(f'{k} = {v};' for k, v in args.items())
        self.short.append(f'  use {comp} {inst} {{ {text} }}')
        if self.first_use is None:
            p = next((k for k, t in T[comp][0] if t == 'length'), None)
            if p is not None:
                line = self.short[-1]
                self.first_use = (len(self.short) - 1, inst, line,
                                  line.replace(f' {p} = {args[p]};', f' {p} = {args[p]} + 1 mm;', 1))
        kinds = dict(T[comp][0])
        self.long += expand(comp, inst, {k: v.replace('.', '__') if kinds[k] == 'solid' else v
                                         for k, v in args.items()})

    def _need(self, comp):
        for d in DEPS.get(comp, []):
            self._need(d)
        self.comps.add(comp)

    def length(self, lo=2, hi=6):
        v = self.rng.randint(lo, hi)
        return self.rng.choice((f'{v} mm', f'{v} mm', f'{v - 1} mm + 1 mm', f'base_r * {v}'))

    def feature(self):
        self.k += 1
        k, rng = self.k, self.rng
        f = rng.choice(('boss', 'hole', 'round', 'pair', 'arr', 'scaled', 'typed', 'deep2', 'deep3', 'polar',
                        'copy'))
        if f == 'boss':
            self.use('boss', f'b{k}', {'r': self.length(), 'h': self.length(), 'at': '10 mm'})
            self.plain(f'boolean u{k} {{ operation = "union"; target = {self._m()}; tool = b{k}.body; }}',
                       f'boolean u{k} {{ operation = "union"; target = {self._ml()}; tool = b{k}__body; }}')
            self.main = f'u{k}'
        elif f == 'hole':
            self.use('holed', f'h{k}', {'plate': self.main, 'r': self.length(1, 3), 'h': self.length(10, 20)})
            self.main = f'h{k}.body'
        elif f == 'round':
            self.use('slab', f's{k}', {'w': self.length(10, 30), 'dd': self.length(10, 30), 't': self.length()})
            self.use('rounded', f'r{k}', {'base': f's{k}.body', 'rr': '1 mm'})
            self._union(f'r{k}')
        elif f == 'pair':
            self.use('pair', f'p{k}', {'r': self.length(), 'gap': self.length()})
            self._union(f'p{k}')
        elif f in ('arr', 'polar'):
            self.plain(f'extrude pin{k} {{ profile = c; distance = 3 mm; }}')
            if f == 'arr':
                self.use('arr', f'a{k}', {'n': str(rng.randint(2, 4)), 'src': f'pin{k}'})
            else:
                n = rng.randint(2, 4)
                self.use('polar', f'a{k}', {'n': str(n), 'a': f'{rng.choice((30, 45, 60, 90))} deg', 'src': f'pin{k}'})
            self.plain(f'boolean u{k} {{ operation = "union"; target = {self._m()}; tool = a{k}.p; }}',
                       f'boolean u{k} {{ operation = "union"; target = {self._ml()}; tool = a{k}__p; }}')
            self.main = f'u{k}'
        elif f == 'scaled':
            self.use('scaled', f'k{k}', {'w': self.length(), 'k': rng.choice(('1.5', '2', '0.5', '3 / 2'))})
            self._union(f'k{k}')
        elif f == 'typed':
            self.use('typed', f't{k}', {'m': f'{rng.randint(1, 9)} kg', 'rho': '2700 kg_per_m3',
                                        'temp': f'{rng.randint(-20, 80)} degC', 'a': f'{rng.randint(1, 90)} deg',
                                        'n': str(rng.randint(0, 9)), 'x': rng.choice(('1', '2', '1.5'))})
            self._union(f't{k}')
        elif f == 'deep2':
            self.use('deep2', f'd{k}', {'r': self.length()})
            self._union(f'd{k}')
        elif f == 'deep3':
            self.use('deep3', f'e{k}', {'r': self.length(1, 3), 'base': self._m()})
            self.main = f'e{k}.body'
        else:  # copy of an instance's body: the body and its copy are each moved once
            self.use('boss', f'b{k}', {'r': self.length(), 'h': self.length(), 'at': '10 mm'})
            self.plain(f'copy bc{k} {{ source = b{k}.body; }}', f'copy bc{k} {{ source = b{k}__body; }}')
            self.plain(f'boolean u{k} {{ operation = "union"; target = {self._m()}; tool = b{k}.body; }}',
                       f'boolean u{k} {{ operation = "union"; target = {self._ml()}; tool = b{k}__body; }}')
            self.plain(f'boolean v{k} {{ operation = "union"; target = u{k}; tool = bc{k}; }}')
            self.main = f'v{k}'

    def _m(self):
        return self.main

    def _ml(self):
        return self.main.replace('.', '__')

    def _union(self, inst):
        self.plain(f'boolean u{self.k} {{ operation = "union"; target = {self._m()}; tool = {inst}.body; }}',
                   f'boolean u{self.k} {{ operation = "union"; target = {self._ml()}; tool = {inst}__body; }}')
        self.main = f'u{self.k}'

    def sources(self) -> tuple[str, str]:
        head = [f'  let base_r = {self.rng.choice(("1 mm", "1.5 mm", "0.5 mm"))};',
                f'  sketch s {{ plane = "XY"; offset = 0 mm; profile = {RECT}; }}',
                '  sketch c { plane = "XY"; offset = 10 mm; profile = [["circle", 100 mm, 100 mm, 2 mm]]; }',
                '  extrude plate { profile = s; distance = 10 mm; }']
        comps = [ln for c in ORDER if c in self.comps for ln in component_text(c)]
        short = ['language mirum "0.4";', *comps, f'design m3_{self.n:03d} {{', *head, *self.short, '}']
        long = ['language mirum "0.3";', f'design m3_{self.n:03d} {{', *head, *self.long, '}']
        return '\n'.join(short) + '\n', '\n'.join(long) + '\n'


def _chain(depth: int, n: int) -> tuple[str, str]:
    """A chain of ``depth`` nested calls: c0 builds a boss, each c_k wraps c_(k-1) and exports its body."""
    short, long = ['language mirum "0.4";'], []
    short += ['component c0(r: length) {',
              '  sketch c { plane = "XY"; offset = 10 mm; profile = [["circle", 0 mm, 0 mm, r]]; }',
              '  extrude body { profile = c; distance = 4 mm; }', '}']
    for i in range(1, depth):
        short += [f'component c{i}(r: length) {{', f'  use c{i - 1} x {{ r = r; }}', '  name body = x.body;', '}']
    top = depth - 1
    design = [f'  sketch s {{ plane = "XY"; offset = 0 mm; profile = {RECT}; }}',
              '  extrude plate { profile = s; distance = 10 mm; }']
    short += [f'design m3_{n:03d} {{', *design, f'  use c{top} top {{ r = 2 mm; }}',
              '  boolean out { operation = "union"; target = plate; tool = top.body; }', '}']
    prefix, lets = 'top', ['  let top__r = 2 mm;']
    for i in range(top, 0, -1):
        lets.append(f'  let {prefix}__x__r = {prefix}__r;')
        prefix += '__x'
    long = ['language mirum "0.3";', f'design m3_{n:03d} {{', *design, *lets,
            f'  sketch {prefix}__c {{ plane = "XY"; offset = 10 mm; profile = [["circle", 0 mm, 0 mm, {prefix}__r]]; }}',
            f'  extrude {prefix}__body {{ profile = {prefix}__c; distance = 4 mm; }}']
    p = prefix
    for i in range(1, depth):
        p = p[:-3]
        long.append(f'  name {p}__body = {p}__x__body;')
    long += ['  boolean out { operation = "union"; target = plate; tool = top__body; }', '}']
    return '\n'.join(short) + '\n', '\n'.join(long) + '\n'


def _at(text: str, key: str, needle: str | None = None, nth: int = 0, line_nth: int = 0) -> tuple[int, int]:
    """Line and column of the ``nth`` ``needle`` (default: ``key``) on the ``line_nth`` line that contains ``key``."""
    hits = [i for i, ln in enumerate(text.split('\n')) if key in ln]
    line = text.split('\n')[hits[line_nth]]
    needle = key if needle is None else needle
    i = -1
    for _ in range(nth + 1):
        i = line.index(needle, i + 1)
    return hits[line_nth] + 1, i + 1


def _line_of(text: str, needle: str, nth: int = 0) -> int:
    return _at(text, needle, line_nth=nth)[0]


BASE = ['component boss(r: length, h: length, at: length) {',
        '  sketch c { plane = "XY"; offset = at; profile = [["circle", 0 mm, 0 mm, r]]; }',
        '  extrude body { profile = c; distance = h; }', '}']


def _prog(comps: list[str], body: list[str], n: int) -> str:
    return '\n'.join(['language mirum "0.4";', *comps, f'design m3_{n:03d} {{',
                      f'  sketch s {{ plane = "XY"; offset = 0 mm; profile = {RECT}; }}',
                      '  extrude plate { profile = s; distance = 10 mm; }', *body, '}']) + '\n'


def faults(rng: random.Random, start: int) -> list[tuple[str, str, str, str, str, int]]:
    """(construct, kind, source, code, needle-description) rows with their line and column."""
    out = []
    n = start

    def add(construct, kind, src, code, at):
        nonlocal n
        out.append((construct, kind, src, code, at))
        n += 1
    use_ok = '  use boss b { r = 3 mm; h = 4 mm; at = 10 mm; }'
    tail = '  boolean out { operation = "union"; target = plate; tool = b.body; }'
    for i in range(4):
        r = rng.randint(2, 9)
        # component declarations
        src = _prog(BASE + BASE, [use_ok, tail], n)
        add('component', 'duplicate_component', src, 'MEL-C005', _at(src, 'component boss', 'boss', line_nth=1))
        src = _prog([f'component k(r: length, h: length, r: length) {{', '  let q = r;', '}'],
                    ['  use k a { r = 1 mm; h = 1 mm; }', ], n)
        add('component', 'duplicate_parameter', src, 'MEL-C005', _at(src, 'component k', 'r:', nth=1))
        bad = rng.choice(('force', 'point', 'face', 'sketch', 'vector'))
        src = _prog([f'component k(r: length, p: {bad}) {{', '  let q = r;', '}'], [], n)
        add('component', 'unknown_type', src, 'MEL-C027', _at(src, 'component k', bad))
        src = _prog(['component k(r: length) {', '  let q = r;', f'  require {{ mass_max = {r} kg; }}', '}'], [], n)
        add('component', 'require_in_body', src, 'MEL-C027', (4, 3))
        src = _prog(['component k(r: length) {', '  plane = "XY";', '}'], [], n)
        add('component', 'field_in_body', src, 'MEL-C027', (3, 3))
        src = _prog(['component k(r: length) {', f'  let a__{r} = r;', '}'], [], n)
        add('component', 'reserved_name', src, 'MEL-C027', _at(src, f'a__{r}'))
        # calls
        src = _prog(BASE, ['  use bos b { r = 3 mm; h = 4 mm; at = 10 mm; }', tail], n)
        add('use', 'unknown_component', src, 'MEL-C006', _at(src, 'use bos ', 'bos'))
        src = _prog(['component k(r: length) {', '  use k x { r = r; }', '}'], ['  use k a { r = 1 mm; }'], n)
        add('use', 'recursion', src, 'MEL-C006', _at(src, 'use k x', 'k x'))
        src = _prog(['component a(r: length) {', '  use b x { r = r; }', '}', 'component b(r: length) {',
                     '  let q = r;', '}'], ['  use a y { r = 1 mm; }'], n)
        add('use', 'cycle_or_forward', src, 'MEL-C006', _at(src, 'use b x', 'b x'))
        chain = ['component c0(r: length) {', '  let q = r;', '}']
        for j in range(1, 9):
            chain += [f'component c{j}(r: length) {{', f'  use c{j - 1} x {{ r = r; }}', '}']
        src = _prog(chain, ['  use c8 top { r = 1 mm; }'], n)
        add('use', 'depth_9', src, 'MEL-R007', (_line_of(src, 'use c0 x'), 3))
        src = _prog(BASE, [f'  use boss b {{ r = 3 mm; h = 4 mm; at = 10 mm; z{i} = 1 mm; }}', tail], n)
        add('use', 'unknown_argument', src, 'MEL-C003', _at(src, f'z{i} =', f'z{i}'))
        src = _prog(BASE, ['  use boss b { r = 3 mm; at = 10 mm; }', tail], n)
        add('use', 'missing_argument', src, 'MEL-C004', _at(src, 'use boss b', 'b {'))
        src = _prog(BASE, ['  use boss b { r = 3 mm; h = 4 mm; at = 10 mm; r = 2 mm; }', tail], n)
        add('use', 'duplicate_argument', src, 'MEL-C005', _at(src, 'use boss b', 'r =', nth=1))
        src = _prog(BASE, [use_ok, '  use boss b { r = 2 mm; h = 4 mm; at = 10 mm; }', tail], n)
        add('use', 'duplicate_instance', src, 'MEL-C005', _at(src, 'use boss b', 'b {', line_nth=1))
        src = _prog(BASE, [use_ok, '  boolean out { operation = "union"; target = plate; tool = b.cap; }'], n)
        add('use', 'unknown_export', src, 'MEL-C008', _at(src, 'b.cap'))
        src = _prog(BASE, [use_ok, '  boolean out { operation = "union"; target = plate; tool = b; }'], n)
        add('use', 'bare_instance', src, 'MEL-C007', _at(src, 'tool = b;', 'b;'))
        long_inst = 'i' * (40 + i)
        src = _prog(BASE + ['component w(r: length) {', f'  use boss {"n" * 24} {{ r = r; h = 2 mm; at = 10 mm; }}', '}'],
                    [f'  use w {long_inst} {{ r = 1 mm; }}'], n)
        add('use', 'long_expanded_name', src, 'MEL-R008', _at(src, 'n' * 24))
        # parameter types
        unit = rng.choice(('kg', 'deg', 'degC', 'kg_per_m3'))
        src = _prog(BASE, [f'  use boss b {{ r = 3 {unit}; h = 4 mm; at = 10 mm; }}', tail], n)
        add('param', 'wrong_dimension', src, 'MEL-C010', _at(src, f'3 {unit}'))
        src = _prog(BASE, ['  use boss b { r = 3; h = 4 mm; at = 10 mm; }', tail], n)
        add('param', 'bare_number_for_length', src, 'MEL-C010', _at(src, 'use boss b', '3;'))
        frac = rng.choice(('2.5', '1 / 3', '7 / 2'))
        src = _prog(['component pc(n: count) {', '  let q = n;', '}'], [f'  use pc k {{ n = {frac}; }}'], n)
        add('param', 'count_not_whole', src, 'MEL-C012', _at(src, 'use pc k', frac))
        src = _prog(['component rr(base: solid) {', '  fillet body { target = base; edges = [base.side_edges]; '
                     'radius = 1 mm; }', '}'], ['  use rr k { base = 3 mm; }'], n)
        add('param', 'solid_given_quantity', src, 'MEL-C009', _at(src, 'use rr k', '3 mm'))
        src = _prog(['component rr(base: solid) {', '  fillet body { target = base; edges = [base.side_edges]; '
                     'radius = 1 mm; }', '}'], ['  use rr k { base = plate.end_cap; }'], n)
        add('param', 'solid_given_selector', src, 'MEL-C007', _at(src, 'plate.end_cap'))
        src = _prog(BASE, ['  use boss b { r = plate; h = 4 mm; at = 10 mm; }', tail], n)
        add('param', 'value_given_step', src, 'MEL-C009', _at(src, 'r = plate', 'plate;'))
        src = _prog(['component k(r: length) {', '  extrude e { profile = s; distance = r; }', '}'],
                    ['  use k a { r = 1 mm; }'], n)
        add('param', 'caller_name_in_body', src, 'MEL-C006', _at(src, 'profile = s;', 's;'))
    for i in range(2):
        # caps
        pc = ['component pc(n: count, src: solid) {', '  pattern p { target = src; arrangement = "linear"; count = n; '
              'direction = "X"; spacing = 1 mm; }', '}']
        src = _prog(pc, ['  sketch c { plane = "XY"; offset = 10 mm; profile = [["circle", 0 mm, 0 mm, 1 mm]]; }',
                         '  extrude p1 { profile = c; distance = 1 mm; }', '  extrude p2 { profile = c; distance = 1 mm; }',
                         f'  use pc a {{ n = {200 + i}; src = p1; }}', '  use pc b { n = 100; src = p2; }'], n)
        add('caps', 'pattern_instances', src, 'MEL-R002', _at(src, 'use pc b', '100'))
        leaf = ['component leaf(r: length) {'] + [
            f'  sketch c{j} {{ plane = "XY"; offset = {j} mm; profile = [["circle", 0 mm, 0 mm, r]]; }}'
            for j in range(10)] + ['}']
        mid = ['component mid(r: length) {'] + [f'  use leaf l{j} {{ r = r; }}' for j in range(10)] + ['}']
        top = ['component top(r: length) {'] + [f'  use mid m{j} {{ r = r; }}' for j in range(10)] + ['}']
        src = _prog(leaf + mid + top, ['  use top t1 { r = 1 mm; }', f'  use top t2 {{ r = {i + 1} mm; }}'], n)
        add('caps', 'steps', src, 'MEL-R001', (_line_of(src, 'sketch c8 '), 3))
        src = _prog(BASE, ['  extrude a__b { profile = s; distance = 1 mm; }'], n)
        add('caps', 'reserved_design_name', src, 'MEL-C027', _at(src, 'a__b'))
    return out


def generate() -> list[dict]:
    rng = random.Random(SEED)
    rows: list[dict] = []
    for i in range(POSITIVES):
        d = Design(rng, len(rows) + 1)
        for _ in range(rng.randint(1, 4)):
            d.feature()
        short, long = d.sources()
        row = {'category': 'equivalence', 'source': short, 'longhand': long}
        if d.first_use is not None and sum(1 for ln in d.short if ln.startswith('  use ')) >= 2:
            idx, inst, old, new = d.first_use
            row['edit'] = {'instance': inst, 'old': old, 'new': new}
        rows.append(row)
    for depth in (1, 4, 6, 7, 8, 8):
        short, long = _chain(depth, len(rows) + 1)
        rows.append({'category': 'equivalence', 'source': short, 'longhand': long, 'chain_depth': depth})
    for construct, kind, src, code, at in faults(rng, len(rows) + 1):
        rows.append({'category': 'fault', 'construct': construct, 'kind': kind, 'source': src,
                     'expected': {'code': code, 'line': at[0], 'column': at[1]}})
    for k, row in enumerate(rows, 1):
        row['id'] = f'm3-{k:03d}'
        row['source'] = re.sub(r'design m3_\d+', f'design m3_{k:03d}', row['source'])
        if 'longhand' in row:
            row['longhand'] = re.sub(r'design m3_\d+', f'design m3_{k:03d}', row['longhand'])
        row['source_sha256'] = hashlib.sha256(row['source'].encode()).hexdigest()
    return rows


def freeze(_args) -> int:
    from engineering.language.parser import parse_v0_3, parse_v0_4
    out = FROZEN / 'corpus.json'
    if out.exists():
        print('already frozen; never regenerate a frozen corpus')
        return 2
    rows = generate()
    for row in rows:  # every program must parse (nothing else is run before freezing)
        parse_v0_4(row['source'].encode())
        if 'longhand' in row:
            parse_v0_3(row['longhand'].encode())
    counts: dict = {}
    for r in rows:
        key = r['category'] if r['category'] != 'fault' else 'fault:' + r['construct']
        counts[key] = counts.get(key, 0) + 1
    payload = {'plan': 'MEL 0.4 M3 (docs/plans/2026-12-21-mel-0.4-components.md)', 'frozen': '2026-12-21',
               'seed': SEED, 'count': len(rows), 'counts': counts, 'rows': rows,
               'rule': ('longhand forms are this script\'s own text expansion; fault expectations are the code and '
                        'the line and column this script records as it writes each program')}
    FROZEN.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    print(out, hashlib.sha256(out.read_bytes()).hexdigest(), len(rows), counts)
    return 0


def _frozen() -> dict:
    data = (FROZEN / 'corpus.json').read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != FROZEN_CORPUS_SHA256:
        raise SystemExit(f'frozen corpus {digest} != {FROZEN_CORPUS_SHA256}; refusing to run')
    return json.loads(data)


# ---------------------------------------------------------------- the gate

def semantic(ir_bytes: bytes) -> dict:
    """The IR without spans, versions and the source hash: what expansion equivalence compares."""
    def strip(v):
        if isinstance(v, dict):
            return {k: strip(x) for k, x in v.items() if k != 'span'}
        if isinstance(v, list):
            return [strip(x) for x in v]
        return v
    ir = strip(json.loads(ir_bytes))
    for k in ('language_version', 'compiler_version'):
        ir.pop(k, None)
    ir['provenance'].pop('source_sha256', None)
    return ir


def corpus_gate(payload: dict) -> dict:
    import mirum_recheck
    from engineering.language.diagnostics import MelError
    from engineering.language.formatter import format_source
    from engineering.language.parser import parse_v0_4
    from engineering.language.semantic import compile_construction
    from engineering.program.certificate import certificate
    from engineering.program.source_map import source_map
    rows = []
    for row in payload['rows']:
        src = row['source'].encode()
        smap = source_map(src)
        out = {'id': row['id'], 'category': row['category'], 'construct': row.get('construct'),
               'kind': row.get('kind')}
        try:
            c = compile_construction(src)
            again = compile_construction(src)
            cert = certificate(c, smap)
            r = mirum_recheck.recheck(smap, ir_bytes=c.ir_bytes, certificate=cert, source=src)
            out.update(decision='accepted', ir_sha256=c.ir_sha256, work_units=c.work_units,
                       repeat_same=again.ir_bytes == c.ir_bytes and again.work_units == c.work_units,
                       agree=r['agree'], differences=r['differences'][:3], ir_identical=r.get('ir_sha256') == c.ir_sha256)
            if 'longhand' in row:
                try:
                    lc = compile_construction(row['longhand'].encode())
                    out['equivalent'] = semantic(c.ir_bytes) == semantic(lc.ir_bytes)
                except MelError as exc:
                    out['equivalent'] = False
                    out['longhand_refused'] = exc.diagnostic.code
            if 'edit' in row:
                e = row['edit']
                assert row['source'].count(e['old'] + '\n') == 1
                edited = compile_construction(row['source'].replace(e['old'] + '\n', e['new'] + '\n', 1).encode())
                before = {s['id']: s for s in json.loads(c.ir_bytes)['construction']['steps']}
                after = {s['id']: s for s in json.loads(edited.ir_bytes)['construction']['steps']}
                mine = lambda sid: sid.startswith(e['instance'] + '__')  # noqa: E731
                out['names_stable'] = (set(before) == set(after) and all(
                    json.dumps(before[k], sort_keys=True) == json.dumps(after[k], sort_keys=True)
                    for k in before if not mine(k)) and any(before[k] != after[k] for k in before if mine(k)))
        except MelError as exc:
            d = exc.diagnostic
            r = mirum_recheck.recheck(smap, ir_bytes=None, compiler_code=d.code, source=src)
            rs = r['decision'].get('rechecker_span') or {}
            out.update(decision='refused', code=d.code, line=d.span.start.line, column=d.span.start.column,
                       agree=r['agree'], rechecker_code=r['decision'].get('rechecker_code'),
                       same_span=(rs.get('line'), rs.get('column')) == (d.span.start.line, d.span.start.column))
        if row['category'] == 'fault':
            exp = row['expected']
            out['as_expected'] = (out['decision'] == 'refused' and out['code'] == exp['code']
                                  and (out['line'], out['column']) == (exp['line'], exp['column']))
        else:
            out['as_expected'] = out['decision'] == 'accepted' and out.get('equivalent') is True
        once = format_source(src)
        out['format_round_trip'] = parse_v0_4(once.encode()) == parse_v0_4(src) and format_source(once) == once
        rows.append(out)
    eq = [r for r in rows if r['category'] == 'equivalence']
    fa = [r for r in rows if r['category'] == 'fault']
    accepted = [r for r in rows if r['decision'] == 'accepted']
    refused = [r for r in rows if r['decision'] == 'refused']
    by_construct: dict = {}
    for r in fa:
        s = by_construct.setdefault(r['construct'], {'programs': 0, 'as_expected': 0})
        s['programs'] += 1
        s['as_expected'] += r['as_expected']
    by_kind: dict = {}
    for r in fa:
        s = by_kind.setdefault(r['kind'], {'programs': 0, 'as_expected': 0})
        s['programs'] += 1
        s['as_expected'] += r['as_expected']
    edits = [r for r in eq if 'names_stable' in r]
    summary = {
        'programs': len(rows), 'equivalence': {'programs': len(eq), 'equivalent': sum(r['as_expected'] for r in eq)},
        'faults': {'programs': len(fa), 'as_expected': sum(r['as_expected'] for r in fa)},
        'by_construct': by_construct, 'by_kind': by_kind,
        'false_refusals': [r['id'] for r in eq if r['decision'] != 'accepted'],
        'not_equivalent': [r['id'] for r in eq if r['decision'] == 'accepted' and not r.get('equivalent')],
        'missed_faults': [r['id'] for r in fa if not r['as_expected']],
        'repeat_same': sum(r['repeat_same'] for r in accepted), 'accepted': len(accepted),
        'edits': len(edits), 'names_stable': sum(r['names_stable'] for r in edits),
        'format_round_trip': sum(r['format_round_trip'] for r in rows),
        'agree': sum(r['agree'] for r in rows), 'ir_identical': sum(r['ir_identical'] for r in accepted),
        'same_code': sum(r['code'] == r['rechecker_code'] for r in refused),
        'same_span': sum(r['same_span'] for r in refused)}
    summary['item1_passed'] = len(eq) >= 100 and summary['equivalence']['equivalent'] == len(eq)
    summary['item2_passed'] = (summary['faults']['as_expected'] == len(fa)
                               and all(by_construct.get(k, {}).get('programs', 0) >= 10
                                       for k in ('component', 'use', 'param')))
    summary['item4_passed'] = summary['edits'] > 0 and summary['names_stable'] == summary['edits']
    summary['rechecker_passed'] = (summary['agree'] == len(rows) and summary['ir_identical'] == len(accepted)
                                   and summary['same_code'] == summary['same_span'] == len(refused))
    summary['format_passed'] = summary['format_round_trip'] == len(rows)
    summary['verdict_digest'] = hashlib.sha256(json.dumps(
        [{k: r.get(k) for k in ('id', 'decision', 'code', 'line', 'column', 'ir_sha256', 'work_units')} for r in rows],
        sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return {'summary': summary, 'rows': rows}


def fresh_process_work_units(payload: dict, rows: list[dict]) -> dict:
    """Item 3: the same work-unit counts and IR hashes in a fresh process."""
    code = ('import json,sys\nfrom engineering.language.semantic import compile_construction\n'
            'out={}\nfor rid,src in json.load(sys.stdin):\n    c=compile_construction(src.encode())\n'
            '    out[rid]=[c.work_units,c.ir_sha256]\nprint(json.dumps(out))\n')
    accepted = {r['id'] for r in rows if r['decision'] == 'accepted'}
    todo = [[r['id'], r['source']] for r in payload['rows'] if r['id'] in accepted]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT), str(ROOT / 'backend')]))
    done = subprocess.run([sys.executable, '-c', code], input=json.dumps(todo), capture_output=True, text=True,
                          env=env, cwd=str(ROOT), timeout=900)
    fresh = json.loads(done.stdout)
    mine = {r['id']: [r['work_units'], r['ir_sha256']] for r in rows if r['decision'] == 'accepted'}
    same = sum(fresh.get(k) == v for k, v in mine.items())
    return {'programs': len(mine), 'same': same, 'passed': same == len(mine) and all(
        r['repeat_same'] for r in rows if r['decision'] == 'accepted')}


def migration() -> dict:
    """Item 5: every R1 and R2 corpus program moved to 0.4."""
    from engineering.language.diagnostics import MelError
    from engineering.language.migrate import migrate_v0_3_to_v0_4
    from engineering.language.semantic import compile_construction
    rows = []
    for path in (R1, R2):
        for row in json.loads(path.read_text(encoding='utf-8'))['rows']:
            src = row['source'].encode()
            out = {'id': row['id']}
            try:
                r = migrate_v0_3_to_v0_4(src)
                out.update(status=r['status'], diff=r['semantic_diff'][:3], diagnostic=r['diagnostic'])
            except MelError as exc:
                a = exc.diagnostic
                out.update(status='refused_by_0_3', code_0_3=a.code, at_0_3=[a.span.start.line, a.span.start.column])
                try:
                    compile_construction(src.replace(b'"0.3"', b'"0.4"', 1))
                    out['same_refusal_in_0_4'] = False
                except MelError as exc4:
                    b = exc4.diagnostic
                    out['same_refusal_in_0_4'] = (b.code, b.span.start.line, b.span.start.column) == \
                        (a.code, a.span.start.line, a.span.start.column)
            rows.append(out)
    valid = [r for r in rows if r['status'] != 'refused_by_0_3']
    invalid = [r for r in rows if r['status'] == 'refused_by_0_3']
    summary = {'programs': len(rows), 'valid_0_3': len(valid), 'clean': sum(r['status'] == 'clean' for r in valid),
               'refused_by_0_3': len(invalid), 'same_refusal_in_0_4': sum(r['same_refusal_in_0_4'] for r in invalid),
               'not_clean': [r['id'] for r in valid if r['status'] != 'clean']}
    summary['passed'] = summary['clean'] == len(valid) and summary['same_refusal_in_0_4'] == len(invalid)
    return {'summary': summary, 'rows': rows}


def environment() -> dict:
    return {'python': sys.version.split()[0], 'platform': platform.platform(), 'cpu_count': os.cpu_count(),
            'ci_job': os.environ.get('MEL_M3_CI_JOB')}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('freeze', 'all'))
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        return freeze(args)
    payload = _frozen()
    corpus = corpus_gate(payload)
    result = {'corpus': corpus, 'fresh_process': fresh_process_work_units(payload, corpus['rows']),
              'migration': migration(), 'environment': environment(), 'frozen_corpus_sha256': FROZEN_CORPUS_SHA256,
              'j4_family_ports': 'not applicable: no J4 family port exists on main'}
    text_out = json.dumps(result, indent=1, sort_keys=True) + '\n'
    if args.out:
        Path(args.out).write_text(text_out, encoding='utf-8')

    def brief(d):
        return {k: (brief(v) if isinstance(v, dict) else v) for k, v in d.items() if k != 'rows'}
    print(json.dumps(brief(result), sort_keys=True))
    s = corpus['summary']
    ok = (s['item1_passed'] and s['item2_passed'] and s['item4_passed'] and s['rechecker_passed']
          and s['format_passed'] and result['fresh_process']['passed'] and result['migration']['summary']['passed'])
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
