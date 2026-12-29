"""The circuit of a finished chip as text for other tools: the gates in Verilog, and the transistors in SPICE."""
from __future__ import annotations

import re

from . import layout, library
from .library import PREFIX
from .meaning import _escaped


def _net(name: str) -> str:
    """count[3] stays a bit of count. Anything else that is no plain word is escaped, as Verilog has it."""
    m = re.fullmatch(r'([A-Za-z_]\w*)(\[\d+\])?', name)
    if not m:
        return f'\\{name} '
    return _escaped(m[1]) + (m[2] or '')


def verilog(name: str, made: dict, record: dict) -> str:
    """The gates, with the cells of the library by their own names. The supply is left out, as is usual."""
    ports = list(made['ports'])
    buses = {**record['inputs'], **{n: o['bits'] for n, o in record['outputs'].items()}}
    if record['clock']:
        buses = {record['clock']['name']: 1, **buses}
    way = {n: made['ports'][n if w == 1 else f'{n}[0]'] for n, w in buses.items()}
    lines = [f'module {name} ({", ".join(_escaped(n) for n in buses)});']
    lines += [f'  {way[n]} {"" if w == 1 else f"[{w - 1}:0] "}{_escaped(n)};' for n, w in buses.items()]
    inner = sorted({n for c in made['cells'].values() for n in c['pins'].values()} - set(ports))
    names, held = {}, {}  # a register keeps its name, so that other tools find it again
    for n, r in record['registers'].items():
        there = {k: q for k in range(r['bits']) for q in (n if r['bits'] == 1 else f'{n}[{k}]',) for q in (q, f'{q}.q') if q in inner}
        if there:
            own = n if n not in buses else f'{n}_q'
            held[own] = r['bits']
            names.update({q: _escaped(own) + ('' if r['bits'] == 1 else f'[{k}]') for k, q in there.items()})
    taken = {*buses, *held}
    for n in inner:
        if n not in names:
            text = re.sub(r'\W', '_', n)
            while text in taken:
                text += '_'
            taken.add(text)
            names[n] = _escaped(text)
            lines.append(f'  wire {names[n]};')
    lines += [f'  wire {"" if w == 1 else f"[{w - 1}:0] "}{_escaped(n)};' for n, w in held.items()]
    for c, cell in made['cells'].items():
        pins = ', '.join(f'.{p}({names[n] if n in names else _net(n)})' for p, n in cell['pins'].items())
        lines.append(f'  {PREFIX}{cell["cell"]} {re.sub(chr(92) + "W", "_", c)} ({pins});')
    return '\n'.join([*lines, 'endmodule']) + '\n'


def spice(name: str, made: dict, floor) -> str:
    """Every transistor that is drawn, filling with its capacitors included."""
    supply = {'VPWR': 'VPWR', 'VPB': 'VPWR', 'VGND': 'VGND', 'VNB': 'VGND'}
    placed = [(re.sub(r'\W', '_', c), cell['cell'], cell['pins']) for c, cell in made['cells'].items()]
    placed += [(f'fill{k}', kind, {}) for k, (kind, *_) in enumerate(layout.fill(made, floor), 1)]
    text = {k: library.cell(k)['spice'] for k in sorted({kind for _, kind, _ in placed})}
    lines = [f'* {name}: the transistors of its cells, from sky130_fd_sc_hd, (c) The SkyWater PDK Authors, Apache License 2.0', *(t for t in text.values() if _devices(t)),
             f'.subckt {name} {" ".join(made["ports"])} VPWR VGND']
    for c, kind, pins in placed:
        if not _devices(text[kind]):
            continue
        order = text[kind].split('\n')[0].split()[2:]
        on = ' '.join(supply.get(p) or pins.get(p) or f'open_{c}_{p}' for p in order)
        lines.append(f'X{c} {on} {PREFIX}{kind}')
    return '\n'.join([*lines, '.ends']) + '\n'


def _devices(text: str) -> bool:
    return any(line[:1].upper() in 'XMRD' for line in text.split('\n')[1:])
