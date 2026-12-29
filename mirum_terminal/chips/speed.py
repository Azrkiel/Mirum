"""How fast a finished chip is, and how much power it takes.

Each cell's delay comes from the factory's tables, by the slope at its input and the load at its output. The load is the inputs that the net feeds and the metal that it is
drawn with. What a wire adds on its way to each input is worked out along its tree (Elmore, 1948). The longest way between two registers, with the time that the clock itself
needs to reach both, says how fast the clock can be; the shortest one, whether a value comes too early. Long ways are judged at the slow corner of the process (100 C, 1.6 V),
short ones at the fast one (-40 C, 1.95 V).
"""
from __future__ import annotations

import math
import random
from bisect import bisect_right
from functools import lru_cache

from . import gates, library
from .layout import PADS
from .place import nets_of
from .route import DX, DY, WIRE, Grid

# From the process: aF for each um2 of area and each um of edge, and ohm for each square, for metal 1 to 4; ohm for each contact (local to metal 1 first).
AREA, EDGE, SQUARE = (25.7784, 16.9423, 12.3729, 8.41537), (40.567, 37.759, 40.989, 36.676), (0.125, 0.125, 0.047, 0.047)
CONTACT = (9.3, 4.5, 3.41, 3.41)
SLOPE = 0.1  # ns: how fast the clock and the inputs of the chip change
VOLTS = {'typical': 1.8, 'slow': 1.6, 'fast': 1.95}
SHARE = 0.25  # of a period: inputs may change that long after the clock, and outputs are there that long before the next tick


def _per_um(layer: int) -> tuple:
    """(ohm, pF) of one um of wire."""
    wide = WIRE[layer] / 1000
    return SQUARE[layer] / wide, (AREA[layer] * wide + 2 * EDGE[layer]) * 1e-6


