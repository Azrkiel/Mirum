"""Is it a car, or a heap of parts? Every part one whole solid, nothing outside of the skin, and nothing inside of something else, except where a pipe or a wire ends in what it belongs to."""
from __future__ import annotations

from pathlib import Path

import cadquery as cq
import numpy as np

from .deliver import COLORS, group

MM = 1e3
SKIN = ('Body', 'Glass and lamps')
# parts that are meant to sit in each other: (words in one name, words in the other)
JOINED = (('tyre', 'rim'), *(('gearbox housing', k) for k in ('gear', 'clutch', 'shaft', 'differential', 'frame', 'joining')), ('carbon tub', 'crash tube'), ('carbon tub', 'hoop'), ('carbon tub', 'frame'), ('frame', 'hoop'), ('hoop', 'roof bar'), ('bumper beam', 'crash tube'), ('rear frame', 'rear frame'), ('fuse', 'board'), ('relay', 'board'), ('knot', ''), ('gear ', 'gear'), ('gears', 'gear'), ('bevel', 'pinion'),
          ('dash', 'steering'), ('screen', 'dash'), ('steering column', 'steering rack'), ('engine, ', 'engine, '), ('bell', 'hub'), ('hub', 'half shaft'), ('output shaft', 'half shaft'), ('seat', 'carbon tub'), ('fan', 'radiator'), ('strake', 'floor'), ('skirt', 'floor'), ('bracket', ''))


def _meet(a, b) -> bool:
    return not any(a[k] > b[k + 3] or b[k] > a[k + 3] for k in range(3))


def _dots(shape, step=7.0) -> np.ndarray:
    """Points all over a part's surface, no further apart than some ``step`` mm."""
    v, f = shape.tessellate(0.6, 0.4)
    v = np.array([q.toTuple() for q in v]).reshape(-1, 3)
    if not f:
        return v
    t = v[np.asarray(f)]
    for _ in range(12):  # halve the longest side of every triangle that is too large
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


def checks(car, parts, drawn: dict) -> list[dict]:
    bad = [n for n, s, _ in parts if not s.isValid() or len(s.Solids()) != 1 or s.Volume() <= 0]
    met, through = clashes(parts, drawn['ends']), outside(car, parts)
    drawn['clashes'], drawn['through'] = met, through
    return [{'name': f'Each of the {len(parts)} parts is one whole solid', 'passed': not bad, 'says': ', '.join(bad[:4])},
            {'name': 'Every part found its room, and every pipe and wire its way', 'passed': not drawn['lost'], 'says': ', '.join(drawn['lost'][:4])},
            {'name': 'No part sits in another', 'passed': not met, 'says': '; '.join(f'{q["parts"][0]} and {q["parts"][1]} share {q["mm3"] / 1e3:.1f} cm3' for q in met[:3])},
            {'name': 'Nothing comes through the skin', 'passed': not through, 'says': ', '.join(n for n, _ in through[:4])}]


def write(parts, path: Path) -> None:
    whole = cq.Assembly(name='car')
    for name, shape, colour in parts:
        r, g, b = COLORS.get(colour, [0.6, 0.6, 0.6])
        whole.add(shape, name=name.replace('/', ' '), color=cq.Color(r, g, b))
    whole.export(str(path))
