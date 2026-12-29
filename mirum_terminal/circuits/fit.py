"""Whether a circuit board fits where an assembly puts it. That no two parts overlap is measured elsewhere, and is not enough: a board can hang in
the air, stand on its own solder joints, or have a socket that no plug and no wire can reach.

``of_look`` keeps what this needs to know about a board when the engine has made it. ``check`` runs in the build process, on the finished solids.
"""
from __future__ import annotations

import math

LEGS = 2.0  # mm that the soldered legs of a part stand out below the board
PLUG = 17.0  # mm above the board that a plug on a pin header takes: 2.5 mm of plastic and a 14 mm plug, with a little air
WIRE = 2.0  # mm: how thick a wire, with its insulation, is taken to be
HELD = 0.4  # of the ring around a screw hole has to lie on something
MOST_CELLS = 16_000_000  # of the grid in which a way for a wire is looked for
FINEST, COARSEST = 0.5, 2.0  # mm: its cells
OUTSIDE = 'outside'


def of_look(look: dict) -> dict:
    """What a housing has to respect, in the board's own coordinates: from the lower left corner of its lower side."""
    from .solid import CONNECTOR
    screws = [h for h in look['holes'] if not h['via'] and not h['plated'] and 'to' not in h]
    plugs = []
    for p in look['parts']:
        kind = (p.get('footprint') or '').rpartition(':')[2]
        if CONNECTOR.match(p['name']) or CONNECTOR.match(p.get('footprint') or ''):
            plugs.append({'name': p['name'], 'corners': [list(c) for c in p['corners']], 'height': p['height'] or 1.0, 'back': bool(p['back']), 'pins': 'header' in kind.lower()})
    return {'thick': look['thickness'], 'screws': [[*h['at'], h['width']] for h in screws],
            'legs': [[*h['at'], h['width'], h.get('part') or ''] for h in look['holes'] if h['plated'] and not h['via'] and 'to' not in h], 'plugs': plugs}


class _Placed:
    """One circuit board in an assembly, with the parts around it."""

    def __init__(self, name: str, item: int, fit: dict, base, around: list, own: list, shapes: dict, build):
        self.name, self.item, self.fit, self.base, self.around, self.own, self.shapes, self.build = name, item, fit, base, around, own, shapes, build

    def hits(self, probe, box) -> list:
        """[(volume in common, leaf)] of a solid given in the board's coordinates, with every part around it."""
        from engineering.program import assembly_tree
        there = assembly_tree.box_of(self.base, box)
        out = []
        for leaf in self.around:
            if all(there[k] < leaf.box[k + 3] and leaf.box[k] < there[k + 3] for k in range(3)):
                shared = self.build.overlap(probe, self.shapes[leaf.part], assembly_tree.compose(assembly_tree.inverse(self.base), leaf.t))
                if shared > 1e-3:
                    out.append((shared, leaf))
        return out


def _cylinder(x, y, low, high, outer, inner=0.0):
    import cadquery as cq
    made = cq.Workplane('XY', origin=(x, y, low)).circle(outer)
    made = (made.circle(inner) if inner else made).extrude(high - low)
    return made.val().wrapped, (x - outer, y - outer, low, x + outer, y + outer, high)


def _block(corners, low, high, less=0.2):
    """The prism over the four corners of a part, a little smaller all around."""
    import cadquery as cq
    mx, my = (sum(c[k] for c in corners) / 4 for k in (0, 1))
    inner = []
    for x, y in corners:
        far = math.hypot(x - mx, y - my) or 1.0
        inner.append((mx + (x - mx) * max(0.1, 1 - less * math.sqrt(2) / far), my + (y - my) * max(0.1, 1 - less * math.sqrt(2) / far)))
    made = cq.Workplane('XY', origin=(0, 0, low)).polyline(inner).close().extrude(high - low)
    return made.val().wrapped, (min(x for x, _ in inner), min(y for _, y in inner), low, max(x for x, _ in inner), max(y for _, y in inner), high)


