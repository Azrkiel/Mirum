"""The drawing of a chip measured again: read back from the GDSII file, against the rules of the process and against the circuit that was meant.

``measure`` checks what Mirum draws itself, which is metal 1 to 4 and the contacts between them, together with the metal of the cells: how wide, how far apart, how large, and
how much metal lies around each contact. Below metal 1 a chip is the factory's own cells side by side, on the grid that they are made for, and that is checked, too.
``connected`` follows the metal from shape to shape and compares what hangs together with the netlist. Both look at nothing but the file and the netlist, so they do not repeat
a mistake of the router. The rules are those of the SKY130 process as its maker publishes them; each has its name there.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict

from . import gds, library
from .library import PREFIX, ROW, SITE

# layer: (name, least width, least distance, least area in nm2, rule for each)
METALS = {(67, 20): ('local', 170, 170, 0, ('li.1', 'li.3', '')), (68, 20): ('metal 1', 140, 140, 83_000, ('m1.1', 'm1.2', 'm1.6')), (69, 20): ('metal 2', 140, 140, 67_600, ('m2.1', 'm2.2', 'm2.6')),
          (70, 20): ('metal 3', 300, 300, 240_000, ('m3.1', 'm3.2', 'm3.6')), (71, 20): ('metal 4', 300, 300, 240_000, ('m4.1', 'm4.2', 'm4.4a'))}
WIDE, WIDE_APART = 3000, {(68, 20): 280, (69, 20): 280, (70, 20): 400, (71, 20): 400}  # metal wider than 3 um keeps more distance (m1.3a and so on)
# contact: (name, size, least distance, metal below, (all around, on two opposite sides), metal above, the same, rules)
CUTS = {(67, 44): ('contact to metal 1', 170, 190, (67, 20), (0, 0), (68, 20), (30, 60), ('ct.1', 'ct.2', 'ct.4', 'm1.4')),
        (68, 44): ('contact to metal 2', 150, 170, (68, 20), (55, 85), (69, 20), (55, 85), ('via.1a', 'via.2', 'via.4a', 'm2.4')),
        (69, 44): ('contact to metal 3', 200, 200, (69, 20), (40, 85), (70, 20), (65, 65), ('via2.1a', 'via2.2', 'via2.4', 'm3.4')),
        (70, 44): ('contact to metal 4', 200, 200, (70, 20), (60, 90), (71, 20), (65, 65), ('via3.1', 'via3.2', 'via3.4', 'm4.3'))}
HOLES = {(68, 20): (140_000, 'm1.7'), (69, 20): (140_000, 'm2.7')}  # nm2: the smallest hole in a piece of metal
OUTLINE = (235, 4)
BIN = 4000  # nm: how the shapes are sorted to find neighbors


class _Shapes:
    """Rectangles of one layer, found by where they are."""

    def __init__(self, boxes):
        self.boxes = sorted(set(boxes))
        self.bins = defaultdict(list)
        for k, (x0, y0, x1, y1) in enumerate(self.boxes):
            for i in range(x0 // BIN, x1 // BIN + 1):
                for j in range(y0 // BIN, y1 // BIN + 1):
                    self.bins[i, j].append(k)
        self.group = self._groups()

    def near(self, x0, y0, x1, y1) -> set:
        """The numbers of the rectangles that touch a box."""
        out = set()
        for i in range(x0 // BIN, x1 // BIN + 1):
            for j in range(y0 // BIN, y1 // BIN + 1):
                for k in self.bins.get((i, j), ()):
                    b = self.boxes[k]
                    if b[0] <= x1 and x0 <= b[2] and b[1] <= y1 and y0 <= b[3]:
                        out.add(k)
        return out

    def _groups(self) -> list:
        """Which rectangles are one piece of metal: they share more than a corner."""
        parent = list(range(len(self.boxes)))

        def top(k):
            while parent[k] != k:
                parent[k] = k = parent[parent[k]]
            return k
        for k, b in enumerate(self.boxes):
            for m in self.near(*b):
                if m > k:
                    c = self.boxes[m]
                    if min(b[2], c[2]) - max(b[0], c[0]) + min(b[3], c[3]) - max(b[1], c[1]) > 0:
                        parent[top(m)] = top(k)
        return [top(k) for k in range(len(parent))]

    def covers(self, x0, y0, x1, y1) -> bool:
        """Whether a box is all metal."""
        left = [(x0, y0, x1, y1)]
        for k in self.near(x0, y0, x1, y1):
            b, again = self.boxes[k], []
            for a in left:
                again += _without(a, b)
            left = again
            if not left:
                return True
        return not left

    def area(self, numbers) -> int:
        """Of rectangles that may lie on each other, counted once."""
        done, total = [], 0
        for k in numbers:
            left = [self.boxes[k]]
            for d in done:
                left = [p for a in left for p in _without(a, d)]
            done.append(self.boxes[k])
            total += sum((a[2] - a[0]) * (a[3] - a[1]) for a in left)
        return total


def _without(a: tuple, b: tuple) -> list:
    """What is left of the box ``a`` without ``b``."""
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    if x0 >= x1 or y0 >= y1:
        return [a]
    out = []
    if a[1] < y0:
        out.append((a[0], a[1], a[2], y0))
    if y1 < a[3]:
        out.append((a[0], y1, a[2], a[3]))
    if a[0] < x0:
        out.append((a[0], y0, x0, y1))
    if x1 < a[2]:
        out.append((x1, y0, a[2], y1))
    return out


def _load(cells: dict, name: str) -> tuple[dict, list]:
    """({layer: _Shapes}, [the boxes of each contact layer as drawn])"""
    wanted = {*METALS, *CUTS}
    boxes = defaultdict(list)
    for layer, kind, points, _ in gds.flat(cells, name, wanted):
        boxes[layer, kind] += gds.rects(points)
    return {k: _Shapes(boxes[k]) for k in wanted}


def measure(data: bytes, name: str, most: int = 200) -> list:
    """[{rule, says, at: (x, y) in um}] of everything against the rules."""
    cells, out = gds.read(data), []
    layers = _load(cells, name)

    def bad(rule: str, says: str, box) -> None:
        if len(out) < most:
            out.append({'rule': rule, 'says': says, 'at': (round((box[0] + box[2]) / 2000, 3), round((box[1] + box[3]) / 2000, 3))})
    for key, (metal, width, apart, area, rules) in METALS.items():
        s = layers[key]
        if key == (67, 20):
            continue  # inside the cells and between them this is the factory's own
        for k, b in enumerate(s.boxes):
            if min(b[2] - b[0], b[3] - b[1]) < width and not _thick(s, b, width):
                bad(rules[0], f'{metal} is {min(b[2] - b[0], b[3] - b[1])} nm wide, and {width} is the least', b)
        for k, b in enumerate(s.boxes):
            for m in s.near(b[0] - WIDE_APART[key], b[1] - WIDE_APART[key], b[2] + WIDE_APART[key], b[3] + WIDE_APART[key]):
                if m <= k:
                    continue
                c = s.boxes[m]
                dx, dy = max(b[0], c[0]) - min(b[2], c[2]), max(b[1], c[1]) - min(b[3], c[3])
                need = WIDE_APART[key] if any(min(q[2] - q[0], q[3] - q[1]) > WIDE for q in (b, c)) else apart
                if (dx <= 0 and dy <= 0) or max(dx, 0) ** 2 + max(dy, 0) ** 2 >= need ** 2:
                    continue
                gap = _between(b, c)
                if dx > 0 and dy > 0:
                    # Corner to corner counts between two corners of the metal. Where more metal goes on beside a corner of a rectangle, its own sides are measured.
                    if not (_corner(s, b, c) and _corner(s, c, b)):
                        continue
                elif s.group[k] == s.group[m] and (s.covers(*gap) if gap[0] < gap[2] and gap[1] < gap[3] else _bridged(s, gap)):
                    continue
                bad(rules[1], f'two pieces of {metal} are {round((max(dx, 0) ** 2 + max(dy, 0) ** 2) ** 0.5)} nm apart, and {need} is the least', gap)
        pieces = defaultdict(list)
        for k, g in enumerate(s.group):
            pieces[g].append(k)
        for there in pieces.values():
            if area and (got := s.area(there)) < area:
                bad(rules[2], f'a piece of {metal} has {got / 1e6:.4f} um2, and {area / 1e6:g} is the least', s.boxes[there[0]])
        if key in HOLES:
            for hole in small_holes(s, HOLES[key][0]):
                got = sum((b[2] - b[0]) * (b[3] - b[1]) for b in hole)
                bad(HOLES[key][1], f'a hole in {metal} has {got / 1e6:.4f} um2, and {HOLES[key][0] / 1e6:g} is the least', hole[0])
    for key, (what, size, apart, low, low_more, high, high_more, rules) in CUTS.items():
        s = layers[key]
        for k, b in enumerate(s.boxes):
            if (b[2] - b[0], b[3] - b[1]) != (size, size):
                bad(rules[0], f'a {what} is {b[2] - b[0]} x {b[3] - b[1]} nm, and has to be {size} x {size}', b)
            for m in s.near(b[0] - apart, b[1] - apart, b[2] + apart, b[3] + apart):
                if m > k:
                    c = s.boxes[m]
                    dx, dy = max(b[0], c[0]) - min(b[2], c[2]), max(b[1], c[1]) - min(b[3], c[3])
                    if max(dx, 0) ** 2 + max(dy, 0) ** 2 < apart ** 2:
                        bad(rules[1], f'two of {what} are closer than {apart} nm', b)
            for metal, (around, two), rule in ((low, low_more, rules[2]), (high, high_more, rules[3])):
                m = layers[metal]
                if not any(m.covers(b[0] - x, b[1] - y, b[2] + x, b[3] + y) for x, y in ((two, around), (around, two))):
                    bad(rule, f'{METALS[metal][0]} does not reach {around} nm, and {two} nm on two sides, around a {what}', b)
    out += _cells(cells, name, most - len(out))
    return out


def _thick(s: _Shapes, b: tuple, width: int) -> bool:
    """Whether a narrow rectangle is only a slice of something wide enough: every part of it lies in a square of metal of the least width."""
    x0, y0, x1, y1 = b
    flat = x1 - x0 >= y1 - y0
    low, high, thin0, thin1 = (x0, x1, y0, y1) if flat else (y0, y1, x0, x1)
    at = low
    while at < high:
        to = min(max(at + 1, min(at + width, high)), high)
        a = max(min(at, high - width), low) if high - low >= width else None
        found = False
        for shift in {thin1 - width, thin0, *(q[1] if flat else q[0] for k in s.near(*b) for q in (s.boxes[k],))}:
            if not thin1 - width <= shift <= thin0:
                continue
            for start in ((a,) if a is not None else (low, high - width, *(q[0] if flat else q[1] for k in s.near(*b) for q in (s.boxes[k],)))):
                if start <= at and to <= start + width and s.covers(*((start, shift, start + width, shift + width) if flat else (shift, start, shift + width, start + width))):
                    found = True
                    break
            if found:
                break
        if not found:
            return False
        at = to
    return True


def _between(b: tuple, c: tuple) -> tuple:
    """The box between two rectangles."""
    x = sorted((max(b[0], c[0]), min(b[2], c[2])))
    y = sorted((max(b[1], c[1]), min(b[3], c[3])))
    return x[0], y[0], x[1], y[1]


def _corner(s: _Shapes, b: tuple, c: tuple) -> bool:
    """Whether the corner of ``b`` that looks at ``c`` is a corner of the whole piece of metal."""
    right, up = c[0] >= b[2], c[1] >= b[3]
    x, y = b[2] if right else b[0], b[3] if up else b[1]
    beside = (x, y - 1, x + 1, y) if right and up else (x, y, x + 1, y + 1) if right else (x - 1, y - 1, x, y) if up else (x - 1, y, x, y + 1)
    above = (x - 1, y, x, y + 1) if right and up else (x - 1, y - 1, x, y) if right else (x, y, x + 1, y + 1) if up else (x, y - 1, x + 1, y)
    return not s.covers(*beside) and not s.covers(*above)


def small_holes(s: _Shapes, least: int) -> list:
    """Every hole in the metal that is smaller than ``least``, as the boxes that it is made of."""
    reach, out, seen = 1200, [], set()
    for x0, _, x1, y in s.boxes:
        there = s.near(x0 - reach, y - reach, x1 + reach, y + reach)
        for start in sorted({s.boxes[k][2] for k in there if x0 <= s.boxes[k][2] < x1 and s.boxes[k][1] <= y < s.boxes[k][3]}):
            # The lower left corner of a hole lies on one piece and beside another.
            if (start, y) in seen or s.covers(start, y, start + 1, y + 1):
                continue
            seen.add((start, y))
            low_x, high_x, low_y, high_y = start - reach, start + reach, y - reach, y + reach
            near = [s.boxes[k] for k in s.near(low_x, low_y, high_x, high_y)]
            xs = sorted({low_x, high_x, *(v for b in near for v in (b[0], b[2]) if low_x < v < high_x)})
            ys = sorted({low_y, high_y, *(v for b in near for v in (b[1], b[3]) if low_y < v < high_y)})
            full = [[False] * (len(ys) - 1) for _ in range(len(xs) - 1)]
            for b in near:
                for i in range(bisect_left(xs, max(b[0], low_x)), bisect_left(xs, min(b[2], high_x))):
                    for j in range(bisect_left(ys, max(b[1], low_y)), bisect_left(ys, min(b[3], high_y))):
                        full[i][j] = True
            stack, found, open_ = [(bisect_left(xs, start), bisect_left(ys, y))], set(), False
            while stack and not open_:
                i, j = stack.pop()
                if (i, j) in found:
                    continue
                if i in (0, len(xs) - 2) or j in (0, len(ys) - 2):
                    open_ = True
                found.add((i, j))
                stack += [q for q in ((i - 1, j), (i + 1, j), (i, j - 1), (i, j + 1)) if 0 <= q[0] < len(xs) - 1 and 0 <= q[1] < len(ys) - 1 and not full[q[0]][q[1]]]
            boxes = [(xs[i], ys[j], xs[i + 1], ys[j + 1]) for i, j in sorted(found)]
            if not open_ and sum((b[2] - b[0]) * (b[3] - b[1]) for b in boxes) < least:
                out.append(boxes)
    return [list(b) for b in dict.fromkeys(map(tuple, out))]


def _bridged(s: _Shapes, gap: tuple) -> bool:
    """Two rectangles that meet in a corner: fine when metal closes it on one side."""
    x0, y0, x1, y1 = gap
    return any(s.covers(*q) for q in ((x0 - 1, y0 - 1, x1 + 1, y1), (x0 - 1, y0, x1 + 1, y1 + 1), (x0 - 1, y0 - 1, x1, y1 + 1), (x0, y0 - 1, x1 + 1, y1 + 1)))


def _cells(cells: dict, name: str, most: int) -> list:
    """The cells: only the factory's, unchanged, on their grid, each row full from end to end, and nothing twice."""
    from . import layout
    out, rows = [], defaultdict(list)

    def bad(rule, says, x, y):
        if len(out) < most:
            out.append({'rule': rule, 'says': says, 'at': (round(x / 1000, 3), round(y / 1000, 3))})
    known = library.load()['cells']
    for kind in {k for k, *_ in cells[name].places}:
        own = kind.removeprefix(PREFIX)
        if own not in known or sorted(cells[kind].shapes) != sorted(layout._cell(own).shapes) or cells[kind].places:
            bad('cell', f'{kind} is not the cell of the library', 0, 0)
    for kind, (x, y), mirrored, turns in cells[name].places:
        own = kind.removeprefix(PREFIX)
        if own not in known:
            continue
        low = y - ROW if mirrored else y
        row = low // ROW
        if turns or x % SITE or low % ROW or mirrored != bool(row % 2):
            bad('grid', f'{own} is not on the grid of the cells', x, y)
        rows[row].append((x, x + known[own]['size'][0], own))
    ends = {(min(a for a, *_ in there), max(b for _, b, _ in there)) for there in rows.values()}
    if len(ends) > 1:
        bad('rows', 'the rows are not equally long', 0, 0)
    for row, there in sorted(rows.items()):
        there.sort()
        for (a, b, one), (c, d, two) in zip(there, there[1:]):
            if b != c:
                bad('rows', f'{one} and {two} overlap' if b > c else f'there is a gap between {one} and {two}', b, row * ROW + ROW / 2)
        ties = [(a + b) / 2 for a, b, kind in there if kind.startswith('tap')]
        for a, b, kind in there:
            middles = [(t + u) / 2 for t, u in zip(ties, ties[1:]) if a < (t + u) / 2 < b]
            if not kind.startswith(('tap', 'fill', 'decap')) and max(min((abs(x - t) for t in ties), default=1e9) for x in (a, b, *middles)) > 15_000:
                bad('LU.2', f'{kind} is more than 15 um from the next tie', a, row * ROW + ROW / 2)
    return out


