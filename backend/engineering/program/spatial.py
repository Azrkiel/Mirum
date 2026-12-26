"""Reverie 0.5 (U3.5): the spatial index for clearance and interference checks (LANGUAGE-0.5.md section 7).

A bounding-volume hierarchy over the placed leaves, built implicitly from the assembly tree without expanding
arrays: an assembly's items are split in halves, a grid array's index box along its longest side, a ring or
``at`` array's element range in halves. Each node's box is computed from its child's local box (a grid range's
box exactly from the lattice's extremes). A dual traversal of two nodes stops where their boxes, enlarged by the
check's limit d, are apart, and emits every pair of leaves whose enlarged boxes meet: the candidate pairs. Only
those get an exact distance, once per pose class (equal parts and equal exact relative transform).

Boxes are floats and only ever enlarged, so a pair the index drops is at least d apart (no misses); the exact
distance decides every pair it keeps.
"""
from __future__ import annotations

from fractions import Fraction

from .assembly_tree import Assembly, Item, Part, box_of, compose, inverse, is_exact

PAD = 1e-6  # mm added to every enlargement, against rounding in the float boxes


def _union(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), min(a[2], b[2]), max(a[3], b[3]), max(a[4], b[4]), max(a[5], b[5]))


def _apart(a, b, d) -> bool:
    return (a[3] + d < b[0] or b[3] + d < a[0] or a[4] + d < b[1] or b[4] + d < a[1] or a[5] + d < b[2]
            or b[5] + d < a[2])


def _volume(b) -> float:
    return (b[3] - b[0]) * (b[4] - b[1]) * (b[5] - b[2])


class Index:
    """Local boxes of every node of a tree; ``parts`` give each Part's box from the build."""

    def __init__(self, root):
        self.root = root
        self._local: dict = {}
        self._item: dict = {}  # id(item) -> its box in its assembly's frame
        self._range: dict = {}  # (id(item), range) -> box, for ring and at arrays
        self._trees: dict = {}  # id(assembly) -> (item order, {(lo, hi): (box, mid)})

    def local(self, node) -> tuple:
        if isinstance(node, Part):
            return node.box
        key = id(node)
        if key not in self._local:
            box = None
            for it in node.items:
                b = self.item_box(it)
                box = b if box is None else _union(box, b)
            self._local[key] = box
        return self._local[key]

    def item_box(self, it: Item) -> tuple:
        """The box of every element of an item, in its assembly's frame."""
        key = id(it)
        if key not in self._item:
            self._item[key] = self.range_box(it, _full(it))
        return self._item[key]

    def tree(self, asm: Assembly) -> tuple:
        """A binary hierarchy over an assembly's items, in its own frame: the items sorted so that each node is a
        contiguous range, split at the median along the longest extent of the range's item centres. Built once
        per assembly (it does not depend on where the assembly is placed)."""
        key = id(asm)
        if key in self._trees:
            return self._trees[key]
        boxes = [self.item_box(it) for it in asm.items]
        order = list(range(len(boxes)))
        nodes: dict = {}
        stack = [(0, len(order))]
        while stack:
            lo, hi = stack.pop()
            box = None
            for k in order[lo:hi]:
                box = boxes[k] if box is None else _union(box, boxes[k])
            if hi - lo == 1:
                nodes[(lo, hi)] = (box, None)
                continue
            centres = [[(boxes[k][c] + boxes[k][3 + c]) / 2 for c in range(3)] for k in order[lo:hi]]
            axis = max(range(3), key=lambda c: max(x[c] for x in centres) - min(x[c] for x in centres))
            order[lo:hi] = sorted(order[lo:hi], key=lambda k: (boxes[k][axis] + boxes[k][3 + axis], k))
            mid = (lo + hi) // 2
            nodes[(lo, hi)] = (box, mid)
            stack.append((lo, mid))
            stack.append((mid, hi))
        self._trees[key] = (order, nodes)
        return self._trees[key]

    def range_box(self, it: Item, rng) -> tuple:
        child = self.local(it.child)
        if it.pattern is None:
            return box_of(it.base, child)
        if 'grid' in it.pattern:
            base = box_of(it.base, child)
            lo, hi = list(base[:3]), list(base[3:])
            for k, row in enumerate(it.pattern['grid']):
                first, last = rng[0][k], rng[1][k] - 1
                for c in range(3):
                    step = float(Fraction(row[c]))
                    a, b = first * step, last * step
                    lo[c] += min(a, b)
                    hi[c] += max(a, b)
            return (*lo, *hi)
        key = (id(it), rng)
        if key in self._range:
            return self._range[key]
        box = None
        if rng[1] - rng[0] > 1:  # the union of the two halves, each cached
            mid = (rng[0] + rng[1]) // 2
            box = _union(self.range_box(it, (rng[0], mid)), self.range_box(it, (mid, rng[1])))
        else:
            box = box_of(it.element(rng[0]), child)
        self._range[key] = box
        return box


