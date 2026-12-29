"""The way of every wire through a finished assembly, and the wire itself as a solid. Runs in the build process, on the finished solids.

The room in and around the assembly is a grid. Each of its cells knows how far the nearest surface is, so a wire can go through a cell where it keeps
clear of everything. The search is A* (Hart, Nilsson and Raphael, 1968) from terminal to terminal: it takes the shortest way, and prefers one along a wall
or beside another wire to one through the open. The steps of the grid are then pulled straight, the corners are rounded, and what comes out is measured
again on the grid. A wire that finds no way because of another one goes first in the next try. That no wire goes through a part is measured once more on the
solids, by the check that every assembly gets.
"""
from __future__ import annotations

import heapq
import math
import random

from ..circuits.fit import Space

AIR = 0.15  # mm that a wire keeps from everything
BARE = 1.5  # mm of bare metal at each end
BEND = 2.5  # a wire bends around at least so many times its own thickness, from its middle. Inside that is twice its thickness
WIDE_BEND = 6.0  # and around so much where there is room
MOST_CELLS = 9_000_000
FINEST, COARSEST = 0.4, 2.0  # mm: the cells
FREE = 14.0  # mm of room around the assembly
LONGEST_STUB = 16.0  # mm straight out of a terminal before the first bend
MOST_LOOKED = 1_200_000  # cells for one wire
EAGER = 1.15  # how much more the way that is left counts: a little more than 1 finds a way far sooner that is at most so much longer
TRIES = 3000
TINY = 1e-3  # mm
OUTSIDE, OPEN = 1.0, 0.6  # what a way outside the assembly, and one through the open, costs on top of its length


class NoWay(Exception):
    def __init__(self, wire: str, why: str):
        super().__init__(why)
        self.wire = wire


class Room(Space):
    """The grid, with the distance of each cell from the nearest surface."""

    def __init__(self, leaves, shapes: dict, box):
        import numpy as np
        from scipy import ndimage
        self.np, self.ndimage = np, ndimage
        size = [high - low + 2 * FREE for low, high in zip(*box)]
        self.cell = min(COARSEST, max(FINEST, (math.prod(size) / MOST_CELLS) ** (1 / 3)))
        self.loose = 0.5 * self.cell  # how far off a distance may be: it is that to the middle of the surface in the nearest cell with one
        self.origin = np.array([low - FREE for low in box[0]])
        self.shape = tuple(int(math.ceil(s / self.cell)) + 1 for s in size)
        self.meshes, self.shapes = {}, shapes
        many, middle = np.zeros(math.prod(self.shape), dtype=np.float32), [np.zeros(math.prod(self.shape), dtype=np.float32) for _ in range(3)]
        for leaf in leaves:
            for cells, at in self.surface(leaf):
                np.add.at(many, cells, 1)
                for k in range(3):
                    np.add.at(middle[k], cells, (at[:, k] - self.origin[k]).astype(np.float32))
        wall = many > 0
        for m in middle:
            m[wall] /= many[wall]
        near = ndimage.distance_transform_edt(~wall.reshape(self.shape), return_distances=False, return_indices=True)
        near = np.ravel_multi_index(tuple(near), self.shape).ravel()
        square = np.zeros(self.shape, dtype=np.float32)
        for k in range(3):
            own = ((np.arange(self.shape[k]) + 0.5) * self.cell).astype(np.float32).reshape([-1 if n == k else 1 for n in range(3)])
            square += (middle[k][near].reshape(self.shape) - own) ** 2
        self.dist = np.sqrt(square)
        out = np.ones(self.shape, dtype=bool)
        inner = tuple(slice(max(0, int((low - o) / self.cell)), int(math.ceil((high - o) / self.cell)) + 1) for low, high, o in zip(*box, self.origin))
        out[inner] = False
        self.out = out
        self.laid = []  # (the places along it, half its thickness) of each wire

    def crossed(self, points, radius: float) -> bool:
        """Whether a wire is in the way that was laid before."""
        return any(float(tree.query(points)[0].min()) < radius + other + 0.02 for tree, other in self.laid)

    def at(self, points):
        """The distances at some places. Outside the grid there is none."""
        np = self.np
        cells = np.floor((np.asarray(points, dtype=float).reshape(-1, 3) - self.origin) / self.cell).astype(int)
        inside = ((cells >= 0) & (cells < np.array(self.shape))).all(1)
        out = np.zeros(len(cells), dtype=np.float32)
        out[inside] = self.dist[tuple(cells[inside].T)]
        return out

    def lay(self, points, radius: float) -> None:
        """Takes a wire in as a wall, with the exact distance from it."""
        np = self.np
        from scipy.spatial import cKDTree
        points, reach = np.asarray(points), 10.0
        low = np.maximum(np.floor((points.min(0) - reach - self.origin) / self.cell).astype(int), 0)
        high = np.minimum(np.ceil((points.max(0) + reach - self.origin) / self.cell).astype(int) + 1, self.shape)
        axes = [self.origin[k] + (np.arange(low[k], high[k]) + 0.5) * self.cell for k in range(3)]
        tree, there = cKDTree(points), tuple(slice(a, b) for a, b in zip(low, high))
        window = self.dist[there]
        for i, x in enumerate(axes[0]):  # a sheet at a time, to spare the memory
            yz = np.stack(np.meshgrid(axes[1], axes[2], indexing='ij'), -1).reshape(-1, 2)
            near, _ = tree.query(np.column_stack([np.full(len(yz), x), yz]), distance_upper_bound=reach)
            window[i] = np.minimum(window[i], (near - radius + self.loose).reshape(window.shape[1:]))

    def wire(self, points, radius: float) -> None:
        from scipy.spatial import cKDTree
        self.lay(points, radius)
        self.laid.append((cKDTree(points), radius))


