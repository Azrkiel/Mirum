"""Is it a car, or a heap of parts? Every part one whole solid, nothing outside of the skin, and nothing inside of something else, except where a pipe or a wire ends in what it belongs to."""
from __future__ import annotations

from pathlib import Path

import cadquery as cq
import numpy as np

from .car import BUMP, LOCK
from .deliver import COLORS, group

MM = 1e3
SKIN = ('Body', 'Glass and lamps')
# parts that are meant to sit in each other: (words in one name, words in the other)
JOINED = (('tyre', 'rim'), *(('gearbox housing', k) for k in ('gear', 'clutch', 'shaft', 'differential', 'frame', 'joining')), ('carbon tub', 'crash tube'), ('carbon tub', 'hoop'), ('carbon tub', 'frame'), ('frame', 'hoop'), ('hoop', 'roof bar'), ('bumper beam', 'crash tube'), ('rear frame', 'rear frame'), ('fuse', 'board'), ('relay', 'board'), ('knot', ''), ('gear ', 'gear'), ('gears', 'gear'), ('bevel', 'pinion'),
          ('dash', 'steering'), ('screen', 'dash'), ('steering column', 'steering rack'), ('engine, ', 'engine, '), ('bell', 'hub'), ('hub', 'half shaft'), ('output shaft', 'half shaft'), ('seat', 'carbon tub'), ('fan', 'radiator'), ('strake', 'floor'), ('skirt', 'floor'), ('bracket', ''))


def _meet(a, b) -> bool:
    return not any(a[k] > b[k + 3] or b[k] > a[k + 3] for k in range(3))


def _dots(shape, step=7.0, near=(0.6, 0.4)) -> np.ndarray:
    """Points all over a part's surface, no further apart than some ``step`` mm. ``near``: how closely triangles follow it; on the large curved skin 0.6 mm asked for come out as centimetres."""
    v, f = shape.tessellate(*near)
    v = np.array([q.toTuple() for q in v]).reshape(-1, 3)
    if not f:
        return v
    t = v[np.asarray(f)]
    for _ in range(40):  # halve the longest side of every triangle that is too large
        sides = np.linalg.norm(t - np.roll(t, -1, axis=1), axis=2)
        k, large = sides.argmax(1), sides.max(1) > step
        if not large.any():
            break
        w, i = t[large], k[large]
        r = np.arange(len(w))
        a, b, c = w[r, i], w[r, (i + 1) % 3], w[r, (i + 2) % 3]
        m = (a + b) / 2
        t = np.concatenate([t[~large], np.stack([a, m, c], 1), np.stack([m, b, c], 1)])
    return np.unique(np.concatenate([v, t.mean(1)]).round(1), axis=0)


def _near(a, b, box, step=7.0) -> bool:
    """Do two surfaces come close to each other inside a box? Far cheaper than cutting solids."""
    from scipy.spatial import cKDTree
    p, q = (w[((w > box[0] - step) & (w < box[1] + step)).all(1)] for w in (a, b))
    return bool(len(p) and len(q) and np.isfinite(cKDTree(p).query(q, distance_upper_bound=step)[0]).any())


def _joined(a: str, b: str) -> bool:
    return any((p in a and q in b) or (p in b and q in a) for p, q in JOINED)


def _hidden(a, b) -> bool:
    """Is one part wholly inside of the other? Their surfaces don't meet, so one point says it."""
    small, large = sorted((a, b), key=lambda q: q.BoundingBox().DiagonalLength)
    return any(s.isInside(small.Vertices()[0].Center() if small.Vertices() else small.Center()) for s in large.Solids())


def clashes(parts, ends: dict, *, least=2000.0) -> list[dict]:
    """Pairs that share more than ``least`` mm3. A pipe may run into a part within 90 mm of the pipe's own end."""
    inside = [(n, s, c) for n, s, c in parts if group(n, c) not in SKIN]
    boxes = []
    for _, s, _ in inside:
        b = s.BoundingBox()
        boxes.append((b.xmin, b.ymin, b.zmin, b.xmax, b.ymax, b.zmax))
    out, dots = [], {}
    order = sorted(range(len(inside)), key=lambda k: boxes[k][0])
    for i, a in enumerate(order):
        for b in order[i + 1:]:
            if boxes[b][0] > boxes[a][3]:
                break
            n, m = inside[a][0], inside[b][0]
            if not _meet(boxes[a], boxes[b]) or _joined(n, m) or ('loom' in n and 'loom' in m):
                continue
            for k in (a, b):
                if k not in dots:
                    dots[k] = _dots(inside[k][1])
            low, high = np.maximum(boxes[a][:3], boxes[b][:3]), np.minimum(boxes[a][3:], boxes[b][3:])
            whole = any(np.all(low <= boxes[k][:3]) and np.all(high >= boxes[k][3:]) for k in (a, b))  # one could be hidden in the other
            if not _near(dots[a], dots[b], (low, high)) and not (whole and _hidden(inside[a][1], inside[b][1])):
                continue
            shared = inside[a][1].intersect(inside[b][1])
            volume = shared.Volume() if shared.Solids() else 0.0
            if volume < least:
                continue
            c = np.array(cq.Shape.centerOfMass(shared).toTuple())
            near = min((float(np.linalg.norm(c - q)) for k in (n, m) for q in ends.get(k, ())), default=1e9)
            if near > 90:
                out.append({'parts': (n, m), 'mm3': round(volume), 'at': c.round().tolist()})
    return sorted(out, key=lambda q: -q['mm3'])


