"""The drawing of a chip: cells, filling, supply lines, wires and contacts as shapes on the layers of SKY130, and the GDSII file with them. Whole nanometers."""
from __future__ import annotations

from . import gds, library, rules
from .library import PREFIX, ROW, SITE
from .place import MARGIN, TAP, Floor
from .route import DX, DY, STRAP, WIRE, X0, Grid, Tree

METAL = ((68, 20), (69, 20), (70, 20), (71, 20))  # metal 1 to 4
PIN = ((68, 16), (69, 16), (70, 16), (71, 16))
LABEL = ((68, 5), (69, 5), (70, 5), (71, 5))
LI, LI_PIN, MCON = (67, 20), (67, 16), (67, 44)
CUT = ((68, 44), (69, 44), (70, 44))  # between metal 1 and 2, 2 and 3, 3 and 4
CUT_WIDE = (75, 100, 100)  # half
OUTLINE = (235, 4)  # where the chip ends
# Half of the metal below and above a contact, along x and y (rules m1.4, m1.5, via.4a, m2.4, m2.5, via2.4, m3.4, via3.4, m4.3)
PADS = (((160, 130), (160, 130)), ((140, 185), (165, 165)), ((190, 165), (165, 165)))
FILLERS = ('decap_12', 'decap_8', 'decap_6', 'decap_4', 'decap_3', 'fill_2', 'fill_1')
PIN_LONG = 840  # nm of metal at the edge for each pin of the chip


def fill(made: dict, floor: Floor) -> list:
    """[(cell, row, site)] for every gap in the rows, and the ties."""
    out = []
    for row in range(floor.rows):
        free = [True] * floor.sites
        for x in floor.ties:
            free[x] = False
            out.append((TAP, row, x))
        for name, (r, x) in floor.cells.items():
            if r == row:
                for k in range(x, x + library.sites(made['cells'][name]['cell'])):
                    free[k] = False
        x = 0
        while x < floor.sites:
            if not free[x]:
                x += 1
                continue
            long = 0
            while x + long < floor.sites and free[x + long]:
                long += 1
            while long:
                kind = next(k for k in FILLERS if library.sites(k) <= long)
                out.append((kind, row, x))
                x, long = x + library.sites(kind), long - library.sites(kind)
    return out


