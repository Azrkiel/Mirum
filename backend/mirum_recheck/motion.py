"""Reverie 0.7: the rechecker's own look at joints and at ``check moves`` (LANGUAGE-0.7.md section 5).

Standard library only. The distances and volumes that the kernel measured are trusted. That nothing was left out between them is not: from
the measured boxes this works out which parts a joint moves, which pairs can meet on its way and how far the way may go on
after a measurement, and then goes over the places that the certificate lists.
"""
from __future__ import annotations

import math
from fractions import Fraction

from .sweep import _AXIS, _IDENT, _axis_turn, _elements, _inv, _items, _mul, _num, _world_box, leaves, path_text

CLOSE = 0.1  # mm
TOL = 1e-6  # mm
OVERLAP = 1e-6  # mm3
ROUGH = 1.0  # mm of way inside a collision
SLACK = 1e-6  # of rounding, relative to a step and in mm between boxes
NOWHERE = (_IDENT, (0, 0, 0))


def turned(joint: dict, value):
    """The motion of one joint: to the hinge line, around it, and back."""
    a = _AXIS[joint['axis']]
    if joint['kind'] == 'slide':
        return _IDENT, tuple(_num(value) if k == a else 0 for k in range(3))
    line = tuple(_num(Fraction(x)) for x in joint['through'])
    r = _axis_turn(joint['axis'], value)
    return _mul((_IDENT, line), _mul((r, (0, 0, 0)), (_IDENT, tuple(-x for x in line))))


def frames(rec: dict, values: dict | None = None) -> dict:
    """item name -> what the joints of a record do to it, each at its ``at`` or at ``values``."""
    by = {j['name']: j for j in rec.get('joints', ())}
    out = {}
    for j in by.values():
        whole, k = None, j
        while k is not None:  # from the item outwards
            m = turned(k, (values or {}).get(k['name'], Fraction(k['at'])))
            whole = m if whole is None else _mul(m, whole)
            k = by.get(k['on'])
        for item in j['moves']:
            out[item] = whole
    return out


def _above(rec: dict, name: str) -> list:
    """The joint and every joint that it rides on, itself first."""
    by = {j['name']: j for j in rec['joints']}
    out = []
    while name is not None:
        out.append(name)
        name = by[name]['on']
    return out


def _parts(records: dict, root: str, values: dict | None) -> list:
    """(names of the joints that move it, path, part, transform) of every leaf."""
    rec = records[root]
    child = {c['name']: c['content_sha256'] for c in rec['children']}
    where, moved = frames(rec, values), {i: _above(rec, j['name']) for j in rec['joints'] for i in j['moves']}
    out = []
    for k, item in enumerate(_items(rec)):
        for e, t in _elements(item):
            for path, h, at in leaves(records, child[item['child']], _mul(where.get(item['name'], NOWHERE), t), ((k, e),)):
                out.append((moved.get(item['name'], []), path_text(path), h, at))
    return out


def _gap(a, b) -> float:
    return math.sqrt(sum(max(a[c] - b[c + 3], b[c] - a[c + 3], 0.0) ** 2 for c in range(3)))