def _and(names) -> str:
    names = list(dict.fromkeys(names))
    return names[0] if len(names) == 1 else f'{", ".join(names[:-1])} and {names[-1]}'


def _row(ok: bool, text: str) -> dict:
    return {'name': text, 'passed': ok}


def _stands(b: _Placed, touching) -> dict:
    thick, screws = b.fit['thick'], b.fit['screws']
    if not screws:
        held = [other.name for one, other in touching if one.board and one.item == b.item and other in b.around] + [
            one.name for one, other in touching if other.board and other.item == b.item and one in b.around]
        return _row(bool(held), f'{b.name}: {_and(held)} holds it' if held else f'{b.name}: nothing holds it. It has no screw holes, and touches nothing')
    loose = []
    for n, (x, y, wide) in enumerate(screws, 1):
        inner, outer = wide / 2 + 0.1, wide / 2 + 1.2
        ring = math.pi * (outer ** 2 - inner ** 2) * 0.3
        below, box = _cylinder(x, y, -0.3, 0, outer, inner)
        under = sum(v for v, _ in b.hits(below, box))
        above, box = _cylinder(x, y, thick, thick + 0.3, outer, inner)
        # The head of a screw lies on the upper side too, and holds nothing by itself. What a board hangs from is larger.
        over = sum(v for v, leaf in b.hits(above, box) if sorted(leaf.box[k + 3] - leaf.box[k] for k in range(3))[1] > 12)
        if max(under, over) < HELD * ring:
            loose.append(f'hole_{n}')
    many = len(screws)
    if loose:
        return _row(False, f'{b.name}: nothing holds it at {_and(loose)}. A post has to touch the board there, around the screw')
    return _row(True, f'{b.name}: it is held at {"its screw hole" if many == 1 else f"each of its {many} screw holes"}')


def _legs(b: _Placed) -> dict | None:
    if not b.fit['legs']:
        return None
    bad = {}
    back = {p['name'] for p in b.fit['plugs'] if p['back']}
    for x, y, wide, part in b.fit['legs']:
        low, high = (b.fit['thick'], b.fit['thick'] + LEGS) if part in back else (-LEGS, 0)
        probe, box = _cylinder(x, y, low, high, wide / 2)
        for _, leaf in b.hits(probe, box):
            bad.setdefault(leaf.name, []).append(part)
    if bad:
        return _row(False, f'{b.name}: the soldered legs of ' + '; of '.join(f'{_and(parts)} hit {other}' for other, parts in bad.items()) + f'. They stand out {LEGS:g} mm under the board')
    return _row(True, f'{b.name}: there is room for the soldered legs under it')


def _plugs(b: _Placed, joined) -> dict | None:
    headers = [p for p in b.fit['plugs'] if p['pins']]
    if not headers:
        return None
    bad = {}
    for p in headers:
        low, high = (b.fit['thick'] + p['height'], b.fit['thick'] + PLUG) if not p['back'] else (-PLUG, -p['height'])
        probe, box = _block(p['corners'], low, high)
        for _, leaf in b.hits(probe, box):
            if (b.item, p['name'], leaf.item) not in joined:  # its own wires come out of the plug
                bad.setdefault(leaf.name, []).append(p['name'])
    if bad:
        return _row(False, f'{b.name}: no room for the plug on ' + '; on '.join(f'{_and(names)}, because {other} is in the way' for other, names in bad.items()) +
                    f'. A plug on a pin header reaches {PLUG:g} mm above the board')
    return _row(True, f'{b.name}: there is room for the plug{"s" * (len(headers) > 1)} on {_and(p["name"] for p in headers)}')


# ------------------------------------------------------------------ the way of a wire