def net_shapes(grid: Grid, tree: Tree, ports: dict) -> list:
    """[(layer, datatype, x0, y0, x1, y1)] of one net."""
    out, layer_of = [], lambda n: n // grid.layer
    along: dict = {}
    turns = []
    for a, b in tree.steps:
        if b - a >= grid.layer:
            turns.append(a)
        else:
            along.setdefault(a, set()).add(b)
    # Neighbors on a line that belong to one net are one piece of metal, also where the way does not go from one to the other: a gap would be too narrow.
    step = (1, grid.nx, 1, 2 * grid.nx)
    for n in tree.nodes:
        layer = layer_of(n)
        m = n + step[layer]
        if m in tree.nodes and layer_of(m) == layer and (layer % 2 or m % grid.nx) and (layer in (1, 2)):
            along.setdefault(n, set()).add(m)
    for layer in range(4):
        half, s = WIRE[layer] // 2, step[layer]
        starts = sorted(n for n in along if layer_of(n) == layer)
        done = set()
        for n in starts:
            if n in done:
                continue
            m = n
            while m + s in along.get(m, ()):
                done.add(m)
                m += s
            (x0, y0), (x1, y1) = grid.spot(n), grid.spot(m)
            out.append((*METAL[layer], x0 - half, y0 - half, x1 + half, y1 + half))
    for low in turns:
        layer, (x, y) = layer_of(low), grid.spot(low)
        c = CUT_WIDE[layer]
        out.append((*CUT[layer], x - c, y - c, x + c, y + c))
        for up, (px, py) in enumerate(PADS[layer]):
            out.append((*METAL[layer + up], x - px, y - py, x + px, y + py))
    contacts = {n for n in turns if n < grid.layer}
    for (name, _), t in tree.taps.items():
        if name is None:
            continue
        gx = grid.spot(t.node)[0]
        out.append((*MCON, t.x - 85, t.y - 85, t.x + 85, t.y + 85))
        out.append((*METAL[0], t.x - 145, t.y - 115, t.x + 145, t.y + 115))
        if gx != t.x:
            out.append((*METAL[0], min(gx, t.x) - 70, t.y - 70, max(gx, t.x) + 70, t.y + 70))
        contacts.add(t.node)
    at = {t.node: t.x for (name, _), t in tree.taps.items() if name is not None}
    lows = {n for n in turns if n < grid.layer}

    def reach(n: int) -> tuple:
        """From where to where the metal of a contact goes on metal 1."""
        x = grid.spot(n)[0]
        ends = [*((x - 160, x + 160) if n in lows else ()), *((at[n] - 145, at[n] + 145) if n in at else ())]
        return min(ends), max(ends)
    for n in contacts:  # two contacts side by side, one of them beside the grid
        if n + 1 in contacts and (n + 1) % grid.nx and 0 < reach(n + 1)[0] - reach(n)[1] < 140:
            y = grid.spot(n)[1]
            out.append((*METAL[0], reach(n)[0], y - 130, reach(n + 1)[1], y + 130))
    for n in contacts:  # two contacts one above the other on metal 1 or 2: the gap between their metal is filled
        if n + grid.nx in contacts:
            y = grid.spot(n)[1]
            (a, b), (c, d) = reach(n), reach(n + grid.nx)
            low, high = max(a, c), min(b, d)
            if high - low < 140:  # as wide as metal 1 has to be, towards the side where one of them goes on
                low, high = (low, low + 140) if max(b, d) - low >= 140 else (high - 140, high)
            out.append((*METAL[0], low, y, high, y + DY))
    for n in contacts:  # two contacts corner to corner, too close because one stands beside the grid: metal goes around the corner over the place of this net between them
        for side in (1, -1):
            other, x = n + grid.nx + side, n % grid.nx
            if other not in contacts or not 0 <= x + side < grid.nx:
                continue
            (a, b), (c, d), y = reach(n), reach(other), grid.spot(n)[1]
            gap = c - b if side == 1 else a - d
            if not 0 < gap < 140:
                continue
            if n + side in tree.nodes:  # along the lower line, then up
                low, high = (c, c + 140) if side == 1 else (d - 140, d)
                out += [(*METAL[0], min(a, low), y - 130, max(b, high), y + 130), (*METAL[0], low, y, high, y + DY)]
            elif n + grid.nx in tree.nodes:  # up, then along the upper line
                low, high = (b - 140, b) if side == 1 else (a, a + 140)
                out += [(*METAL[0], min(c, low), y + DY - 130, max(d, high), y + DY + 130), (*METAL[0], low, y, high, y + DY)]
    seconds = lows
    for n in seconds:
        if n + grid.nx in seconds:
            x, y = grid.spot(n)
            out.append((*METAL[1], x - 160, y, x + 160, y + DY))
    thirds = {n - grid.layer for n in turns if layer_of(n) == 1}
    for n in thirds:  # and a wide contact beside a wire of the same net
        for m in (n - grid.nx, n + grid.nx):
            if m + grid.layer in tree.nodes:
                (x, y0), (_, y1) = grid.spot(min(m, n)), grid.spot(max(m, n))
                wide = 160 if m in seconds else 70
                out.append((*METAL[1], x - max(wide, 0), y0, x + max(wide, 0), y1))
    fourths = thirds | {n - 2 * grid.layer for n in turns if layer_of(n) == 2}
    for n in fourths:  # two contacts side by side on metal 3
        if n + 1 in fourths and (n + 1) % grid.nx:
            x, y = grid.spot(n)
            out.append((*METAL[2], x, y - 165, x + DX, y + 165))
    for (name, port) in tree.taps:
        if name is None:
            out.append((*METAL[2], *port_box(grid, ports[port])))
    return sorted(set(out))


