"""MEL 0.5 (U3): the gate's frozen inputs. Fixtures per new construct, the bolt field, the mixed assembly, the
10,000,000-step model and the brute-force samples. Everything is generated from fixed seeds; ``freeze`` writes the
fixtures and a manifest with the SHA-256 of each file and of this generator, before the first scored run.
"""
from __future__ import annotations

import hashlib
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'backend' / 'tests' / 'fixtures' / 'u3'
SEED = 20261226
V = 'language mirum "0.5";\n'


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------------ parts

def bolt(name: str = 'bolt', r: str = '2', length: str = '10', head: str = '6', head_h: str = '3') -> bytes:
    """A shank of radius r and a square head (side ``head``) on top; exports tip (point), head_face and under_head
    (planar faces) and shank_side (a cylindrical face)."""
    half = f'{float(head) / 2:g}'
    return (V + f'''part {name}
  export tip = [0 mm, 0 mm, 0 mm];
  export head_face = head.end_cap;
  export under_head = head.start_cap;
  export shank_side = shank.side_1;
{{
  sketch s {{ plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, {r} mm]]; }}
  extrude shank {{ profile = s; distance = {length} mm; }}
  sketch hs {{ plane = "XY"; offset = {length} mm; profile = [["start", -{half} mm, -{half} mm], ["line", "du", {head} mm, "horizontal"], ["line", "vertical", "dv", {head} mm], ["line", "horizontal", "u", -{half} mm], ["close"]]; }}
  extrude head {{ profile = hs; distance = {head_h} mm; }}
  boolean out {{ operation = "union"; target = shank; tool = head; }}
}}
''').encode()


def block(name: str, w: str, d: str, h: str) -> bytes:
    """A w x d x h box from the origin; exports top, bottom (faces) and corner, centre_top (points)."""
    return (V + f'''part {name}
  export top = b.end_cap;
  export bottom = b.start_cap;
  export corner = [0 mm, 0 mm, 0 mm];
  export centre_top = [{float(w) / 2:g} mm, {float(d) / 2:g} mm, {h} mm];
{{
  sketch s {{ plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", {w} mm, "horizontal"], ["line", "vertical", "dv", {d} mm], ["line", "horizontal", "u", 0 mm], ["close"]]; }}
  extrude b {{ profile = s; distance = {h} mm; }}
}}
''').encode()


def small_block(name: str, w: int, d: int, h: int) -> bytes:
    """A w x d x h block exporting its top face and its corner only, so a change of its depth d (one step, the
    sketch) keeps its interface."""
    return (V + f'''part {name}
  export top = b.end_cap;
  export corner = [0 mm, 0 mm, 0 mm];
{{
  sketch s {{ plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", {w} mm, "horizontal"], ["line", "vertical", "dv", {d} mm], ["line", "horizontal", "u", 0 mm], ["close"]]; }}
  extrude b {{ profile = s; distance = {h} mm; }}
}}
''').encode()


PLATE = block('plate', '100', '100', '8')
BOLT = bolt()


def asm(name: str, imports: list[tuple[str, str, bytes]], body: str) -> bytes:
    lines = [f'  use {kind} {n} = sha256:{sha(src)};' for kind, n, src in imports]
    return (V + f'assembly {name} {{\n' + '\n'.join(lines) + '\n' + body + '}\n').encode()


def case(construct: str, cid: str, root: bytes, store: list[bytes], expect: str = 'ok', note: str = '',
         verify: bool = True) -> dict:
    return {'construct': construct, 'id': cid, 'expect': expect, 'note': note, 'root': root.decode(),
            'store': {sha(s): s.decode() for s in store}, 'verify': verify}


