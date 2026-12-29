"""A circuit board in Reverie as one part of a larger circuit: its parts and nets as a SPICE sub-circuit between the pins of its connectors.

What the board has to test it alone, its sources and what is plugged into it, stays out: in a device that is what the wires bring.
"""
from __future__ import annotations

import re

from ..shapes import SizeError

FACTOR = {'p': 1e-12, 'n': 1e-9, 'u': 1e-6, 'm': 1e-3, '': 1.0, 'k': 1e3, 'M': 1e6, 'G': 1e9}  # as the board writes them. SPICE takes M for m
LETTER = {'resistor': 'R', 'capacitor': 'C', 'polarized_capacitor': 'C', 'inductor': 'L'}
DIODES, BIPOLAR, FIELD = ('diode', 'zener', 'led'), ('npn', 'pnp'), ('nmos', 'pmos')
LEGS = {**dict.fromkeys(DIODES, {'anode': 'a', 'a': 'a', '2': 'a', 'cathode': 'k', 'k': 'k', '1': 'k'}), **dict.fromkeys(BIPOLAR, {'c': 'c', 'collector': 'c', 'b': 'b', 'base': 'b', 'e': 'e', 'emitter': 'e'}),
        **dict.fromkeys(FIELD, {'d': 'd', 'drain': 'd', 'g': 'g', 'gate': 'g', 's': 's', 'source': 's'}),
        **dict.fromkeys(LETTER, {'1': '1', '2': '2', 'plus': '1', 'minus': '2', 'a': '1', 'b': '2'})}


def word(pin: str) -> str:
    return re.sub(r'\W', '_', pin).lower()


def number(text: str) -> float:
    found = re.fullmatch(r'([-+0-9.eE]+)([pnumkMG]?)', text)
    return float(found[1]) * FACTOR[found[2]]


def of(description: dict, name: str) -> tuple[str, tuple, list]:
    """(the sub-circuit ``name``, its pins such as J1.1, the parts that no simulation knows)."""
    kinds = {p['name']: p for p in description['parts']}
    at: dict = {}  # part -> {leg: net}
    pins, lines, unknown = [], [], []
    for net, there in description['nets'].items():
        for pin in there:
            part, _, leg = pin.partition('.')
            kind = kinds[part]['kind']
            if kind == 'connector':
                numbers = {q['name']: q['number'] for q in kinds[part].get('pins', ())}
                pins.append((f'{part}.{numbers.get(leg, leg)}', net))
                continue
            if kind not in LEGS:
                continue
            known = LEGS[kind].get(leg.lower())
            if known is None:
                raise SizeError(f'{pin} is given by its number, and in a device Mirum has to know which leg that is. Write it as {part}.{next(k for k in LEGS[kind] if len(k) > 1)}')
            at.setdefault(part, {})[known] = net
    node = lambda net: f'n_{word(net)}'
    for part, p in kinds.items():
        kind, legs = p['kind'], at.get(part, {})
        if kind == 'connector':
            continue
        leg = lambda k: node(legs[k]) if k in legs else f'free_{word(part)}_{k}'
        if kind in LETTER:
            if 'value' not in p:
                raise SizeError(f'{part} has no value')
            lines.append(f'{LETTER[kind]}{part} {leg("1")} {leg("2")} {number(p["value"]):.9g}')
        elif kind in LEGS and 'model' in p:
            own = re.sub(r'(?i)^\s*\.model\s+\S+', f'.model m_{word(part)}', p['model'])
            if kind in DIODES:
                lines.append(f'D{part} {leg("a")} {leg("k")} m_{word(part)}')
            elif kind in BIPOLAR:
                lines.append(f'Q{part} {leg("c")} {leg("b")} {leg("e")} m_{word(part)}')
            else:
                lines.append(f'M{part} {leg("d")} {leg("g")} {leg("s")} {leg("s")} m_{word(part)}')
            lines.append(own)
        else:
            unknown.append(part)
            continue
        lines += [f'Rfree_{word(part)}_{k} {leg(k)} 0 1e9' for k in set(LEGS[kind].values()) - set(legs)]
    pins.sort(key=lambda q: (q[0].partition('.')[0], len(q[0]), q[0]))
    lines += [f'Vpin_{word(pin)} p_{word(pin)} {node(net)} 0' for pin, net in pins]
    return f'.subckt {name} {" ".join(f"p_{word(pin)}" for pin, _ in pins)}\n' + '\n'.join(lines) + f'\n.ends {name}\n', tuple(pin for pin, _ in pins), unknown
