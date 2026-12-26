"""Reverie 0.5 (U3) assemblies, derived again from the source map (LANGUAGE-0.5.md sections 3 to 9), standard library
only. Rotations are kept as signed permutations (``perm``, ``signs``: row i has ``signs[i]`` in column
``perm[i]``), composed by index arithmetic, not by matrix products; the orientation number is the rank of the
matrix's rows, largest first, among the 24 rotations, as the spec numbers them.
"""
from __future__ import annotations

import hashlib
import json
from fractions import Fraction

from .derive import Derivation, _decimal, _no

RECORD_VERSION = 'mirum_assembly_ir_v0_1'
RECORD_VERSION_V0_7 = 'mirum_assembly_ir_v0_2'  # with joints
MAX_ARRAY = 1_000_000
MAX_LEAVES = 100_000_000
AXES = ('X', 'Y', 'Z')
LENGTH, ANGLE, PLAIN = (1, 0, 0, 0, 0), (0, 0, 0, 0, 1), (0, 0, 0, 0, 0)


def _rows(perm, signs) -> tuple:
    return tuple(tuple(signs[i] if j == perm[i] else 0 for j in range(3)) for i in range(3))


def _parity(perm) -> int:
    inv = sum(1 for i in range(3) for j in range(i + 1, 3) if perm[i] > perm[j])
    return -1 if inv % 2 else 1


_PERMS = [(0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0)]
_SIGNS = [(a, b, c) for a in (1, -1) for b in (1, -1) for c in (1, -1)]
_ALL = [(p, s) for p in _PERMS for s in _SIGNS
        if _parity(p) * s[0] * s[1] * s[2] == 1]
_RANK = {_rows(p, s): k for k, (p, s) in enumerate(sorted(_ALL, key=lambda ps: _rows(*ps), reverse=True))}
IDENTITY = ((0, 1, 2), (1, 1, 1))


def _turn90(axis: str, k: int):
    """A quarter-turn rotation about a world axis as (perm, signs): (x, y, z) -> rows."""
    a = AXES.index(axis)
    i, j = (a + 1) % 3, (a + 2) % 3
    perm, signs = [0, 1, 2], [1, 1, 1]
    for _ in range(k % 4):  # one quarter turn: new_i = -old_j, new_j = old_i
        perm[i], perm[j] = perm[j], perm[i]
        signs[i], signs[j] = -signs[j], signs[i]
    return tuple(perm), tuple(signs)


def _then(first, second):
    """second after first."""
    (p1, s1), (p2, s2) = first, second
    return tuple(p1[p2[i]] for i in range(3)), tuple(s2[i] * s1[p2[i]] for i in range(3))


def _act(rot, x) -> tuple:
    perm, signs = rot
    return tuple(signs[i] * x[perm[i]] for i in range(3))


