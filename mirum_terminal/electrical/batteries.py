"""Batteries: single cells, a pouch with its leads, a 9 V block, and packs of cells."""
from __future__ import annotations

import math
from dataclasses import replace

from .component import BACK, DOWN, LEFT, RIGHT, UP, Component, Drawing, Terminal, family, make, size
from .draft import bend, box, circle, middle

STEEL, NICKEL, GOLD, BLACK, RED, WHITE = '#b9bec4', '#d6d3c8', '#c9a227', '#1b1d20', '#c0272d', '#e8e6df'
LITHIUM = 'Lithium-ion voltage over charge: typical curve of cells with a graphite electrode at rest, 25 °C'
# Open voltage of a lithium-ion cell at rest, from empty to full in steps of a tenth.
REST = (3.00, 3.45, 3.55, 3.61, 3.65, 3.70, 3.79, 3.88, 3.98, 4.08, 4.18)
ALKALINE = (0.90, 1.10, 1.18, 1.22, 1.25, 1.28, 1.32, 1.36, 1.42, 1.50, 1.60)
COIN = (2.00, 2.60, 2.78, 2.85, 2.90, 2.94, 2.97, 3.00, 3.02, 3.05, 3.10)
SIZES = {  # diameter, height, curve, Ah, ohm, amps that it may give, nominal volts, chemistry
    '18650': (18.4, 65.1, REST, 2.5, 0.025, 10, 3.6, 'lithium-ion'), '21700': (21.2, 70.2, REST, 4.8, 0.020, 10, 3.6, 'lithium-ion'),
    '26650': (26.2, 65.4, REST, 5.0, 0.030, 10, 3.6, 'lithium-ion'), '14500': (14.2, 50.4, REST, 0.8, 0.060, 1.6, 3.6, 'lithium-ion'),
    'AA': (14.5, 50.5, ALKALINE, 2.5, 0.150, 1.5, 1.5, 'alkaline'), 'AAA': (10.5, 44.5, ALKALINE, 1.1, 0.250, 0.75, 1.5, 'alkaline'),
}
COINS = {'CR2032': (20.0, 3.2, 0.22, 15, 0.003), 'CR2025': (20.0, 2.5, 0.16, 18, 0.003), 'CR2016': (20.0, 1.6, 0.09, 25, 0.003), 'CR2450': (24.5, 5.0, 0.60, 12, 0.003)}
IEC = ('Sizes: IEC 60086-2 (AA, AAA, 9 V and coin cells) and IEC 61960-3 (lithium-ion cells), the largest that they allow', 'https://webstore.iec.ch')


def volts(curve, charge: float) -> float:
    k = min(int(charge * 10), 9)
    return curve[k] + (curve[k + 1] - curve[k]) * (charge * 10 - k)


def cell_model(curve, ohms: float, series: int = 1, parallel: int = 1):
    """A voltage at its charge behind a resistance. A tenth of the resistance is a layer that takes a while to react (50 ms)."""
    def model(use: dict) -> str:
        r = ohms * series / parallel
        return (f'V1 inner minus {volts(curve, use["charge"]) * series:.6g}\nR1 inner mid {r * 0.8:.6g}\nR2 mid plus {r * 0.2:.6g}\nC1 mid plus {0.05 / (r * 0.2):.6g}')
    return model


def _battery(d: Drawing, curve, ah: float, ohms: float, amps: float, nominal: float, chemistry: str, *, series=1, parallel=1, cuts=None, **more) -> Component:
    full = volts(curve, 0.8) * series
    short = float(f'{volts(curve, 1.0) * parallel / ohms:.3g}')  # amps that it drives through nothing but itself
    return d.done('battery', cell_model(curve, ohms, series, parallel), ('plus', 'minus'), uses={'charge': (0.8, 0.0, 1.0)},
                  limits={'gives': amps * parallel, 'short': short, **({'cuts': cuts} if cuts else {})}, rated={'open': full}, facts=(
                      ('Voltage', f'{nominal * series:g} V, {full:.3g} V at 80 % charge'), ('Charge', f'{ah * parallel:g} Ah'),
                      ('Energy', f'{nominal * series * ah * parallel:.3g} Wh'), ('May give', f'{amps * parallel:g} A'),
                      ('Resistance', f'{ohms * series / parallel * 1000:.3g} mohm'), ('Chemistry', chemistry), ('ah', f'{ah * parallel:g}')),
                  typical=('capacity', 'resistance', 'largest current'), basis=(IEC, (LITHIUM, '')) if curve is REST else (IEC,), **more)