def fixtures() -> list[dict]:
    P, B = PLATE, BOLT
    pb = [('part', 'plate', P), ('part', 'bolt', B)]
    out = []
    base = '  place base = plate;\n'

    # ---- assembly units and imports
    A = []
    A.append(case('assembly', 'assembly.pos.0', asm('a0', pb, base), [P, B], note='one place'))
    A.append(case('assembly', 'assembly.pos.1', asm('a1', pb[:1], '  let w = 10 mm;\n' + base
                                                     + '  place b = plate { move = [w, 0 mm, 8 mm]; }\n'), [P],
                  note='a let used by a move'))
    sub = asm('sub', pb, base + '  place b1 = bolt { move = [10 mm, 10 mm, 8 mm]; }\n  export top = base.top;\n')
    A.append(case('assembly', 'assembly.pos.2', asm('top', [('assembly', 'sub', sub)], '  place s = sub;\n'),
                  [sub, P, B], note='use assembly'))
    A.append(case('assembly', 'assembly.pos.3', asm('top', [('assembly', 'sub', sub), ('part', 'plate', P)],
                                                    '  place s = sub;\n  place p = plate { move = [200 mm, 0 mm, 0 mm]; }\n'),
                  [sub, P, B], note='an assembly and a part side by side'))
    nest = sub
    chain = [sub, P, B]
    for k in range(3):
        nest = asm(f'n{k}', [('assembly', 'c', nest)], '  place x = c { move = [0 mm, 0 mm, 20 mm]; }\n')
        chain.append(nest)
    A.append(case('assembly', 'assembly.pos.4', asm('top', [('assembly', 'c', nest)], '  place x = c;\n'), chain,
                  note='four levels'))
    A.append(case('assembly', 'assembly.pos.5', asm('twice', [('assembly', 'sub', sub)],
                                                    '  place s1 = sub;\n  place s2 = sub { move = [0 mm, 200 mm, 0 mm]; }\n'),
                  [sub, P, B], note='one sub-assembly placed twice'))
    A.append(case('assembly', 'assembly.pos.6', asm('empty_checks', pb, base + '  check no_interference;\n'), [P, B],
                  note='a check and no export'))
    A.append(case('assembly', 'assembly.pos.7', asm('arr_sub', [('assembly', 'sub', sub)],
                                                    '  array g = sub { grid = [[200 mm, 0 mm, 0 mm, 3]]; }\n'),
                  [sub, P, B], note='an array of a sub-assembly'))
    A.append(case('assembly', 'assembly.pos.8', asm('only_parts', [('part', 'bolt', B)],
                                                    '  place b = bolt;\n'), [B], note='one import, one place'))
    A.append(case('assembly', 'assembly.pos.9', asm('lets', pb, '  let a = 5 mm;\n  let b = a * 2;\n' + base
                                                    + '  place q = bolt { move = [b, b, 8 mm]; }\n'), [P, B],
                  note='lets computed from lets'))
    # negatives
    A.append(case('assembly', 'assembly.neg.0', asm('x', [('part', 'sub', sub)], '  place s = sub;\n'), [sub, P, B],
                  'MEL-C032', 'an assembly imported with use part'))
    A.append(case('assembly', 'assembly.neg.1', asm('x', [('assembly', 'p', P)], '  place s = p;\n'), [P],
                  'MEL-C035', 'a part imported with use assembly'))
    design = (V + 'design d {\n  sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 1 mm]]; }\n'
              '  extrude e { profile = s; distance = 1 mm; }\n}\n').encode()
    A.append(case('assembly', 'assembly.neg.2', asm('x', [('part', 'd', design)], '  place s = d;\n'), [design],
                  'MEL-C032', 'a design imported'))
    A.append(case('assembly', 'assembly.neg.3', asm('x', [('part', 'bolt', B)], '  place b = bolt;\n'), [],
                  'MEL-C028', 'import not in the store'))
    A.append(case('assembly', 'assembly.neg.4', asm('x', pb, base + '  export t = base.top;\n  place b = bolt;\n'),
                  [P, B], 'MEL-C035', 'a place after an export'))
    A.append(case('assembly', 'assembly.neg.5', asm('x', pb, base + '  check no_interference;\n  place b = bolt;\n'),
                  [P, B], 'MEL-C035', 'a place after a check'))
    A.append(case('assembly', 'assembly.neg.6', asm('x', pb, base + '  extrude e { profile = s; distance = 1 mm; }\n'),
                  [P, B], 'MEL-C035', 'a construction step in an assembly'))
    # cycle: a unit that names its own hash is impossible to write, so the cycle goes through the store: unit X's
    # store entry is replaced by bytes that import the root (the hash check is off for this case only)
    # a cycle cannot be written with content hashes, so this one case turns the hash check off: the root imports
    # a store entry (named by a made-up hash) whose bytes import the root back
    fake = 'c' * 64
    root7 = (V + f'assembly cyc_a {{\n  use assembly b = sha256:{fake};\n  place x = b;\n}}\n').encode()
    back = asm('cyc_b', [('assembly', 'a', root7)], '  place y = a;\n')
    c7 = case('assembly', 'assembly.neg.7', root7, [], 'MEL-C030', 'an assembly cycle (hash check off)', verify=False)
    c7['store'] = {fake: back.decode()}
    A.append(c7)
    deep = B
    store_deep = [B]
    for k in range(64):
        kind = 'part' if k == 0 else 'assembly'
        deep = asm(f'd{k}', [(kind, 'c', deep)], '  place x = c;\n')
        store_deep.append(deep)
    A.append(case('assembly', 'assembly.neg.8', asm('top', [('assembly', 'c', deep)], '  place x = c;\n'),
                  store_deep, 'MEL-R009', 'depth 65'))
    A.append(case('assembly', 'assembly.neg.9', asm('x', pb, base + '  place base = bolt;\n'), [P, B], 'MEL-C005',
                  'a name used twice'))
    out += A

    # ---- place
    Q = []
    Q.append(case('place', 'place.pos.0', asm('q', pb, base + '  place b = bolt { turn = [["X", 180 deg]]; attach = [tip, base.centre_top]; }\n'), [P, B], note='attach a point after a half turn'))
    Q.append(case('place', 'place.pos.1', asm('q', pb, base + '  place b = bolt { move = [30 mm, 30 mm, 0 mm]; seat = [under_head, base.top]; }\n'.replace('[30 mm, 30 mm, 0 mm]', '[30 mm, 30 mm, -2 mm]')), [P, B], note='seat the head on the plate top (shank through the plate)'))
    Q.append(case('place', 'place.pos.2', asm('q', pb, base + '  place b = bolt { turn = [["Z", 90 deg]]; move = [5 mm, 5 mm, 8 mm]; }\n'), [P, B], note='quarter turn about Z'))
    Q.append(case('place', 'place.pos.3', asm('q', pb, base + '  place b = bolt { turn = [["Z", 30 deg]]; move = [50 mm, 50 mm, 8 mm]; }\n'), [P, B], note='a turn that is not a quarter turn, with move'))
    Q.append(case('place', 'place.pos.4', asm('q', pb, base + '  place b = bolt { turn = [["X", 90 deg], ["Y", 90 deg], ["Z", 270 deg]]; move = [0 mm, 0 mm, 100 mm]; }\n'), [P, B], note='three quarter turns'))
    Q.append(case('place', 'place.pos.5', asm('q', pb, base + '  place p2 = plate { turn = [["X", 180 deg]]; seat = [top, base.top]; move = [0 mm, 100 mm, 16 mm]; }\n'), [P, B], note='a flipped plate seated face to face'))
    Q.append(case('place', 'place.pos.6', asm('q', pb, base + '  place p2 = plate { seat = [bottom, base.top]; move = [0 mm, 0 mm, 8 mm]; }\n'), [P, B], note='plate stacked on plate'))
    Q.append(case('place', 'place.pos.7', asm('q', pb, base + '  place b = bolt { attach = [tip, base.corner]; }\n'), [P, B], note='attach with no turn'))
    Q.append(case('place', 'place.pos.8', asm('q', pb, base + '  place b = bolt { turn = [["Z", 360 deg]]; }\n'), [P, B], note='a full turn is the identity'))
    Q.append(case('place', 'place.pos.9', asm('q', pb, base + '  place b = bolt { move = [0.001 mm, -0.5 mm, 1e2 mm]; }\n'.replace('1e2 mm', '100 mm')), [P, B], note='exact decimals'))
    Q.append(case('place', 'place.neg.0', asm('q', pb, base + '  place b = bolt { seat = [under_head, base.nothing]; }\n'), [P, B], 'MEL-C031', 'seat on an unknown face'))
    Q.append(case('place', 'place.neg.1', asm('q', pb, base + '  place b = bolt { seat = [shank_side, base.top]; }\n'), [P, B], 'MEL-C033', 'seat on a cylindrical face'))
    Q.append(case('place', 'place.neg.2', asm('q', pb, base + '  place b = bolt { turn = [["Z", 30 deg]]; attach = [tip, base.corner]; }\n'), [P, B], 'MEL-C034', 'attach after a turn that is not exact'))
    Q.append(case('place', 'place.neg.3', asm('q', pb, base + '  place b = bolt { attach = [tip, base.corner]; move = [1 mm, 0 mm, 0 mm]; }\n'), [P, B], 'MEL-C034', 'attach and move'))
    Q.append(case('place', 'place.neg.4', asm('q', pb, base + '  place b = bolt { move = [0 mm, 0 mm, 1 mm]; seat = [under_head, base.top]; }\n'), [P, B], 'MEL-C034', 'faces not coplanar'))
    Q.append(case('place', 'place.neg.5', asm('q', pb, base + '  place b = bolt { seat = [head_face, base.top]; move = [0 mm, 0 mm, -5 mm]; }\n'), [P, B], 'MEL-C034', 'faces coplanar but not opposed'))
    Q.append(case('place', 'place.neg.6', asm('q', pb, base + '  place b = bolt { attach = [tip, nobody.corner]; }\n'), [P, B], 'MEL-C031', 'attach to an unknown placement'))
    Q.append(case('place', 'place.neg.7', asm('q', pb, base + '  place b = bolt { grid = [[1 mm, 0 mm, 0 mm, 2]]; }\n'), [P, B], 'MEL-C003', 'a pattern on a place'))
    Q.append(case('place', 'place.neg.8', asm('q', pb, base + '  place b = nut;\n'), [P, B], 'MEL-C006', 'placing a name that is not imported'))
    Q.append(case('place', 'place.neg.9', asm('q', pb, base + '  place b = bolt { attach = [tip, base.top]; }\n'), [P, B], 'MEL-C033', 'attach a point to a face'))
    out += Q

    # ---- array
    R = []
    R.append(case('array', 'array.pos.0', asm('r', pb, '  array g = bolt { grid = [[10 mm, 0 mm, 0 mm, 5]]; }\n'), [P, B], note='a row'))
    R.append(case('array', 'array.pos.1', asm('r', pb, '  array g = bolt { grid = [[10 mm, 0 mm, 0 mm, 1000], [0 mm, 10 mm, 0 mm, 1000]]; }\n'), [P, B], note='1,000,000 elements'))
    R.append(case('array', 'array.pos.2', asm('r', pb, '  array g = bolt { grid = [[10 mm, 0 mm, 0 mm, 4], [0 mm, 10 mm, 0 mm, 4], [0 mm, 0 mm, 20 mm, 2]]; }\n'), [P, B], note='three rows'))
    R.append(case('array', 'array.pos.3', asm('r', pb, '  array g = bolt { move = [50 mm, 0 mm, 0 mm]; ring = ["Z", 90 deg, 4]; }\n'), [P, B], note='a ring of quarter turns'))
    R.append(case('array', 'array.pos.4', asm('r', pb, '  array g = bolt { move = [50 mm, 0 mm, 0 mm]; ring = ["Z", 30 deg, 12]; }\n'), [P, B], note='a ring of 30 degree steps'))
    R.append(case('array', 'array.pos.5', asm('r', pb, '  array g = bolt { at = [[0 mm, 0 mm, 0 mm], [15 mm, 0 mm, 0 mm], [0 mm, 15 mm, 0 mm]]; }\n'), [P, B], note='at'))
    R.append(case('array', 'array.pos.6', asm('r', pb, '  array g = bolt { turn = [["X", 180 deg]]; move = [0 mm, 0 mm, 13 mm]; grid = [[10 mm, 0 mm, 0 mm, 3]]; }\n'), [P, B], note='a turned base'))
    R.append(case('array', 'array.pos.7', asm('r', pb, base + '  array g = bolt { move = [10 mm, 10 mm, 8 mm]; grid = [[20 mm, 0 mm, 0 mm, 4], [0 mm, 20 mm, 0 mm, 4]]; }\n  check clearance(g) >= 10 mm;\n  check clearance(g, base) >= 0 mm;\n'), [P, B], note='an array with checks'))
    R.append(case('array', 'array.pos.8', asm('r', pb, '  let n = 7;\n  array g = bolt { grid = [[10 mm, 0 mm, 0 mm, n]]; }\n'), [P, B], note='a count from a let'))
    R.append(case('array', 'array.pos.9', asm('r', [('assembly', 'sub', sub)], '  array g = sub { grid = [[150 mm, 0 mm, 0 mm, 2], [0 mm, 150 mm, 0 mm, 2]]; }\n'), [sub, P, B], note='a grid of sub-assemblies'))
    R.append(case('array', 'array.neg.0', asm('r', pb, '  array g = bolt { grid = [[10 mm, 0 mm, 0 mm, 1001], [0 mm, 10 mm, 0 mm, 1000]]; }\n'), [P, B], 'MEL-R011', 'over 1,000,000 elements'))
    R.append(case('array', 'array.neg.1', asm('r', pb, '  array g = bolt { move = [1 mm, 0 mm, 0 mm]; }\n'), [P, B], 'MEL-C004', 'no pattern'))
    R.append(case('array', 'array.neg.2', asm('r', pb, '  array g = bolt { grid = [[10 mm, 0 mm, 0 mm, 2]]; at = [[0 mm, 0 mm, 0 mm]]; }\n'), [P, B], 'MEL-C003', 'two patterns'))
    R.append(case('array', 'array.neg.3', asm('r', pb, '  array g = bolt { grid = [[10 mm, 0 mm, 0 mm, 0]]; }\n'), [P, B], 'MEL-C012', 'a count of 0'))
    R.append(case('array', 'array.neg.4', asm('r', pb, '  array g = bolt { ring = ["Z", 100 deg, 4]; }\n'), [P, B], 'MEL-C012', 'a ring over 360 degrees'))
    R.append(case('array', 'array.neg.5', asm('r', pb, '  array g = bolt { grid = [[10 mm, 0 mm, 2]]; }\n'), [P, B], 'MEL-C009', 'a grid row of 3'))
    R.append(case('array', 'array.neg.6', asm('r', pb, '  array g = bolt { grid = [[10 mm, 0 mm, 0 mm, 2]]; seat = [under_head, x.top]; }\n'), [P, B], 'MEL-C003', 'seat on an array'))
    million = asm('million', pb[1:], '  array f = bolt { grid = [[10 mm, 0 mm, 0 mm, 1000], [0 mm, 10 mm, 0 mm, 1000]]; }\n')
    R.append(case('array', 'array.neg.7', asm('r', [('assembly', 'm', million)], '  array g = m { grid = [[20000 mm, 0 mm, 0 mm, 101]]; }\n'), [million, B], 'MEL-R011', 'over 100,000,000 leaves'))
    R.append(case('array', 'array.neg.8', asm('r', pb, '  array g = bolt { grid = [[10 mm, 0 mm, 0 mm, 2.5]]; }\n'), [P, B], 'MEL-C012', 'a count that is not whole'))
    R.append(case('array', 'array.neg.9', asm('r', pb, '  array g = bolt { at = []; }\n'), [P, B], 'MEL-C009', 'an empty at'))
    out += R

    # ---- export
    E = []
    for k, (body, note) in enumerate([
            (base + '  export top = base.top;\n', 'a face of a place'),
            (base + '  export c = base.corner;\n', 'a point'),
            (base + '  place b = bolt { turn = [["X", 180 deg]]; move = [10 mm, 10 mm, 13 mm]; }\n  export t = b.tip;\n', 'a point of a turned place'),
            (base + '  place b = bolt { turn = [["Z", 90 deg]]; move = [10 mm, 10 mm, 8 mm]; }\n  export h = b.head_face;\n', 'a face of a turned place'),
            (base + '  export top = base.top;\n  export bottom = base.bottom;\n  export c = base.corner;\n', 'three exports'),
            (base + '  place b = bolt { turn = [["Z", 30 deg]]; move = [50 mm, 50 mm, 8 mm]; }\n  export top = base.top;\n', 'an export beside a place with a non-exact turn'),
            (base + '  export top = base.top;\n  check no_interference;\n', 'an export and a check'),
            (base + '  place p2 = plate { move = [0 mm, 0 mm, 8 mm]; }\n  export upper = p2.top;\n  export lower = base.top;\n', 'exports of two places'),
            (base + '  place b = bolt { attach = [tip, base.centre_top]; }\n  export h = b.head_face;\n', 'a face of an attached place'),
            (base + '  export ct = base.centre_top;\n', 'the plate centre')]):
        E.append(case('export', f'export.pos.{k}', asm('e', pb, body), [P, B], note=note))
    neg = [
        (base + '  export top = base.nothing;\n', 'MEL-C031', 'an unknown export of the child'),
        (base + '  export top = nobody.top;\n', 'MEL-C031', 'an unknown placement'),
        (base + '  place b = bolt { turn = [["Z", 30 deg]]; move = [50 mm, 50 mm, 8 mm]; }\n  export t = b.tip;\n', 'MEL-C034', 'an export through a non-exact turn'),
        ('  array g = bolt { grid = [[10 mm, 0 mm, 0 mm, 2]]; }\n  export t = g.tip;\n', 'MEL-C035', 'an export of an array'),
        (base + '  export top = base.top;\n  export top = base.bottom;\n', 'MEL-C005', 'an export name used twice'),
        ('  place base = plate { turn = [["Z", 45 deg]]; }\n  export t = base.top;\n', 'MEL-C034', 'a face through a turn that is not a quarter turn'),
        (base + '  export t = base;\n', 'MEL-C009', 'an export that is not q.r'),
        (base + '  export t = base.top.x;\n', 'MEL-C009', 'a three-part reference'),
        (base + '  check no_interference;\n  export t = base.top;\n', 'MEL-C035', 'an export after a check'),
        (base + '  export t = base.shank_side;\n', 'MEL-C031', 'an export the plate does not have')]
    for k, (body, code, note) in enumerate(neg):
        E.append(case('export', f'export.neg.{k}', asm('e', pb, body), [P, B], code, note))
    out += E

    # ---- check
    C = []
    for k, (body, note) in enumerate([
            (base + '  check no_interference;\n', 'no_interference'),
            (base + '  place b = bolt { move = [10 mm, 10 mm, 8 mm]; }\n  check clearance(base, b) >= 0 mm;\n', 'two places'),
            ('  array g = bolt { grid = [[10 mm, 0 mm, 0 mm, 3]]; }\n  check clearance(g) >= 4 mm;\n', 'within an array'),
            ('  array g = bolt { grid = [[10 mm, 0 mm, 0 mm, 3]]; }\n  check clearance(g) >= 4.5 mm;\n', 'a decimal limit'),
            (base + '  array g = bolt { move = [10 mm, 10 mm, 8 mm]; grid = [[10 mm, 0 mm, 0 mm, 3]]; }\n  check clearance(g, base) >= 0 mm;\n', 'array against a place'),
            (base + '  check clearance(base) >= 1 mm;\n', 'one place alone (no pairs)'),
            (base + '  check no_interference;\n  check clearance(base) >= 0 mm;\n', 'two checks'),
            ('  place s = bolt;\n  place t = bolt { move = [100 mm, 0 mm, 0 mm]; }\n  check clearance(s, t) >= 90 mm;\n', 'a large limit'),
            (base + '  place b = bolt { move = [0 mm, 0 mm, 50 mm]; }\n  check clearance(b, base) >= 42 mm;\n', 'a vertical gap'),
            ('  array g = bolt { ring = ["Z", 90 deg, 4]; move = [40 mm, 0 mm, 0 mm]; }\n  check clearance(g) >= 10 mm;\n', 'a ring')]):
        C.append(case('check', f'check.pos.{k}', asm('c', pb, body), [P, B], note=note))
    neg = [
        (base + '  check clearance(nobody) >= 1 mm;\n', 'MEL-C006', 'an unknown subject'),
        (base + '  check clearance(base) >= -1 mm;\n', 'MEL-C012', 'a negative limit'),
        (base + '  check clearance(base) > 1 mm;\n', 'MEL-C035', 'an operator other than >='),
        (base + '  check clearance(base) >= 1;\n', 'MEL-C010', 'a limit with no unit'),
        (base + '  check volume(base) >= 1 mm;\n', 'MEL-P004', 'an unknown check'),
        (base + '  check clearance(base, base, base) >= 1 mm;\n', 'MEL-C035', 'three subjects'),
        (base + '  check clearance(base) >= base;\n', 'MEL-C006', 'a limit that names a placement'),
        (base + '  check clearance() >= 1 mm;\n', 'MEL-P004', 'no subject'),
        (base + '  check no_interference(base);\n', 'MEL-P005', 'no_interference with a subject'),
        (base + '  check clearance(base) >= 1 deg;\n', 'MEL-C010', 'a limit in degrees')]
    for k, (body, code, note) in enumerate(neg):
        C.append(case('check', f'check.neg.{k}', asm('c', pb, body), [P, B], code, note))
    out += C
    return out


