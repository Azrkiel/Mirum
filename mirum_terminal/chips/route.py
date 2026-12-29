"""The wires of a chip, on four layers of metal.

All wires lie on one grid: metal 1 and 3 along x, metal 2 and 4 along y. Each net is a tree that A* grows from pin to pin. At first nets may share a place. Then every shared
place gets dearer from round to round, and only the nets on it look for another way, until none is shared (negotiated congestion: McMurchie and Ebeling, "PathFinder", 1995).

A place is more than a point of the grid. What the rules of the process forbid between neighbors is a place, too: two contacts one above the other come too close, so the gap
between them belongs to one net. That way a routing without shared places is one that keeps the rules, and ``rules.py`` measures on the drawn shapes that it does.
"""
from __future__ import annotations

import heapq
import random
from dataclasses import dataclass, field

from . import library
from .library import ROW, SITE
from .place import MARGIN, Floor, nets_of

X0, Y0, DX, DY = 230, 170, 460, 340  # nm: the grid
WIRE = (140, 140, 300, 300)  # nm: how wide the wires of each layer are
STRAP, STRAP_EVERY = 1600, 84  # nm wide, sites from one pair of supply lines to the next
TURN = (3.0, 4.0, 5.0)  # what a contact between two layers costs, in steps of the grid
MOST_ROUNDS = 120
WORSE, DEARER, DEAREST = 2.0, 1.6, 10.0  # how much dearer a shared place gets for good in each round, and how sharing gets dearer altogether


class Unroutable(Exception):
    pass


@dataclass(frozen=True)
class Tap:
    """One way onto a pin: a contact at x on the wire of a grid point."""
    node: int
    x: int
    y: int
    claims: tuple  # places on metal 1 that it needs beside its own


@dataclass
class Tree:
    nodes: set = field(default_factory=set)
    steps: set = field(default_factory=set)  # (a, b), a < b: along a wire or through a contact
    taps: dict = field(default_factory=dict)  # (cell, pin) -> Tap

    def __bool__(self):
        return bool(self.nodes)


