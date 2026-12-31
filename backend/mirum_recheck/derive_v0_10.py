"""The steps of Reverie 0.10 (LANGUAGE-0.10.md sections 2 to 6), derived again for the rechecker. Written apart from the compiler's
own code: crossings by a sweep over sorted ends, bends by the law of cosines. Standard library only."""
from __future__ import annotations

import math
from bisect import insort
from fractions import Fraction

from .derive import (AXIS_DIR, FRAMES, KIND_FIELDS, STEP_KINDS, Derivation, Entity, Sketch, _no, outline_points, quantity_ir, ref_ir, text_ir)
from .exact import circle_centre, closed_segments_meet, exact_quantity, orient, to_float
from .kinds import kinds as kinds_of

MOST = 1000


def reach(sk: Sketch, k: int) -> tuple:
    """The ends of a profile along its coordinate ``k`` (an arc with its bulge, a free curve with its points)."""
    values = [float(p[k]) for p in outline_points(sk)]
    for tag, a, b, mid, _ in sk.segments:
        if tag != 'arc':
            continue
        c = circle_centre(a, mid, b)
        r = math.sqrt(float((a[0] - c[0]) ** 2 + (a[1] - c[1]) ** 2))
        side = orient(a, b, mid)
        for sign in (1, -1):
            tip = [float(c[0]), float(c[1])]
            tip[k] += sign * r
            # on the arc when it is on the same side of the chord as the middle point
            if (float(b[0] - a[0]) * (tip[1] - float(a[1])) - float(b[1] - a[1]) * (tip[0] - float(a[0]))) * (1 if side > 0 else -1) >= 0:
                values.append(tip[k])
    return min(values), max(values)