def bolt_field(n: int = 1000, pitch: str = '10') -> tuple[bytes, dict]:
    """1,000,000 identical bolts on a 1000 x 1000 grid: head 6 mm square on a 10 mm pitch, so the clearance is
    exactly 4 mm (head to head, along x and y)."""
    root = asm('bolt_field', [('part', 'bolt', BOLT)],
               f'  array field = bolt {{ grid = [[{pitch} mm, 0 mm, 0 mm, {n}], [0 mm, {pitch} mm, 0 mm, {n}]]; }}\n'
               '  check clearance(field) >= 4 mm;\n  check no_interference;\n')
    return root, {sha(BOLT): BOLT}


def over_cap() -> tuple[bytes, dict]:
    """The seeded over-cap request: two 1,000 x 1,000 bolt fields side by side (2,000,000 bolts). Within the
    front end's caps (each array at most 1,000,000 elements), but its delivery (the STEP re-read of 2,000,000
    instances) needs more than the 4 GiB a worker may use."""
    root = asm('over_cap', [('part', 'bolt', BOLT)],
               '  array a = bolt { grid = [[10 mm, 0 mm, 0 mm, 1000], [0 mm, 10 mm, 0 mm, 1000]]; }\n'
               '  array b = bolt { move = [0 mm, 10000 mm, 0 mm]; grid = [[10 mm, 0 mm, 0 mm, 1000], '
               '[0 mm, 10 mm, 0 mm, 1000]]; }\n')
    return root, {sha(BOLT): BOLT}