def port_box(grid: Grid, port: tuple) -> tuple:
    side, (a, _) = port
    y = grid.spot(a)[1]
    whole = grid.nx * SITE
    return (0, y - 150, PIN_LONG, y + 150) if side == 'left' else (whole - PIN_LONG, y - 150, whole, y + 150)


def supply_shapes(grid: Grid) -> list:
    """The wide lines on metal 4 and their contacts down to every rail."""
    out, high = [], grid.floor.rows * ROW
    row = lambda x, each, many: [x + each * (2 * k - many + 1) // 2 for k in range(many)]
    for kind, c in grid.straps:
        x, half = X0 + DX * c, STRAP // 2
        out.append((*METAL[3], x - half, -240, x + half, high + 240))
        for r in range(grid.floor.rows + 1):
            if (r % 2 == 0) != (kind == 'VGND'):
                continue
            y = r * ROW
            out += [(*CUT[0], v - 75, y - 75, v + 75, y + 75) for v in row(x, 320, 4)]
            out += [(*CUT[1], v - 100, y - 100, v + 100, y + 100) for v in row(x, 400, 3)]
            out += [(*CUT[2], v - 100, y - 100, v + 100, y + 100) for v in row(x, 400, 3)]
            out.append((*METAL[1], x - half, y - 185, x + half, y + 185))
            out.append((*METAL[2], x - half, y - 165, x + half, y + 165))
    return out


def draw(name: str, made: dict, floor: Floor, grid: Grid, trees: dict, ports: dict) -> dict:
    """{name of a cell: gds.Cell} with the chip as the last one."""
    top = gds.Cell()
    used = []

    def put(kind: str, row: int, site: int) -> None:
        if kind not in used:
            used.append(kind)
        x, y = (site + MARGIN) * SITE, row * ROW
        top.places.append((PREFIX + kind, (x, y + ROW), True, 0) if row % 2 else (PREFIX + kind, (x, y), False, 0))
    for n, (row, site) in floor.cells.items():
        put(made['cells'][n]['cell'], row, site)
    for kind, row, site in fill(made, floor):
        put(kind, row, site)
    whole, high = grid.nx * SITE, floor.rows * ROW
    top.rect(OUTLINE, 0, -240, whole, high + 240)
    drawn = [shape for net in sorted(trees) for shape in net_shapes(grid, trees[net], ports)]
    for key, (least, _) in rules.HOLES.items():  # what a net runs around closely is filled
        drawn += [(*key, *box) for hole in rules.small_holes(rules._Shapes([d[2:] for d in drawn if d[:2] == key]), least) for box in hole]
    for shape in drawn:
        top.rect(shape[:2], *shape[2:])
    for shape in supply_shapes(grid):
        top.rect(shape[:2], *shape[2:])
    for port, at in ports.items():
        x0, y0, x1, y1 = port_box(grid, at)
        top.rect(PIN[2], x0, y0, x1, y1)
        if port not in trees:  # an input that nothing reads still has its pin
            top.rect(METAL[2], x0, y0, x1, y1)
        top.texts.append((*LABEL[2], ((x0 + x1) // 2, (y0 + y1) // 2), port))
    for kind, c in grid.straps:
        x = X0 + DX * c
        top.rect(PIN[3], x - STRAP // 2, -240, x + STRAP // 2, high + 240)
        top.texts.append((*LABEL[3], (x, high // 2), kind))
    cells = {PREFIX + k: _cell(k) for k in sorted(used)}
    cells[name] = top
    return cells


def _cell(kind: str) -> gds.Cell:
    c = library.cell(kind)
    return gds.Cell([(layer, t, tuple(zip(ps[::2], ps[1::2]))) for layer, t, ps in c['shapes']], [(a, b, (x, y), said) for a, b, x, y, said in c['texts']])
