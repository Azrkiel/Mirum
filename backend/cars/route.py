"""Room inside the car, in small cubes: what is taken, where a thing still fits, and the way of a pipe or a wire through what is left.

Every finished part marks the cubes that its surface touches. A pipe looks for its shortest way through free cubes (Dijkstra), as far from everything as its own thickness asks; then the steps are pulled straight,
and what is left are a few straight runs with round corners. Millimetres."""
from __future__ import annotations

import numpy as np
from scipy import ndimage
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

CELL = 20.0
MM = 1e3


class Room:
    def __init__(self, car, cell: float = CELL):
        self.car, self.shell, self.cell = car, car.shell(), cell
        half = car.half * MM
        self.low = np.array([0.0, -half - cell, 0.0])
        self.count = np.ceil((np.array([self.shell.long * MM, half + cell, 1300.0]) - self.low) / cell).astype(int)
        x, y, z = (self.low[k] + cell * (np.arange(self.count[k]) + 0.5) for k in range(3))
        self.axes = (x, y, z)
        side = y >= 0
        g = np.stack(np.meshgrid(x, y[side], z, indexing='ij'), -1).reshape(-1, 3)
        out = (self.deep(g) > 0.985) | self.wheels(g)
        out = out.reshape(len(x), int(side.sum()), len(z))
        whole = np.zeros(self.count, bool)
        whole[:, side] = out
        n = min(int(side.sum()), int((~side).sum()))
        first = int(np.argmax(side))
        whole[:, first - n:first] = out[:, :n][:, ::-1]
        if first > n:
            whole[:, :first - n] = True
        self.out = whole  # outside of the skin or in the room of a wheel
        self.ends: dict = {}  # where every pipe and wire begins and ends, by its name
        self.full = np.zeros(self.count, bool)
        self.dear = np.ones(self.count)  # what a cube costs a pipe: much where people sit, little in the tunnel
        self.soft = np.zeros(self.count, bool)  # walls that a wire or a pipe may go through, in a hole of its own

    def deep(self, points) -> np.ndarray:
        """Below 1 inside the skin."""
        p = np.atleast_2d(np.asarray(points, float)) / MM
        d = np.empty(len(p))
        for k in range(0, len(p), 200000):
            q = p[k:k + 200000]
            d[k:k + 200000] = self.shell.depth(np.clip(q[:, 0], 2e-3, self.shell.long - 2e-3), q[:, 1], q[:, 2])
        out = (p[:, 0] < 0.01) | (p[:, 0] > self.shell.long - 0.01) | (p[:, 2] < self.car.floor_at(p[:, 0]) + 0.006)
        return np.where(out, 9.0, d)

    def wheels(self, p) -> np.ndarray:
        """Points in the way of a wheel that jumps or steers."""
        out = np.zeros(len(p), bool)
        for k, end in enumerate(('front', 'rear')):
            t = self.car.tyres[k]
            r = (t.outer / 2 + (0.050 if end == 'rear' else 0.085)) * MM
            y0 = (self.car.tracks[k] / 2 - t.width / 2 - (0.025 if end == 'rear' else 0.10)) * MM
            out |= (np.hypot(p[:, 0] - self.car.at[end] * MM, p[:, 2] - t.outer / 2 * MM) < r) & (np.abs(p[:, 1]) > y0)
        return out

    def wide(self, x, z, margin=18.0) -> float:
        """How far out from the middle a thing may reach."""
        y = np.linspace(0, 1100, 111)
        inside = self.deep(np.stack([np.full(111, x), y, np.full(111, z)], -1)) < 1
        return max(float(y[inside].max() - margin), 0.0) if inside.any() else 0.0

    # ------------------------------------------------------------ what is taken
    def index(self, p):
        return np.floor((np.asarray(p, float) - self.low) / self.cell).astype(int)

    def mark(self, shape, soft=False):
        """The cubes that a solid takes: those that its surface runs through, and those inside."""
        into = np.zeros(self.count, bool)
        points, faces = shape.tessellate(4.0, 0.5)
        if not faces:
            return
        p = np.array([(q.x, q.y, q.z) for q in points])[np.array(faces)]
        size = max(float(np.linalg.norm(p[:, [1, 2, 2]] - p[:, [0, 0, 1]], axis=2).max()), 1.0)
        while size > self.cell * 0.7:  # halve the longest triangles until none is longer than a cube
            edge = np.linalg.norm(p[:, [1, 2, 0]] - p, axis=2)
            long = edge.max(axis=1) > self.cell * 0.7
            keep, cut = p[~long], p[long]
            k = edge[long].argmax(axis=1)
            n = np.arange(len(cut))
            a, b, c = cut[n, k], cut[n, (k + 1) % 3], cut[n, (k + 2) % 3]
            m = (a + b) / 2
            self._touch(keep, into)
            p = np.concatenate([np.stack([a, m, c], 1), np.stack([m, b, c], 1)])
            if not len(p):
                break
            size = float(np.linalg.norm(p[:, [1, 2, 0]] - p, axis=2).max())
        self._touch(p, into)
        some = np.argwhere(into)
        if not len(some):
            return
        part = tuple(slice(a, b + 1) for a, b in zip(some.min(0), some.max(0)))
        whole = self.soft if soft else self.full
        whole[part] |= into[part] if soft else ndimage.binary_fill_holes(into[part])  # what a wall closes in is taken too

    def _touch(self, p, into):
        if len(p):
            i = self.index(np.concatenate([p.reshape(-1, 3), p.mean(axis=1)]))
            i = i[((i >= 0) & (i < self.count)).all(axis=1)]
            into[i[:, 0], i[:, 1], i[:, 2]] = True

    def fits(self, points) -> bool:
        i = self.index(points)
        if ((i < 0) | (i >= self.count)).any():
            return False
        k = i[:, 0], i[:, 1], i[:, 2]
        return not (self.out[k] | self.full[k] | self.soft[k]).any()

    def blocked(self, points) -> np.ndarray:
        """Of every point, whether something is there already."""
        i = self.index(points)
        off = ((i < 0) | (i >= self.count)).any(1)
        k = tuple(np.clip(i, 0, self.count - 1).T)
        return off | self.out[k] | self.full[k] | self.soft[k]

    def settle(self, size, near, *, gap=4.0, reach=(1e9, 1e9, 1e9), weigh=(1, 1, 1)):
        """The middle of the free place for a box that is nearest to a point; None when there is none."""
        taken = self.full | self.out | self.soft
        n = np.ceil((np.asarray(size, float) + 2 * gap) / self.cell).astype(int)
        total = np.pad(taken.astype(np.int32), ((1, 0),) * 3).cumsum(0).cumsum(1).cumsum(2)
        a, b, c = n
        if (n >= self.count).any():
            return None
        t = total
        inside = (t[a:, b:, c:] - t[:-a, b:, c:] - t[a:, :-b, c:] - t[a:, b:, :-c] + t[:-a, :-b, c:] + t[:-a, b:, :-c] + t[a:, :-b, :-c] - t[:-a, :-b, :-c])
        free = np.argwhere(inside == 0)
        if not len(free):
            return None
        middle = self.low + (free + n / 2) * self.cell
        off = np.abs(middle - np.asarray(near, float))
        ok = (off <= np.asarray(reach, float)).all(axis=1)
        if not ok.any():
            return None
        cost = np.where(ok, ((off * np.asarray(weigh, float)) ** 2).sum(axis=1), np.inf)
        return middle[int(np.argmin(cost))]

    def price(self, x, y, z, times: float):
        """A pipe through this box costs so many times more."""
        lo, hi = (np.clip(self.index([q[k] for q in (x, y, z)]), 0, self.count) for k in (0, 1))
        self.dear[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]] = times

    # ------------------------------------------------------------ ways
    def _net(self, start, ends, radius, gap, open_, through=0.0):
        """The free cubes round a start and its ends as a graph: (free, first cube, cubes too close to a part, cubes, graph, corners). ``through`` is what a cube costs more that is open only because it is near an end: inside a part, or for a pipe wider than 14 mm too close to it."""
        grow = (radius + gap) / self.cell
        taken = self.full | self.soft if radius > 36 else self.full  # nobody cuts a hole for a duct into a wall that carries
        far = ndimage.distance_transform_edt(~taken) if taken.any() else np.full(self.count, 99.0)
        skin = ndimage.distance_transform_edt(~self.out)
        g = np.stack(np.meshgrid(*self.axes, indexing='ij'), -1)
        near = np.min([np.linalg.norm(g - q, axis=-1) for q in (start, *ends)], axis=0)
        free = ((far > grow + 0.45) | (near < open_ + radius)) & ((skin > grow) | (near < open_ * 0.5 + radius))
        corners = np.array([np.clip(self.index(q), 0, self.count - 1) for q in (start, *ends)])
        free[tuple(corners.T)] = True
        lo, hi = np.maximum(corners.min(axis=0) - 28, 0), np.minimum(corners.max(axis=0) + 29, self.count)
        cut = tuple(slice(p, q) for p, q in zip(lo, hi))
        part = free[cut]
        cost = 1.0 + 1.2 / np.maximum(np.minimum(far, skin)[cut] - grow, 0.5) + 2.5 * self.soft[cut]  # rather in the open than along a wall or through it
        tight = far <= grow + 0.45
        cost = cost * self.dear[cut] + 12.0 * self.out[cut] + 4.0 * (skin[cut] <= grow)  # a pipe that begins near the skin goes inwards first
        cost = cost + through * (tight if radius > 14 else taken)[cut]
        number = np.full(part.shape, -1)
        n = int(part.sum())
        number[part] = np.arange(n)
        rows, cols, data = [], [], []
        for step in ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 0), (1, -1, 0), (1, 0, 1), (1, 0, -1), (0, 1, 1), (0, 1, -1)):
            one = tuple(slice(max(-s, 0), part.shape[k] - max(s, 0)) for k, s in enumerate(step))
            two = tuple(slice(max(s, 0), part.shape[k] - max(-s, 0)) for k, s in enumerate(step))
            both = part[one] & part[two]
            rows.append(number[one][both])
            cols.append(number[two][both])
            data.append(np.sqrt(sum(abs(s) for s in step)) * (cost[one][both] + cost[two][both]) / 2)
        graph = csr_matrix((np.concatenate(data), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n))
        return free, lo, tight, np.argwhere(part) + lo, graph, [int(number[tuple(c - lo)]) for c in corners]

    def route(self, start, end, radius: float, *, gap=3.0, open_=70.0, through=0.0) -> np.ndarray | None:
        """Corners of a way from one point to another for a pipe of this radius. Round its two ends (``open_`` mm) other parts do not count, since that is where it joins them. None: there is no way."""
        start, end = np.asarray(start, float), np.asarray(end, float)
        free, _, tight, cells, graph, (s, e) = self._net(start, [end], radius, gap, open_, through)
        far, before = dijkstra(graph, directed=False, indices=s, return_predecessors=True)
        if not np.isfinite(far[e]):
            return None
        points = self.low + (cells[_way(before, s, e)] + 0.5) * self.cell
        points[0], points[-1] = start, end
        inner = free & (ndimage.distance_transform_edt(~self.out) > (radius + gap) / self.cell)  # only short pieces at its ends may run closer to the skin
        return self._straight(points, inner, tight if through else None) if len(points) > 1 else np.stack([start, end])

    def _straight(self, points, free, shut=None):
        """Leaves corners out where a straight line is free. ``shut``: cubes inside parts; no line may pass more of them than the way it replaces."""
        inside = np.concatenate([[0], np.cumsum([self._count(p, q, shut) for p, q in zip(points, points[1:])])]) if shut is not None else None
        keep, at = [points[0]], 0
        while at < len(points) - 1:
            k = len(points) - 1
            while k > at + 1 and not (self._clear(points[at], points[k], free) and (shut is None or self._count(points[at], points[k], shut) <= inside[k] - inside[at] + 1e-6)):
                k -= 1
            keep.append(points[k])
            at = k
        return np.array(keep)

    def tree(self, start, ends, areas, *, gap=2.0, open_=60.0) -> tuple[list, list]:
        """A wiring loom: the shortest ways from one box to many places share their first part. (runs of points with the mm2 in them, the numbers of the ends that no way reaches)."""
        start, ends = np.asarray(start, float), [np.asarray(e, float) for e in ends]
        free, _, _, cells, graph, (s, *es) = self._net(start, ends, 8.0, gap, open_, 12.0)  # a wire goes into the box where it ends, and round the boxes where others end
        far, before = dijkstra(graph, directed=False, indices=s, return_predecessors=True)
        load, lost = {}, []
        for k, e in enumerate(es):
            if not np.isfinite(far[e]):
                lost.append(k)
                continue
            way = _way(before, s, e)
            for p, q in zip(way, way[1:]):
                load.setdefault(q, [0.0, p, set()])
                load[q][0] += areas[k]
                load[q][2].add(k)
        children: dict = {}
        for q, (_, p, _) in load.items():
            children.setdefault(p, []).append(q)
        runs, heads = [], [(s, q) for q in children.get(s, [])]
        goal = {e: ends[k] for k, e in enumerate(es)}
        while heads:
            p, q = heads.pop()
            run, area = [p, q], load[q][0]
            while len(children.get(q, [])) == 1 and q not in goal:
                q = children[q][0]
                run.append(q)
            heads += [(q, c) for c in children.get(q, [])]
            points = self.low + (cells[run] + 0.5) * self.cell
            if p == s:
                points[0] = start
            if q in goal and q not in children:
                points[-1] = goal[q]
            runs.append((self._straight(points, free, self.full), area, len(load[run[1]][2])))
        return runs, lost

    def _count(self, a, b, shut) -> float:
        """How many mm of a straight line lie in these cubes."""
        n = max(int(np.linalg.norm(b - a) / (self.cell * 0.4)), 2)
        i = np.clip(self.index(a + (b - a) * np.linspace(0, 1, n)[:, None]), 0, self.count - 1)
        return float(shut[i[:, 0], i[:, 1], i[:, 2]].mean() * np.linalg.norm(b - a))

    def _clear(self, a, b, free) -> bool:
        n = max(int(np.linalg.norm(b - a) / (self.cell * 0.4)), 2)
        i = np.clip(self.index(a + (b - a) * np.linspace(0, 1, n)[:, None]), 0, self.count - 1)
        return bool(free[i[:, 0], i[:, 1], i[:, 2]].all())


def _way(before, s, e) -> list:
    way, k = [], e
    while k != s and k >= 0:
        way.append(int(k))
        k = before[k]
    return [s, *way[::-1]]