class Space:
    """The free room in and around an assembly, as a grid of small cubes. A wire can go where it keeps clear of every surface, and two places are joined
    when the wire can go from one to the other. The grid errs on the side of the wall: what it calls a way is one."""

    def __init__(self, leaves, shapes: dict, box):
        import numpy as np
        from scipy import ndimage
        self.np, self.ndimage = np, ndimage
        size = [high - low + 24 for low, high in zip(*box)]
        self.cell = min(COARSEST, max(FINEST, (math.prod(size) / MOST_CELLS) ** (1 / 3)))
        self.need = WIRE / 2 + 0.87 * self.cell  # half the diagonal of a cell on top, for where in its cell a surface is
        self.opening = max(5, math.ceil(2 * (self.need + 1.8 * self.cell)))  # mm: a round opening this wide is always found
        pad = self.need + 3 * self.cell
        self.origin = np.array([low - pad for low in box[0]])
        self.shape = tuple(int(math.ceil((high - low + 2 * pad) / self.cell)) + 1 for low, high in zip(*box))
        self.meshes, self.shapes = {}, shapes
        wall = np.zeros(self.shape, dtype=bool)
        for leaf in leaves:
            wall[tuple(self.cells(leaf).T)] = True
        self.free = ndimage.distance_transform_edt(~wall) * self.cell >= self.need
        self.room, _ = ndimage.label(self.free)
        self.out = int(self.room[0, 0, 0])

    def cells(self, leaf):
        """The cells that the surface of a part goes through."""
        np = self.np
        found = [np.unique(cells) for cells, _ in self.surface(leaf)]
        return np.column_stack(np.unravel_index(np.unique(np.concatenate(found)), self.shape))

    def surface(self, leaf):
        """Places on the surface of a part, close together, a few at a time: (the cell of each as one number, which sorts faster than three, the places)."""
        np = self.np
        if leaf.part not in self.meshes:
            import cadquery as cq
            points, faces = cq.Shape(self.shapes[leaf.part]).tessellate(self.cell / 5, 0.3)
            self.meshes[leaf.part] = np.array([p.toTuple() for p in points])[np.array(faces)]
        place = np.array(leaf.matrix).reshape(3, 4)
        corners = self.meshes[leaf.part] @ place[:, :3].T + place[:, 3]
        a, u, v = corners[:, 0], corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]
        long = np.sqrt(np.maximum((u ** 2).sum(1), np.maximum((v ** 2).sum(1), ((u - v) ** 2).sum(1))))
        steps = np.ceil(long / (0.6 * self.cell)).astype(int).clip(1)
        for n in np.unique(steps):
            i, j = np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing='ij')
            inside = i + j <= n
            s, t = i[inside] / n, j[inside] / n
            chosen = np.flatnonzero(steps == n)
            for part in np.array_split(chosen, max(1, len(chosen) * len(s) // 2_000_000)):
                at = (a[part, None] + s[None, :, None] * u[part, None] + t[None, :, None] * v[part, None]).reshape(-1, 3)
                x, y, z = np.floor((at - self.origin) / self.cell).astype(np.int64).T
                yield (x * self.shape[1] + y) * self.shape[2] + z, at

    def around(self, cells) -> set:
        """The rooms that a wire which starts at one of these cells can be in."""
        np = self.np
        reach = int(math.ceil(self.need / self.cell)) + 2
        low, high = np.maximum(cells.min(0) - reach, 0), np.minimum(cells.max(0) + reach + 1, self.shape)
        there = np.zeros(high - low, dtype=bool)
        there[tuple((cells - low).T)] = True
        near = self.ndimage.distance_transform_edt(~there) * self.cell <= self.need + 1.5 * self.cell
        rooms = self.room[tuple(slice(a, b) for a, b in zip(low, high))]
        return set(np.unique(rooms[near]).tolist()) - {0}


def _wires(boards: list, leaves, shapes, box, wanted) -> tuple[list, list]:
    """(checks, notes). ``wanted``: [{board: a placement, plug: J1, to: a placement or outside}], or None where nobody said where the wires go."""
    if not any(b.fit['plugs'] for b in boards):
        return [], []
    space = Space(leaves, shapes, box)
    rows, notes = [], []
    for b in boards:
        # A wire starts at the body that stands for the connector on the board.
        starts = {p['name']: space.around(cells) if (cells := _body(space, b, p)) is not None else set() for p in b.fit['plugs']}
        if wanted is None:
            shut = [n for n, rooms in starts.items() if space.out not in rooms]
            if shut:
                notes.append(f'{b.name}: a wire of {WIRE:g} mm finds no way from {_and(shut)} to the outside.')
            continue
        for w in (w for w in wanted if w['board'] == b.item):
            if w['to'] == OUTSIDE:
                ok, where = space.out in starts.get(w['plug'], ()), 'the outside'
            else:
                there = [leaf for leaf in leaves if leaf.item == w['to']]
                where = there[0].name.partition(':')[0]
                ok = bool(starts.get(w['plug'], set()) & set().union(*(space.around(space.cells(leaf)) for leaf in there)))
            rows.append(_row(ok, f'{b.name}: a wire finds its way from {w["plug"]} to {where}' if ok else
                             f'{b.name}: a wire of {WIRE:g} mm finds no way from {w["plug"]} to {where}. ' + (
                                 f'The housing needs an opening of at least {space.opening} mm for it' if w['to'] == OUTSIDE else f'Leave a gap of at least {space.opening} mm between the two')))
    return rows, notes


def _body(space, b: _Placed, plug: dict):
    """The cells of the surface of a connector's body."""
    from engineering.program import assembly_tree
    np = space.np
    x, y = (sum(c[k] for c in plug['corners']) / 4 for k in (0, 1))
    z = -plug['height'] / 2 if plug['back'] else b.fit['thick'] + plug['height'] / 2
    at = [float(v) for v in assembly_tree.apply(b.base, (x, y, z))]
    leaf = min((leaf for leaf in b.own), key=lambda leaf: max(max(leaf.box[k] - at[k], at[k] - leaf.box[k + 3], 0) for k in range(3)) + 1e-3 * sum(
        abs((leaf.box[k] + leaf.box[k + 3]) / 2 - at[k]) for k in range(3)), default=None)
    return None if leaf is None else np.asarray(space.cells(leaf))


def check(leaves, touching, compiled, shapes: dict, build, box, wanted=None, joined=()) -> tuple[list, list]:
    """(checks, notes) about every circuit board of an assembly. ``joined``: (a board, J1, a wire that ends there), by their places in the assembly. ``leaves`` and ``touching`` are ``worker.Between``'s. Where nobody said what goes where
    (``wanted`` is None), what is wrong is a note: a housing may be half done, or held in a way that Mirum does not see."""
    from mirum_terminal.assembly import board_title
    known = dict(compiled.model.boards)
    groups: dict = {}
    for leaf in leaves:
        if leaf.board:
            groups.setdefault(leaf.board, []).append(leaf)
    boards = []
    for own in groups.values():
        name = next((n for n in (compiled.model.on_board.get(compiled.names[leaf.part]) for leaf in own) if n), None)
        fit = known[name].record().get('fit') if name in known else None
        plate = next((leaf for leaf in own if compiled.names[leaf.part].endswith('_plate')), None)
        if fit and plate:
            mine = {id(leaf) for leaf in own}
            title = board_title(name) if len(groups) == 1 or len(known) == len(groups) else own[0].name.partition(':')[0]
            boards.append(_Placed(title, plate.item, fit, plate.t, [leaf for leaf in leaves if id(leaf) not in mine], own, shapes, build))
    if not boards or not any(b.around for b in boards):
        return [], []
    rows = [row for b in boards for row in (_stands(b, touching), _legs(b), _plugs(b, joined)) if row]
    more, notes = _wires(boards, leaves, shapes, box, wanted)
    rows += more
    if wanted is None:
        return [], [r['name'].rstrip('.') + '.' for r in rows if not r['passed']] + notes
    return rows, notes