def _full(it: Item):
    if it.pattern is None:
        return None
    if 'grid' in it.pattern:
        return (tuple(0 for _ in it.shape()), tuple(it.shape()))
    return (0, it.count)


class _Node:
    """A node of the implicit hierarchy: a leaf, an assembly (its items), an item range, or one item's element
    range, under the world transform ``t`` of the assembly it belongs to."""
    __slots__ = ('kind', 'obj', 't', 'path', 'rng', 'box')

    def __init__(self, kind, obj, t, path, rng, box):
        self.kind, self.obj, self.t, self.path, self.rng, self.box = kind, obj, t, path, rng, box


class Search:
    def __init__(self, index: Index):
        self.index = index

    def node(self, obj, t, path) -> _Node:
        """The node for ``obj`` (a Part or an Assembly) placed by world transform ``t``."""
        if isinstance(obj, Part):
            return _Node('leaf', obj, t, path, None, box_of(t, obj.box))
        order, nodes = self.index.tree(obj)
        return _Node('items', obj, t, path, (0, len(order)), box_of(t, nodes[(0, len(order))][0]))

    def item_node(self, asm: Assembly, it: Item, t, path) -> _Node:
        if isinstance(it.child, Assembly) and it.child.wraps:  # an array that a joint moved
            return self.item_node(it.child, it.child.items[0], compose(t, it.base), path)
        if it.pattern is None:
            return self.node(it.child, compose(t, it.base), path + ((it.index, None),))
        rng = _full(it)
        return _Node('elements', it, t, path, rng, box_of(t, self.index.range_box(it, rng)))

    def children(self, n: _Node) -> list:
        if n.kind == 'items':
            lo, hi = n.rng
            order, nodes = self.index.tree(n.obj)
            if hi - lo == 1:
                return [self.item_node(n.obj, n.obj.items[order[lo]], n.t, n.path)]
            mid = nodes[(lo, hi)][1]
            return [self._items(n, lo, mid), self._items(n, mid, hi)]
        it = n.obj
        if 'grid' in it.pattern:
            lo, hi = n.rng
            sizes = [b - a for a, b in zip(lo, hi)]
            if all(s == 1 for s in sizes):
                e = tuple(lo)
                return [self.node(it.child, compose(n.t, it.element(e)), n.path + ((it.index, e),))]
            k = max(range(len(sizes)), key=lambda i: sizes[i])
            mid = lo[k] + sizes[k] // 2
            a = (lo, tuple(mid if i == k else hi[i] for i in range(len(hi))))
            b = (tuple(mid if i == k else lo[i] for i in range(len(lo))), hi)
            return [self._elements(n, a), self._elements(n, b)]
        lo, hi = n.rng
        if hi - lo == 1:
            return [self.node(it.child, compose(n.t, it.element(lo)), n.path + ((it.index, lo),))]
        mid = (lo + hi) // 2
        return [self._elements(n, (lo, mid)), self._elements(n, (mid, hi))]

    def _items(self, n, lo, hi) -> _Node:
        _, nodes = self.index.tree(n.obj)
        return _Node('items', n.obj, n.t, n.path, (lo, hi), box_of(n.t, nodes[(lo, hi)][0]))

    def _elements(self, n, rng) -> _Node:
        return _Node('elements', n.obj, n.t, n.path, rng, box_of(n.t, self.index.range_box(n.obj, rng)))

    # ------------------------------------------------------------ traversal
    def pairs_within(self, a: _Node, d: float, emit) -> None:
        """Every candidate pair of distinct leaves under ``a``."""
        d = d + PAD
        stack = [('self', a, None)]
        while stack:
            what, x, y = stack.pop()
            if what == 'self':
                if x.kind == 'leaf':
                    continue
                cs = self.children(x)
                for i, c in enumerate(cs):
                    stack.append(('self', c, None))
                    for c2 in cs[i + 1:]:
                        stack.append(('dual', c, c2))
                continue
            self._dual(x, y, d, emit, stack)

    def pairs_between(self, a: _Node, b: _Node, d: float, emit) -> None:
        d = d + PAD
        stack = [('dual', a, b)]
        while stack:
            _, x, y = stack.pop()
            self._dual(x, y, d, emit, stack)

    def _dual(self, x, y, d, emit, stack) -> None:
        if _apart(x.box, y.box, d):
            return
        if x.kind == 'leaf' and y.kind == 'leaf':
            emit(x, y)
            return
        if y.kind == 'leaf' or (x.kind != 'leaf' and _volume(x.box) >= _volume(y.box)):
            for c in self.children(x):
                stack.append(('dual', c, y))
        else:
            for c in self.children(y):
                stack.append(('dual', x, c))