def wires(grid: Grid, trees: dict, made: dict) -> dict:
    """{net: (pF of the metal, {(cell, pin): (ohm to it, ns to it for each pF at its end left out)})} as {net: {'pf', 'to': {(cell, pin): ns}}}, pins with their typical load."""
    out = {}
    for net, ends in nets_of(made).items():
        tree = trees.get(net)
        if not tree:
            out[net] = {'pf': 0.0, 'to': {}}
            continue
        beside: dict = {n: [] for n in tree.nodes}
        pf = dict.fromkeys(tree.nodes, 0.0)
        for a, b in tree.steps:
            layer = a // grid.layer
            if b - a >= grid.layer:
                ohm, c = CONTACT[layer + 1], sum(4 * px * py * 1e-6 * AREA[layer + k] * 1e-6 for k, (px, py) in enumerate(PADS[layer]))
            else:
                r, f = _per_um(layer)
                long = (DX if layer in (0, 2) else DY * (b - a) // grid.nx) / 1000
                ohm, c = r * long, f * long
            beside[a].append((b, ohm))
            beside[b].append((a, ohm))
            pf[a] += c / 2
            pf[b] += c / 2
        first, *users = ends
        metal = sum(pf.values())
        for name, pin in users:
            if name is not None:
                pf[tree.taps[name, pin].node] += library.cell(made['cells'][name]['cell'])['pins'][pin]['pf']
        root = tree.taps[first].node
        order, back = [root], {root: (None, 0.0)}
        for n in order:
            for m, ohm in beside[n]:
                if m not in back:
                    back[m] = n, ohm
                    order.append(m)
        below = dict(pf)
        for n in reversed(order[1:]):
            below[back[n][0]] += below.get(n, 0.0)
        late = {root: CONTACT[0] * below[root] * 1e-3}
        for n in order[1:]:
            late[n] = late[back[n][0]] + back[n][1] * below[n] * 1e-3  # ohm times pF is 1e-3 ns
        out[net] = {'pf': metal, 'to': {u: late.get(tree.taps[u].node, 0.0) for u in users}}
    return out


def look(table: dict, x: float, y: float, first: str = 'in', second: str = 'load') -> float:
    """A value from a table, between its points and a little beyond them."""
    a, b, v = table[first], table[second], table['ns']
    i = min(max(bisect_right(a, x) - 1, 0), len(a) - 2)
    j = min(max(bisect_right(b, y) - 1, 0), len(b) - 2)
    p, q = (x - a[i]) / (a[i + 1] - a[i]), (y - b[j]) / (b[j + 1] - b[j])
    return (1 - p) * ((1 - q) * v[i][j] + q * v[i][j + 1]) + p * ((1 - q) * v[i + 1][j] + q * v[i + 1][j + 1])


@lru_cache(None)
def _arcs(corner: str, cell: str) -> tuple:
    return tuple((p, a) for p, v in library.cell(cell)['speed'][corner]['pins'].items() for a in v.get('arcs', ()))


def _through(arc: dict, slopes: dict, load: float):
    """(edge at the input, edge at the output, delay, slope at the output) for each way through a cell."""
    pairs = {'positive_unate': (('rise', 'rise'), ('fall', 'fall')), 'negative_unate': (('fall', 'rise'), ('rise', 'fall'))}.get(
        arc['sense'], (('rise', 'rise'), ('rise', 'fall'), ('fall', 'rise'), ('fall', 'fall')))
    for i, o in pairs:
        if i in slopes:
            yield i, o, look(arc[f'cell_{o}'], slopes[i], load), max(look(arc[f'{o}_transition'], slopes[i], load), 0.005)


def arrive(made: dict, loads: dict, corner: str, late: bool, clock: str | None, quarter: float) -> dict:
    """{net: {edge: (when, slope, where it comes from)}} at the output of what drives it, for the latest or the earliest edge. Time 0 is a tick at the clock pin."""
    cells, better = made['cells'], max if late else min
    at: dict = {}
    for port, way in made['ports'].items():
        if way == 'input' and (late or port == clock):  # what comes from outside too early is for whoever sends it
            when = 0.0 if port == clock else quarter if late else 0.0
            at[port] = {e: (when, SLOPE, None) for e in ('rise', 'fall')}
    # First the clock tree, then the registers, then everything between them.
    order = gates.order(cells)
    tree, reached = [], {clock}
    for n in order:
        if any(cells[n]['pins'][p] in reached for p in library.inputs(cells[n]['cell'])) and cells[n]['cell'].startswith('clkbuf'):
            tree.append(n)
            reached.add(cells[n]['pins']['X'])
    rest = set(tree)
    for n in [*tree, *(n for n in cells if gates.registers(cells[n])), *(n for n in order if n not in rest)]:
        cell = cells[n]
        for out, arc in _arcs(corner, cell['cell']):
            net, source = cell['pins'].get(out), cell['pins'].get(arc['from'])
            if net is None or source not in at:
                continue
            more = loads[source]['to'].get((n, arc['from']), 0.0)
            before = {e: v for e, v in at[source].items() if not gates.registers(cell) or e == 'rise'}
            # The wire makes the edge less steep, too (Bakoglu 1990).
            slopes = {e: math.hypot(v[1], 2.2 * more) for e, v in before.items()}
            for i, o, delay, slope in _through(arc, slopes, loads[net]['whole']):
                when = before[i][0] + more + delay
                old = at.setdefault(net, {}).get(o)
                if old is None or better(when, old[0]) == when and when != old[0]:
                    at[net][o] = when, slope, (n, arc['from'], source, i, delay, more)
    return at


def judge(record: dict, made: dict, grid: Grid, trees: dict) -> dict:
    """{period, most_hz, slack, early, way: [...], loads} in ns."""
    clock = record['clock'] and record['clock']['name']
    metal = wires(grid, trees, made)
    out = {'loads': metal}
    period = 1e9 / record['clock']['hz'] if clock else None
    users = nets_of(made)
    whole = {}
    for corner in VOLTS:
        whole[corner] = {}
        for net, m in metal.items():
            pins = sum(library.cell(made['cells'][c]['cell'])['speed'][corner]['pins'][p].get('pf', 0.0) for c, p in users[net] if c is not None and p in library.inputs(made['cells'][c]['cell']))
            whole[corner][net] = {**m, 'whole': m['pf'] + pins}
    out['heavy'] = [(net, round(whole['typical'][net]['whole'], 4), library.cell(made['cells'][ends[0][0]]['cell'])['pins'][ends[0][1]]['most_pf']) for net, ends in users.items() if ends[0][0] is not None and
                    whole['typical'][net]['whole'] > library.cell(made['cells'][ends[0][0]]['cell'])['pins'][ends[0][1]].get('most_pf', 1e9)]
    late = arrive(made, whole['slow'], 'slow', True, clock, (period or 0) * SHARE)
    if not clock:
        ends = [(max(v[0] for v in late[p].values()) + metal[p]['to'].get((None, p), 0.0), p) for p, w in made['ports'].items() if w == 'output' and p in late]
        worst, port = max(ends, default=(0.0, None))
        return {**out, 'delay': worst, 'way': _way(late, port, made) if port else []}
    registers = {n: c for n, c in made['cells'].items() if gates.registers(c)}
    ticks = {}
    for n, c in registers.items():
        net = c['pins']['CLK']
        ticks[n] = late[net]['rise'][0] + metal[net]['to'].get((n, 'CLK'), 0.0), late[net]['rise'][1]
    ways = []  # (what is left, the least period, where it ends, the edge)
    for n, c in registers.items():
        net = c['pins']['D']
        needs = library.cell(c['cell'])['speed']['slow']['pins']['D']['needs']['setup']
        for edge, (when, slope, _) in late.get(net, {}).items():
            at = when + metal[net]['to'].get((n, 'D'), 0.0)
            need = look(needs[edge], ticks[n][1], slope, 'clock', 'data')
            ways.append((ticks[n][0] + period - need - at, net, edge, at + need - ticks[n][0]))
    for port, way in made['ports'].items():
        if way == 'output':
            for edge, (when, _, _) in late.get(port, {}).items():
                at = when + metal[port]['to'].get((None, port), 0.0)
                ways.append((period * (1 - SHARE) - at, port, edge, at / (1 - SHARE)))
    slack, net, edge, _ = min(ways, default=(period, None, None, 0.0))  # outputs that never change have no way
    # An input counts with a quarter of the period, so the least period is found by trying.
    low, high = 0.0, max(period - slack, 0.05) * 2
    for _ in range(24):
        middle = (low + high) / 2
        try_ = arrive(made, whole['slow'], 'slow', True, clock, middle * SHARE)
        if _left(try_, made, metal, registers, ticks, middle) >= 0:
            high = middle
        else:
            low = middle
    early_at = arrive(made, whole['fast'], 'fast', False, clock, 0.0)
    latest = arrive(made, whole['fast'], 'fast', True, clock, 0.0)
    early = []
    for n, c in registers.items():
        net_c, net_d = c['pins']['CLK'], c['pins']['D']
        tick = latest[net_c]['rise'][0] + metal[net_c]['to'].get((n, 'CLK'), 0.0)
        needs = library.cell(c['cell'])['speed']['fast']['pins']['D']['needs']['hold']
        for e, (when, slope, source) in early_at.get(net_d, {}).items():
            if source is not None:
                early.append((when + metal[net_d]['to'].get((n, 'D'), 0.0) - tick - look(needs[e], latest[net_c]['rise'][1], slope, 'clock', 'data'), n))
    return {**out, 'period': period, 'slack': slack, 'least': high, 'early': min(early, default=(float('inf'), None)), 'way': _way(late, net, made, edge) if net else [],
            'skew': max((t for t, _ in ticks.values()), default=0.0) - min((t for t, _ in ticks.values()), default=0.0)}


def _left(late, made, metal, registers, ticks, period) -> float:
    worst = float('inf')
    for n, c in registers.items():
        net = c['pins']['D']
        needs = library.cell(c['cell'])['speed']['slow']['pins']['D']['needs']['setup']
        for edge, (when, slope, _) in late.get(net, {}).items():
            worst = min(worst, ticks[n][0] + period - look(needs[edge], ticks[n][1], slope, 'clock', 'data') - when - metal[net]['to'].get((n, 'D'), 0.0))
    for port, way in made['ports'].items():
        if way == 'output':
            for when, _, _ in late.get(port, {}).values():
                worst = min(worst, period * (1 - SHARE) - when - metal[port]['to'].get((None, port), 0.0))
    return worst


def _way(at: dict, net: str, made: dict, edge: str | None = None) -> list:
    """The cells along the longest way, first to last: {cell, is, net, edge, ns, wire}."""
    edge = edge or max(at[net], key=lambda e: at[net][e][0])
    out = []
    while net in at and at[net][edge][2] is not None:
        name, _, source, before, delay, more = at[net][edge][2]
        out.append({'cell': name, 'is': made['cells'][name]['cell'], 'net': net, 'edge': edge, 'ns': delay, 'wire': more, 'at': at[net][edge][0]})
        net, edge = source, before
        if gates.registers(made['cells'][name]):
            break
    return out[::-1]


def power(record: dict, made: dict, loads: dict, ticks: int = 256, seed: int = 1) -> dict:
    """{watts, still, share} at 1.8 V and 25 C, with inputs that change at random at every tick: an estimate for the usual chip."""
    cells, wander = made['cells'], random.Random(seed)
    order = gates.order(cells)
    clock = record['clock'] and record['clock']['name']
    held = {n: c for n, c in cells.items() if gates.registers(c)}
    if clock:  # every tick at once cannot be worked out, because one follows from the other: so many short runs side by side
        lanes, steps = 64, max(2, ticks // 64 + 2)
        ones = (1 << lanes) - 1
        state = {c['pins']['Q']: 0 for c in held.values()}
        turns, before = {}, None
        for step in range(steps + 24):
            known = {p: (ones if step < 2 else 0) if p == 'reset' else wander.getrandbits(lanes) for p, w in made['ports'].items() if w == 'input'}
            known[clock] = 0
            values = gates.run(cells, {**known, **state}, ones, order)
            if before is not None and step >= 24:
                for net, v in values.items():
                    turns[net] = turns.get(net, 0) + (v ^ before[net]).bit_count()
            before = values
            state = {c['pins']['Q']: values[c['pins']['D']] for c in held.values()}
        rate = {net: t / lanes / steps for net, t in turns.items()}
        hz = record['clock']['hz']
        reached = {clock}
        for n in order:
            if cells[n]['cell'].startswith('clkbuf') and cells[n]['pins']['A'] in reached:
                reached.add(cells[n]['pins']['X'])
        rate.update(dict.fromkeys(reached, 2.0))
    else:
        ones = (1 << ticks) - 1
        values = gates.run(cells, {p: wander.getrandbits(ticks) for p, w in made['ports'].items() if w == 'input'}, ones, order)
        rate, hz = {net: ((v ^ v >> 1) & ones >> 1).bit_count() / (ticks - 1) for net, v in values.items()}, 1e6
    users, joules = nets_of(made), 0.0  # pJ for each tick
    for net, r in rate.items():
        ends = users.get(net, ())
        pf = loads[net]['pf'] + sum(library.cell(cells[c]['cell'])['pins'][p].get('pf', 0.0) for c, p in ends if c is not None and p in library.inputs(cells[c]['cell']))
        joules += r / 2 * pf * VOLTS['typical'] ** 2
    for c in cells.values():
        for p, net in c['pins'].items():
            joules += rate.get(net, 0.0) / 2 * max(library.cell(c['cell'])['speed']['typical']['pins'].get(p, {}).get('pj') or 0.0, 0.0)
    still = sum(library.cell(c['cell'])['speed']['typical']['leak_nw'] for c in cells.values() if 'typical' in library.cell(c['cell'])['speed']) * 1e-9
    return {'watts': joules * 1e-12 * hz + still, 'still': still, 'hz': hz, 'changes': sum(rate.values()) / max(1, len(rate))}