def outside(car, parts) -> list[tuple[str, float]]:
    """Parts under the skin that come through it: (name, share of the way beyond). An open exhaust pipe may leave through the open tail, nowhere else."""
    shell, out = car.shell(), []
    for name, shape, colour in parts:
        if group(name, colour) in SKIN or any(k in name for k in ('tyre', 'rim', 'wheel nut', 'tail pipe', 'brake', 'caliper', 'hub', 'wishbone', 'upright', 'track rod', 'filler', 'disc', 'pushrod', 'strake', 'skirt', 'brake duct')):
            continue
        p = _dots(shape, 40.0) / MM
        deep = shell.depth(np.clip(p[:, 0], 2e-3, shell.long - 2e-3), p[:, 1], p[:, 2])
        worst = float(np.maximum(deep, np.where((p[:, 0] < 0) | ((p[:, 0] > shell.long) & ('open exhaust pipe' not in name)), 2.0, 0)).max())
        if worst > 1.004:
            out.append((name, worst - 1))
    return sorted(out, key=lambda q: -q[1])


_PANELS: dict = {}


def _skin(parts) -> np.ndarray:
    """Points all over the drawn panels, mm. Kept for the next question."""
    mine = [s for n, s, c in parts if group(n, c) in SKIN]
    key = tuple(id(s) for s in mine)
    if key not in _PANELS:
        _PANELS.clear()
        _PANELS[key] = np.concatenate([_dots(s, 9.0, (0.3, 0.1)) for s in mine]), mine
    return _PANELS[key][0]


def holes(car, parts) -> list[tuple]:
    """Points of the skin, mm, where no panel is and nothing asks for an opening: (x, y, z). The air is solved round a whole skin, so the car has to have one."""
    from scipy.spatial import cKDTree

    from .solids_body import openings
    shell = car.shell()
    points = shell.grid(150, 121)[3:-3]
    points = np.concatenate([points, points * [1, -1, 1]]).reshape(-1, 3)
    panels = _skin(parts)
    gone = points[cKDTree(panels).query(points, distance_upper_bound=12.0)[0] > 12.0]
    for end, track, t in zip(('front', 'rear'), car.tracks, car.tyres):  # beside a wheel it is open from the tyre's middle outwards, and round its foot
        x, z, r = car.at[end] * MM, (t.outer / 2 + 0.012) * MM, (t.outer / 2 + 0.065) * MM
        drum = np.hypot(gone[:, 0] - x, gone[:, 2] - z) < r
        gone = gone[~(drum & ((np.abs(gone[:, 1]) > track / 2 * MM - 12) | (gone[:, 2] < z + 12)))]
    tools = [s for _, s in openings(car, lambda x: {k: float(q) * MM for k, q in shell.hull(np.array([x / MM])).items()})[0]]
    for s in tools:
        b = s.BoundingBox()
        near = ((gone > [b.xmin - 14, b.ymin - 14, b.zmin - 14]) & (gone < [b.xmax + 14, b.ymax + 14, b.zmax + 14])).all(1)
        gone = gone[~near]
    for name, s, colour in parts:  # the triangles of a large flat panel can lie a centimetre from it: what is still open is asked again with narrower ones
        if len(gone) and group(name, colour) in SKIN:
            b = s.BoundingBox()
            near = np.flatnonzero(((gone > [b.xmin - 14, b.ymin - 14, b.zmin - 14]) & (gone < [b.xmax + 14, b.ymax + 14, b.zmax + 14])).all(1))
            if len(near):
                gone = np.delete(gone, near[cKDTree(_dots(s, 9.0, (0.05, 0.02))).query(gone[near], distance_upper_bound=12.0)[0] <= 12.0], axis=0)
    return [tuple(q) for q in gone.round()]