class Way:
    """One joint, seen in the frame in which it turns or slides about its own axis."""

    def __init__(self, records: dict, root: str, name: str, boxes: dict):
        rec = records[root]
        self.joint = next(j for j in rec['joints'] if j['name'] == name)
        self.boxes = boxes
        self.low, self.high = float(Fraction(self.joint['from'])), float(Fraction(self.joint['to']))
        chain = _above(rec, name)
        lead = NOWHERE
        for n in chain[1:]:
            j = next(x for x in rec['joints'] if x['name'] == n)
            lead = _mul(turned(j, Fraction(j['at'])), lead)
        back = _inv(lead)
        self.parts = {path: (name in above, h, _mul(back, t)) for above, path, h, t in _parts(records, root, {name: Fraction(0)})}
        self.about = {path: self._about(h, t) for path, (_, h, t) in self.parts.items()}

    def _about(self, h, t) -> tuple:
        """(box, lowest and highest along the axis, largest distance from the line)"""
        box, a = self.boxes[h], _AXIS[self.joint['axis']]
        world = _world_box(t, box)
        if self.joint['kind'] == 'slide':
            return world, world[a], world[a + 3], 0.0
        line = [float(Fraction(x)) for x in self.joint['through']]
        far, along = 0.0, []
        for corner in range(8):
            p = [float(t[1][r]) + sum(float(t[0][r][c]) * box[c + 3 * (corner >> c & 1)] for c in range(3)) for r in range(3)]
            along.append(p[a])
            far = max(far, math.sqrt(sum((p[c] - line[c]) ** 2 for c in range(3) if c != a)))
        return world, min(along), max(along), far

    def _near(self, path) -> float:
        a, box = _AXIS[self.joint['axis']], self.about[path][0]
        line = [float(Fraction(x)) for x in self.joint['through']]
        return math.sqrt(sum(max(box[c] - line[c], line[c] - box[c + 3], 0.0) ** 2 for c in range(3) if c != a))

    def can_meet(self) -> set:
        """Every pair (what stands, what moves) that could touch somewhere on the way."""
        out, room = set(), CLOSE - SLACK
        a = _AXIS[self.joint['axis']]
        still = [p for p, (moves, *_) in self.parts.items() if not moves]
        for m in (p for p, (moves, *_) in self.parts.items() if moves):
            box, low, high, far = self.about[m]
            if self.joint['kind'] == 'hinge':
                near = self._near(m)
                for s in still:
                    _, l2, h2, f2 = self.about[s]
                    if max(low, l2) - min(high, h2) <= room and self._near(s) - far <= room and near - f2 <= room:
                        out.add((s, m))
            else:
                swept = list(box)
                swept[a] += self.low
                swept[a + 3] += self.high
                out |= {(s, m) for s in still if all(max(swept[c], self.about[s][0][c]) - min(swept[c + 3], self.about[s][0][c + 3]) <= room
                                                     for c in range(3))}
        return out

    def step(self, still: str, moving: str, distance: float, shared: float) -> float:
        """How far the joint may go on, as a value, after a place with this distance and shared volume."""
        if self.joint['kind'] == 'hinge':
            each = math.radians(1) * max(min(self.about[still][3], self.about[moving][3]), 1e-9)
        else:
            each = 1.0
        return (ROUGH if shared > OVERLAP else max(distance, CLOSE)) / each * (1 + SLACK) + 1e-9

    def gap(self, still: str, moving: str, value: float) -> float:
        """Between the boxes of the two with the joint at ``value``: no distance between the parts is smaller."""
        (_, _, ts), (_, h, tm) = self.parts[still], self.parts[moving]
        return _gap(self.about[still][0], _world_box(_mul(turned(self.joint, value), tm), self.boxes[h]))