@family('battery-cylindrical', 'Cylindrical battery cell', 'One round cell with its can, sleeve, seal and cap', 'Batteries',
        size('size', '18650', 'Size', choices=tuple(SIZES)))
def cylindrical(d: Drawing, size: str) -> Component:
    dia, high, curve, ah, ohms, amps, nominal, chemistry = SIZES[size]
    r, wall, lithium = dia / 2, 0.12, chemistry == 'lithium-ion'
    nub = min(3.0, r * 0.36) if not lithium else r * 0.46
    lift = 1.6 if not lithium else 0.4  # an alkaline cell has a button, a bare lithium cell a flat cap
    top, inner = high - lift, r - wall
    groove = top - 0.075 * high
    can = d.piece('can', STEEL)
    can.add(can.turned('Z', [(0, 0), ('to', inner - 0.6, 0), ('arc', inner - 0.6 * (1 - math.sqrt(0.5)), 0.6 * (1 - math.sqrt(0.5)), inner, 0.6), ('to', inner, groove - 0.7),
                             ('arc', inner - 0.7, groove, inner, groove + 0.7), ('to', inner, top - 0.6), ('arc', inner - 0.6 * (1 - math.sqrt(0.5)), top - 0.6 * (1 - math.sqrt(0.5)), inner - 0.6, top),
                             ('to', inner * 0.80, top), ('to', inner * 0.80, top - 1.2), ('to', 0, top - 1.2)]))
    seal = d.piece('seal', '#2b5c8a' if lithium else WHITE)
    seal.add(seal.turned('Z', [(nub + 0.6, top - 1.2), ('to', inner * 0.80, top - 1.2), ('to', inner * 0.80, top - 0.1), ('to', nub + 0.6, top - 0.1)]))
    cap = d.piece('cap', NICKEL)
    cap.add(cap.turned('Z', [(0, top - 1.2), ('to', nub + 0.6, top - 1.2), ('to', nub + 0.6, top - 0.1), ('to', nub, top - 0.1), ('to', nub, high - 0.2), ('to', nub - 0.2, high), ('to', 0, high)]))
    sleeve = d.piece('sleeve', {'18650': '#1f8a70', '21700': '#2d6fb7', '26650': '#d97b29', '14500': '#7a4fb0'}.get(size, '#2a2c2f'))
    sleeve.add(sleeve.turned('Z', [(inner, 0.6), ('to', r, 0.6), ('to', r, top - 0.6), ('to', inner, top - 0.6)]))
    d.terminal('plus', cap, (0, 0, high), UP)
    d.terminal('minus', can, (0, 0, 0), DOWN)
    return _battery(d, curve, ah, ohms, amps, nominal, chemistry, title=f'{size} cell', size=(dia, dia, high))


@family('battery-coin', 'Coin cell', 'A flat lithium cell with its can, seal and lid', 'Batteries', size('size', 'CR2032', 'Size', choices=tuple(COINS)))
def coin(d: Drawing, size: str) -> Component:
    dia, high, ah, ohms, amps = COINS[size]
    r, e = dia / 2, min(0.5, high / 5)
    k = e * (1 - math.sqrt(0.5))
    can = d.piece('can', STEEL)  # the plus side, upwards
    can.add(can.turned('Z', [(0, high - 0.3), ('to', r - 0.3, high - 0.3), ('to', r - 0.3, 0.25), ('to', r, 0.25), ('to', r, high - e), ('arc', r - k, high - k, r - e, high), ('to', 0, high)]))
    can.cut(can.prism('XY', high - 0.08, high + 1, middle(0, r * 0.45, r * 0.5, r * 0.12)), can.prism('XY', high - 0.08, high + 1, middle(0, r * 0.45, r * 0.12, r * 0.5)))
    seal = d.piece('seal', BLACK)
    seal.add(seal.turned('Z', [(r - 1.1, 0.15), ('to', r - 0.3, 0.15), ('to', r - 0.3, high - 0.3), ('to', r - 1.1, high - 0.3)]))
    lid = d.piece('lid', NICKEL)
    lid.add(lid.turned('Z', [(0, 0), ('to', r - 1.4, 0), ('to', r - 1.1, 0.3), ('to', r - 1.1, high - 0.3), ('to', 0, high - 0.3)]))
    d.terminal('plus', can, (0, 0, high), UP)
    d.terminal('minus', lid, (0, 0, 0), DOWN)
    return _battery(d, COIN, ah, ohms, amps, 3.0, 'lithium manganese dioxide', title=f'{size} coin cell', size=(dia, dia, high))


