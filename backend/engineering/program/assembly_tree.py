"""Reverie 0.5 (U3): a compiled assembly graph as a tree of placements, without expanding arrays.

A transform is ``(R, t)``: a point x goes to R x + t. When every rotation is a quarter turn and every translation
an exact decimal, R holds ints and t Fractions (``exact``); otherwise both are floats. A leaf is a placed part;
its path is the tuple of (item index, element index) steps from the root.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction

from engineering.language.assembly import ORIENTATIONS

IDENTITY = (((1, 0, 0), (0, 1, 0), (0, 0, 1)), (Fraction(0), Fraction(0), Fraction(0)))
AXIS = {'X': 0, 'Y': 1, 'Z': 2}


def is_exact(t) -> bool:
    return all(isinstance(x, int) for row in t[0] for x in row) and all(isinstance(x, Fraction) for x in t[1])


def compose(a, b):
    """a after b: x -> Ra (Rb x + tb) + ta."""
    ra, ta = a
    rb, tb = b
    r = tuple(tuple(sum(ra[i][k] * rb[k][j] for k in range(3)) for j in range(3)) for i in range(3))
    t = tuple(sum(ra[i][k] * tb[k] for k in range(3)) + ta[i] for i in range(3))
    if not (is_exact((ra, ta)) and is_exact((rb, tb))):
        r = tuple(tuple(float(x) for x in row) for row in r)
        t = tuple(float(x) for x in t)
    return r, t


def inverse(a):
    r, t = a
    rt = tuple(tuple(r[j][i] for j in range(3)) for i in range(3))
    return rt, tuple(-sum(rt[i][k] * t[k] for k in range(3)) for i in range(3))


def rotation(axis: str, degrees) -> tuple:
    """The rotation about a world axis; exact ints for a whole number of quarter turns, floats otherwise."""
    d = Fraction(degrees) % 360
    a = AXIS[axis]
    i, j = (a + 1) % 3, (a + 2) % 3
    if d % 90 == 0:
        c, s = ((1, 0), (0, 1), (-1, 0), (0, -1))[int(d // 90)]
    else:
        rad = math.radians(float(d))
        c, s = math.cos(rad), math.sin(rad)
    m = [[1 if p == q else 0 for q in range(3)] for p in range(3)]
    m[i][i], m[i][j], m[j][i], m[j][j] = c, -s, s, c
    if not isinstance(c, int):
        m = [[float(x) for x in row] for row in m]
    return tuple(tuple(r) for r in m)


def transform_of(record: dict):
    """The (R, t) of a canonical transform from an assembly record."""
    move = tuple(Fraction(x) for x in record['move'])
    if 'orientation' in record:
        return ORIENTATIONS[record['orientation']], move
    r = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    for axis, deg in record['turn']:
        r = compose((rotation(axis, Fraction(deg)), (0.0, 0.0, 0.0)), (r, (0.0, 0.0, 0.0)))[0]
    return r, tuple(float(x) for x in move)


def apply(t, x) -> tuple:
    r, v = t
    return tuple(sum(r[i][k] * x[k] for k in range(3)) + v[i] for i in range(3))


def box_of(t, box) -> tuple:
    """The axis-aligned box (xmin, ymin, zmin, xmax, ymax, zmax), as floats, of a local box after a transform."""
    lo, hi = box[:3], box[3:]
    r, v = t
    out_lo, out_hi = [], []
    for i in range(3):
        a = b = float(v[i])
        for k in range(3):
            e, f = float(r[i][k]) * lo[k], float(r[i][k]) * hi[k]
            a += min(e, f)
            b += max(e, f)
        out_lo.append(a)
        out_hi.append(b)
    return (*out_lo, *out_hi)


@dataclass
class Part:
    content_sha256: str
    box: tuple | None = None  # local box from the build, as floats


@dataclass
class Item:
    index: int
    name: str
    child: object  # Part | Assembly
    base: tuple  # (R, t)
    pattern: dict | None = None  # None for a place
    count: int = 1

    def element(self, e):
        """The transform of element ``e`` (a tuple for a grid, an int otherwise), relative to the assembly."""
        if self.pattern is None:
            return self.base
        if 'grid' in self.pattern:
            off = [Fraction(0)] * 3
            for k, row in enumerate(self.pattern['grid']):
                for c in range(3):
                    off[c] += e[k] * Fraction(row[c])
            return compose((IDENTITY[0], tuple(off)), self.base)
        if 'ring' in self.pattern:
            axis, step, _ = self.pattern['ring']
            return compose((rotation(axis, Fraction(step) * e), (Fraction(0),) * 3), self.base)
        return compose((IDENTITY[0], tuple(Fraction(x) for x in self.pattern['at'][e])), self.base)

    def shape(self) -> tuple:
        if self.pattern is None:
            return ()
        if 'grid' in self.pattern:
            return tuple(row[3] for row in self.pattern['grid'])
        return (self.count,)


@dataclass
class Assembly:
    content_sha256: str
    name: str
    items: list = field(default_factory=list)
    leaves: int = 0


def load(graph) -> object:
    """The tree of a compiled unit graph (``units.UnitGraph``) whose root is an assembly; each unit once."""
    nodes: dict = {}

    def node(h: str):
        if h in nodes:
            return nodes[h]
        unit = graph.units[h]
        if unit.compiled.unit_kind != 'assembly':
            nodes[h] = Part(h)
            return nodes[h]
        rec = unit.compiled.record
        by_name = {c['name']: c['content_sha256'] for c in rec['children']}
        asm = Assembly(h, rec['assembly'], leaves=rec['leaves'])
        nodes[h] = asm
        for k, p in enumerate(rec['placements'] + rec['arrays']):  # item index: places, then arrays
            asm.items.append(Item(k, p['name'], node(by_name[p['child']]), transform_of(p['transform']),
                                  p.get('pattern'), p.get('count', 1)))
        return asm
    return node(graph.root), nodes


def parts_of(root) -> dict:
    """content hash -> Part, every distinct part in the tree."""
    out: dict = {}

    def walk(n):
        if isinstance(n, Part):
            out[n.content_sha256] = n
            return
        for it in n.items:
            walk(it.child)
    walk(root)
    return out


def leaves(root, base=IDENTITY, path=()):
    """Every leaf as (path, part, world transform). Expands arrays: use for samples and small models."""
    if isinstance(root, Part):
        yield path, root, base
        return
    for it in root.items:
        for e in _elements(it):
            yield from leaves(it.child, compose(base, it.element(e)), path + ((it.index, e),))


def _elements(it: Item):
    if it.pattern is None:
        return [None]
    if 'grid' in it.pattern:
        from itertools import product
        return list(product(*(range(n) for n in it.shape())))
    return range(it.count)