def leaks(car, parts, most=10.0) -> list[tuple]:
    """Where the skirts and the wall under the nose don't reach the skin: (part, mm from the nose, mm of air over it). The air is solved as if none got over them."""
    from scipy.spatial import cKDTree
    out = []
    for name, shape, _ in parts:
        if not name.startswith(('skirt', 'wall under the nose')):
            continue
        p = np.array([q.toTuple() for e in shape.Edges() for q in e.positions(np.linspace(0, 1, 2 + int(e.Length() / 8)))])  # its rim
        b = np.round(p[:, :2] / 25.0).astype(int)  # the highest point of every little square of road
        keys, which = np.unique(b, axis=0, return_inverse=True)
        top = np.full(len(keys), -np.inf)
        np.maximum.at(top, which.ravel(), p[:, 2])
        best = np.flatnonzero(p[:, 2] >= top[which.ravel()] - 1e-9)
        gap = car.under(p[best, 0] / MM, np.abs(p[best, 1]) / MM) * MM - p[best, 2]
        if gap.max() > most:
            out.append((name, float(p[best[gap.argmax()], 0].round()), float(gap.max().round())))
    if car.plan.fan:
        from .flow import dam
        q = car.fan
        x0, x1 = q['middle'] - q['long'] / 2, q['middle'] + q['long'] / 2
        line = [np.stack([(x := np.linspace(x0, x1, 60)), np.full(60, q['wide'] / 2)], 1)] + ([np.stack([(x := np.linspace(0.05, x0 - 0.02, 60)), dam(car, x)], 1)] if car.plan.dam else [])
        line = np.concatenate([np.concatenate(line) * (1, side) for side in (1, -1)]) * MM
        there = [_dots(s, 10.0)[:, :2] for n, s, _ in parts if n.startswith(('skirt', 'wall under the nose'))]
        far = np.array([np.inf]) if not there else cKDTree(np.concatenate(there)).query(line)[0]
        if far.max() > 30:
            out.append(('nothing there', float(line[int(far.argmax()) % len(line), 0].round()), round(float(min(far.max(), 999)))))
    return out


def rubs(car, parts) -> list[tuple]:
    """Where a front wheel at full lock, or any wheel at its stop, would touch the skin: (which wheel, degrees, mm up, mm3 or so of skin in its way)."""
    panels = _skin(parts) / MM
    out = []
    for end, track, t in zip(('front', 'rear'), car.tracks, car.tyres):
        for side in (1, -1):
            q = panels * [1, side, 1] - [car.at[end], track / 2, t.outer / 2]
            q = q[np.abs(q).max(1) < t.outer]
            for lock in (-LOCK, -LOCK / 2, 0.0, LOCK / 2, LOCK) if end == 'front' else (0.0,):
                a = np.radians(lock)
                along, across = q[:, 0] * np.cos(a) + q[:, 1] * np.sin(a), np.abs(q[:, 1] * np.cos(a) - q[:, 0] * np.sin(a)) / t.width
                for up in (0.0, BUMP):
                    high = q[:, 2] - up
                    shoulder = np.interp(across, [0.0, 0.44, 0.47, 0.5], [0.0, 0.0, 0.007, 0.022])
                    meets = (across < 0.5) & (np.hypot(along, high) < t.outer / 2 - shoulder) & (high > 0)
                    if meets.any():
                        out.append((f'{end} {"left" if side > 0 else "right"}', lock, up * MM, int(meets.sum())))
    return out


def checks(car, parts, drawn: dict) -> list[dict]:
    bad = [n for n, s, _ in parts if not s.isValid() or len(s.Solids()) != 1 or s.Volume() <= 0]
    met, through = clashes(parts, drawn['ends']), outside(car, parts)
    open_, rub, over = holes(car, parts), rubs(car, parts), leaks(car, parts)
    drawn['clashes'], drawn['through'], drawn['holes'], drawn['rubs'], drawn['leaks'] = met, through, open_, rub, over
    return [{'name': f'Each of the {len(parts)} parts is one whole solid', 'passed': not bad, 'says': ', '.join(bad[:4])},
            {'name': 'Every part found its room, and every pipe and wire its way', 'passed': not drawn['lost'], 'says': ', '.join(drawn['lost'][:4])},
            {'name': 'No part sits in another', 'passed': not met, 'says': '; '.join(f'{q["parts"][0]} and {q["parts"][1]} share {q["mm3"] / 1e3:.1f} cm3' for q in met[:3])},
            {'name': 'The skin has no holes but those that air, wheels and light need', 'passed': not open_, 'says': f'{len(open_)} points, such as {open_[len(open_) // 2]} mm' if open_ else ''},
            *([{'name': 'Skirts and the wall under the nose reach up to the skin', 'passed': not over, 'says': '; '.join(f'{n}: {g:.0f} mm short' for n, _, g in over[:3])}] if car.plan.fan else []),
            {'name': f'The wheels clear the skin {BUMP * MM:.0f} mm higher, the front ones also turned by {LOCK:.0f} degrees', 'passed': not rub, 'says': '; '.join(f'{w} at {a:.0f} degrees, {u:.0f} mm up' for w, a, u, _ in rub[:3])},
            {'name': 'Nothing comes through the skin', 'passed': not through, 'says': ', '.join(n for n, _ in through[:4])}]


def write(parts, path: Path) -> None:
    whole = cq.Assembly(name='car')
    for name, shape, colour in parts:
        r, g, b = COLORS.get(colour, [0.6, 0.6, 0.6])
        whole.add(shape, name=name.replace('/', ' '), color=cq.Color(r, g, b))
    whole.export(str(path))