def connected(data: bytes, name: str, made: dict, floor, margin: int) -> list:
    """What the metal joins against what the netlist says: [{says, at}], empty when they are the same."""
    cells = gds.read(data)
    layers = _load(cells, name)
    order = [(67, 20), (68, 20), (69, 20), (70, 20), (71, 20)]
    start, total = {}, 0
    for key in order:
        start[key] = total
        total += len(layers[key].boxes)
    parent = list(range(total))

    def top(k):
        while parent[k] != k:
            parent[k] = k = parent[parent[k]]
        return k
    for key in order:
        for k, g in enumerate(layers[key].group):
            parent[top(start[key] + k)] = top(start[key] + g)
    for key, (_, _, _, low, _, high, _, _) in CUTS.items():
        for b in layers[key].boxes:
            there = [start[m] + k for m in (low, high) for k in layers[m].near(b[0] + 1, b[1] + 1, b[2] - 1, b[3] - 1)]
            for k in there[1:]:
                parent[top(k)] = top(there[0])
    piece = lambda key, box: {top(start[key] + k) for k in layers[key].near(box[0] + 1, box[1] + 1, box[2] - 1, box[3] - 1)}
    out, belongs, seen = [], {}, {}
    names = {'li1': (67, 20), 'met1': (68, 20)}

    def join(net: str, where: str, key, box) -> None:
        for p in piece(key, box):
            at = (round((box[0] + box[2]) / 2000, 3), round((box[1] + box[3]) / 2000, 3))
            if belongs.setdefault(p, net) != net:
                out.append({'says': f'{where} belongs to {net}, and its metal hangs together with {belongs[p]}', 'at': at})
            seen.setdefault(net, {}).setdefault(p, (where, at))
    supply = {'VPWR': 'VPWR', 'VGND': 'VGND'}
    for c, (row, site) in floor.cells.items():
        cell = made['cells'][c]
        x, y = (site + margin) * SITE, row * ROW
        for pin, at in library.cell(cell['cell'])['pins'].items():
            net = supply.get(pin) or cell['pins'].get(pin)
            if net is None:
                continue
            for layer, a, b, u, v in at['at']:
                if layer in names and u - a >= 170 and v - b >= 170:
                    join(net, f'{pin} of {c}', names[layer], (x + a, y + ROW - v, x + u, y + ROW - b) if row % 2 else (x + a, y + b, x + u, y + v))
    for layer, kind, (x, y), said in cells[name].texts:
        if (layer, kind) in ((70, 5), (71, 5)):
            join(said, f'the pin {said}', (layer, 20), (x - 5, y - 5, x + 5, y + 5))
    for net, pieces in sorted(seen.items()):
        if len(pieces) > 1:
            (a, _), (b, at) = list(pieces.values())[:2]
            out.append({'says': f'{net} is in {len(pieces)} pieces: {a} and {b} do not hang together', 'at': at})
    for net in {n for c in made['cells'].values() for n in c['pins'].values()} | set(made['ports']):
        if net not in seen:
            out.append({'says': f'{net} is nowhere in the drawing', 'at': (0, 0)})
    return out