class Way:
    """One wire on its way."""

    def __init__(self, room: Room, wire: dict, seed: int = 1):
        self.room, self.np, self.wire = room, room.np, wire
        self.radius = wire['across'] / 2
        self.need = self.radius + AIR + room.loose
        self.bend, self.wide = BEND * wire['across'], WIDE_BEND * wire['across']
        self.random = random.Random(seed)

    def run(self) -> list:
        """The corners of the way, both terminals included."""
        ends = [self.stub(e) for e in self.wire['ends']]
        why = None
        for behind in (2.2 * self.bend, 1.1 * self.bend, 0.0):
            for step in (2, 1):  # on every second cell first, which is far quicker, and on all of them where that finds nothing
                try:
                    corners = self.straight(self.search(ends, behind, step), ends)
                    return self.rounded(corners, ends)
                except NoWay as exc:
                    why = exc
        raise why

    # -------------------------------------------------------------- the ends

    def stub(self, end: dict) -> tuple:
        """(the terminal, the way out of it, how far it goes straight). The wire leaves by the way that the terminal gives, until it is clear of it."""
        np, at = self.np, self.np.array(end['at'], dtype=float)
        ways = [np.array(end['way'], dtype=float)] if end.get('way') else [np.array(w, dtype=float) for w in (
            (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))]
        best, crossed = None, False
        for way in ways:
            along = np.arange(BARE + 0.5, LONGEST_STUB, 0.25)
            clear = self.room.at(at + along[:, None] * way) >= self.need
            if not clear.any():
                continue
            first = float(along[int(np.argmax(clear))])
            after = [float(s) for s, c in zip(along, clear) if c and s >= first]
            run = [s for k, s in enumerate(after) if s - first <= 0.25 * k + 1e-9]  # without a gap
            wanted = max(first, self.bend + BARE)
            long = min((s for s in run if s >= wanted), default=run[-1])
            if self.room.crossed(at + np.arange(0, long + 0.25, 0.25)[:, None] * way, self.radius):
                crossed = True
                continue
            if best is None or first < best[2]:
                best = at, way, first, long, run[-1]
        if best is None:
            if crossed:
                raise NoWay(self.wire['name'], f'another wire lies in front of {end["name"]}')
            raise NoWay(self.wire['name'], f'nothing leads out of {end["name"]}: something is within {LONGEST_STUB:g} mm in front of it')
        return best

    # -------------------------------------------------------------- the search

    def search(self, ends, behind: float, step: int = 1) -> list:
        np, room = self.np, self.room
        tips = [at + way * long for at, way, _, long, _ in ends]
        dist = room.dist[::step, ::step, ::step]
        free = dist >= self.need + (0.3 * room.cell if step > 1 else 0)
        free[0], free[-1], free[:, 0], free[:, -1], free[:, :, 0], free[:, :, -1] = (False,) * 6
        for tip, (_, way, *_) in zip(tips, ends):
            if behind:  # not back past the terminal at once: a wire cannot turn on the spot
                self._shut(free, tip, way, behind, step)
        start, goal = (self._door(free, tip, way, step) for tip, (_, way, *_) in zip(tips, ends))
        if (rooms := room.ndimage.label(free, np.ones((3, 3, 3)))[0])[start] != rooms[goal]:  # said at once, without looking through all of it
            raise self._shut_in()
        open_ = np.clip((dist - self.need) / 6, 0, 1).astype(np.float32)
        price = memoryview((1 + OPEN * open_ + OUTSIDE * room.out[::step, ::step, ::step]).astype(np.float32).tobytes()).cast('f')
        passable = memoryview(free.astype(np.uint8).tobytes())
        ny, nz = free.shape[1], free.shape[2]
        flat = lambda c: (c[0] * ny + c[1]) * nz + c[2]
        ways = [((dx * ny + dy) * nz + dz, math.sqrt(dx * dx + dy * dy + dz * dz)) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1) if dx or dy or dz]
        first, last = flat(start), flat(goal)
        gx, gy, gz = goal
        done, came, cost = set(), {}, {first: 0.0}
        heap = [(0.0, first)]
        push, pop, sqrt = heapq.heappush, heapq.heappop, math.sqrt
        while heap:
            _, here = pop(heap)
            if here in done:
                continue
            if here == last:
                break
            done.add(here)
            if len(done) > MOST_LOOKED:
                raise NoWay(self.wire['name'], 'its way is too long to find')
            base, here_price = cost[here], price[here]
            for by, long in ways:
                there = here + by
                if not passable[there] or there in done:
                    continue
                total = base + long * (here_price + price[there]) / 2
                if total < cost.get(there, math.inf):
                    cost[there] = total
                    came[there] = here
                    xy, z = divmod(there, nz)
                    x, y = divmod(xy, ny)
                    push(heap, (total + EAGER * sqrt((x - gx) ** 2 + (y - gy) ** 2 + (z - gz) ** 2), there))
        else:
            raise self._shut_in()
        cells = [last]
        while cells[-1] != first:
            cells.append(came[cells[-1]])
        cells = np.array([[*divmod(c // nz, ny), c % nz] for c in reversed(cells)])
        points = room.origin + (cells * step + 0.5) * room.cell
        return [tips[0], *points, tips[1]]

    def _shut_in(self) -> NoWay:
        return NoWay(self.wire['name'], f'there is no way for a wire of {self.wire["across"]:.2g} mm. Leave a gap or an opening of at least {self.opening():.2g} mm')

    def opening(self) -> float:
        return 2 * (self.need + 0.5 * self.room.cell)

    def _cell(self, p, step: int = 1):
        """The cell whose middle is nearest."""
        return self.np.rint(((p - self.room.origin) / self.room.cell - 0.5) / step).astype(int)

    def _door(self, free, tip, way, step: int) -> tuple:
        """The free cell nearest to the end of the straight piece, and not behind it."""
        np, room = self.np, self.room
        c, n = self._cell(tip, step), 4
        low, high = np.maximum(c - n, 0), np.minimum(c + n + 1, free.shape)
        cells = np.argwhere(free[tuple(slice(a, b) for a, b in zip(low, high))]) + low
        off = room.origin + (cells * step + 0.5) * room.cell - tip
        if not len(cells):
            raise self._shut_in()
        far = np.sqrt((off * off).sum(1)) + np.where(off @ way < -0.1, 100.0, 0.0)
        return tuple(int(v) for v in cells[int(far.argmin())])

    def _shut(self, free, tip, way, reach: float, step: int) -> None:
        np, room = self.np, self.room
        c, n = self._cell(tip, step), int(math.ceil(reach / (room.cell * step))) + 1
        low, high = np.maximum(c - n, 0), np.minimum(c + n + 1, free.shape)
        axes = [room.origin[k] + (np.arange(low[k], high[k]) * step + 0.5) * room.cell - tip[k] for k in range(3)]
        x, y, z = np.meshgrid(*axes, indexing='ij')
        back = (x * way[0] + y * way[1] + z * way[2] < -0.5 * room.cell) & (x * x + y * y + z * z < reach * reach)
        there = free[tuple(slice(a, b) for a, b in zip(low, high))]
        there[back] = False

    # -------------------------------------------------------------- pulled straight

    def _sample(self, a, b):
        n = max(2, int(math.dist(a, b) / (0.5 * self.room.cell)) + 1)
        return a + self.np.linspace(0, 1, n)[:, None] * (b - a)

    def clear(self, a, b) -> bool:
        return bool((self.room.at(self._sample(a, b)) >= self.need).all())

    def price(self, a, b) -> float:
        d = self.room.at(self._sample(a, b))
        return math.dist(a, b) * float((1 + OPEN * self.np.clip((d - self.need) / 6, 0, 1)).mean())

    def straight(self, points: list, ends) -> list:
        """The same way with as few corners as it needs, and no dearer."""
        np = self.np
        points = [np.asarray(p, dtype=float) for p in points]
        sums = [0.0]
        for a, b in zip(points, points[1:]):
            sums.append(sums[-1] + self.price(a, b))
        out, i = [points[0]], 0
        while i < len(points) - 1:
            best, missed = i + 1, 0
            for j in range(i + 2, len(points)):
                if self.clear(points[i], points[j]) and self.price(points[i], points[j]) <= 1.02 * (sums[j] - sums[i]) + 0.1:
                    best, missed = j, 0
                else:
                    missed += 1
                    if missed > 12:
                        break
            i = best
            out.append(points[i])
        return [ends[0][0], *out, ends[1][0]]

    # -------------------------------------------------------------- with round corners

    def turns(self, corners: list) -> list:
        """For each corner between the ends: the length that a bend of the tightest radius takes from both of its sides."""
        np, out = self.np, []
        for a, b, c in zip(corners, corners[1:], corners[2:]):
            u, v = b - a, c - b
            lu, lv = math.sqrt(u @ u), math.sqrt(v @ v)
            if lu < 1e-9 or lv < 1e-9:
                out.append(math.inf)
                continue
            cos = float(np.clip(u @ v / (lu * lv), -1, 1))
            out.append(math.inf if cos < -0.94 else self.bend * math.sqrt((1 - cos) / (1 + cos)))
        return out

    def misfit(self, corners: list) -> float:
        """How many mm are missing for the bends, over all sides of the way."""
        t = [BARE, *self.turns(corners), BARE]
        return sum(min(1e4, max(0.0, a + b - math.dist(p, q))) for a, b, p, q in zip(t, t[1:], corners, corners[1:]))

    def rounded(self, corners: list, ends) -> list:
        """The corners moved until every bend has the room that it needs. Tries small changes at random and keeps the ones that help; the same way always comes out."""
        np, wander = self.np, self.random
        corners = [np.asarray(c, dtype=float) for c in corners]
        long = lambda cs: sum(math.dist(a, b) for a, b in zip(cs, cs[1:]))
        score = lambda cs: 100 * self.misfit(cs) + long(cs)
        now = score(corners)
        for k in range(TRIES):
            fits = self.misfit(corners) <= 1e-9
            if fits and (k > 60 or len(corners) <= 4) and self.arcs_clear(corners):
                return corners
            new, n = list(corners), len(corners)
            pick = wander.randrange(1, n - 1)
            kind = wander.random()
            if pick in (1, n - 2):  # the end of the straight piece slides along the way out of the terminal
                at, way, first, _, last = ends[0 if pick == 1 else 1]
                if n <= 3:
                    continue
                new[pick] = at + way * wander.uniform(first, last)
            elif kind < 0.25:
                del new[pick]
            elif kind < 0.35 and pick + 1 < n - 2:
                new[pick:pick + 2] = [(new[pick] + new[pick + 1]) / 2]
            else:
                spread = self.bend * wander.choice((0.15, 0.5, 1.2))
                new[pick] = new[pick] + np.array([wander.gauss(0, spread) for _ in range(3)])
            then = score(new)
            if then >= now - 1e-9 and not (fits and not self.arcs_clear(corners) and then < now + self.bend):
                continue
            low, high = max(1, pick - 1), min(len(new) - 2, pick + 2)
            if all(self.clear(new[i], new[i + 1]) for i in range(low, high)):
                corners, now = new, then
        if self.misfit(corners) <= 1e-9 and self.arcs_clear(corners):
            return corners
        raise NoWay(self.wire['name'], f'there is no room for its bends. A wire of {self.wire["across"]:.2g} mm bends around {self.bend:.2g} mm')

    def path(self, corners: list, wide: bool = True) -> list:
        """The way as straight pieces and bows: ('line', a, b) and ('bow', a, middle, b, radius)."""
        np = self.np
        least = [BARE, *self.turns(corners), BARE]
        sides = [math.dist(p, q) for p, q in zip(corners, corners[1:])]
        spare = [side - a - b for side, a, b in zip(sides, least, least[1:])]
        out, at = [], corners[0]
        for k in range(1, len(corners) - 1):
            if least[k] < 1e-6 * self.bend:
                continue
            t = least[k] + (min(max(0.0, min(spare[k - 1], spare[k]) / 2), least[k] * (self.wide / self.bend - 1)) if wide else 0.0)
            u, v = corners[k] - corners[k - 1], corners[k + 1] - corners[k]
            u, v = u / math.sqrt(u @ u), v / math.sqrt(v @ v)
            a, b = corners[k] - t * u, corners[k] + t * v
            half = math.acos(max(-1.0, min(1.0, float(u @ v)))) / 2
            radius = t / math.tan(half)
            inward = v - u
            inward = inward / math.sqrt(inward @ inward)
            middle = corners[k] + inward * radius * (1 / math.cos(half) - 1)
            if math.dist(at, a) > 1e-6:
                out.append(('line', at, a))
            out.append(('bow', a, middle, b, radius, 2 * half))
            at = b
        out.append(('line', at, corners[-1]))
        return out

    def arcs_clear(self, corners: list) -> bool:
        for piece in self.path(corners, wide=False):
            if piece[0] == 'bow' and not (self.room.at(points_of([piece], 0.5 * self.room.cell)) >= self.need).all():
                near = min(math.dist(piece[2], corners[1]), math.dist(piece[2], corners[-2]))  # beside its own terminal it may be close
                if near > 1.0 * self.bend:
                    return False
        return True

    def best_path(self, corners: list) -> list:
        """With wide bends where they keep clear, and tight ones elsewhere."""
        path = self.path(corners)
        points = points_of(path[1:-1], 0.5 * self.room.cell) if len(path) > 2 else []
        return path if not len(points) or (self.room.at(points) >= self.need).all() else self.path(corners, wide=False)


def points_of(path: list, each: float):
    """Places along a way, no more than ``each`` apart."""
    import numpy as np
    out = []
    for piece in path:
        if piece[0] == 'line':
            _, a, b = piece
            n = max(2, int(math.dist(a, b) / each) + 2)
            out.append(a + np.linspace(0, 1, n)[:, None] * (b - a))
        else:
            _, a, m, b, radius, turn = piece
            chord = b - a
            middle = m + (a + chord / 2 - m) / (radius * (1 - math.cos(turn / 2))) * radius
            n = max(3, int(radius * turn / each) + 2)
            u = a - middle
            v = (b - middle) - u * math.cos(turn)
            v = v / math.sqrt(v @ v) * radius
            w = np.linspace(0, turn, n)[:, None]
            out.append(middle + np.cos(w) * u + np.sin(w) * v)
    return np.concatenate(out)


def long_of(path: list) -> float:
    return sum(math.dist(p[1], p[2]) if p[0] == 'line' else p[4] * p[5] for p in path)


def solid(path: list, wire: dict):
    """The wire as one solid: its insulation along the way, and bare metal at both ends."""
    import cadquery as cq
    vec = lambda p: cq.Vector(*(float(v) for v in p))
    path = list(path)
    ends = []
    for k in (0, -1):  # the bare ends
        kind, a, b = path[k]
        assert kind == 'line'
        far, near = (a, b) if k == 0 else (b, a)
        way = (near - far) / math.dist(near, far)
        cut = far + way * BARE if math.dist(near, far) - BARE > TINY else near
        ends.append(cq.Solid.makeCylinder(wire['bare'] / 2, BARE + 0.3, vec(far), vec(way)))
        path[k] = (kind, cut, b) if k == 0 else (kind, a, cut)
    for k in range(len(path) - 1, 0, -1):  # the kernel makes nothing of a tiny straight piece between two bows
        if path[k][0] == 'line' and math.dist(path[k][1], path[k][2]) <= TINY and k + 1 < len(path):
            path[k + 1] = (path[k + 1][0], path[k][1], *path[k + 1][2:])
    path = [p for p in path if p[0] == 'bow' or math.dist(p[1], p[2]) > TINY]
    edges = [cq.Edge.makeLine(vec(p[1]), vec(p[2])) if p[0] == 'line' else cq.Edge.makeThreePointArc(vec(p[1]), vec(p[2]), vec(p[3])) for p in path]
    first = path[0]
    along = first[2] - first[1] if first[0] == 'line' else None
    if along is None:
        along = points_of([first], 0.01)[1] - first[1]
    ring = cq.Wire.assembleEdges([cq.Edge.makeCircle(wire['across'] / 2, vec(first[1]), vec(along))])
    made = cq.Solid.sweep(ring, [], cq.Wire.assembleEdges(edges), True, False)
    whole = made.fuse(*ends)
    solids = whole.Solids()
    if len(solids) != 1 or not solids[0].isValid():
        raise NoWay(wire['name'], 'its solid did not come out whole')
    should = math.pi * (wire['across'] / 2) ** 2 * long_of(path) + 2 * math.pi * (wire['bare'] / 2) ** 2 * BARE
    if abs(solids[0].Volume() - should) > 2e-3 * should:
        raise NoWay(wire['name'], 'its solid is not as large as it should be')
    return solids[0]


def _apart(room: Room, wires: list) -> None:
    """Where two wires leave one terminal they stand side by side."""
    import numpy as np
    at: dict = {}
    for w in wires:
        for e in w['ends']:
            at.setdefault(e['name'], []).append((w, e))
    for there in at.values():
        if len(there) < 2 or not there[0][1].get('way'):
            continue
        way = np.array(there[0][1]['way'], dtype=float)
        aside = np.cross(way, (0, 0, 1) if abs(way[2]) < 0.9 else (1, 0, 0))
        aside = aside / math.sqrt(aside @ aside)
        other = np.cross(way, aside)
        spot, step = np.array(there[0][1]['at'], dtype=float), max(w['across'] for w, _ in there) + 0.1
        shifts = [(k - (len(there) - 1) / 2) * step for k in range(len(there))]
        # On the side where the metal goes on, and where the wires have air in front of them.
        chosen = max((aside, other), key=lambda u: (min(float(room.at([spot + u * s + way * 4])[0]) for s in shifts), -max(float(room.at([spot + u * s])[0]) for s in shifts)))
        for s, (_, e) in zip(shifts, there):
            e['at'] = [float(v) for v in spot + chosen * s]


def _path(room: Room, wire: dict, later: list) -> list:
    """The way of one wire. It leaves the place free in front of the terminals of the ``later`` ones, where that can be."""
    import numpy as np
    before, own = room.dist.copy(), {e['name'] for e in wire['ends']}
    doors = [(e, w['across']) for w in later for e in w['ends'] if e.get('way') and e['name'] not in own]
    for e, across in doors:
        room.lay(np.array(e['at'], dtype=float) + np.arange(0, BEND * across + 2 * BARE, 0.25)[:, None] * np.array(e['way'], dtype=float), across / 2)
    try:
        return _tried(room, wire)
    except NoWay:
        if not doors:
            raise
    finally:
        room.dist[...] = before
    return _tried(room, wire)


def _tried(room: Room, wire: dict) -> list:
    way = Way(room, wire)
    path = way.best_path(way.run())
    if room.crossed(points_of(path, 0.25), way.radius):  # its bends beside a terminal are not held to the grid
        raise NoWay(wire['name'], 'it would touch another wire')
    return path


def find(leaves, shapes: dict, box, wires: list, say=lambda text: None) -> list:
    """[{name, length, radius, corners, beside, solid}] of all ``wires``: {name, across, bare, ends: two of {name, at, way}}, or ``NoWay``."""
    say('Measuring the room for the wires')
    room = Room(leaves, shapes, box)
    _apart(room, wires)
    empty = room.dist.copy()
    order = sorted(wires, key=lambda w: (-w['across'], math.dist(w['ends'][0]['at'], w['ends'][1]['at']), w['name']))
    seen = set()
    while True:
        room.dist[...] = empty
        room.laid.clear()
        found: dict = {}
        try:
            for k, w in enumerate(order, 1):
                say(f'Finding the way of wire {w["name"]}, {k} of {len(order)}')
                path = _path(room, w, order[k:])
                found[w['name']] = {'path': path, 'points': points_of(path, 0.5), 'solid': solid(path, w)}
                room.wire(points_of(path, 0.25), w['across'] / 2)
            break
        except NoWay as exc:
            seen.add(tuple(w['name'] for w in order))
            failed = next(w for w in order if w['name'] == exc.wire)
            order = [failed, *(w for w in order if w is not failed)]
            if tuple(w['name'] for w in order) in seen or len(seen) > 2 * len(order) + 2:
                raise
    from scipy.spatial import cKDTree
    trees = {n: cKDTree(f['points']) for n, f in found.items()}
    across = {w['name']: w['across'] for w in wires}
    out = []
    for w in wires:
        f, n = found[w['name']], w['name']
        beside = sum((trees[m].query(f['points'])[0] <= (across[n] + across[m]) / 2 + 2).astype(int) for m in found if m != n) if len(found) > 1 else [0]
        out.append({'name': n, 'length': long_of(f['path']), 'radius': min((p[4] for p in f['path'] if p[0] == 'bow'), default=None), 'beside': int(max(beside)) + 1,
                    'corners': [[round(float(v), 3) for v in p] for piece in f['path'] for p in ([piece[1]] if piece[0] == 'line' else [piece[1], piece[2]])] + [
                        [round(float(v), 3) for v in f['path'][-1][-1]]], 'solid': f['solid']})
    return out
