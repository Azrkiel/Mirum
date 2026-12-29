"""Where every cell of a chip goes.

First all cells sit where springs along their nets pull them (Kleinhans, Sigl and Johannes, "GORDIAN", 1991), while the area is cut in halves again and again so that they
spread. Then each takes a legal place in a row. Then cells move to gaps or swap places as long as the wires get shorter. Clock and wide nets get buffers in between, near
the cells that they feed. Everything is a function of the netlist and the seed, so the same chip always comes out.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from ..shapes import SizeError
from . import library
from .library import ROW, SITE

FULL = 0.62  # how much of the rows the cells take. The rest is air for the wires, filled at the end
TAP, TAP_EVERY = 'tapvpwrvgnd_1', 56  # sites. No transistor is more than 15 um from the next tie of its well (rule LU.2 and LU.3)
MOST_USERS = 12  # inputs on one output before it gets buffers
PF_PER_UM = 0.00022  # what a wire adds to the load of its cell, about
CLOCKED = 16  # registers on one clock buffer
MOST_CELLS = 4000
MARGIN = 6  # sites left free of cells beside the rows, for the pins of the chip


@dataclass
class Floor:
    rows: int
    sites: int  # in each row
    cells: dict = field(default_factory=dict)  # name -> (row, first site)
    pins: dict = field(default_factory=dict)  # port -> ('left' or 'right', how high, 0 to 1)
    ties: list = field(default_factory=list)  # the first site of each tie, the same in every row

    def at(self, name: str, kind: str) -> tuple:
        """The middle of a cell in nm."""
        row, x = self.cells[name]
        return (x + library.sites(kind) / 2) * SITE, (row + 0.5) * ROW


def nets_of(made: dict) -> dict:
    """{net: [(cell or None for a port, pin or port)]}, what drives it first."""
    out: dict = {}
    for port, way in made['ports'].items():
        out.setdefault(port, []).append((None, port))
    for name, c in made['cells'].items():
        for pin, net in c['pins'].items():
            if pin in library.outputs(c['cell']):
                out.setdefault(net, []).insert(0, (name, pin))
            else:
                out.setdefault(net, []).append((name, pin))
    return out


# ------------------------------------------------------------------ springs

def _springs(made: dict, floor: Floor) -> dict:
    """{cell: (x, y)} in sites and rows, spread over the floor."""
    import numpy as np
    from scipy.sparse import coo_matrix, diags
    from scipy.sparse.linalg import cg
    names = list(made['cells'])
    index = {n: k for k, n in enumerate(names)}
    wide = np.array([library.sites(made['cells'][n]['cell']) for n in names], dtype=float)
    n = len(names)
    a, b, w, fixed = [], [], [], np.zeros(n)
    pull = np.zeros((n, 2))
    spot = lambda port: (0.0 if floor.pins[port][0] == 'left' else floor.sites, floor.pins[port][1] * floor.rows)
    scale = ROW / SITE  # a row is as high as so many sites
    for net, ends in nets_of(made).items():
        cells = [index[c] for c, _ in ends if c is not None]
        ports = [spot(p) for c, p in ends if c is None]
        many = len(cells) + len(ports)
        if many < 2 or many > 40:
            continue
        force = 1 / (many - 1)
        for i, p in enumerate(cells):
            for q in cells[i + 1:]:
                if p != q:
                    a.append(p)
                    b.append(q)
                    w.append(force)
            for x, y in ports:
                fixed[p] += force
                pull[p] += force * x, force * y * scale
    a, b, w = np.array(a, dtype=int), np.array(b, dtype=int), np.array(w)
    middle = np.array([floor.sites / 2, floor.rows * scale / 2])
    anchor, strong = np.tile(middle, (n, 1)), np.full(n, 1e-4)
    regions = [(np.arange(n), 0.0, 0.0, float(floor.sites), floor.rows * scale)]
    spots = anchor.copy()
    for level in range(20):
        total = fixed + strong
        off = coo_matrix((-np.concatenate([w, w]), (np.concatenate([a, b]), np.concatenate([b, a]))), shape=(n, n)).tocsr() if len(a) else coo_matrix((n, n)).tocsr()
        whole = off + diags(total - np.asarray(off.sum(1)).ravel())
        for k in (0, 1):
            spots[:, k], _ = cg(whole, pull[:, k] + strong * anchor[:, k], x0=spots[:, k], rtol=1e-5, maxiter=400)
        again = []
        for inside, x0, y0, x1, y1 in regions:
            if len(inside) <= 3:
                again.append((inside, x0, y0, x1, y1))
                continue
            across = x1 - x0 >= y1 - y0
            k = 0 if across else 1
            line = inside[np.lexsort((inside, spots[inside, k]))]
            sums = np.cumsum(wide[line])
            cut = min(max(int(np.searchsorted(sums, sums[-1] / 2)) + 1, 1), len(line) - 1)
            part = sums[cut - 1] / sums[-1]
            if across:
                m = x0 + part * (x1 - x0)
                again += [(line[:cut], x0, y0, m, y1), (line[cut:], m, y0, x1, y1)]
            else:
                m = y0 + part * (y1 - y0)
                again += [(line[:cut], x0, y0, x1, m), (line[cut:], x0, m, x1, y1)]
        done = len(again) == len(regions)
        regions = again
        for inside, x0, y0, x1, y1 in regions:
            anchor[inside] = (x0 + x1) / 2, (y0 + y1) / 2
        strong[:] = 0.02 * 1.6 ** level
        if done:
            break
    return {name: (float(spots[k, 0] - wide[k] / 2), float(spots[k, 1] / scale - 0.5)) for k, name in enumerate(names)}


# ------------------------------------------------------------------ rows

class _Rows:
    """Which site of which row belongs to whom."""

    def __init__(self, floor: Floor):
        self.floor = floor
        self.taken = [bytearray(floor.sites) for _ in range(floor.rows)]
        for row in self.taken:
            for x in floor.ties:
                row[x] = 1

    def free(self, row: int, x: int, wide: int) -> bool:
        return 0 <= row < self.floor.rows and 0 <= x and x + wide <= self.floor.sites and not any(self.taken[row][x:x + wide])

    def fill(self, row: int, x: int, wide: int, value: int) -> None:
        self.taken[row][x:x + wide] = bytes([value]) * wide

    def near(self, row: int, x: float, wide: int):
        """The free place nearest to one, or None."""
        best, zero = None, bytes(wide)
        for off in range(self.floor.rows):
            if best and off * ROW / SITE >= best[0]:
                break
            for r in {row - off, row + off}:
                if not 0 <= r < self.floor.rows:
                    continue
                line, start = self.taken[r], min(max(int(round(x)), 0), self.floor.sites - wide)
                right = line.find(zero, start)
                left = line.rfind(zero, 0, start + wide)
                for s in (left, right):
                    if s >= 0:
                        far = abs(s - x) + off * ROW / SITE
                        if best is None or far < best[0]:
                            best = far, r, s
        return best and best[1:]


def _legal(made: dict, floor: Floor, wished: dict) -> None:
    """Every cell at the free place nearest to its wish, the wide ones first."""
    rows = _Rows(floor)
    floor.cells = {}
    for name in sorted(wished, key=lambda n: (-library.sites(made['cells'][n]['cell']), n)):
        wide = library.sites(made['cells'][name]['cell'])
        found = rows.near(min(max(int(round(wished[name][1])), 0), floor.rows - 1), wished[name][0], wide)
        if found is None:
            raise SizeError('The cells do not fit on the floor of the chip')
        rows.fill(*found, wide, 1)
        floor.cells[name] = found


def _better(made: dict, floor: Floor, rounds: int, seed: int) -> None:
    """Moves and swaps that make the wires shorter. At first some that make them longer are allowed, too (Kirkpatrick and others 1983)."""
    wander = random.Random(seed)
    names = sorted(floor.cells)
    wide = {n: library.sites(made['cells'][n]['cell']) for n in names}
    rows = _Rows(floor)
    whose = [[None] * floor.sites for _ in range(floor.rows)]
    for n, (r, x) in floor.cells.items():
        rows.fill(r, x, wide[n], 1)
        whose[r][x:x + wide[n]] = [n] * wide[n]
    pin = {n: {p: _offset(made['cells'][n]['cell'], p) for p in made['cells'][n]['pins']} for n in names}
    ends, touch = {}, {n: [] for n in names}
    for net, there in nets_of(made).items():
        if 2 <= len(there) <= 40:
            ends[net] = [((n, pin[n][p]) if n is not None else (None, (-MARGIN if floor.pins[p][0] == 'left' else floor.sites + MARGIN, floor.pins[p][1] * floor.rows * ROW / SITE))) for n, p in there]
            for n in {n for n, _ in there if n is not None}:
                touch[n].append(net)
    where = {n: (x, r) for n, (r, x) in floor.cells.items()}
    high = ROW / SITE

    def long(net: str) -> float:
        x0 = y0 = 1e9
        x1 = y1 = -1e9
        for n, off in ends[net]:
            if n is None:
                x, y = off
            else:
                x, r = where[n]
                x, y = x + off[0], r * high + (high - off[1] if r & 1 else off[1])
            if x < x0:
                x0 = x
            if x > x1:
                x1 = x
            if y < y0:
                y0 = y
            if y > y1:
                y1 = y
        return x1 - x0 + y1 - y0
    now = {net: long(net) for net in ends}
    tries = rounds * len(names)
    warm, reach = 4.0, max(floor.sites, floor.rows * high)
    for k in range(tries):
        part = k / tries
        heat, far = warm * (1 - part) ** 2 + 1e-3, max(4.0, reach * 0.5 * (1 - part) ** 1.5)
        a = names[wander.randrange(len(names))]
        ax, ar = where[a]
        wa = wide[a]
        nx, nr = int(ax + wander.uniform(-far, far)), ar + int(round(wander.uniform(-far, far) / high))
        if not (0 <= nr < floor.rows and 0 <= nx <= floor.sites - wa):
            continue
        row = whose[nr]
        others = {row[x] for x in range(nx, nx + wa)}
        others.discard(None)
        others.discard(a)
        if len(others) > 1:
            continue
        rows.fill(ar, ax, wa, 0)
        b = next(iter(others), None)
        if b is None:
            ok = rows.free(nr, nx, wa)
            if ok:
                where[a] = nx, nr
        else:
            bx, br = where[b]
            wb = wide[b]
            rows.fill(br, bx, wb, 0)
            ok = rows.free(nr, nx, wa)
            if ok:
                rows.fill(nr, nx, wa, 1)
                spot = next((s for s in (ax, ax + wa - wb) if rows.free(ar, s, wb)), None)
                rows.fill(nr, nx, wa, 0)
                ok = spot is not None
                if ok:
                    where[a], where[b] = (nx, nr), (spot, ar)
        if ok:
            nets = set(touch[a]) | set(touch[b] if b else ())
            new = {net: long(net) for net in nets}
            more = sum(new.values()) - sum(now[net] for net in nets)
            ok = more <= 0 or wander.random() < math.exp(-more / heat)
        if ok:
            now.update(new)
        else:
            where[a] = ax, ar
            if b is not None:
                where[b] = bx, br
        moved = [(a, ax, ar)] + ([(b, bx, br)] if b is not None else [])
        for n, x, r in moved:
            whose[r][x:x + wide[n]] = [None] * wide[n]
        for n, _, _ in moved:
            x, r = where[n]
            rows.fill(r, x, wide[n], 1)
            whose[r][x:x + wide[n]] = [n] * wide[n]
    floor.cells = {n: (r, x) for n, (x, r) in where.items()}


def _offset(kind: str, pin: str) -> tuple:
    """The middle of a pin in sites, from the lower left corner of its cell."""
    at = library.cell(kind)['pins'][pin]['at']
    x0, y0, x1, y1 = min(r[1] for r in at), min(r[2] for r in at), max(r[3] for r in at), max(r[4] for r in at)
    return (x0 + x1) / 2 / SITE, (y0 + y1) / 2 / SITE


# ------------------------------------------------------------------ buffers

def _groups(items: list, most: int) -> list:
    """Neighbors together, at most so many: cut in halves along the longer side."""
    if len(items) <= most:
        return [items]
    xs, ys = [p[1] for p in items], [p[2] for p in items]
    k = 1 if max(xs) - min(xs) >= max(ys) - min(ys) else 2
    items = sorted(items, key=lambda p: (p[k], p[0]))
    parts = math.ceil(len(items) / most)
    cut = round(len(items) * (parts // 2) / parts)
    return _groups(items[:cut], most) + _groups(items[cut:], most)


def _heavy(cells: dict, wished: dict, ends: list) -> bool:
    """Whether what drives a net is too weak for its inputs and about so much wire."""
    name, pin = ends[0]
    if name is None or pin not in library.outputs(cells[name]['cell']):
        return False
    most = library.cell(cells[name]['cell'])['pins'][pin].get('most_pf', 1e9)
    load = sum(library.cell(cells[c]['cell'])['pins'][p].get('pf', 0.0) for c, p in ends[1:] if c is not None)
    spots = [wished[c] for c, _ in ends if c is not None]
    um = (max(x for x, _ in spots) - min(x for x, _ in spots)) * SITE / 1000 + (max(y for _, y in spots) - min(y for _, y in spots)) * ROW / 1000
    return load + um * PF_PER_UM * max(1.0, len(ends) / 4) > 0.8 * most


def buffered(made: dict, floor: Floor, clock: str | None) -> dict:
    """The wished places again, with buffers for the clock and for every output with too many users. Changes ``made``."""
    cells = made['cells']
    wished = {n: (x, r) for n, (r, x) in floor.cells.items()}
    high = ROW / SITE

    def feed(net: str, users: list, most: int, kinds: tuple, name: str, always: bool) -> None:
        """Buffers between ``net`` and its ``users``, layer after layer, until few enough are left."""
        level = 0
        while len(users) > most or (always and level == 0):
            again = []
            for k, group in enumerate(_groups([((c, p), *_spot(c)) for c, p in users], most), 1):
                b = f'{name}{level + 1}_{k}'
                kind = kinds[min(level, len(kinds) - 1)]
                cells[b] = {'cell': kind, 'pins': {'A': net, 'X': f'{b}.x'}}
                for (c, p), *_ in group:
                    cells[c]['pins'][p] = f'{b}.x'
                wished[b] = sum(g[1] for g in group) / len(group) - library.sites(kind) / 2, sum(g[2] for g in group) / len(group) / high
                again.append((b, 'A'))
            users, level = again, level + 1

    def _spot(c: str) -> tuple:
        return wished[c][0] + library.sites(cells[c]['cell']) / 2, wished[c][1] * high
    nets = nets_of(made)
    if clock and (ticked := [(c, p) for c, p in nets.get(clock, ()) if c is not None]):
        feed(clock, ticked, CLOCKED, ('clkbuf_4', 'clkbuf_8'), 'clock', True)
    k = 0
    for net, ends in nets.items():
        users = [(c, p) for c, p in ends if c is not None and p not in library.outputs(cells[c]['cell'])]
        if net != clock and users and (len(users) > MOST_USERS or _heavy(cells, wished, ends)):
            k += 1
            feed(net, users, MOST_USERS, ('buf_2', 'buf_4'), f'wide{k}_', True)
    return wished


# ------------------------------------------------------------------ the whole

def _size(made: dict, full: float) -> tuple[int, int]:
    """(rows, sites) of a floor that is about square."""
    need = sum(library.sites(c['cell']) for c in made['cells'].values()) / full
    widest = max(library.sites(c['cell']) for c in made['cells'].values())
    rows = max(2, round(math.sqrt(need * SITE / ROW)))
    rows += rows % 2  # both rails end at the edge, so that the upper and lower one are of the same kind
    sites = max(math.ceil(need / rows), widest + 4, 30)
    return rows, sites + len(_ties(sites + 4))


def _ties(sites: int) -> list:
    many = max(2, math.ceil((sites - 1) / TAP_EVERY) + 1)
    return [round(k * (sites - 1) / (many - 1)) for k in range(many)]


def _edges(made: dict, floor: Floor) -> None:
    """The pins along the edges, in the order in which what they lead to lies: inputs on the left, outputs on the right."""
    nets = nets_of(made)
    for side, way in (('left', 'input'), ('right', 'output')):
        there = []
        for port, w in made['ports'].items():
            if w == way:
                rows = [floor.cells[c][0] for c, _ in nets[port] if c is not None and c in floor.cells]
                there.append((sum(rows) / len(rows) if rows else floor.rows / 2, port))
        there.sort(key=lambda t: (t[0], list(made['ports']).index(t[1])))
        for k, (_, port) in enumerate(there):
            floor.pins[port] = side, (k + 0.5) / len(there)


def place(made: dict, clock: str | None, *, full: float = FULL, seed: int = 1, rounds: int = 1000, say=lambda text: None) -> Floor:
    """A floor for ``made``, which gets its buffers here."""
    if len(made['cells']) > MOST_CELLS:
        raise SizeError(f'That takes {len(made["cells"])} cells. Mirum lays out chips of up to {MOST_CELLS}')
    room = math.ceil(sum(1 for c in made['cells'].values() if c['cell'].startswith('dfxtp')) / CLOCKED) * 8  # for the buffers that come later
    rows, sites = _size(made, full)
    sites += math.ceil(room / rows / full)
    many = max(sum(1 for w in made['ports'].values() if w == way) for way in ('input', 'output'))
    while rows * 3 < many + 1:
        rows += 2
    floor = Floor(rows, sites, ties=_ties(sites))
    for side, way in (('left', 'input'), ('right', 'output')):
        there = [p for p, w in made['ports'].items() if w == way]
        for k, port in enumerate(there):
            floor.pins[port] = side, (k + 0.5) / len(there)
    say(f'Finding a place for {len(made["cells"])} cells')
    for _ in range(2):
        _legal(made, floor, _springs(made, floor))
        _edges(made, floor)
    _better(made, floor, rounds // 10, seed)
    _edges(made, floor)
    _legal(made, floor, buffered(made, floor, clock))
    _better(made, floor, rounds, seed + 1)
    _edges(made, floor)
    return floor


def length(made: dict, floor: Floor) -> float:
    """Half the way around every net, added up, in um."""
    total = 0.0
    for net, ends in nets_of(made).items():
        xs, ys = [], []
        for n, p in ends:
            if n is None:
                xs.append(-MARGIN if floor.pins[p][0] == 'left' else floor.sites + MARGIN)
                ys.append(floor.pins[p][1] * floor.rows * ROW / SITE)
            else:
                (r, x), (u, v) = floor.cells[n], _offset(made['cells'][n]['cell'], p)
                xs.append(x + u)
                ys.append((r + 1) * ROW / SITE - v if r & 1 else r * ROW / SITE + v)
        total += max(xs) - min(xs) + max(ys) - min(ys)
    return total * SITE / 1000