def pose_key(a: _Node, b: _Node):
    """The pose class of a leaf pair: both parts and the exact relative transform, in a canonical direction; None
    when a transform is not exact (the pair is its own class)."""
    return pose_of(a.obj.content_sha256, a.t, b.obj.content_sha256, b.t)


def pose_of(ha, ta, hb, tb):
    if not (is_exact(ta) and is_exact(tb)):
        return None
    ka = (ha, hb, _key(compose(inverse(ta), tb)))
    kb = (hb, ha, _key(compose(inverse(tb), ta)))
    return min(ka, kb)


def single_key(a: _Node, b: _Node) -> tuple:
    """The class of a pair whose relative transform is not exact: the pair itself, its paths in order."""
    p, q = sorted((path_text(a.path), path_text(b.path)))
    return ('single', p, q)


def _key(t) -> tuple:
    r, v = t
    return (tuple(x for row in r for x in row), tuple(v))


def path_text(path) -> str:
    return '/'.join(f'{i}' if e is None else f'{i}:' + (','.join(map(str, e)) if isinstance(e, tuple) else str(e))
                    for i, e in path)


class Collector:
    """Candidate pairs by pose class: key -> {'count', 'example'}; explicit pairs only when ``explicit``."""

    def __init__(self, explicit: bool = False):
        self.classes: dict = {}
        self.pairs = 0
        self.explicit = [] if explicit else None

    def add(self, key, count: int, example, pairs=None) -> None:
        c = self.classes.get(key)
        if c is None:
            self.classes[key] = c = {'count': 0, 'example': example}
        c['count'] += count
        self.pairs += count
        if self.explicit is not None and pairs is not None:
            self.explicit.extend(pairs)

    def leaf_pair(self, x: _Node, y: _Node) -> None:
        key = pose_key(x, y) or single_key(x, y)
        pair = tuple(sorted((path_text(x.path), path_text(y.path))))
        self.add(key, 1, (x, y), [pair] if self.explicit is not None else None)


ONE_BY_ONE = 10_000  # elements of a grid at an odd angle whose pairs are listed one by one, as every pair at an odd angle is