class Grid:
    def __init__(self, made: dict, floor: Floor):
        self.made, self.floor = made, floor
        self.nx, self.ny = floor.sites + 2 * MARGIN, 8 * floor.rows
        self.layer = self.nx * self.ny
        n = 4 * self.layer
        # Places after the points: gaps above each point, for contacts on metal 1 and on metal 2, and gaps to the right of each point on metal 3.
        self.gap1, self.gap2, self.gap3 = n, n + self.layer, n + 2 * self.layer
        self.size = n + 3 * self.layer
        self.shut = bytearray(n)  # points where no wire may be
        self.no_turn = bytearray(self.layer)  # and those on metal 1 where only a contact is too wide
        self.users: list = [0] * self.size
        self.straps = self._straps()
        self._walls()

    def point(self, layer: int, i: int, j: int) -> int:
        return layer * self.layer + j * self.nx + i

    def of(self, node: int) -> tuple:
        layer, rest = divmod(node, self.layer)
        j, i = divmod(rest, self.nx)
        return layer, i, j

    def spot(self, node: int) -> tuple:
        _, i, j = self.of(node)
        return X0 + DX * i, Y0 + DY * j

    # -------------------------------------------------------------- what is there before any wire

    def _straps(self) -> list:
        """[(VPWR or VGND, the grid column of its middle)] of the wide lines on metal 4."""
        sites = self.floor.sites
        many = max(1, round(sites / STRAP_EVERY))
        out = []
        for k in range(many):
            middle = MARGIN + sites * (k + 0.5) / many
            left = int(middle - 4) // 2 * 2
            out += [('VPWR', left), ('VGND', left + 8)]
        return out

    def _walls(self) -> None:
        shut, nx, ny = self.shut, self.nx, self.ny
        for j in range(ny):
            if j % 8 in (0, 7):  # under the rails
                for i in range(nx):
                    shut[self.point(0, i, j)] = 1
            for i in range(nx):
                if j % 2:
                    shut[self.point(2, i, j)] = 1
                if j % 2 or i % 2:
                    shut[self.point(3, i, j)] = 1
        for kind, c in self.straps:
            for j in range(ny):
                for i in range(c - 2, c + 3):
                    shut[self.point(3, i, j)] = 1
            for r in range(self.floor.rows + 1):
                if (r % 2 == 0) != (kind == 'VGND'):
                    continue
                for i in range(c - 3, c + 4):
                    off = abs(i - c) * DX
                    for j in (8 * r - 2, 8 * r - 1, 8 * r):
                        if not 0 <= j < ny:
                            continue
                        if j != 8 * r - 2 and off < STRAP / 2 + 140 + 130:
                            shut[self.point(1, i, j)] = 1
                        if j % 2 == 0 and off < STRAP / 2 + 300 + 230:
                            shut[self.point(2, i, j)] = 1
        for name in self.floor.cells:
            for layer, x0, y0, x1, y1 in self.drawn(name, library.cell(self.made['cells'][name]['cell'])['obs']):
                if layer == 'met1':
                    self._wall(x0, y0, x1, y1)

    def _wall(self, x0, y0, x1, y1) -> None:
        for j in range(max(0, (y0 - 600) // DY), min(self.ny, (y1 + 600) // DY + 1)):
            y = Y0 + DY * j
            for i in range(max(0, (x0 - 700) // DX), min(self.nx, (x1 + 700) // DX + 1)):
                x = X0 + DX * i
                if x0 - 140 < x + 230 and x - 230 < x1 + 140 and y0 - 140 < y + 70 and y - 70 < y1 + 140:
                    self.shut[self.point(0, i, j)] = 1
                if x0 - 140 < x + 160 and x - 160 < x1 + 140 and y0 - 140 < y + 130 and y - 130 < y1 + 140:
                    self.no_turn[j * self.nx + i] = 1

    def drawn(self, name: str, shapes: list) -> list:
        """Shapes of a cell where the cell is on the chip."""
        row, site = self.floor.cells[name]
        x, y = (site + MARGIN) * SITE, row * ROW
        if row % 2:
            return [(layer, x + a, y + ROW - d, x + c, y + ROW - b) for layer, a, b, c, d in shapes]
        return [(layer, x + a, y + b, x + c, y + d) for layer, a, b, c, d in shapes]

    # -------------------------------------------------------------- onto the pins

    def taps(self, name: str, pin: str) -> list:
        """The ways onto a pin of a cell, best first."""
        found: dict = {}
        for layer, x0, y0, x1, y1 in self.drawn(name, library.cell(self.made['cells'][name]['cell'])['pins'][pin]['at']):
            if layer != 'li1' or x1 - x0 < 170:
                continue
            for j in range(max(0, -(-(y0 + 85 - Y0) // DY)), min(self.ny - 1, (y1 - 85 - Y0) // DY) + 1):
                low, high = x0 + 85, x1 - 85
                for i in range(max(0, (low - X0) // DX), min(self.nx - 1, -(-(high - X0) // DX)) + 1):
                    grid = X0 + DX * i
                    x = min(max(grid, low), high)
                    node = self.point(0, i, j)
                    if abs(x - grid) > 230 or self.shut[node] or self.no_turn[node]:
                        continue
                    if node not in found or abs(x - grid) < abs(found[node].x - grid):
                        found[node] = Tap(node, x, Y0 + DY * j, self._claims(i, j, x))
        return sorted(found.values(), key=lambda t: (abs(t.x - self.spot(t.node)[0]), t.node))

    def _claims(self, i: int, j: int, x: int) -> tuple:
        low, high, out = min(x - 145, X0 + DX * i - 70), max(x + 145, X0 + DX * i + 70), []
        for k in (i - 1, i, i + 1):
            if not 0 <= k < self.nx:
                continue
            grid = X0 + DX * k
            far = max(grid - 160 - high, low - grid - 160)
            if k != i and far < 140:
                out.append(self.point(0, k, j))
            if far < 140:
                out += [self.gap1 + j * self.nx + k, *([self.gap1 + (j - 1) * self.nx + k] if j else [])]
        return tuple(out)

    def turn(self, low: int) -> tuple:
        """The places that a contact from the point ``low`` to the layer above needs beside both points."""
        layer, rest = divmod(low, self.layer)
        nx, below = self.nx, rest - self.nx
        if layer == 0:
            return (self.gap1 + rest, self.gap2 + rest, *((self.gap1 + below, self.gap2 + below) if below >= 0 else ()))
        if layer == 1:
            up = rest + nx
            return (*((self.layer + up,) if up < self.layer else ()), *((self.layer + below,) if below >= 0 else ()))
        return ()

    def claims(self, tree: Tree) -> set:
        """Every place that a tree takes."""
        out = set(tree.nodes)
        for n in tree.nodes:
            layer, rest = divmod(n, self.layer)
            if layer == 2:
                out.add(self.gap3 + rest)
                if rest % self.nx:
                    out.add(self.gap3 + rest - 1)
        for a, b in tree.steps:
            if b - a >= self.layer:
                out.update(self.turn(a))
        for t in tree.taps.values():
            out.update(t.claims)
        return out


class Router:
    def __init__(self, made: dict, floor: Floor, say=lambda text: None):
        self.grid = g = Grid(made, floor)
        self.say = say
        self.trees: dict = {}
        self.held: dict = {}  # net -> its places
        self.history = [0.0] * g.size
        self.cost = [0.0] * g.size
        self.dear = 0.5
        self.nets = {}
        self.ports = self._ports(made, floor)
        fixed = {n: net for net, (_, nodes) in self.ports.items() for n in nodes}
        for net, ends in nets_of(made).items():
            pins = []
            for name, pin in ends:
                if name is None:
                    pins.append((None, pin, [Tap(self.ports[pin][1][1 if self.ports[pin][0] == 'left' else 0], 0, 0, ())]))
                    continue
                taps = g.taps(name, pin)
                if not taps:
                    raise Unroutable(f'no wire reaches {pin} of {name}')
                pins.append((name, pin, taps))
                if len(taps) == 1:  # nobody else may stand on the only way in, or two pins side by side block each other forever
                    if fixed.setdefault(taps[0].node, net) != net:
                        raise Unroutable(f'two wires need the same place at {pin} of {name}')
            if len(pins) > 1:
                self.nets[net] = pins
        self.fixed = fixed

    def _ports(self, made: dict, floor: Floor) -> dict:
        """{port: (side, its two points on metal 3 at the edge)}"""
        g, out = self.grid, {}
        for side in ('left', 'right'):
            there = sorted((v[1], p) for p, v in floor.pins.items() if v[0] == side)
            rows, last = g.ny // 2, -1
            for k, (high, port) in enumerate(there):
                j = max(last + 1, min(rows - (len(there) - k), int(high * rows)))
                last = j
                at = (0, 1) if side == 'left' else (g.nx - 2, g.nx - 1)
                out[port] = side, tuple(g.point(2, i, 2 * j) for i in at)
        return out

    # -------------------------------------------------------------- bookkeeping

    def _take(self, net: str, tree: Tree) -> None:
        self.trees[net], self.held[net] = tree, self.grid.claims(tree)
        users, cost, history = self.grid.users, self.cost, self.history
        for p in self.held[net]:
            users[p] += 1
            cost[p] = history[p] + self.dear * users[p] * (1 + history[p])

    def _give(self, net: str) -> None:
        users, cost, history = self.grid.users, self.cost, self.history
        for p in self.held.pop(net, ()):
            users[p] -= 1
            cost[p] = history[p] + self.dear * users[p] * (1 + history[p])
        self.trees.pop(net, None)

    # -------------------------------------------------------------- one net

    def grow(self, net: str) -> Tree:
        g = self.grid
        pins = self.nets[net]
        middle = lambda taps: (sum(g.spot(t.node)[0] for t in taps) / len(taps), sum(g.spot(t.node)[1] for t in taps) / len(taps))
        spots = [middle(t) for *_, t in pins]
        tree, left = Tree(), list(range(1, len(pins)))
        near = {k: abs(spots[k][0] - spots[0][0]) + abs(spots[k][1] - spots[0][1]) for k in left}
        first = 0
        while left:
            k = min(left, key=lambda k: (near[k], k))
            left.remove(k)
            self._reach(net, tree, pins[first] if first is not None else None, pins[k])
            first = None
            for q in left:
                near[q] = min(near[q], abs(spots[q][0] - spots[k][0]) + abs(spots[q][1] - spots[k][1]))
        return tree

    def _reach(self, net: str, tree: Tree, start, goal) -> None:
        """One more pin joined to the tree."""
        g, cost, shut, fixed = self.grid, self.cost, self.grid.shut, self.fixed
        nx, layer, gap1, gap2, gap3, no_turn = g.nx, g.layer, g.gap1, g.gap2, g.gap3, g.no_turn
        price = lambda t: sum(cost[p] for p in t.claims) + cost[t.node] + 0.004 * abs(t.x - g.spot(t.node)[0] if t.x else 0)
        ends = {t.node: t for t in goal[2]}
        toll = {n: price(t) for n, t in ends.items()}
        boxes = [g.of(n) for n in ends]
        i0, i1, j0, j1 = min(b[1] for b in boxes), max(b[1] for b in boxes), min(b[2] for b in boxes), max(b[2] for b in boxes)
        up0 = min(b[0] for b in boxes)
        far_i, far_j = DX / 400, DY / 400

        def guess(rest: int, high: int) -> float:
            j, i = divmod(rest, nx)
            return (i0 - i if i < i0 else i - i1 if i > i1 else 0) * far_i + (j0 - j if j < j0 else j - j1 if j > j1 else 0) * far_j + (3.0 * (high - up0) if high > up0 else 0)
        best, came, heap, begun = {}, {}, [], {}
        if tree:
            for n in tree.nodes:
                best[n] = 0.0
                heap.append((guess(n % layer, n // layer), n))
        else:
            for t in start[2]:
                c = price(t)
                if t.node not in best or c < best[t.node]:
                    best[t.node], begun[t.node] = c, t
                    heap.append((c + guess(t.node % layer, t.node // layer), t.node))
        heapq.heapify(heap)
        push, pop, done, own = heapq.heappush, heapq.heappop, set(), tree.nodes
        reached, limit = None, float('inf')
        while heap:
            f, n = pop(heap)
            if f >= limit:
                break
            if n in done:
                continue
            done.add(n)
            now = best[n]
            if n in ends and now + toll[n] < limit:
                limit, reached = now + toll[n], n
            high, rest = divmod(n, layer)
            before = came.get(n, n)
            ways = []
            if high == 0 or high == 2:
                i = rest % nx
                if i:
                    ways.append((n - 1, far_i + (cost[gap3 + rest - 2] if high and i > 1 else 0)))
                if i < nx - 1:
                    ways.append((n + 1, far_i + (cost[gap3 + rest + 1] if high else 0)))
            else:
                step = nx if high == 1 else 2 * nx
                if rest >= step:
                    ways.append((n - step, far_j * (high if high == 1 else 2)))
                if rest + step < layer:
                    ways.append((n + step, far_j * (high if high == 1 else 2)))
            if high < 3 and not (high == 2 and before == n - layer):  # a contact on a contact on metal 3 would leave too little metal there
                more = TURN[high]
                if high == 0:
                    if no_turn[rest]:
                        more = None
                    else:
                        more += cost[gap1 + rest] + cost[gap2 + rest] + (cost[gap1 + rest - nx] + cost[gap2 + rest - nx] if rest >= nx else 0)
                elif high == 1:
                    more += (cost[n + nx] if rest + nx < layer else 0) + (cost[n - nx] if rest >= nx else 0) + cost[gap3 + rest] + (cost[gap3 + rest - 1] if rest % nx else 0)
                if more is not None:
                    ways.append((n + layer, more))
            if high and not (high == 2 and before == n + layer):
                more = TURN[high - 1]
                if high == 1:
                    if no_turn[rest]:
                        more = None
                    else:
                        more += cost[gap1 + rest] + cost[gap2 + rest] + (cost[gap1 + rest - nx] + cost[gap2 + rest - nx] if rest >= nx else 0)
                elif high == 2:
                    below = n - layer
                    more += (cost[below + nx] if rest + nx < layer else 0) + (cost[below - nx] if rest >= nx else 0)
                else:
                    more += cost[gap3 + rest] + (cost[gap3 + rest - 1] if rest % nx else 0)
                if more is not None:
                    ways.append((n - layer, more))
            for m, more in ways:
                if shut[m] or m in done or fixed.get(m, net) != net:
                    continue
                c = now + more + (0 if m in own else cost[m])
                if c < best.get(m, 1e30):
                    best[m], came[m] = c, n
                    push(heap, (c + guess(m % layer, m // layer), m))
        if reached is None:
            raise Unroutable(f'{net} finds no way to {goal[1]} of {goal[0] or "the edge"}')
        tree.taps[goal[0], goal[1]] = ends[reached]
        n = reached
        tree.nodes.add(n)
        while n in came:
            m = came[n]
            tree.steps.add((min(m, n), max(m, n)))
            tree.nodes.add(m)
            n = m
        if start is not None:
            tree.taps[start[0], start[1]] = begun[n]
        for name, pin in (goal[:2], *([start[:2]] if start else [])):
            if name is None:  # the pin of the chip is metal from its first point to its second
                a, b = self.ports[pin][1]
                tree.nodes.update((a, b))
                tree.steps.add((a, b))

    # -------------------------------------------------------------- all of them

    def run(self) -> dict:
        """{net: Tree} in which no place is shared."""
        spread = {n: self._reach_of(n) for n in self.nets}
        order = sorted(self.nets, key=lambda n: (spread[n], n))
        for k, net in enumerate(order):
            if k % 100 == 0:
                self.say(f'Wiring {len(order)} nets, first try, {k} done')
            self._take(net, self.grow(net))
        wander, crowded = random.Random(1), ()
        for turn in range(MOST_ROUNDS):
            crowded = {p for p, n in enumerate(self.grid.users) if n > 1}
            if not crowded:
                return self.trees
            again = [n for n in order if not self.held[n].isdisjoint(crowded)]
            wander.shuffle(again)  # in one fixed order the same few nets would push each other around forever
            if turn % 3 == 0:
                self.say(f'Wiring again {len(again)} nets that share {len(crowded)} places, round {turn + 1}')
            for p in crowded:
                self.history[p] += WORSE * (self.grid.users[p] - 1)
            self.dear = min(DEAREST, self.dear * DEARER)
            users, history, dear = self.grid.users, self.history, self.dear
            self.cost = [h + dear * u * (1 + h) if u or h else 0.0 for h, u in zip(history, users)]
            for net in again:
                self._give(net)
                self._take(net, self.grow(net))
        raise Unroutable(f'{len(crowded)} places are still shared by two wires')

    def _reach_of(self, net: str) -> float:
        xs, ys = zip(*(self.grid.spot(taps[0].node) for *_, taps in self.nets[net]))
        return max(xs) - min(xs) + max(ys) - min(ys)
