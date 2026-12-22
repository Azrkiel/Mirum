"""MEL 0.5 (U3.5): the rechecker's own candidate pairs and verdicts for an assembly's checks.

Standard library only. From this rechecker's own assembly records (content hash -> record) and the measured local
box of each distinct part (the measure worker is trusted), it expands every leaf of a check's subjects with its
own transforms, sweeps their world boxes along x (a sort and sweep, not the compiler's index), groups the pairs by
pose class (both parts and the exact relative transform, in the same canonical direction as the compiler) and
compares the classes, their pair counts and the verdicts with the certificate's.
"""
from __future__ import annotations

import math
from fractions import Fraction

PAD = 1e-6  # mm, the same enlargement as the compiler's spatial index
TOL = 1e-6  # mm: a clearance holds when the measured distance is at least the limit minus TOL
OVERLAP = 1e-6  # mm3

_IDENT = ((1, 0, 0), (0, 1, 0), (0, 0, 1))
_AXIS = {'X': 0, 'Y': 1, 'Z': 2}


def _orientations() -> list:
    """The 24 rotation matrices, sorted by their rows in descending order (index 0 is the identity)."""
    from itertools import permutations, product
    out = []
    for p in permutations(range(3)):
        for s in product((1, -1), repeat=3):
            m = tuple(tuple(s[i] if j == p[i] else 0 for j in range(3)) for i in range(3))
            det = (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
                   + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
            if det == 1:
                out.append(m)
    return sorted(out, reverse=True)


ORIENT = _orientations()


def _exact(t) -> bool:
    return all(type(x) is int for row in t[0] for x in row) and all(isinstance(x, Fraction) for x in t[1])


def _mul(a, b):
    """a after b."""
    ra, ta = a
    rb, tb = b
    r = tuple(tuple(sum(ra[i][k] * rb[k][j] for k in range(3)) for j in range(3)) for i in range(3))
    t = tuple(sum(ra[i][k] * tb[k] for k in range(3)) + ta[i] for i in range(3))
    if not (_exact(a) and _exact(b)):
        r = tuple(tuple(float(x) for x in row) for row in r)
        t = tuple(float(x) for x in t)
    return r, t


def _inv(a):
    r, t = a
    rt = tuple(tuple(r[j][i] for j in range(3)) for i in range(3))
    return rt, tuple(-sum(rt[i][k] * t[k] for k in range(3)) for i in range(3))


def _axis_turn(axis: str, deg: Fraction):
    d = deg % 360
    a = _AXIS[axis]
    i, j = (a + 1) % 3, (a + 2) % 3
    if d % 90 == 0:
        c, s = ((1, 0), (0, 1), (-1, 0), (0, -1))[int(d // 90)]
    else:
        c, s = math.cos(math.radians(float(d))), math.sin(math.radians(float(d)))
    m = [[1 if p == q else 0 for q in range(3)] for p in range(3)]
    m[i][i], m[i][j], m[j][i], m[j][j] = c, -s, s, c
    if type(c) is not int:
        m = [[float(x) for x in row] for row in m]
    return tuple(tuple(row) for row in m)


def transform(rec: dict):
    move = tuple(Fraction(x) for x in rec['move'])
    if 'orientation' in rec:
        return ORIENT[rec['orientation']], move
    r = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    for axis, deg in rec['turn']:
        r = _mul((_axis_turn(axis, Fraction(deg)), (0.0, 0.0, 0.0)), (r, (0.0, 0.0, 0.0)))[0]
    return r, tuple(float(x) for x in move)


def _elements(item: dict):
    """(element label, transform of the element relative to the item's parent) for one place or array."""
    base = transform(item['transform'])
    pat = item.get('pattern')
    if pat is None:
        yield None, base
        return
    if 'grid' in pat:
        sizes = [row[3] for row in pat['grid']]
        steps = [tuple(Fraction(x) for x in row[:3]) for row in pat['grid']]
        idx = [0] * len(sizes)
        while True:
            off = tuple(sum(idx[k] * steps[k][c] for k in range(len(sizes))) for c in range(3))
            yield tuple(idx), _mul((_IDENT, off), base)
            k = len(sizes) - 1
            while k >= 0:
                idx[k] += 1
                if idx[k] < sizes[k]:
                    break
                idx[k] = 0
                k -= 1
            if k < 0:
                return
    elif 'ring' in pat:
        axis, step, n = pat['ring']
        for e in range(n):
            yield e, _mul((_axis_turn(axis, Fraction(step) * e), (Fraction(0),) * 3), base)
    else:
        for e, at in enumerate(pat['at']):
            yield e, _mul((_IDENT, tuple(Fraction(x) for x in at)), base)


def _items(rec: dict) -> list:
    return rec['placements'] + rec['arrays']  # item index: places, then arrays (as the compiler numbers them)


def leaves(records: dict, h: str, base=None, path=()):
    """(path, part content hash, world transform) of every leaf under unit ``h``."""
    base = (_IDENT, (Fraction(0),) * 3) if base is None else base
    rec = records.get(h)
    if rec is None:
        yield path, h, base
        return
    child_hash = {c['name']: c['content_sha256'] for c in rec['children']}
    for k, item in enumerate(_items(rec)):
        for e, t in _elements(item):
            yield from leaves(records, child_hash[item['child']], _mul(base, t), path + ((k, e),))


def path_text(path) -> str:
    return '/'.join(f'{i}' if e is None else f'{i}:' + (','.join(map(str, e)) if isinstance(e, tuple) else str(e))
                    for i, e in path)


def _world_box(t, box) -> tuple:
    r, v = t
    lo, hi = box[:3], box[3:]
    out_lo, out_hi = [], []
    for i in range(3):
        a = b = float(v[i])
        for k in range(3):
            c = float(r[i][k])
            x, y = c * lo[k], c * hi[k]
            a += min(x, y)
            b += max(x, y)
        out_lo.append(a)
        out_hi.append(b)
    return tuple(out_lo + out_hi)


def _pose(ha, ta, hb, tb):
    if not (_exact(ta) and _exact(tb)):
        return None
    def key(t):
        r, v = t
        return (tuple(x for row in r for x in row), tuple(v))
    return min((ha, hb, key(_mul(_inv(ta), tb))), (hb, ha, key(_mul(_inv(tb), ta))))


def pose_json(key) -> dict:
    """A pose class as the certificate writes it."""
    if key[0] == 'single':
        return {'single': [key[1], key[2]]}
    ha, hb, (r, v) = key
    return {'parts': [ha, hb], 'rotation': list(r), 'translation': [str(x) for x in v]}


def candidates(records: dict, root: str, check: dict, boxes: dict) -> dict:
    """{'pairs': n, 'classes': {canonical pose json text: count}} for one check, by sort and sweep."""
    import json
    rec = records[root]
    child_hash = {c['name']: c['content_sha256'] for c in rec['children']}
    groups = []
    if check['kind'] == 'no_interference':
        groups.append(list(leaves(records, root)))
        d = 0.0
    else:
        d = float(Fraction(check['limit']))
        by_name = {it['name']: (k, it) for k, it in enumerate(_items(rec))}
        for s in check['subjects']:
            k, it = by_name[s]
            g = []
            for e, t in _elements(it):
                g.extend(leaves(records, child_hash[it['child']], t, ((k, e),)))
            groups.append(g)
    dd = d + PAD
    rows = []
    for gi, g in enumerate(groups):
        for path, h, t in g:
            b = _world_box(t, boxes[h])
            rows.append((b[0] - dd, b, gi, path, h, t))
    rows.sort(key=lambda x: x[0])
    classes: dict = {}
    pairs = 0
    active: list = []
    for row in rows:
        lo_x = row[0]
        active = [a for a in active if a[1][3] >= lo_x]
        b = row[1]
        for a in active:
            if len(groups) == 2 and a[2] == row[2]:
                continue
            ab = a[1]
            if all(b[c] - dd <= ab[3 + c] and ab[c] - dd <= b[3 + c] for c in range(3)):
                key = _pose(a[4], a[5], row[4], row[5])
                if key is None:
                    p, q = sorted((path_text(a[3]), path_text(row[3])))
                    key = ('single', p, q)
                k = json.dumps(pose_json(key), sort_keys=True)
                classes[k] = classes.get(k, 0) + 1
                pairs += 1
        active.append(row)
    return {'pairs': pairs, 'classes': classes}


def verdict(check: dict, measured: list) -> str:
    """passed or failed, from the certificate's measured classes (each with a distance, and an overlap volume
    for no_interference)."""
    for c in measured:
        if check['kind'] == 'no_interference':
            if c['distance'] <= TOL and c.get('overlap', 0.0) > OVERLAP:
                return 'failed'
        elif c['distance'] < float(Fraction(check['limit'])) - TOL:
            return 'failed'
    return 'passed'


def recheck_checks(records: dict, root: str, certificate: dict) -> dict:
    """Compare every check of an assembly certificate with this rechecker's sweep and verdicts."""
    import json
    problems = []
    boxes = {h: tuple(b) for h, b in certificate['boxes'].items()}
    for row, check in zip(certificate['checks'], records[root]['checks']):
        mine = candidates(records, root, check, boxes)
        theirs = {json.dumps(c['pose'], sort_keys=True): c['pairs'] for c in row['classes']}
        if mine['pairs'] != row['candidate_pairs']:
            problems.append({'path': f"checks.{check['id']}.candidate_pairs", 'rechecker': mine['pairs'],
                             'compiler': row['candidate_pairs']})
        if mine['classes'] != theirs:
            diff = sorted(set(mine['classes'].items()) ^ set(theirs.items()))[:3]
            problems.append({'path': f"checks.{check['id']}.classes", 'rechecker': len(mine['classes']),
                             'compiler': len(theirs), 'first_differences': diff})
        state = verdict(check, row['classes'])
        if state != row['state']:
            problems.append({'path': f"checks.{check['id']}.state", 'rechecker': state, 'compiler': row['state']})
    return {'agree': not problems, 'differences': problems}