class LatticeSearch(Search):
    """``Search`` that takes the pairs inside a whole grid array from its lattice: element e and e + o are a
    candidate pair exactly when the element box and the same box moved by o's offset meet (all elements share
    one box shape), so each offset o is one pose class (for a part) covering prod(n_k - |o_k|) pairs, found
    without visiting the elements. Pairs inside one element (a placed assembly) are found once and counted for
    every element."""

    def pairs_within(self, a: _Node, d: float, out: Collector) -> None:
        dd = d + PAD
        stack = [('self', a, None)]
        while stack:
            what, x, y = stack.pop()
            if what == 'self':
                if x.kind == 'leaf':
                    continue
                if x.kind == 'elements' and 'grid' in x.obj.pattern and x.rng == _full(x.obj) and \
                        (x.obj.count > ONE_BY_ONE or is_exact(compose(x.t, x.obj.base))):
                    self._lattice(x, d, out)
                    continue
                cs = self.children(x)
                for i, c in enumerate(cs):
                    stack.append(('self', c, None))
                    for c2 in cs[i + 1:]:
                        stack.append(('dual', c, c2))
                continue
            self._dual(x, y, dd, out.leaf_pair, stack)

    def pairs_between(self, a: _Node, b: _Node, d: float, out: Collector) -> None:
        dd = d + PAD
        stack = [('dual', a, b)]
        while stack:
            _, x, y = stack.pop()
            self._dual(x, y, dd, out.leaf_pair, stack)

    def _lattice(self, x: _Node, d: float, out: Collector) -> None:
        from itertools import product
        it = x.obj
        sizes = it.shape()
        rows = [tuple(Fraction(r[c]) for c in range(3)) for r in it.pattern['grid']]
        base_box = box_of(it.base, self.index.local(it.child))
        ext = [base_box[3 + c] - base_box[c] + d + PAD for c in range(3)]
        bounds = _offset_bounds(rows, ext, sizes)
        n_elements = 1
        for m in sizes:
            n_elements *= m
        # pairs inside one element (a placed assembly): the same in every element
        if isinstance(it.child, Assembly):
            inner = Collector(out.explicit is not None)
            self.pairs_within(self.node(it.child, compose(x.t, it.base), ()), d, inner)
            for key, c in inner.classes.items():
                out.add(key, c['count'] * n_elements, c['example'])
            if out.explicit is not None:
                out.explicit.extend(self._expand_inner(x, inner))
        for o in product(*(range(-b, b + 1) for b in bounds)):
            if o <= tuple(0 for _ in o) or any(abs(o[k]) >= sizes[k] for k in range(len(o))):
                continue  # each unordered pair once: o > 0 lexicographically
            off = tuple(sum(o[k] * rows[k][c] for k in range(len(o))) for c in range(3))
            moved = tuple(base_box[c] + float(off[c % 3]) for c in range(6))
            if _apart(base_box, moved, d + PAD):
                continue
            count = 1
            for k, m in enumerate(sizes):
                count *= m - abs(o[k])
            first = tuple(max(0, -o[k]) for k in range(len(o)))
            second = tuple(first[k] + o[k] for k in range(len(o)))
            ta, tb = compose(x.t, it.element(first)), compose(x.t, it.element(second))
            na = self.node(it.child, ta, x.path + ((it.index, first),))
            nb = self.node(it.child, tb, x.path + ((it.index, second),))
            if isinstance(it.child, Part):
                key = pose_key(na, nb) or single_key(na, nb)
                pairs = self._expand(x, o, sizes) if out.explicit is not None else None
                out.add(key, count, (na, nb), pairs)
                continue
            between = Collector(out.explicit is not None)
            self.pairs_between(na, nb, d, between)
            for key, c in between.classes.items():
                out.add(key, c['count'] * count, c['example'])
            if out.explicit is not None:
                out.explicit.extend(self._expand_between(x, o, sizes, between))

    def _expand(self, x, o, sizes) -> list:
        from itertools import product
        it = x.obj
        out = []
        for e in product(*(range(m) for m in sizes)):
            f = tuple(e[k] + o[k] for k in range(len(o)))
            if all(0 <= f[k] < sizes[k] for k in range(len(o))):
                out.append(tuple(sorted((path_text(x.path + ((it.index, e),)), path_text(x.path + ((it.index, f),))))))
        return out

    def _expand_inner(self, x, inner) -> list:  # pragma: no cover - samples use parts as array children
        raise NotImplementedError('explicit pairs inside arrays of assemblies')

    def _expand_between(self, x, o, sizes, between) -> list:  # pragma: no cover - as above
        raise NotImplementedError('explicit pairs inside arrays of assemblies')