def mixed(seed: int = SEED, parts: int = 10_000, groups: int = 100, per: int = 100) -> tuple[bytes, dict, dict]:
    """10,000 distinct parts (blocks of seeded sizes) in 100 sub-assemblies of 100 parts each; every part is
    placed as a 10 x 10 grid, so 100 x 100 x 100 = 1,000,000 placements. Returns (root, store, info)."""
    rng = random.Random(seed)
    store: dict = {}
    subs = []
    names = []
    for g in range(groups):
        imports, body = [], []
        for k in range(per):
            i = g * per + k
            w, d, h = rng.randint(4, 9), rng.randint(4, 9), rng.randint(2, 9)
            src = small_block(f'p{i}', w, d, h)
            store[sha(src)] = src
            names.append((sha(src), f'p{i}'))
            imports.append(('part', f'p{k}', src))
            x, y = (k % 10) * 1000, (k // 10) * 1000
            body.append(f'  array a{k} = p{k} {{ move = [{x} mm, {y} mm, 0 mm]; grid = [[10 mm, 0 mm, 0 mm, 10], '
                        '[0 mm, 10 mm, 0 mm, 10]]; }\n')
        sub = asm(f'g{g}', imports, ''.join(body))
        store[sha(sub)] = sub
        subs.append(('assembly', f'g{g}', sub))
    body = ''.join(f'  place s{g} = g{g} {{ move = [{(g % 10) * 10000} mm, {(g // 10) * 10000} mm, 0 mm]; }}\n'
                   for g in range(groups))
    root = asm('mixed', subs, body)
    return root, store, {'parts': parts, 'groups': groups, 'placements': parts * 100}


def big_part(i: int, steps: int = 100) -> bytes:
    """A part of exactly ``steps`` steps: unused sketches to pad, a base plate, then (sketch, extrude, union)
    triples that add seeded pegs; the last step is the solid."""
    triples = (steps - 2) // 3
    pad = steps - 2 - 3 * triples
    lines = [f'part q{i}\n  export top = e0.end_cap;\n{{\n']
    for k in range(pad):
        lines.append(f'  sketch z{k} {{ plane = "XY"; offset = 0 mm; profile = [["circle", 1 mm, 1 mm, 0.5 mm]]; }}\n')
    lines.append('  sketch s0 { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", 50 mm, '
                 '"horizontal"], ["line", "vertical", "dv", 50 mm], ["line", "horizontal", "u", 0 mm], ["close"]]; }\n')
    lines.append('  extrude e0 { profile = s0; distance = 5 mm; }\n')
    prev = 'e0'
    for k in range(1, triples + 1):
        x, y = (k * 7 + i) % 40 + 5, (k * 3) % 40 + 5
        lines.append(f'  sketch s{k} {{ plane = "XY"; offset = 5 mm; profile = [["circle", {x} mm, {y} mm, 1 mm]]; }}\n')
        lines.append(f'  extrude e{k} {{ profile = s{k}; distance = {1 + k % 5} mm; }}\n')
        lines.append(f'  boolean u{k} {{ operation = "union"; target = {prev}; tool = e{k}; }}\n')
        prev = f'u{k}'
    lines.append('}\n')
    return (V + ''.join(lines)).encode()


def ten_million(parts: int = 100_000, steps: int = 100, per: int = 100):
    """Yields (content hash, source) for 100,000 parts of 100 steps each (10,000,000 steps), then groups of 100
    parts, groups of 100 groups and the root (a unit's source is at most 64 KiB, so 1,000 groups cannot sit in one
    unit); streamed, so the generator never holds the whole model."""
    level = []
    for g in range(parts // per):
        imports = []
        for k in range(per):
            src = big_part(g * per + k, steps)
            yield sha(src), src
            imports.append(('part', f'q{k}', src))
        sub = asm(f'h{g}', imports, ''.join(f'  place x{k} = q{k} {{ move = [{k * 60} mm, 0 mm, 0 mm]; }}\n'
                                            for k in range(per)))
        yield sha(sub), sub
        level.append(sub)
    depth = 0
    while len(level) > 1:
        depth += 1
        nxt = []
        for g in range(0, len(level), per):
            chunk = level[g:g + per]
            src = asm(f'l{depth}_{g // per}', [('assembly', f'c{k}', c) for k, c in enumerate(chunk)],
                      ''.join(f'  place y{k} = c{k} {{ move = [0 mm, {k * 60 * 100 ** (depth - 1)} mm, 0 mm]; }}\n'
                              for k in range(len(chunk))))
            yield sha(src), src
            nxt.append(src)
        level = nxt


def samples(seed: int = SEED, count: int = 3, placements: int = 10_000) -> list[dict]:
    """Brute-force samples of 10,000 placements each: 98 sub-assemblies of 100 seeded places (four parts, seeded
    quarter-turn orientations, positions on a 1 mm lattice, so many pairs share a pose; a unit's source is at most
    64 KiB, so the places are split), a grid array of 100 cubes and a ring of 100 studs at 3.6 degree steps. Its
    checks: clearance inside the grid, ring against grid, two sub-assemblies against each other, and
    no_interference over all 10,000 leaves."""
    rng = random.Random(seed + 1)
    parts = [BOLT, PLATE, block('cube', '5', '5', '5'), bolt('stud', '1', '6', '3', '2')]
    names = ['bolt', 'plate', 'cube', 'stud']
    imports = [('part', n, src) for n, src in zip(names, parts)]
    out = []
    for s in range(count):
        side = 600 + 150 * s
        store = {sha(p): p.decode() for p in parts}
        subs = []
        groups = (placements - 200) // 100
        for g in range(groups):
            body = []
            for k in range(100):
                p = rng.choice(['bolt', 'cube', 'stud']) if rng.random() < 0.97 else 'plate'
                turns = rng.choice(['', '[["X", 90 deg]]', '[["Y", 180 deg]]', '[["Z", 90 deg], ["X", 270 deg]]',
                                    '[["Z", 180 deg]]'])
                x, y, z = rng.randrange(side), rng.randrange(side), rng.randrange(40)
                fields = (f'turn = {turns}; ' if turns else '') + f'move = [{x} mm, {y} mm, {z} mm];'
                body.append(f'  place i{k} = {p} {{ {fields} }}\n')
            sub = asm(f's{s}g{g}', imports, ''.join(body))
            store[sha(sub)] = sub.decode()
            subs.append(('assembly', f'g{g}', sub))
        body = ''.join(f'  place k{g} = g{g};\n' for g in range(groups))
        body += '  array grid = cube { move = [0 mm, 0 mm, 60 mm]; grid = [[7 mm, 0 mm, 0 mm, 10], [0 mm, 7 mm, 0 mm, 10]]; }\n'
        body += '  array ring = stud { move = [30 mm, 0 mm, 58 mm]; ring = ["Z", 3.6 deg, 100]; }\n'
        body += ('  check clearance(grid) >= 2 mm;\n  check clearance(ring, grid) >= 1 mm;\n'
                 '  check clearance(k0, k1) >= 3 mm;\n  check no_interference;\n')
        root = asm(f'sample{s}', subs + imports[2:], body)
        out.append({'id': f'sample{s}', 'root': root.decode(), 'store': store, 'placements': groups * 100 + 200})
    return out


def freeze() -> int:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    files = {'fixtures.json': {'cases': fixtures()}, 'samples.json': {'samples': samples()}}
    manifest = {'seed': SEED, 'generator_sha256': sha(Path(__file__).read_bytes()), 'files': {}}
    for name, payload in files.items():
        data = (json.dumps(payload, indent=1, sort_keys=True) + '\n').encode()
        (FIXTURES / name).write_bytes(data)
        manifest['files'][name] = sha(data)
    root, store = bolt_field()
    manifest['bolt_field'] = {'root_sha256': sha(root), 'parts': len(store)}
    root, _ = over_cap()
    manifest['over_cap'] = {'root_sha256': sha(root)}
    root, store, info = mixed()
    manifest['mixed'] = {'root_sha256': sha(root), 'units': len(store) + 1, **info}
    h = None
    count = 0
    for h, _ in ten_million():
        count += 1
    manifest['ten_million'] = {'root_sha256': h, 'units': count}
    (FIXTURES / 'manifest.json').write_text(json.dumps(manifest, indent=1, sort_keys=True) + '\n')
    print(json.dumps(manifest, indent=1))
    return 0


if __name__ == '__main__':
    raise SystemExit(freeze() if sys.argv[1:] == ['freeze'] else 2)