def recheck_way(records: dict, root: str, name: str, row: dict, boxes: dict) -> tuple[list, bool]:
    """(what is wrong with what the certificate says about one joint, whether something collides on its way)."""
    way, wrong = Way(records, root, name, boxes), []
    said = {'name': way.joint['name'], 'kind': way.joint['kind'], 'from': way.joint['from'], 'to': way.joint['to']}
    if {k: row.get(k) for k in said} != said:
        wrong.append(('joint', said, {k: row.get(k) for k in said}))
    seen, hits, nearest, proven = set(), [], None, True
    for p in row['pairs']:
        still, moving = p['pair']
        if still not in way.parts or moving not in way.parts or way.parts[still][0] or not way.parts[moving][0] \
                or p['parts'] != [way.parts[still][1], way.parts[moving][1]] or (still, moving) in seen:
            wrong.append(('pair', 'one part that stands and one that moves', p['pair']))
            continue
        seen.add((still, moving))
        places = p['places']
        if not places or places[0][0] != way.low or places[-1][0] != way.high:
            wrong.append(('way', [way.low, way.high], [places[0][0], places[-1][0]] if places else []))
            continue
        run = None
        for k, (value, d, shared) in enumerate(places):
            if k and not 0 < value - places[k - 1][0] <= way.step(still, moving, *places[k - 1][1:]):
                wrong.append(('step', places[k - 1], [value, p['pair']]))
            if not (d >= 0 and shared >= -OVERLAP and (shared <= OVERLAP or d <= TOL)) or way.gap(still, moving, value) > d + SLACK:
                wrong.append(('distance', p['pair'], [value, d, shared]))
            proven = proven and d >= CLOSE
            if nearest is None or d < nearest[0]:
                nearest = (d, value, p['pair'])
            if shared <= OVERLAP:
                run = None
            elif run is None:
                run = [p['pair'], places[k - 1][0] if k else value, value, value, shared, value]
                hits.append(run)
            else:
                run[3] = value
                if shared > run[4]:
                    run[4:] = shared, value
    if missing := sorted(way.can_meet() - seen):
        wrong.append(('missing pair', missing[0], len(missing)))
    listed = row['hits']
    if len(listed) != len(hits) or any(a['pair'] != b[0] or not b[1] <= a['from'] <= b[2] or [a['to'], a['volume'], a['at']] != b[3:]
                                       for a, b in zip(listed, hits)):
        wrong.append(('hits', [[*h] for h in hits[:3]], listed[:3]))
    mine = None if nearest is None else {'distance': nearest[0], 'at': nearest[1], 'pair': nearest[2]}
    if row['nearest'] != mine:
        wrong.append(('nearest', mine, row['nearest']))
    if row['proven'] is not proven:
        wrong.append(('proven', proven, row['proven']))
    return wrong, bool(hits)


def recheck_ends(records: dict, root: str, names: list, rows: list, boxes: dict) -> tuple[list, bool]:
    """The same for the combinations of the ends of several joints."""
    rec = records[root]
    by = {j['name']: j for j in rec['joints']}
    wanted: list = [{}] if len(names) > 1 else []
    for n in names:
        wanted = [{**w, n: end} for w in wanted for end in (by[n]['from'], by[n]['to'])]
    if [r['values'] for r in rows] != wanted:
        return [('ends', wanted, [r['values'] for r in rows])], False
    wrong, collides = [], False
    for r in rows:
        parts = [(frozenset(above) & frozenset(names), path, _world_box(t, boxes[h]))
                 for above, path, h, t in _parts(records, root, {n: Fraction(v) for n, v in r['values'].items()})]
        listed = {(a, b) for a, b, _ in r['pairs']}
        for i, (ja, pa, ba) in enumerate(parts):
            for jb, pb, bb in parts[i + 1:]:
                if ja != jb and tuple(sorted((pa, pb))) not in listed and all(max(ba[c], bb[c]) - min(ba[c + 3], bb[c + 3]) < -SLACK for c in range(3)):
                    wrong.append(('missing pair at the ends', r['values'], [pa, pb]))
        collides = collides or any(v > OVERLAP for *_, v in r['pairs'])
    return wrong, collides


def recheck_moves(records: dict, root: str, check: dict, row: dict, boxes: dict) -> list:
    """The differences between a ``check moves`` of a certificate and this look at it, as ``sweep.recheck_checks`` writes them."""
    def problem(what, mine, theirs):
        return {'path': f"checks.{check['id']}.{what}", 'rechecker': mine, 'compiler': theirs}
    if row['state'] == 'not_evaluated':  # it claims nothing
        return []
    if [j['name'] for j in row['joints']] != check['joints']:
        return [problem('joints', check['joints'], [j['name'] for j in row['joints']])]
    wrong, collides = recheck_ends(records, root, check['joints'], row['ends'], boxes)
    for j in row['joints']:
        w, c = recheck_way(records, root, j['name'], j, boxes)
        wrong += [(f'{j["name"]}.{what}', *rest) for what, *rest in w]
        collides = collides or c
    state = 'failed' if collides else 'passed'
    if state != row['state']:
        wrong.append(('state', state, row['state']))
    return [problem(*w) for w in wrong]