class AssemblyDerivation:
    def __init__(self, smap: dict, imports: dict | None):
        self.smap = smap
        self.values = Derivation(smap, imports)  # lets and 0.3 arithmetic
        self.imports = imports or {}
        self.children: dict = {}
        self.order: list = []
        self.placed: dict = {}
        self.exports: list = []
        self.internal: list = []
        self.checks: list = []
        self.obligations: list = []
        self.leaves = 0
        self.work = 0
        self.joints: list = []  # 0.7: (its record, the item that it rides on, whether that was said, its source)
        self.driver: dict = {}  # item -> the joint that names it, and later the one that moves it

    def charge(self, sp):
        self.values.charge(10, sp)

    def exact(self, v, dims, sp=None) -> Fraction:
        d, lo, hi, _ = self.values.compute(v)
        if tuple(d) != dims:
            raise _no('MEL-C010', v['span'], 'wrong dimension')
        if lo != hi:
            raise _no('MEL-C034', v['span'], 'not exact')
        try:
            _decimal(lo, hi, v['span'])
        except Exception:
            raise _no('MEL-C034', v['span'], 'not an exact decimal') from None
        return Fraction(lo)

    def dec(self, x, sp) -> str:
        return _decimal(Fraction(x), Fraction(x), sp)

    def run(self):
        sm = self.smap
        if sm.get('components'):
            raise _no('MEL-C035', sm['components'][0]['span'], 'components in an assembly')
        import re
        if not re.fullmatch('[a-z][a-z0-9_]{0,63}', sm['design']):
            raise _no('MEL-S010', sm['design_span'], 'assembly name')
        rank = {'import': 0, 'let': 1, 'place': 1, 'array': 1, 'joint': 2, 'export': 3, 'check': 4}
        v7 = sm['version'] == '0.7'
        phase = 0
        for it in sm['items']:
            r = rank.get(it['item'])
            if r is None or it['item'] == 'joint' and not v7:
                raise _no('MEL-C035', it['span'], 'not allowed in an assembly')
            if it['item'] != 'let':
                if r < phase:
                    raise _no('MEL-C035', it['span'], 'out of order')
                if phase <= 2 < r:
                    self.settle()
                phase = r
            getattr(self, 'item_' + it['item'])(it)
        if not self.placed:
            raise _no('MEL-C035', sm['design_span'], 'nothing placed')
        if phase <= 2:
            self.settle()
        interface = {'assembly': sm['design'], 'exports': self.exports, 'checks': [c['text'] for c in self.checks],
                     'leaves': self.leaves}
        iface = hashlib.sha256(_bytes(interface)).hexdigest()
        imports = [{'name': n, 'unit': c['kind'], 'content_sha256': h, 'interface_sha256': c['interface_sha256']}
                   for n, (c, h) in self.children.items()]
        record = {'schema_version': RECORD_VERSION_V0_7 if v7 else RECORD_VERSION, 'language_version': sm['version'],
                  'compiler_version': 'mirum_mel_compiler_v0_7' if v7 else 'mirum_mel_compiler_v0_5', 'assembly': sm['design'], 'children': imports,
                  'placements': [p['record'] for p in self.placed.values() if p['kind'] == 'place'],
                  'arrays': [p['record'] for p in self.placed.values() if p['kind'] == 'array'],
                  'exports': self.internal, 'checks': [{k: v for k, v in c.items() if k != 'span'}
                                                       for c in self.checks],
                  'leaves': self.leaves, 'interface_sha256': iface,
                  'provenance': {'kind': 'language', 'source_sha256': sm['source_sha256'],
                                 **({'source_id': sm['source_id']} if 'source_id' in sm else {})}}
        if v7:
            record['joints'] = [j[0] for j in self.joints]
        height = max([0] + [c['height'] + 1 for c, _ in self.children.values()])
        unit = {'kind': 'assembly', 'name': sm['design'], 'interface': interface, 'interface_sha256': iface,
                'exports': self.internal, 'imports': imports, 'height': height, 'leaves': self.leaves}
        return record, self.obligations, self.values.work, unit

    # ------------------------------------------------------------ items
    def item_import(self, it):
        self.charge(it['span'])
        if it['target_kind'] != 'hash':
            raise _no('MEL-C029', it['target_span'], 'not a content hash')
        t = it['target']
        if len(t) != 71 or any(ch not in '0123456789abcdef' for ch in t[7:]):
            raise _no('MEL-C029', it['target_span'], 'malformed content hash')
        if it['name'] in self.children or it['name'] in self.values.env:
            raise _no('MEL-C005', it['name_span'], 'already defined')
        h = t[7:]
        child = self.imports.get(h)
        if child is None:
            raise _no('MEL-C028', it['target_span'], 'no store entry')
        want = it.get('unit', 'part')
        if (child['kind'] == 'assembly') != (want == 'assembly') or child['kind'] == 'design':
            raise _no('MEL-C032' if want == 'part' else 'MEL-C035', it['target_span'], 'wrong unit kind')
        if child['height'] + 1 > 64:
            raise _no('MEL-R009', it['target_span'], 'too deep')
        self.children[it['name']] = (child, h)

    def item_let(self, it):
        self.values.let(it)

    def item_place(self, it):
        self._placement(it, 'place')

    def item_array(self, it):
        self._placement(it, 'array')

    def _placement(self, it, kind):
        self.charge(it['span'])
        name = it['name']
        if name in self.children or name in self.placed or name in self.values.env:
            raise _no('MEL-C005', it['name_span'], 'already defined')
        if it['child'] not in self.children:
            raise _no('MEL-C006', it['child_span'], 'not an import')
        child, _ = self.children[it['child']]
        allowed = ('turn', 'move', 'attach', 'seat') if kind == 'place' else ('turn', 'move', 'grid', 'ring', 'at')
        fields = {}
        for f in it['fields']:
            if f['name'] not in allowed:
                raise _no('MEL-C003', f['name_span'], 'unknown field')
            if f['name'] in fields:
                raise _no('MEL-C005', f['name_span'], 'set twice')
            fields[f['name']] = f
        turns, rot = self.turn(fields.get('turn'))
        if 'attach' in fields and 'move' in fields:
            raise _no('MEL-C034', fields['attach']['name_span'], 'attach and move')
        move = self.triple(fields['move']['value']) if 'move' in fields else (Fraction(0),) * 3
        if 'attach' in fields:
            move = self.attach(fields['attach'], child, rot)
        tr = {'orientation': _RANK[_rows(*rot)]} if rot is not None else \
            {'turn': [[a, self.dec(x, it['span'])] for a, x in turns]}
        tr['move'] = [self.dec(x, it['span']) for x in move]
        record = {'name': name, 'child': it['child'], 'transform': tr}
        leaves = child.get('leaves', 1)
        if kind == 'array':
            pats = [n for n in ('grid', 'ring', 'at') if n in fields]
            if len(pats) != 1:
                raise _no('MEL-C004' if not pats else 'MEL-C003',
                          it['name_span'] if not pats else fields[pats[1]]['name_span'], 'one pattern')
            pattern, count = self.pattern(pats[0], fields[pats[0]])
            if count > MAX_ARRAY:
                raise _no('MEL-R011', fields[pats[0]]['span'], 'array too large')
            record.update(pattern=pattern, count=count)
            leaves *= count
        if 'seat' in fields:
            self.seat(fields['seat'], name, child, rot, move)
        self.leaves += leaves
        if self.leaves > MAX_LEAVES:
            raise _no('MEL-R011', it['span'], 'too many leaves')
        self.placed[name] = {'kind': kind, 'child': child, 'rot': rot, 'move': move, 'record': record,
                             'holds': [fields[k]['value']['items'][1]['parts'][0] for k in ('attach', 'seat') if k in fields], 'span': it['span']}

    # ------------------------------------------------------------ joints (0.7)
    def item_joint(self, it):
        self.charge(it['span'])
        name, kind = it['name'], it['motion']
        if name in self.children or name in self.placed or name in self.values.env or name in {j[0]['name'] for j in self.joints}:
            raise _no('MEL-C005', it['name_span'], 'already defined')
        if kind not in ('hinge', 'slide') or len(self.joints) == 32:
            raise _no('MEL-C041', it['span'], 'no such joint, or too many')
        need = ['moves', 'axis', 'from', 'to'] + (['through'] if kind == 'hinge' else [])
        fields = {}
        for f in it['fields']:
            if f['name'] not in (*need, 'at', 'on'):
                raise _no('MEL-C003', f['name_span'], 'unknown field')
            if f['name'] in fields:
                raise _no('MEL-C005', f['name_span'], 'set twice')
            fields[f['name']] = f['value']
        if any(n not in fields for n in need):
            raise _no('MEL-C004', it['name_span'], 'a field is missing')
        mine = fields['moves']
        if mine['kind'] != 'list' or not mine['items'] or any(x['kind'] != 'ref' or len(x['parts']) != 1 for x in mine['items']):
            raise _no('MEL-C009', mine['span'], 'a list of items')
        for x in mine['items']:
            if x['parts'][0] not in self.placed:
                raise _no('MEL-C006', x['span'], 'not placed')
            if x['parts'][0] in self.driver:
                raise _no('MEL-C041', x['span'], 'in two joints')
            self.driver[x['parts'][0]] = name
        axis = fields['axis']
        if axis['kind'] != 'string' or axis['value'] not in AXES:
            raise _no('MEL-C009', axis['span'], 'axis')
        rec, base = {'name': name, 'kind': kind, 'axis': axis['value']}, None
        if kind == 'hinge':
            v = fields['through']
            if v['kind'] == 'ref' and len(v['parts']) == 2:
                q, base = self.other(v), v['parts'][0]
                p = _act(q['rot'], [Fraction(x) for x in self.entry(q['child'], v['parts'][1], v['span'], 'point')['point']])
                line = [a + b for a, b in zip(q['move'], p)]
            elif v['kind'] == 'list':
                line = self.triple(v)
            else:
                raise _no('MEL-C009', v['span'], 'a point or three lengths')
            rec['through'] = [self.dec(x, v['span']) for x in line]
        dims, most = (ANGLE, 360) if kind == 'hinge' else (LENGTH, 10_000)
        value = {k: self.exact(fields[k], dims) for k in ('from', 'to', 'at') if k in fields}
        for k, x in value.items():
            if not -most <= x <= most:
                raise _no('MEL-C012', fields[k]['span'], 'too far')
        a, b = value['from'], value['to']
        at = value.get('at', sorted((a, Fraction(0), b))[1] if a < b else a)
        if not a < b or kind == 'hinge' and b - a > 360 or not a <= at <= b:
            raise _no('MEL-C041', it['span'], 'the range')
        rec.update({'from': self.dec(a, it['span']), 'to': self.dec(b, it['span']), 'at': self.dec(at, it['span'])})
        if 'on' in fields:
            v = fields['on']
            if v['kind'] != 'ref' or len(v['parts']) != 1:
                raise _no('MEL-C009', v['span'], 'on')
            base = v['parts'][0]
            if base not in self.placed:
                raise _no('MEL-C006', v['span'], 'not placed')
        self.joints.append((rec, base, 'on' in fields, it))

    def settle(self):
        """Who moves with whom, once all joints are known."""
        named = dict(self.driver)
        for name, p in self.placed.items():
            if name not in named:
                held = {self.driver.get(q) for q in p['holds']}
                if len(held) == 2:
                    raise _no('MEL-C041', p['span'], 'held by two that move apart')
                if held and None not in held:
                    self.driver[name], = held
        rides = {}
        for rec, base, said, it in self.joints:
            on = self.driver.get(base)
            if on == rec['name']:
                if said:
                    raise _no('MEL-C041', it['span'], 'rides on itself')
                on = None
            rec['on'] = rides[rec['name']] = on
            rec['moves'] = [n for n in self.placed if self.driver.get(n) == rec['name']]
        for rec, _, _, it in self.joints:
            above, k = {rec['name']}, rides[rec['name']]
            while k is not None:
                if k in above:
                    raise _no('MEL-C041', it['span'], 'a ring of joints')
                above.add(k)
                k = rides[k]
            for item in rec['moves']:
                if item in named and any(self.driver.get(q) not in above | {None} for q in self.placed[item]['holds']):
                    raise _no('MEL-C041', it['span'], 'pulled apart')

    def turn(self, f):
        if f is None:
            return [], IDENTITY
        v = f['value']
        if v['kind'] != 'list' or not 1 <= len(v['items']) <= 3:
            raise _no('MEL-C009', v['span'], 'turn list')
        out = []
        for e in v['items']:
            if not (e['kind'] == 'list' and len(e['items']) == 2 and e['items'][0]['kind'] == 'string'
                    and e['items'][0]['value'] in AXES):
                raise _no('MEL-C009', e['span'], 'rotation')
            ang = self.exact(e['items'][1], ANGLE) % 360
            ax = e['items'][0]['value']
            if out and out[-1][0] == ax:
                out[-1] = (ax, (out[-1][1] + ang) % 360)
            else:
                out.append((ax, ang))
            out = [r for r in out if r[1] != 0]
        if all(a % 90 == 0 for _, a in out):
            rot = IDENTITY
            for ax, a in out:
                rot = _then(rot, _turn90(ax, int(a // 90)))
            return out, rot
        return out, None

    def triple(self, v):
        if v['kind'] != 'list' or len(v['items']) != 3:
            raise _no('MEL-C009', v['span'], 'three lengths')
        return tuple(self.exact(x, LENGTH) for x in v['items'])

    def pair(self, f):
        v = f['value']
        ok = v['kind'] == 'list' and len(v['items']) == 2 and all(x['kind'] == 'ref' for x in v['items']) \
            and len(v['items'][0]['parts']) == 1 and len(v['items'][1]['parts']) == 2
        if not ok:
            raise _no('MEL-C009', v['span'], 'pair')
        return v['items']

    def entry(self, child, name, sp, want):
        e = child['exports'].get(name)
        if e is None:
            raise _no('MEL-C031', sp, 'not exported')
        if want == 'point' and e['kind'] != 'point':
            raise _no('MEL-C033', sp, 'not a point')
        if want == 'face':
            g = e.get('geometry')
            if e.get('type', 'face') != 'face' or g is None or 'surface' not in g:
                raise _no('MEL-C033', sp, 'no face kind')
            if g['surface'] != 'planar' or 'plane' not in g:
                raise _no('MEL-C033', sp, 'not a planar face with a plane')
        return e

    def other(self, ref):
        p = self.placed.get(ref['parts'][0])
        if p is None:
            raise _no('MEL-C031', ref['span'], 'unknown placement')
        if p['kind'] != 'place':
            raise _no('MEL-C035', ref['span'], 'an array')
        if p['rot'] is None:
            raise _no('MEL-C034', ref['span'], 'not quarter turns')
        return p

    def attach(self, f, child, rot):
        mine, theirs = self.pair(f)
        if rot is None:
            raise _no('MEL-C034', f['name_span'], 'attach needs quarter turns')
        p = [Fraction(x) for x in self.entry(child, mine['parts'][0], mine['span'], 'point')['point']]
        q = self.other(theirs)
        r = [Fraction(x) for x in self.entry(q['child'], theirs['parts'][1], theirs['span'], 'point')['point']]
        target = tuple(a + b for a, b in zip(_act(q['rot'], r), q['move']))
        here = _act(rot, p)
        self.obligations.append({'id': f'attach.{len(self.obligations) + 1}', 'kind': 'attach', 'holds': True,
                                 'value': [self.dec(x, f['span']) for x in target]})
        return tuple(a - b for a, b in zip(target, here))

    def seat(self, f, name, child, rot, move):
        mine, theirs = self.pair(f)
        if rot is None:
            raise _no('MEL-C034', f['name_span'], 'seat needs quarter turns')
        ea = self.entry(child, mine['parts'][0], mine['span'], 'face')
        q = self.other(theirs)
        eb = self.entry(q['child'], theirs['parts'][1], theirs['span'], 'face')
        pa, na = _plane(ea)
        pb, nb = _plane(eb)
        pa = tuple(a + b for a, b in zip(_act(rot, pa), move))
        na = _act(rot, na)
        pb = tuple(a + b for a, b in zip(_act(q['rot'], pb), q['move']))
        nb = _act(q['rot'], nb)
        # opposed: na = -k nb with k > 0; coplanar: (pa - pb) . nb = 0
        k = [na[i] * nb[j] - na[j] * nb[i] for i, j in ((1, 2), (2, 0), (0, 1))]
        if any(k) or sum(x * y for x, y in zip(na, nb)) >= 0 or sum((x - y) * n for x, y, n in zip(pa, pb, nb)):
            raise _no('MEL-C034', f['span'], 'the seat does not hold')
        self.obligations.append({'id': f'seat.{name}', 'kind': 'seat', 'holds': True,
                                 'value': [_pt(pa, self.dec, f['span']), _pt(na, self.dec, f['span'])]})

    def pattern(self, name, f):
        v = f['value']
        if name == 'grid':
            if v['kind'] != 'list' or not 1 <= len(v['items']) <= 3:
                raise _no('MEL-C009', v['span'], 'grid rows')
            rows, count = [], 1
            for row in v['items']:
                if row['kind'] != 'list' or len(row['items']) != 4:
                    raise _no('MEL-C009', row['span'], 'grid row')
                step = [self.dec(self.exact(x, LENGTH), x['span']) for x in row['items'][:3]]
                n = self.count(row['items'][3])
                rows.append([*step, n])
                count *= n
            return {'grid': rows}, count
        if name == 'ring':
            ok = v['kind'] == 'list' and len(v['items']) == 3 and v['items'][0]['kind'] == 'string' \
                and v['items'][0]['value'] in AXES
            if not ok:
                raise _no('MEL-C009', v['span'], 'ring')
            step = self.exact(v['items'][1], ANGLE)
            n = self.count(v['items'][2])
            if not step > 0 or step * n > 360:
                raise _no('MEL-C012', v['items'][1]['span'], 'ring step')
            return {'ring': [v['items'][0]['value'], self.dec(step, v['span']), n]}, n
        if v['kind'] != 'list' or not v['items']:
            raise _no('MEL-C009', v['span'], 'at list')
        if len(v['items']) > MAX_ARRAY:
            raise _no('MEL-R011', v['span'], 'array too large')
        return {'at': [[self.dec(x, t['span']) for x in self.triple(t)] for t in v['items']]}, len(v['items'])

    def count(self, v) -> int:
        x = self.exact(v, PLAIN)
        if x.denominator != 1 or not 1 <= x <= MAX_ARRAY:
            raise _no('MEL-R011' if x.denominator == 1 and x > MAX_ARRAY else 'MEL-C012', v['span'], 'count')
        return int(x)

    def item_export(self, it):
        self.charge(it['span'])
        v = it['value']
        if it['name'] in {e['name'] for e in self.exports}:
            raise _no('MEL-C005', it['name_span'], 'export twice')
        if v['kind'] != 'ref' or len(v['parts']) != 2:
            raise _no('MEL-C009', v['span'], 'placement.export')
        q = self.other(v)
        if v['parts'][0] in self.driver:
            raise _no('MEL-C041', v['span'], 'a joint moves it')
        e = q['child']['exports'].get(v['parts'][1])
        if e is None:
            raise _no('MEL-C031', v['span'], 'not exported')
        sp = it['span']
        if e['kind'] == 'point':
            pt = tuple(a + b for a, b in zip(_act(q['rot'], [Fraction(x) for x in e['point']]), q['move']))
            out = {'name': it['name'], 'kind': 'point', 'point': [self.dec(x, sp) for x in pt]}
        else:
            g = dict(e.get('geometry') or {})
            if 'plane' in g:
                p0, n0 = _plane(e)
                pt = tuple(a + b for a, b in zip(_act(q['rot'], p0), q['move']))
                g['plane'] = {'point': [self.dec(x, sp) for x in pt],
                              'normal': [self.dec(x, sp) for x in _act(q['rot'], n0)]}
            out = {'name': it['name'], 'kind': 'face' if e.get('type', 'face') == 'face' else e.get('type'),
                   'geometry': g}
        self.exports.append(out)
        self.internal.append({'name': it['name'], 'placement': v['parts'][0], 'export': v['parts'][1]})

    def item_check(self, it):
        self.charge(it['span'])
        n = len(self.checks) + 1
        if it['check'] == 'no_interference':
            self.checks.append({'id': f'check.{n}', 'kind': 'no_interference', 'text': 'check no_interference;'})
            return
        subs = it['subjects']
        if it['check'] == 'moves':
            names = [s['parts'][0] for s in subs]
            have = {j[0]['name'] for j in self.joints}
            for s in subs:
                if s['parts'][0] not in have:
                    raise _no('MEL-C041' if s['parts'][0] in self.placed else 'MEL-C006', s['span'], 'not a joint')
            if not 0 < len(names) <= 6 or len(names) != len(set(names)):
                raise _no('MEL-C041', it['check_span'], '1 to 6 different joints')
            self.checks.append({'id': f'check.{n}', 'kind': 'moves', 'text': f"check moves({', '.join(names)});", 'joints': names})
            return
        if not 1 <= len(subs) <= 2:
            raise _no('MEL-C035', it['check_span'], 'one or two placements')
        for s in subs:
            if s['parts'][0] not in self.placed:
                raise _no('MEL-C006', s['span'], 'unknown placement')
        if len(subs) == 2 and subs[0]['parts'][0] == subs[1]['parts'][0]:
            raise _no('MEL-C005', subs[1]['span'], 'same placement')
        if it['op'] != '>=':
            raise _no('MEL-C035', it['check_span'], 'clearance is >=')
        limit = self.exact(it['limit'], LENGTH)
        if limit < 0:
            raise _no('MEL-C012', it['limit']['span'], 'negative limit')
        from .arith import text_of
        text = f"check clearance({', '.join(s['parts'][0] for s in subs)}) >= {text_of(it['limit'])};"
        self.checks.append({'id': f'check.{n}', 'kind': 'clearance', 'text': text,
                            'subjects': [s['parts'][0] for s in subs], 'limit': self.dec(limit, it['span'])})


def _plane(e):
    pl = e['geometry']['plane']
    return tuple(Fraction(x) for x in pl['point']), tuple(Fraction(x) for x in pl['normal'])


def _pt(v, dec, sp) -> str:
    return '[' + ', '.join(dec(x, sp) for x in v) + ']'


def _bytes(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')


def derive_assembly(smap: dict, imports: dict | None):
    """(record, obligations, work units, unit) of an assembly source map."""
    return AssemblyDerivation(smap, imports).run()


def record_bytes(record: dict) -> bytes:
    return _bytes(record)
