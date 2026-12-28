"""Reverie 0.7: whether parts collide while a joint moves (LANGUAGE-0.7.md sections 3 and 4).

One pair at a time, a part that stands and one that moves. The distance between them says how far the joint can go before they
could meet, so the next place to measure is there, and nothing thin in between is missed. Only where they come closer than
``CLOSE`` the places are ``CLOSE`` apart, and the room that they share is measured.

The kernel is a function ``measure(part, part, how the second lies to the first) -> (distance, shared volume)``. Nothing else here knows a
kernel.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import product

from . import assembly_tree as T
from .spatial import path_text

CLOSE = 0.1  # mm (proposed, section 3)
TOL = 1e-6  # mm: at this distance parts touch
OVERLAP = 1e-6  # mm3, as no_interference has it
SHARP = 0.01  # mm of way to which the start of a collision is found (proposed)
ROUGH = 1.0  # mm of way to which its end is found (proposed)
MOST = 200_000  # measurements of one check (proposed)


class TooMuch(Exception):
    """A check that would take more measurements than it may."""


@dataclass
class Leaf:
    path: tuple
    part: str  # content hash
    t: tuple  # where it is, in the frame of the joint with everything on the way to it taken out
    box: tuple  # its box there
    low: float = 0.0  # along the axis
    high: float = 0.0
    near: float = 0.0  # from the line of a hinge
    far: float = 0.0


@dataclass
class Pair:
    still: Leaf
    moving: Leaf
    reach: float  # mm that the joint moves the moving part, where the two can meet, for each radian or mm of its way
    places: list = field(default_factory=list)  # (value, distance, shared volume)
    hits: list = field(default_factory=list)  # (from, to, largest shared volume, where)

    @property
    def proven(self) -> bool:
        return all(d >= CLOSE for _, d, _ in self.places)


def _corners(leaf_t, box) -> list:
    return [T.apply(leaf_t, [box[3 * ((c >> k) & 1) + k] for k in range(3)]) for c in range(8)]


def _ranges(leaf: Leaf, joint: dict, local) -> None:
    """How far the leaf is from the hinge line and where it is along the axis. ``far`` and the ends along the axis are those of the
    corners of its own box, so they are never too small."""
    a = T.AXIS[joint['axis']]
    points = [[float(x) for x in p] for p in _corners(leaf.t, local)]
    leaf.low, leaf.high = min(p[a] for p in points), max(p[a] for p in points)
    if joint['kind'] == 'hinge':
        c = [float(Fraction(x)) for x in joint['through']]
        u, v = (k for k in range(3) if k != a)
        leaf.far = max(math.hypot(p[u] - c[u], p[v] - c[v]) for p in points)
        leaf.near = math.hypot(*(max(leaf.box[k] - c[k], 0.0, c[k] - leaf.box[k + 3]) for k in (u, v)))


def leaves_of(asm, record: dict, joint: dict, values: dict | None = None) -> tuple[list, list]:
    """(what stands, what ``joint`` moves), both in the frame in which the joint turns or slides along its own axis from 0, with every
    other joint at ``values`` or its ``at``. ``asm`` is where its items were placed."""
    joints = {j['name']: j for j in record['joints']}
    zero = {**(values or {}), joint['name']: Fraction(0)}
    moves = T.joint_moves(record, zero)
    above = T.IDENTITY if joint['on'] is None else T.joint_moves({'joints': [*record['joints'], {**joints[joint['on']], 'name': '', 'moves': ['']}]}, zero)['']
    back = T.inverse(above)
    carried = set()
    for j in record['joints']:
        k = j
        while k is not None:
            if k['name'] == joint['name']:
                carried |= set(j['moves'])
                break
            k = joints.get(k['on'])
    still, moving = [], []
    for it in asm.items:
        lead = T.compose(back, moves.get(it.name, T.IDENTITY))
        for e in T._elements(it):
            for path, part, t in T.leaves(it.child, T.compose(lead, it.element(e)), ((it.index, e),)):
                leaf = Leaf(path, part.content_sha256, t, T.box_of(t, part.box))
                _ranges(leaf, joint, part.box)
                (moving if it.name in carried else still).append(leaf)
    return still, moving


def pairs(joint: dict, still: list, moving: list) -> list:
    """The pairs that can meet at all on the way of the joint."""
    out = []
    low, high = (float(Fraction(joint[k])) for k in ('from', 'to'))
    a = T.AXIS[joint['axis']]
    for m in moving:
        if joint['kind'] == 'hinge':
            for s in still:
                if s.low <= m.high + CLOSE and m.low <= s.high + CLOSE and s.near <= m.far + CLOSE and m.near <= s.far + CLOSE:
                    out.append(Pair(s, m, min(s.far, m.far)))
        else:
            swept = [m.box[k] + (low if k == a else 0) for k in range(3)] + [m.box[k + 3] + (high if k == a else 0) for k in range(3)]
            for s in still:
                if all(s.box[k] <= swept[k + 3] + CLOSE and swept[k] <= s.box[k + 3] + CLOSE for k in range(3)):
                    out.append(Pair(s, m, 1.0))
    return out


class Walk:
    """The whole way of one joint. ``step()`` measures once and says whether there is more to do."""

    def __init__(self, asm, record: dict, name: str, measure, *, values: dict | None = None, most: int = MOST):
        self.joint = next(j for j in record['joints'] if j['name'] == name)
        self.low, self.high = (float(Fraction(self.joint[k])) for k in ('from', 'to'))
        self.unit = math.pi / 180 if self.joint['kind'] == 'hinge' else 1.0  # of a value, in rad or mm
        self.measure, self.most, self.count = measure, most, 0
        self.pairs = pairs(self.joint, *leaves_of(asm, record, self.joint, values))
        self._work = self._all()
        self.done = False

    def step(self) -> bool:
        try:
            next(self._work)
        except StopIteration:
            self.done = True
        return not self.done

    def run(self) -> 'Walk':
        while self.step():
            pass
        return self

    def _all(self):
        for pair in self.pairs:
            yield from self._one(pair)

    def _at(self, pair: Pair, value: float) -> tuple:
        """(distance, shared volume) with the joint at ``value``. Far apart, the gap between the boxes will do."""
        here = T.compose(T.joint_transform(self.joint, _nice(value)), pair.moving.t)
        gap = _gap(pair.still.box, T.box_of(here, self.boxes[pair.moving.part])) if self.boxes else 0.0
        if gap > 10 * CLOSE:
            return gap, 0.0
        self.count += 1
        if self.count > self.most:
            raise TooMuch
        return self.measure(pair.still.part, pair.moving.part, T.compose(T.inverse(pair.still.t), here))

    boxes: dict | None = None  # part -> its own box, to save measurements

    def _one(self, pair: Pair):
        unit = max(pair.reach, 1e-9) * self.unit  # mm that the nearest thing can move for one of the value
        value, free = self.low, None
        while True:
            d, shared = self._at(pair, value)
            pair.places.append((value, d, shared))
            yield
            if shared > OVERLAP:
                begin = value
                if free is not None:
                    for begin in self._edge(pair, free, value, SHARP / unit):
                        yield
                most, where, last = shared, value, value
                while last < self.high:  # over to the other side, in larger steps
                    value = min(last + ROUGH / unit, self.high)
                    d, shared = self._at(pair, value)
                    yield
                    if shared <= OVERLAP:
                        break
                    pair.places.append((value, d, shared))
                    last = value
                    if shared > most:
                        most, where = shared, value
                end = last
                pair.hits.append((begin, end, most, where))
                if shared > OVERLAP:
                    return  # it ends inside
                pair.places.append((value, d, shared))
            if value >= self.high:
                return
            free = value
            value = min(value + max(d - TOL, CLOSE) / unit, self.high)

    def _edge(self, pair: Pair, free: float, hit: float, near: float):
        """Halves the way between a place without and one with shared room. The last thing it gives is the start of it."""
        while hit - free > near:
            middle = (free + hit) / 2
            if self._at(pair, middle)[1] > OVERLAP:
                hit = middle
            else:
                free = middle
            yield hit
        yield hit


def _text(x) -> str:
    from engineering.language.assembly import _dec
    return _dec(x)


def _nice(value: float):
    """Exact where it is a whole number, so that a quarter turn is one."""
    return Fraction(round(value)) if value == round(value) else value


def _gap(a, b) -> float:
    return math.sqrt(sum(max(a[k] - b[k + 3], 0.0, b[k] - a[k + 3]) ** 2 for k in range(3)))


def ends(asm, record: dict, names: list, measure, boxes: dict):
    """Every combination of the ends of two or more joints: gives (values, [(path, path, shared volume)]) one by one, for the pairs whose
    boxes meet there and that one of these joints moves against each other."""
    joints = {j['name']: j for j in record['joints']}
    by = {item: j['name'] for j in record['joints'] for item in j['moves']}

    def chain(item) -> frozenset:
        out, name = [], by.get(item)
        while name is not None:
            out.append(name)
            name = joints[name]['on']
        return frozenset(out) & frozenset(names)
    known: dict = {}
    for picked in product(*((joints[n]['from'], joints[n]['to']) for n in names)):
        values = {n: Fraction(v) for n, v in zip(names, picked)}
        moves = T.joint_moves(record, values)
        found = []
        for it in asm.items:
            m = moves.get(it.name, T.IDENTITY)
            for e in T._elements(it):
                for path, part, t in T.leaves(it.child, T.compose(m, it.element(e)), ((it.index, e),)):
                    found.append((chain(it.name), path, part.content_sha256, t, T.box_of(t, boxes[part.content_sha256])))
        found.sort(key=lambda f: f[4][0])
        hits, open_ = [], []
        for f in found:
            open_ = [o for o in open_ if o[4][3] >= f[4][0]]
            for o in open_:
                if o[0] == f[0] or any(o[4][k + 3] < f[4][k] or f[4][k + 3] < o[4][k] for k in (1, 2)):
                    continue
                rel = T.compose(T.inverse(o[3]), f[3])
                key = (o[2], f[2], tuple(round(float(x), 9) for row in rel[0] for x in row), tuple(round(float(x), 9) for x in rel[1]))
                if key not in known:
                    known[key] = measure(o[2], f[2], rel)
                    yield None
                hits.append((o[1], f[1], known[key][1]))
            open_.append(f)
        yield values, hits


def check(asm, record: dict, asked: dict, measure, boxes: dict, *, most: int = MOST):
    """One ``check moves`` as a generator: it gives None after each measurement and the finished result last."""
    result = {'id': asked['id'], 'kind': 'moves', 'text': asked['text'], 'state': 'passed', 'joints': [], 'ends': []}
    left = most
    try:
        for name in asked['joints']:
            walk = Walk(asm, record, name, measure, most=left)
            walk.boxes = boxes
            while walk.step():
                yield None
            left -= walk.count
            result['joints'].append(outcome(walk))
        if len(asked['joints']) > 1:
            for found in ends(asm, record, asked['joints'], measure, boxes):
                if found is None:
                    left -= 1
                    if left < 0:
                        raise TooMuch
                    yield None
                else:
                    values, hits = found
                    result['ends'].append({'values': {n: _text(v) for n, v in values.items()},
                                           'pairs': [[*sorted((path_text(a), path_text(b))), v] for a, b, v in hits]})
    except TooMuch:
        yield not_evaluated(asked, f'it needs more than {most:,} measurements')
        return
    if any(j['hits'] for j in result['joints']) or any(v > OVERLAP for e in result['ends'] for _, _, v in e['pairs']):
        result['state'] = 'failed'
    yield result


def not_evaluated(asked: dict, why: str) -> dict:
    return {'id': asked['id'], 'kind': 'moves', 'text': asked['text'], 'state': 'not_evaluated', 'why': why, 'joints': [], 'ends': []}


def outcome(walk: Walk) -> dict:
    """What a walk found, as plain data, with every place that was measured so that someone else can go over it."""
    nearest = min(((d, v, p) for p in walk.pairs for v, d, _ in p.places), default=None, key=lambda x: x[0])
    text = lambda p: [path_text(p.still.path), path_text(p.moving.path)]  # noqa: E731
    return {'name': walk.joint['name'], 'kind': walk.joint['kind'], 'from': walk.joint['from'], 'to': walk.joint['to'],
            'measurements': walk.count, 'proven': all(p.proven for p in walk.pairs),
            'nearest': None if nearest is None else {'distance': nearest[0], 'at': nearest[1], 'pair': text(nearest[2])},
            'hits': [{'pair': text(p), 'from': a, 'to': b, 'volume': v, 'at': w} for p in walk.pairs for a, b, v, w in p.hits],
            'pairs': [{'pair': text(p), 'parts': [p.still.part, p.moving.part], 'reach': p.reach, 'places': [list(x) for x in p.places]} for p in walk.pairs]}