@family('battery-pouch', 'Lithium pouch battery', 'A flat lithium cell in its foil, with the protection board and two leads', 'Batteries',
        size('length', 50.0, 'Length without its leads', 'mm', low=20, high=200), size('width', 34.0, 'Width', 'mm', low=12, high=120), size('thickness', 5.0, 'Thickness', 'mm', low=2.5, high=12))
def pouch(d: Drawing, length: float, width: float, thickness: float) -> Component:
    board = 3.5  # mm along the length for the protection board
    body, t = length - board, thickness
    foil = d.piece('foil', '#c3c8ce')
    foil.add(foil.rounded(foil.prism('XY', 0, t, box(1.2, 0, width - 1.2, body, min(1.5, t / 3))), 'end_edges', min(0.8, t / 4)))
    foil.add(foil.prism('XY', t / 2 - 0.08, t / 2 + 0.08, box(0, 0.4, width, body - 0.2)))
    guard = d.piece('board', '#1f6b3a')
    guard.add(guard.prism('XY', t / 2 - 0.4, t / 2 + 0.4, box(2, body, width - 2, length - 0.2)))
    chip = d.piece('guard', BLACK)
    chip.add(chip.prism('XY', t / 2 + 0.4, t / 2 + 1.3 if t > 3.4 else t / 2 + 0.7, box(width / 2 - 1.5, body + 0.4, width / 2 + 1.5, length - 0.6)))
    tape = d.piece('tape', '#d8a520')
    tape.add(tape.prism('XY', t, t + 0.06, box(3, body - 7, width - 3, body - 1)))
    r = min(0.55, (t / 2 - 0.4) / 2)  # no higher than the cell
    for name, x, color in (('plus', width / 2 - 4, RED), ('minus', width / 2 + 4, '#202124')):
        lead = d.piece(f'lead_{name}', color)
        z = t / 2 + 0.4 + r
        lead.add(lead.tube('YZ', x, bend([(length - 2.6, z), (length + 8, z), (length + 14, r), (length + 20, r)], 3), r))
        d.terminal(name, lead, (x, length + 20, r), BACK)
    ah = round(body * width * t / 1000 * 0.115 / 0.05) * 0.05 or 0.05  # about 425 Wh for a litre
    return _battery(d, REST, round(ah, 2), round(0.09 / max(ah, 0.05), 4), round(2 * ah, 2), 3.7, 'lithium polymer', cuts=round(max(3.0, 4 * ah), 2), title='Lithium pouch battery', size=(width, length + 20, t + 0.06))


@family('battery-9v', '9 V battery', 'A 9 V block with its two snaps', 'Batteries')
def block(d: Drawing) -> Component:
    w, t, high = 26.5, 17.5, 46.4
    case = d.piece('case', '#27292d')
    case.add(case.prism('XY', 0, high - 6, middle(0, 0, w, t, 2)))
    collar = d.piece('collar', GOLD)
    collar.add(collar.prism('XY', high - 6, high, middle(0, 0, w, t, 2)))
    plus = d.piece('snap_plus', NICKEL)
    plus.add(plus.turned('Z', [(0, high), ('to', 2.9, high), ('to', 2.5, high + 0.9), ('to', 2.9, high + 1.7), ('to', 2.6, high + 2.1), ('to', 0, high + 2.1)]))
    minus = d.piece('snap_minus', NICKEL)
    cup = [(4.2 * math.cos(math.radians(60 * k + 30)), 4.2 * math.sin(math.radians(60 * k + 30))) for k in range(6)]
    minus.add(minus.prism('XY', high, high + 2.1, [cup[0], *(('to', *p) for p in cup[1:])]))
    minus.cut(minus.prism('XY', high + 0.4, high + 3, circle(0, 0, 3.0)))
    d.items[:] = [i for i in d.items if 'snap_' not in i] + [f'  place snap_plus = {plus.name} {{ move = [-6.35 mm, 0 mm, 0 mm]; }}', f'  place snap_minus = {minus.name} {{ move = [6.35 mm, 0 mm, 0 mm]; }}']
    d.terminal('plus', plus, (0, 0, high + 2.1), UP)
    d.terminal('minus', minus, (0, 0, high + 0.4), UP)
    made = _battery(d, tuple(6 * v for v in ALKALINE), 0.55, 1.7, 0.5, 9.0, 'alkaline', size=(w, t, high + 2.1))
    return _moved(made, {'plus': (-6.35, 0, 0), 'minus': (6.35, 0, 0)})