class DerivationV0_10(Derivation):
    most_work = 10_000_000

    @staticmethod
    def solver_work(rows, n) -> int:
        given: dict = {}
        for variables, _, _ in rows:
            newest = max(variables)
            given[newest // 2] = given.get(newest // 2, 0) | (1 << newest % 2 if not given.get(newest // 2, 0) >> newest % 2 & 1 else 4)
        return 10 + 10 * n + (2 * sum(given.get(p, 0) != 3 for p in range(n))) ** 3

    step_kinds = (*STEP_KINDS, 'move', 'coil', 'pipe', 'group')
    kind_fields = {**KIND_FIELDS, 'move': ('target', 'turn', 'by'), 'coil': ('profile', 'axis', 'pitch', 'turns', 'hand'),
                   'pipe': ('points', 'bend', 'radius', 'hole'), 'group': ('solids',)}
    most_instances = MOST

    def registry(self) -> str:
        return 'mirum_operation_registry_v0_11'

    def operation_version(self, kind: str) -> str:
        return '0.10.0' if kind in ('sketch', 'boolean', 'pattern', 'move', 'coil', 'pipe', 'group') else '0.2.0'

    # ------------------------------------------------------------ free curves
    def curve_points(self, e, least: int) -> list:
        rest = e['items'][1:]
        if len(rest) < least or len(rest) > 255:
            raise _no('MEL-C016', e['span'], 'too few or too many points')
        out = []
        for p in rest:
            if p['kind'] != 'list' or len(p['items']) != 2:
                raise _no('MEL-C016', p['span'], 'a point is [u, v]')
            out.append(tuple(self.exact_coordinate(x) for x in p['items']))
        self.charge(10 * len(out), e['span'])
        return out

    def loop(self, entries, plane, offset):
        if len(entries) > 1:
            raise _no('MEL-C016', entries[1]['span'], 'a loop is the only entry')
        pts = self.curve_points(entries[0], 4)
        if pts[-1] == pts[0]:
            raise _no('MEL-C016', entries[0]['items'][-1]['span'], 'the first point again')
        piece = ('loop', pts[0], pts[0], pts[1:], 0)
        self.uncrossed([piece], entries)
        vals = [text_ir('loop')]
        for p in pts:
            vals += [quantity_ir('length', to_float(p[0])), quantity_ir('length', to_float(p[1]))]
        return Sketch(plane, offset, 'loop', pts, [piece]), [{'kind': 'list', 'items': vals}]

    def uncrossed(self, pieces, entries) -> None:
        rows = []
        for tag, a, b, mid, idx in pieces:
            if tag == 'arc':
                continue
            chain = [a, *(mid or ()), b]
            for p, q in zip(chain, chain[1:]):
                if p == q:
                    raise _no('MEL-C016', entries[idx]['span'], 'the same point twice')
                rows.append((p, q, idx))
        events = sorted([(min(p[0], q[0]), 0, k) for k, (p, q, _) in enumerate(rows)] + [(max(p[0], q[0]), 1, k) for k, (p, q, _) in enumerate(rows)])
        alive: list = []  # (lowest v, row), sorted
        for _, leaving, k in events:
            p, q, idx = rows[k]
            low, high = min(p[1], q[1]), max(p[1], q[1])
            if leaving:
                alive.remove((low, k))
                continue
            for other_low, j in alive:
                if other_low > high:
                    break
                r, s, jdx = rows[j]
                if max(r[1], s[1]) < low or not self.clash(p, q, r, s):
                    continue
                raise _no('MEL-C016', entries[max(idx, jdx)]['span'], 'the outline crosses itself')
            insort(alive, (low, k))

    @staticmethod
    def clash(p, q, r, s) -> bool:
        common = {p, q} & {r, s}
        if not common:
            return closed_segments_meet(p, q, r, s)
        if len(common) == 2:
            return True
        at = common.pop()
        x, y = (q if p == at else p), (s if r == at else r)
        return orient(at, x, y) == 0 and (x[0] - at[0]) * (y[0] - at[0]) + (x[1] - at[1]) * (y[1] - at[1]) > 0

    def kind_sweep(self, item, fields):
        _, path = self.sketch_input(fields, 'path', 'sketch_open')
        if any(pc[0] == 'curve' for pc in path.segments):
            raise _no('MEL-C017', fields['path']['span'], 'a free curve as a path')
        return super().kind_sweep(item, fields)

    def kind_loft(self, item, fields):
        args, names, ent = super().kind_loft(item, fields)
        if args['mode']['text'] == 'fair' and any(pc[0] in ('curve', 'loop') for n in names for pc in self.env[n].sketch.segments):
            raise _no('MEL-C017', fields['mode']['span'], 'a fair loft of free curves')
        return args, names, ent

    # ------------------------------------------------------------ sets
    def taken_input(self, v, field_code='MEL-C009') -> str:
        """The solid or set that a reference names, taken away by this step."""
        if v['kind'] != 'ref':
            raise _no(field_code, v['span'], 'must reference a solid')
        step, sel, sp = self.target(v)
        if sel is not None or self.env[step].makes not in ('solid', 'solid_set'):
            raise _no('MEL-C007', sp, 'not a solid or a set')
        body = self.body_named(v)
        if body in self.taken:
            raise _no('MEL-C022', sp, 'solid already moved')
        self.taken[body] = self.at
        return step

    def solid_input(self, fields, name, sets_ok=False, kind=None):
        if kind in ('pattern', 'move'):
            return self.taken_input(self.val(fields, name))
        return super().solid_input(fields, name, sets_ok, kind)

    def kind_group(self, item, fields):
        v = self.val(fields, 'solids')
        if v['kind'] != 'list' or len(v['items']) < 2:
            raise _no('MEL-C009', v['span'], 'two or more solids')
        steps = [self.taken_input(x) for x in v['items']]
        bodies = sum(self.env[s].bodies for s in steps)
        if bodies > MOST:
            raise _no('MEL-R002', v['span'], 'a set of too many solids')
        self.charge(10 * bodies, item['span'])
        return {'solids': {'kind': 'list', 'items': [ref_ir(s) for s in steps]}}, steps, Entity('step', makes='solid_set', bodies=bodies)

    def kind_pattern(self, item, fields):
        target = self.solid_input(fields, 'target', kind='pattern')
        how = self.choice(self.val(fields, 'arrangement'), 'arrangement')
        cv = self.val(fields, 'count')
        count = self.measure_literal(cv, 'dimensionless')
        if count != int(count) or count < 2 or count > MOST:
            raise _no('MEL-C012', cv['span'], 'count')
        self.oblige(f"{item['name']}.count", fields['count']['span'], count, '1', 'int[2,1000]')
        bodies = int(count) * self.env[target].bodies
        self.instances += bodies
        if self.instances > MOST:
            raise _no('MEL-R002', cv['span'], 'too many solids from patterns')
        args = {'target': ref_ir(target), 'arrangement': text_ir(how), 'count': quantity_ir('dimensionless', count)}
        if how == 'linear':
            args['direction'] = text_ir(self.choice(self.val(fields, 'direction'), 'axis'))
            args['spacing'] = quantity_ir('length', self.positive(self.val(fields, 'spacing'), 'length', f"{item['name']}.spacing",
                                                                  fields['spacing']['span']))
        else:
            args['axis'] = text_ir(self.choice(self.val(fields, 'axis'), 'axis'))
            sv = self.val(fields, 'step')
            step = self.measure_literal(sv, 'angle')
            if step <= 0 or (Fraction(step) * int(count) - 360) * 10 ** 9 > 1:
                raise _no('MEL-C012', sv['span'], 'more than once around')
            self.oblige(f"{item['name']}.step", fields['step']['span'], step, 'deg', f'once:{int(count)}')
            args['step'] = quantity_ir('angle', step)
        self.charge(1000 * bodies, item['span'])
        return args, [target], Entity('step', makes='solid_set', bodies=bodies)

    # ------------------------------------------------------------ the new steps
    def three(self, v) -> tuple:
        if v['kind'] != 'list' or len(v['items']) != 3:
            raise _no('MEL-C009', v['span'], 'three lengths')
        out = []
        for x in v['items']:
            self.measure_literal(x, 'length')
            out.append(exact_quantity(x['number'], x['unit'])[1])
        return tuple(out)

    def kind_move(self, item, fields):
        target = self.solid_input(fields, 'target', kind='move')
        v = self.val(fields, 'turn')
        if v['kind'] != 'list' or len(v['items']) > 3:
            raise _no('MEL-C009', v['span'], 'up to three rotations')
        turns = []
        for e in v['items']:
            if e['kind'] != 'list' or len(e['items']) != 2 or e['items'][0]['kind'] != 'string' or e['items'][0]['value'] not in AXIS_DIR:
                raise _no('MEL-C009', e['span'], 'a rotation is [axis, angle]')
            turns.append((e['items'][0]['value'], self.measure_literal(e['items'][1], 'angle')))
        by = self.three(self.val(fields, 'by'))
        if by == (0, 0, 0) and not any(math.fmod(a, 360) for _, a in turns):
            raise _no('MEL-C012', item['name_span'], 'nothing changes')
        src = self.env[target]
        self.charge(100 * src.bodies, item['span'])
        args = {'target': ref_ir(target), 'by': {'kind': 'list', 'items': [quantity_ir('length', to_float(x)) for x in by]},
                'turn': {'kind': 'list', 'items': [{'kind': 'list', 'items': [text_ir(a), quantity_ir('angle', x)]} for a, x in turns]}}
        kd = src.kinds
        if src.part is not None:
            kd = {n: e['geometry'] for n, e in src.part['exports'].items() if e['kind'] == 'selector' and 'geometry' in e}
        kd = {n: shifted(k, turns, by) for n, k in (kd or {}).items()}
        return args, [target], Entity('step', makes=src.makes, sketch=src.sketch, bodies=src.bodies, kinds=kd,
                                      selectors={n: k for n, k in src.selectors.items() if n in kd})

    def kind_coil(self, item, fields):
        name, sk = self.sketch_input(fields, 'profile', 'sketch_closed')
        axis = self.choice(self.val(fields, 'axis'), 'axis')
        pitch = self.positive(self.val(fields, 'pitch'), 'length', f"{item['name']}.pitch", fields['pitch']['span'])
        tv = self.val(fields, 'turns')
        turns = self.measure_literal(tv, 'dimensionless')
        if turns <= 0 or turns > 200:
            raise _no('MEL-C012', tv['span'], 'turns')
        self.oblige(f"{item['name']}.turns", fields['turns']['span'], turns, '1', 'gt0')
        hv = self.val(fields, 'hand')
        hand = self.text(hv)
        if hand not in ('left', 'right'):
            raise _no('MEL-C013', hv['span'], 'hand')
        u_ax, v_ax, _ = FRAMES[sk.plane]
        if sk.offset != 0 or AXIS_DIR[axis] not in (u_ax, v_ax):
            raise _no('MEL-C017', fields['axis']['span'], 'axis outside the plane of the profile')
        along = 0 if AXIS_DIR[axis] == u_ax else 1
        low, high = reach(sk, 1 - along)
        if low * high <= 0:
            raise _no('MEL-C017', fields['profile']['span'], 'the profile reaches the axis')
        low, high = reach(sk, along)
        if turns > 1 and high - low >= pitch:
            raise _no('MEL-C017', fields['pitch']['span'], 'turns that run into each other')
        self.charge(1000 + 500 * -(-turns // 1), item['span'])
        self.work = int(self.work)
        return ({'profile': ref_ir(name), 'axis': text_ir(axis), 'pitch': quantity_ir('length', pitch),
                 'turns': quantity_ir('dimensionless', turns), 'hand': text_ir(hand)}, [name],
                Entity('step', makes='solid', selectors={'start_cap': 'face', 'end_cap': 'face'}, kinds=kinds_of('coil', None)))

    def kind_pipe(self, item, fields):
        v = self.val(fields, 'points')
        if v['kind'] != 'list' or len(v['items']) < 2 or len(v['items']) > 100:
            raise _no('MEL-C009', v['span'], '2 to 100 points')
        exact = [self.three(p) for p in v['items']]
        for k in range(1, len(exact)):
            if exact[k] == exact[k - 1]:
                raise _no('MEL-C017', v['items'][k]['span'], 'the same point twice')
        bend = self.positive(self.val(fields, 'bend'), 'length', f"{item['name']}.bend", fields['bend']['span'])
        radius = self.positive(self.val(fields, 'radius'), 'length', f"{item['name']}.radius", fields['radius']['span'])
        hv = self.val(fields, 'hole')
        hole = self.measure_literal(hv, 'length')
        if hole < 0 or hole >= radius:
            raise _no('MEL-C012', hv['span'], 'hole')
        self.oblige(f"{item['name']}.hole", fields['hole']['span'], hole, 'mm', 'nonnegative')
        if not bend > radius:
            raise _no('MEL-C012', fields['bend']['span'], 'bend')
        pts = [[to_float(x) for x in p] for p in exact]
        need = [0.0] * len(pts)
        for k in range(1, len(pts) - 1):
            into = [b - a for a, b in zip(pts[k - 1], pts[k])]
            on = [b - a for a, b in zip(pts[k], pts[k + 1])]
            li, lo = math.dist(pts[k - 1], pts[k]), math.dist(pts[k], pts[k + 1])
            unit_i, unit_o = [x / li for x in into], [x / lo for x in on]
            half = math.atan2(math.dist(unit_i, unit_o), math.hypot(*(a + b for a, b in zip(unit_i, unit_o))))  # of the angle that it turns
            if math.degrees(2 * half) > 179.9:
                raise _no('MEL-C017', v['items'][k]['span'], 'back into itself')
            need[k] = 0.0 if math.degrees(2 * half) < 0.001 else bend * math.tan(half)
        for k in range(1, len(pts)):
            if need[k - 1] + need[k] > math.dist(pts[k - 1], pts[k]) + 1e-9:
                raise _no('MEL-C017', v['items'][k]['span'], 'no room for the bends')
        self.charge(1000 + 100 * len(pts), item['span'])
        return ({'points': {'kind': 'list', 'items': [{'kind': 'list', 'items': [quantity_ir('length', x) for x in p]} for p in pts]},
                 'bend': quantity_ir('length', bend), 'radius': quantity_ir('length', radius), 'hole': quantity_ir('length', hole)}, [],
                Entity('step', makes='solid', selectors={'start_cap': 'face', 'end_cap': 'face'}, kinds=kinds_of('pipe', None)))


def quarter(p, axis: str, quarters: int) -> tuple:
    x, y, z = p
    for _ in range(quarters % 4):
        x, y, z = {'X': (x, -z, y), 'Y': (z, y, -x), 'Z': (-y, x, z)}[axis]
    return x, y, z


def shifted(entry: dict, turns: list, by: tuple) -> dict:
    """A kind after a move, in the interface form. Its exact plane survives quarter turns only."""
    if 'members' in entry:
        return {'members': [shifted(m, turns, by) for m in entry['members']]}
    if 'plane' not in entry:
        return entry
    if any(a % 90 for _, a in turns):
        return {k: v for k, v in entry.items() if k != 'plane'}
    point, normal = (tuple(Fraction(c) for c in entry['plane'][k]) for k in ('point', 'normal'))
    for axis, angle in turns:
        point, normal = quarter(point, axis, int(angle / 90)), quarter(normal, axis, int(angle / 90))
    return {**entry, 'plane': {'point': [a + b for a, b in zip(point, by)], 'normal': list(normal)}}
