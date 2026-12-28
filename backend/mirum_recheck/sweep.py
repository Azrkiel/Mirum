"""Reverie 0.5 (U3.5): the rechecker's own candidate pairs and verdicts for an assembly's checks.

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
    perms = [(0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0)]
    signs = [(a, b, c) for a in (1, -1) for b in (1, -1) for c in (1, -1)]
    out = []
    for p in perms:
        for s in signs:
            m = tuple(tuple(s[i] if j == p[i] else 0 for j in range(3)) for i in range(3))
            det = (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
                   + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
            if det == 1:
                out.append(m)
    return sorted(out, reverse=True)


ORIENT = _orientations()


def _exact(t) -> bool:
    return all(type(x) is int for row in t[0] for x in row) and \
        all(type(x) is int or isinstance(x, Fraction) for x in t[1])


def _num(x):
    """A whole Fraction as an int (exact either way, and faster to add)."""
    return int(x) if isinstance(x, Fraction) and x.denominator == 1 else x


def _mul(a, b):
    """a after b."""
    ra, ta = a
    rb, tb = b
    if ra is _IDENT and rb is _IDENT:
        return _IDENT, tuple(_num(x + y) for x, y in zip(ta, tb))
    r = tuple(tuple(sum(ra[i][k] * rb[k][j] for k in range(3)) for j in range(3)) for i in range(3))
    t = tuple(sum(ra[i][k] * tb[k] for k in range(3)) + ta[i] for i in range(3))
    if not (_exact(a) and _exact(b)):
        r = tuple(tuple(float(x) for x in row) for row in r)
        t = tuple(float(x) for x in t)
    else:
        t = tuple(_num(x) for x in t)
        if r == _IDENT:
            r = _IDENT
    return r, t


def _inv(a):
    r, t = a
    if r is _IDENT:
        return _IDENT, tuple(-x for x in t)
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
    move = tuple(_num(Fraction(x)) for x in rec['move'])
    if 'orientation' in rec:
        return (_IDENT if rec['orientation'] == 0 else ORIENT[rec['orientation']]), move
    r = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    for axis, deg in rec['turn']:
        r = _mul((_axis_turn(axis, Fraction(deg)), (0.0, 0.0, 0.0)), (r, (0.0, 0.0, 0.0)))[0]
    return r, tuple(float(x) for x in move)


def _moved(rec: dict, item: dict):
    """``_elements``, with the joints of the record (0.7) at their ``at``."""
    if rec.get('joints'):
        from .motion import frames
        frame = frames(rec).get(item['name'])
        if frame is not None:
            for e, t in _elements(item):
                yield e, _mul(frame, t)
            return
    yield from _elements(item)


def _elements(item: dict):
    """(element label, transform of the element relative to the item's parent) for one place or array."""
    base = transform(item['transform'])
    pat = item.get('pattern')
    if pat is None:
        yield None, base
        return
    if 'grid' in pat:
        sizes = [row[3] for row in pat['grid']]
        steps = [tuple(_num(Fraction(x)) for x in row[:3]) for row in pat['grid']]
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
            yield e, _mul((_IDENT, tuple(_num(Fraction(x)) for x in at)), base)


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
        for e, t in _moved(rec, item):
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
    """{'pairs': n, 'classes': {canonical pose json text: count}} for one check. Every leaf's world box goes into
    a uniform grid of cells (cell size: the median box extent plus the limit); two boxes are tested when they share
    a cell, and a pair is counted only in the cell holding the low corner of the overlap of their enlarged
    extents, so each pair once. A plain spatial hash, independent of the compiler's hierarchy and lattice."""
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
            for e, t in _moved(rec, it):
                g.extend(leaves(records, child_hash[it['child']], t, ((k, e),)))
            groups.append(g)
    dd = d + PAD
    leaf = []  # (box, group, path, part hash, transform)
    for gi, g in enumerate(groups):
        for path, h, t in g:
            leaf.append((_world_box(t, boxes[h]), gi, path, h, t))
    groups = len(groups)
    if not leaf:
        return {'pairs': 0, 'classes': {}}
    sizes = sorted(max(b[3 + c] - b[c] for c in range(3)) for b, *_ in leaf)
    cell = sizes[len(sizes) // 2] + dd
    grid: dict = {}
    for i, (b, *_) in enumerate(leaf):
        lo = [math.floor((b[c] - dd) / cell) for c in range(3)]
        hi = [math.floor(b[3 + c] / cell) for c in range(3)]
        for x in range(lo[0], hi[0] + 1):
            for y in range(lo[1], hi[1] + 1):
                for z in range(lo[2], hi[2] + 1):
                    grid.setdefault((x, y, z), []).append(i)
    classes: dict = {}
    inverse: dict = {}
    pairs = 0
    for key, members in grid.items():
        n = len(members)
        for u in range(n):
            i = members[u]
            a = leaf[i]
            ab = a[0]
            for v in range(u + 1, n):
                j = members[v]
                b = leaf[j]
                if groups == 2 and a[1] == b[1]:
                    continue
                bb = b[0]
                if not all(bb[c] - dd <= ab[3 + c] and ab[c] - dd <= bb[3 + c] for c in range(3)):
                    continue
                corner = tuple(math.floor((max(ab[c], bb[c]) - dd) / cell) for c in range(3))
                if corner != key:
                    continue  # counted in the cell of the overlap's low corner
                k = _pose_cached(a, b, inverse)
                if k is None:
                    p, q = sorted((path_text(a[2]), path_text(b[2])))
                    k = ('single', p, q)
                classes[k] = classes.get(k, 0) + 1
                pairs += 1
    return {'pairs': pairs, 'classes': {json.dumps(pose_json(k), sort_keys=True): n for k, n in classes.items()}}


def _pose_cached(a, b, inverse: dict):
    ta, tb = a[4], b[4]
    if not (_exact(ta) and _exact(tb)):
        return None
    ia = inverse.get(id(ta)) or inverse.setdefault(id(ta), _inv(ta))
    ib = inverse.get(id(tb)) or inverse.setdefault(id(tb), _inv(tb))

    def key(t):
        r, v = t
        return (tuple(x for row in r for x in row), tuple(v))
    return min((a[3], b[3], key(_mul(ia, tb))), (b[3], a[3], key(_mul(ib, ta))))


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
        if check['kind'] == 'moves':  # 0.7
            from .motion import recheck_moves
            problems += recheck_moves(records, root, check, row, boxes)
            continue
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