def _moved(made: Component, by: dict) -> Component:
    """Terminals of pieces that do not stand where they are drawn."""
    return replace(made, terminals={n: Terminal(tuple(a + b for a, b in zip(t.at, by.get(n, (0, 0, 0)))), t.way) for n, t in made.terminals.items()})


@family('battery-pack', 'Battery pack', 'Cells in series and parallel, each in its holders, joined by nickel strips', 'Batteries',
        size('cells', '18650', 'Cells', choices=('18650', '21700', '26650')), size('series', 3, 'Cells in series', low=1, high=14), size('parallel', 2, 'Cells side by side', low=1, high=8))
def pack(d: Drawing, cells: str, series: int, parallel: int) -> Component:
    cell = make('battery-cylindrical', {'size': cells})
    dia, high, curve, ah, ohms, amps, nominal, chemistry = SIZES[cells]
    pitch, metal, wide = dia + 1.6, 0.2, min(8.0, dia * 0.36)
    up = [(s * pitch, p * pitch, 0) for s in range(series) for p in range(parallel) if s % 2 == 0]
    down = [(s * pitch, p * pitch, high) for s in range(series) for p in range(parallel) if s % 2]
    d.inside(cell, 'cells_up', up)
    if down:
        d.inside(cell, 'cells_down', down, '[["X", 180 deg]]')
    x0, y0, x1, y1 = -pitch / 2, -pitch / 2, (series - 0.5) * pitch, (parallel - 0.5) * pitch
    # A holder for each cell, below and above, that locks into the ones beside it.
    holder = d.piece('holder', '#23262b')
    holder.add(holder.prism('XY', 0, 6, middle(0, 0, pitch, pitch)))
    holder.cut(holder.rod('Z', 0, 0, dia / 2, -1, 7))
    d.many(holder, 'holders', [(x, y, z) for z in (0.4, high - 6.4) for x, y, _ in up + down])
    # Every second cell stands on its head, so a strip joins two neighbors, below and above in turn.
    ends = {}
    for side, z0 in (('low', -metal), ('high', high)):
        s = 0
        while s < series:
            group = [s] if (s == 0 and side == 'low') or s + 1 == series else [s, s + 1]
            s += len(group)
            n = d.piece(f'strip_{side}_{group[0] + 1}', '#cfd3d6')
            for k in group:
                n.add(n.prism('XY', z0, z0 + metal, box(k * pitch - wide / 2, -wide / 2, k * pitch + wide / 2, (parallel - 1) * pitch + wide / 2)))
                ends[side, k] = n
                if len(group) == 2 and k == group[0]:
                    n.add(n.row_of(n.prism('XY', z0, z0 + metal, middle((k + 0.5) * pitch, 0, pitch, wide * 0.8)), parallel, 'Y', pitch))
    last = series - 1
    for name, side, x, edge, way in (('minus', 'low', 0, x0 - 6, LEFT), ('plus', 'high' if last % 2 == 0 else 'low', last * pitch, x1 + 6, RIGHT)):
        z = -metal if side == 'low' else high
        n = ends[side, last if name == 'plus' else 0]
        n.add(n.prism('XY', z, z + metal, box(min(x, edge), -2.5, max(x, edge), 2.5)))
        d.terminal(name, n, (edge, 0, z + metal / 2), way)
    return _battery(d, curve, ah, ohms, amps, nominal, chemistry, series=series, parallel=parallel, title=f'Battery pack {series}S{parallel}P, {cells}',
                    size=(x1 - x0 + 12, y1 - y0, high + 2 * metal))