def _offset_bounds(rows, ext, sizes) -> list:
    """For each grid row k, a bound b_k with |o_k| <= b_k for every offset whose moved box can meet the box: from
    the rows' pseudo-inverse (A A^T)^-1 A, in exact rationals, when they are independent, else the row's length."""
    n = len(rows)
    a = [[Fraction(r[c]) for c in range(3)] for r in rows]  # n x 3
    g = [[sum(a[i][c] * a[j][c] for c in range(3)) for j in range(n)] for i in range(n)]
    inv = _inverse(g)
    if inv is None:  # dependent rows: no bound tighter than the grid itself
        return [m - 1 for m in sizes]
    pinv = [[sum(inv[k][j] * a[j][c] for j in range(n)) for c in range(3)] for k in range(n)]
    bounds = []
    for k in range(n):
        b = sum(abs(float(pinv[k][c])) * ext[c] for c in range(3))
        bounds.append(min(sizes[k] - 1, int(b) + 1))
    return bounds


def _inverse(m: list):
    """The inverse of a small square matrix of Fractions by Gauss-Jordan, or None when it is singular."""
    n = len(m)
    aug = [list(row) + [Fraction(int(i == j)) for j in range(n)] for i, row in enumerate(m)]
    for col in range(n):
        pivot = next((r for r in range(col, n) if aug[r][col] != 0), None)
        if pivot is None:
            return None
        aug[col], aug[pivot] = aug[pivot], aug[col]
        p = aug[col][col]
        aug[col] = [x / p for x in aug[col]]
        for r in range(n):
            if r != col and aug[r][col] != 0:
                f = aug[r][col]
                aug[r] = [x - f * y for x, y in zip(aug[r], aug[col])]
    return [row[n:] for row in aug]


def find(index: Index, root_node: _Node, check: dict, nodes_by_name: dict, *, explicit: bool = False) -> Collector:
    """The candidate pairs of one check, by pose class (``Collector``)."""
    search = LatticeSearch(index)
    out = Collector(explicit)
    d = float(Fraction(check.get('limit', '0')))
    if check['kind'] == 'no_interference':
        search.pairs_within(root_node, 0.0, out)
    elif len(check['subjects']) == 1:
        search.pairs_within(nodes_by_name[check['subjects'][0]], d, out)
    else:
        search.pairs_between(nodes_by_name[check['subjects'][0]], nodes_by_name[check['subjects'][1]], d, out)
    return out


def brute_force(index: Index, root_node: _Node, check: dict, nodes_by_name: dict) -> list:
    """Every pair of leaves of the check's subjects whose boxes, enlarged by its limit, meet: all pairs tested."""
    from .assembly_tree import leaves
    d = float(Fraction(check.get('limit', '0'))) + PAD

    def leaf_list(node):
        if node.kind == 'leaf':
            return [(path_text(node.path), node.box)]
        out = []
        for c in Search(index).children(node):
            out.extend(leaf_list(c))
        return out
    if check['kind'] == 'no_interference':
        groups = [leaf_list(root_node)]
    else:
        groups = [leaf_list(nodes_by_name[s]) for s in check['subjects']]
    del leaves
    pairs = []
    if len(groups) == 1:
        g = groups[0]
        for i in range(len(g)):
            for j in range(i + 1, len(g)):
                if not _apart(g[i][1], g[j][1], d):
                    pairs.append(tuple(sorted((g[i][0], g[j][0]))))
    else:
        for pa, ba in groups[0]:
            for pb, bb in groups[1]:
                if not _apart(ba, bb, d):
                    pairs.append(tuple(sorted((pa, pb))))
    return pairs


def placement_nodes(index: Index, root) -> dict:
    """name -> node for every place and array of the root assembly (the subjects a check may name)."""
    search = Search(index)
    from .assembly_tree import IDENTITY
    return {it.name: search.item_node(root, it, IDENTITY, ()) for it in root.items}
