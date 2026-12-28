"""The drawing of an assembly: the whole with its outside sizes, then pulled apart with a number on every different part
and the parts list. The drawing of each part that is made follows, numbered as in the list."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import numpy as np

from . import layout, page, solid
from .page import FAMILY, FOOT, MARGIN, NOT_GIVEN, SPACE, Given
from .scheme import number
from .sheet import SIZES, Circle, Fill, Sheet, Stroke, Text, printable, width

SCALES = (*page.SCALES, 1 / 200, 1 / 500, 1 / 1000)
CORNER = np.array([1.0, -1.0, 1.0]) / math.sqrt(3)  # where the eye is for the picture from a corner
ROUND, APART, ROW = 4.0, 9.5, 6.5  # mm on paper: radius of a number's circle, from one to the next, and a row of the list
CLEAR = 1.2  # mm on paper that the end of a number's line keeps from the edges around it
X, Y, Z = np.eye(3)


@dataclass
class Kind:
    """One different part, or a circuit board."""
    name: str  # as a person reads it
    count: int
    file: str
    shape: object = field(repr=False)  # of the CAD kernel, where its own design has it
    board: bool = False
    given: Given = field(default_factory=Given)
    note: str = ''  # what takes the place of a material, for what is not made from one
    bought: bool = False


@dataclass
class Placed:
    kind: int
    place: np.ndarray  # 3 x 4
    group: tuple = ()  # copies made by one array stay together when the assembly is pulled apart


@dataclass
class Move:
    """A hinge or a slide of the whole: what it moves, and where that is at either end."""
    name: str
    slides: bool
    axis: int
    low: float
    high: float
    at: float
    ends: dict  # {value: {index of a placed part: its place there}}

    @property
    def says(self) -> str:
        what, unit = ('SLIDES', ' mm') if self.slides else ('TURNS', '°')
        return (f'{printable(self.name).upper()} {what} FROM {number(self.low)}{unit} TO {number(self.high)}{unit}. '
                f'SHOWN AT {number(self.at)}{unit}.')


# ------------------------------------------------------------------ parts in their places

class Body:
    """What is drawn of one kind of part, where its own design has it."""

    def __init__(self, shape, size: float):
        from OCP.TopAbs import TopAbs_FACE
        from OCP.TopoDS import TopoDS
        self.shape, self.mesh = shape, solid.Mesh(shape, size)
        faces = solid._explore(shape, TopAbs_FACE, TopoDS.Face_s)
        self.edges = solid._shown(solid._joints(shape, faces), [solid._face(f).kind for f in faces])


class Scene:
    """Parts where they are placed, as one thing to look at."""

    def __init__(self, bodies: list, placed: list, cells: int = 150):
        from OCP.BRep import BRep_Builder
        from OCP.TopoDS import TopoDS, TopoDS_Compound
        self.bodies, self.placed = bodies, placed
        rows = [(bodies[p.kind].mesh.triangles @ p.place[:, :3].T + p.place[:, 3]) for p in placed]
        self.owner = np.repeat(np.arange(len(rows)), [len(r) for r in rows])  # of every triangle: which placed part it is of
        self.mesh = solid.Mesh.of(np.concatenate(rows), max(b.mesh.off for b in bodies), cells)
        self.edges, self.compound = [], TopoDS_Compound()
        build = BRep_Builder()
        build.MakeCompound(self.compound)
        for p in placed:
            at, body = _location(p.place), bodies[p.kind]
            self.edges += [(TopoDS.Edge_s(edge.Moved(at)), smooth) for edge, smooth in body.edges]
            for piece in [body.shape] if body.mesh.plain is None else body.mesh.plain:
                build.Add(self.compound, piece.Moved(at))

    def lines(self, right, up) -> list:
        """What is seen of the edges from there."""
        out = [line for line in solid.project(self.compound, self.mesh, self.edges, right, up) if not line.hidden]
        skins = [p for p in self.placed if self.bodies[p.kind].mesh.plain is not None]
        seen = self.mesh.seen_from(right, up) if skins else None
        for p in skins:  # a free-form body has no edge where it turns away from the eye
            mesh = self.bodies[p.kind].mesh
            own = solid.Mesh.of(mesh.triangles @ p.place[:, :3].T + p.place[:, 3], mesh.off)
            out += [solid.Line(points) for points in own.rim(right, up, seen)]
        return out

    @property
    def box(self) -> tuple:
        """Exact, from the solids and not from their triangles."""
        boxes = [solid.box(self.bodies[p.kind].shape.Moved(_location(p.place))) for p in self.placed]
        return np.min([b[0] for b in boxes], axis=0), np.max([b[1] for b in boxes], axis=0)


def _location(place):
    from OCP.gp import gp_Trsf
    from OCP.TopLoc import TopLoc_Location
    t = gp_Trsf()
    t.SetValues(*map(float, np.asarray(place).ravel()))
    return TopLoc_Location(t)


def corner_view(eye=CORNER) -> tuple:
    right = np.cross(Z, eye)
    right /= np.linalg.norm(right)
    return right, np.cross(eye, right)


# ------------------------------------------------------------------ sheet 1: the whole

VIEWS = (('front', X, Z, 0, 0), ('top', X, Y, 0, 1), ('right', Y, Z, 1, 0))


def whole(bodies: list, placed: list, moves: list, *, size: str, first_angle: bool) -> tuple:
    """(the sheet without its title block, scale) of the assembly from three sides and from a corner."""
    scene = Scene(bodies, placed)
    low, high = scene.box
    side = -1 if first_angle else 1
    ghosts = {name: _ends(bodies, placed, moves, right, up) for name, right, up, *_ in VIEWS}
    views, middle = {}, (low + high) / 2
    for name, right, up, col, row in VIEWS:
        zero = np.array([middle @ right, middle @ up])
        lines = [replace(line, points=line.points - zero, centre=None if line.centre is None else line.centre - zero)
                 for line in scene.lines(right, up)]
        faint = [points - zero for points in ghosts[name]]
        half = np.array([(high - low) @ right, (high - low) @ up]) / 2
        around = np.concatenate([[-half, half], *faint])
        views[name] = lines, faint, half, around.min(axis=0), around.max(axis=0), col * side, row * side
    right, up = corner_view()
    picture = scene.lines(right, up)
    points = np.concatenate([line.points for line in picture])
    p0, p1 = points.min(axis=0), points.max(axis=0)
    room = SIZES[size][0] - 2 * MARGIN - 6, SIZES[size][1] - 2 * MARGIN - FOOT - 6
    texts = [number(v) for v in high - low]
    margin = 2 * layout.FIRST + 4  # for one row of sizes with its text
    aside = 0.26 * room[0], 0.26 * room[1]  # what the picture from the corner needs at the least

    def spans(k, scale):  # of the columns or the rows, as {place: (low, high)}
        out = {}
        for lines, _, half, lo, hi, *where in views.values():
            a, b = out.get(where[k], (0.0, 0.0))
            out[where[k]] = min(a, float(lo[k]) * scale), max(b, float(hi[k]) * scale)
        return out
    for scale in SCALES:
        cols, rows = spans(0, scale), spans(1, scale)
        wide = [sum(b - a for a, b in s.values()) for s in (cols, rows)]
        grown = [max(aside[k] - (s[side][1] - s[side][0]), 0) for k, s in enumerate((cols, rows))]
        need = [wide[k] + grown[k] + 1.6 * SPACE + margin for k in (0, 1)]
        if need[0] <= room[0] and need[1] <= room[1]:
            break
    else:
        raise solid.CannotDraw('The assembly is too large for a drawing')
    spare = [room[k] - need[k] for k in (0, 1)]
    gap = [1.6 * SPACE + min(spare[k] * 0.4, 30) for k in (0, 1)]
    sheet, at = Sheet(SIZES[size]), []
    for k, s in enumerate((cols, rows)):
        start = (MARGIN + 3, MARGIN + FOOT + 3)[k]
        if side > 0:
            zero = start + margin + min(spare[k] * 0.2, 12) - s[0][0]
            at.append({0: zero, 1: zero + s[0][1] + gap[k] - s[1][0]})
        else:
            zero = start + room[k] - margin - min(spare[k] * 0.2, 12) - s[0][1]
            at.append({0: zero, -1: zero + s[0][0] - gap[k] - s[-1][1]})
    blocks = {}
    for name, (lines, faint, half, lo, hi, col, row) in views.items():
        block = blocks[name] = layout.Block(None, scale)
        block.origin = np.array([at[0][col], at[1][row]])
        for points in faint:
            block.items.append(Stroke(points * scale, 'PHANTOM'))
        block.items += [_drawn(line, scale) for line in lines]
        reach = lo * scale, hi * scale
        if name in ('front',):  # its width under it, or over it where the top view is under it
            _size(block, 0, -half[0] * scale, half[0] * scale, -side * half[1] * scale, (reach[0] if side > 0 else reach[1])[1], -side, texts[0])
        if name in ('front', 'top'):
            _size(block, 1, -half[1] * scale, half[1] * scale, -side * half[0] * scale, (reach[0] if side > 0 else reach[1])[0], -side,
                  texts[2 if name == 'front' else 1])
        sheet.add(*(page._shift(item, block.origin) for item in block.items))
    # the picture from the corner, in the free quarter
    edges = []
    for k, s in enumerate((cols, rows)):
        end = (MARGIN + 3, MARGIN + FOOT + 3)[k] + room[k]
        edges.append((at[k][0] + s[0][1] + gap[k], end - 2) if side > 0 else ((MARGIN + 5, MARGIN + FOOT + 5)[k], at[k][0] + s[0][0] - gap[k]))
    k = min((edges[0][1] - edges[0][0]) / (p1 - p0)[0], (edges[1][1] - edges[1][0]) / (p1 - p0)[1], 2.5 * scale)
    spot = np.array([(a + b) / 2 for a, b in edges]) - (p1 - p0) * k / 2
    sheet.add(*(page._shift(_drawn(line, k, 'PICTURE'), spot - p0 * k) for line in picture))
    sheet.sizes = dict(zip(('width', 'depth', 'height'), zip(texts, map(float, high - low))))
    return sheet, scale


def _drawn(line, k: float, layer: str = 'FRAME'):
    layer = 'SMOOTH' if line.smooth else layer
    return Stroke(line.points * k, layer) if line.centre is None else Circle(tuple(line.centre * k), line.r * k, layer, line.sweep)


def _size(block, axis: int, a: float, b: float, edge: float, past: float, way: int, text: str) -> None:
    """One outside size: extension lines from the outline at ``edge``, past what a joint reaches at ``past``."""
    def p(along, off):
        return (along, off) if axis == 0 else (off, along)
    row = past + way * layout.FIRST
    for end in (a, b):
        block.line(p(end, edge + way * layout.GAP), p(end, row + way * layout.PAST))
    long, middle = width(text, layout.TEXT), (a + b) / 2
    if b - a > long + 2 * layout.ARROW + 4:
        for end, other in ((a, middle - long / 2 - 1.2), (b, middle + long / 2 + 1.2)):
            block.line(p(end, row), p(other, row))
            block.arrow(p(end, row), p(end - middle, 0))
        spot = middle
    else:  # arrows from outside, and the size beside them
        for end, turn in ((a, -1), (b, 1)):
            block.line(p(end, row), p(end + turn * 7, row))
            block.arrow(p(end, row), p(-turn, 0))
        spot = b + 8.5 + long / 2
    if axis == 0:
        block.text(spot, row - layout.TEXT / 2, text, layout.TEXT, 'center')
    else:
        block.text(row + layout.TEXT / 2, spot, text, layout.TEXT, 'center', turned=True)


def _ends(bodies, placed, moves, right, up) -> list:
    """The outlines of what a joint moves at either end of its way, in the view that shows the way best."""
    out, toward = [], np.cross(right, up)
    for move in moves:
        along = abs(toward[move.axis]) > 0.5
        if move.slides and (along or move.axis != 1 and abs(toward[1]) < 0.5 or move.axis == 1 and abs(toward[0]) < 0.5) or not move.slides and not along:
            continue
        for value, there in move.ends.items():
            if abs(value - move.at) < 1e-9 or not move.slides and abs((value - move.at) % 360) < 1e-9:
                continue
            rows = [bodies[placed[i].kind].mesh.triangles @ m[:, :3].T + m[:, 3] for i, m in there.items()]
            out += solid.Mesh.of(np.concatenate(rows), max(bodies[placed[i].kind].mesh.off for i in there), 100).rim(right, up)
    return out


# ------------------------------------------------------------------ sheet 2: pulled apart

@dataclass
class Exploded:
    """The parts moved away from each other, how they are seen, and where the line of every number ends."""
    scene: Scene
    right: np.ndarray
    up: np.ndarray
    k: float = 1.0
    spot: np.ndarray = None
    ends: dict = field(default_factory=dict)  # {number: point on the page}
    columns: int = 1  # side by side, each read from the bottom

    def on_view(self, point) -> np.ndarray:
        return (np.asarray(point) - self.spot) / self.k


def explode(bodies: list, placed: list, frame: tuple) -> Exploded:
    """Every group of parts moved along one axis, past those that lie before it, so far that a bit of every kind is seen."""
    groups: dict = {}
    for i, p in enumerate(placed):
        groups.setdefault(p.group, []).append(i)
    groups = list(groups.values())
    points = [_samples(bodies, [placed[i] for i in g]) for g in groups]
    boxes = np.array([[np.min([_corner_box(bodies, placed[i])[0] for i in g], axis=0),
                       np.max([_corner_box(bodies, placed[i])[1] for i in g], axis=0)] for g in groups])
    right, up = corner_view()
    size = float(np.max(boxes[:, 1].max(axis=0) - boxes[:, 0].min(axis=0)))
    best = None
    for axis in (2, 0, 1):
        above, stuck = _above(points, boxes, axis)
        offsets = _stack(boxes, above, axis, 0.2 * size)
        lo, hi = _on_page(boxes, offsets, axis, right, up)
        k = min(frame[0] / (hi - lo)[0], frame[1] / (hi - lo)[1])
        worth = round(stuck * 20), -k * (1.1 if axis == 2 else 1.0)
        if best is None or worth < best[0]:
            best = worth, axis, above
    _, axis, above = best
    for share in (0.08, 0.2, 0.4, 0.8, None):
        offsets = _apart(boxes, above, axis, right, up) if share is None else _stack(boxes, above, axis, share * size)
        shifts, k, columns = _columns(boxes, offsets, axis, right, up, frame, [placed[g[0]].kind for g in groups])
        moved = list(placed)
        for g, d in zip(groups, shifts):
            for i in g:
                place = placed[i].place.copy()
                place[:, 3] += d
                moved[i] = Placed(placed[i].kind, place, placed[i].group)
        out = Exploded(Scene(bodies, moved), right, up, k, columns=columns)
        out.spots = _spots(out)
        if all(sum(area for _, area in rows) * out.k ** 2 > 12 for rows in out.spots.values()):
            break
    return out


def _corner_box(bodies, p) -> tuple:
    t = bodies[p.kind].mesh.triangles.reshape(-1, 3) @ p.place[:, :3].T + p.place[:, 3]
    return t.min(axis=0), t.max(axis=0)


def _spread(triangles, count: int, seed: int = 7) -> tuple:
    """(points spread evenly over the triangles, the triangle of each), the same ones every time."""
    area = np.linalg.norm(np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]), axis=1) / 2
    steps = (np.arange(count) + 0.5) / count * area.sum()
    which = np.searchsorted(np.cumsum(area), steps).clip(0, len(area) - 1)
    r = np.random.default_rng(seed).random((count, 2))
    a = np.sqrt(r[:, :1])
    t = triangles[which]
    return (1 - a) * t[:, 0] + a * (1 - r[:, 1:]) * t[:, 1] + a * r[:, 1:] * t[:, 2], which, float(area.sum())


def _samples(bodies, group: list) -> np.ndarray:
    few = group[:: max(1, len(group) // 40)]
    each = max(60, 4000 // len(few))
    return np.concatenate([_spread(bodies[p.kind].mesh.triangles, each)[0] @ p.place[:, :3].T + p.place[:, 3] for p in few])


def _above(points: list, boxes, axis: int, cells: int = 40) -> tuple:
    """(for every pair of groups, whether the first lies past the second along the axis; how much of what faces each
    other cannot be told so, because it goes round the other). Where they face each other says it, not their middles:
    a battery lies past the floor of the case that it stands in, though the walls of that case are higher."""
    n, (b, c) = len(points), [k for k in range(3) if k != axis]
    middle = boxes[:, :, axis].mean(axis=1)
    if n > 400:
        low = boxes[:, 0, axis]
        return low[:, None] > low[None, :], 0.0
    start, step = boxes[:, 0].min(axis=0), (boxes[:, 1].max(axis=0) - boxes[:, 0].min(axis=0)) / cells + 1e-9
    low, high = np.full((n, cells * cells), np.inf), np.full((n, cells * cells), -np.inf)
    for k, p in enumerate(points):
        at = ((p - start) / step).astype(int).clip(0, cells - 1)
        cell = at[:, b] * cells + at[:, c]
        np.minimum.at(low[k], cell, p[:, axis])
        np.maximum.at(high[k], cell, p[:, axis])
    there, slack = np.isfinite(low), 1e-3 * float(np.max(step)) * cells
    above, shared, undecided = np.zeros((n, n), bool), 0, 0
    for k in range(n):
        both = there & there[k]
        over = np.count_nonzero(both & (low[k] >= high - slack), axis=1)
        under = np.count_nonzero(both & (low >= high[k] - slack), axis=1)
        many = np.count_nonzero(both, axis=1)
        close = np.all((boxes[:, 0, [b, c]] < boxes[k, 1, [b, c]]) & (boxes[:, 1, [b, c]] > boxes[k, 0, [b, c]]), axis=1)
        above[k] = (over > under) | (over == under) & (many > 0) & ((middle[k] > middle) | (middle[k] == middle) & (np.arange(n) < k))
        above[k] |= (many == 0) & close & (middle[k] > middle)
        above[k, k] = False
        many[k] = 0
        shared += int(many.sum())
        undecided += int(np.maximum(many - over - under, 0).sum())
    return above, undecided / shared if shared else 0.0


def _order(above, middle) -> list:
    """The groups from the first to the last, each after those that it lies past. Rings are cut at the least entangled one."""
    left, out = list(range(len(above))), []
    before = above.sum(axis=1).astype(int)
    while left:
        k = min(left, key=lambda i: (before[i], middle[i], i))
        out.append(k)
        left.remove(k)
        before -= above[:, k].astype(int)
    return out


def _stack(boxes, above, axis: int, gap: float) -> np.ndarray:
    sides, offsets, done = [k for k in range(3) if k != axis], np.zeros(len(boxes)), []
    for k in _order(above, boxes[:, :, axis].mean(axis=1)):
        need = 0.0
        for other in done:
            if above[k, other] or np.all((boxes[k, 0, sides] < boxes[other, 1, sides]) & (boxes[k, 1, sides] > boxes[other, 0, sides])):
                need = max(need, boxes[other, 1, axis] + offsets[other] + gap - boxes[k, 0, axis])
        offsets[k] = need
        done.append(k)
    return offsets


def _corners(boxes) -> np.ndarray:
    pick = np.array([[i >> 0 & 1, i >> 1 & 1, i >> 2 & 1] for i in range(8)])
    return boxes[:, pick, np.arange(3)]


def _on_page(boxes, offsets, axis, right, up) -> tuple:
    corners = _corners(boxes) + offsets[:, None, None] * np.eye(3)[axis]
    flat = np.stack([corners @ right, corners @ up], axis=-1).reshape(-1, 2)
    return flat.min(axis=0), flat.max(axis=0)


def _columns(boxes, offsets, axis: int, right, up, frame: tuple, kinds: list) -> tuple:
    """(how far every group goes, the scale at which that fills the frame, how many columns). A tall row of parts goes on
    in a second column beside the first when that lets everything be drawn clearly larger."""
    away = offsets[:, None] * np.eye(3)[axis]
    corners = _corners(boxes) + away[:, None]
    flat = np.stack([corners @ right, corners @ up], axis=-1)
    low, high = flat.min(axis=1), flat.max(axis=1)
    whole_ = high.max(axis=0) - low.min(axis=0)
    best = min(frame[0] / whole_[0], frame[1] / whole_[1]), away, 1
    if axis != 2:
        return best[1], best[0], 1
    runs: list = []  # neighbours of one kind stay together, such as the four feet of a case
    for g in np.argsort((low + high)[:, 1], kind='stable'):
        if runs and kinds[runs[-1][-1]] == kinds[g]:
            runs[-1].append(int(g))
        else:
            runs.append([int(g)])
    for tall in np.linspace(whole_[1], whole_[1] / 8, 60):
        columns: list = [[]]
        for run in runs:
            if columns[-1] and high[[*columns[-1], *run], 1].max() - low[[*columns[-1], *run], 1].min() > tall:
                columns.append([])
            columns[-1] += run
        gap = 0.06 * whole_[0]
        wide = [np.ptp(np.concatenate([low[c, 0], high[c, 0]])) for c in columns]
        deep = [np.ptp(np.concatenate([low[c, 1], high[c, 1]])) for c in columns]
        k = min(frame[0] / (sum(wide) + gap * (len(wide) - 1)), frame[1] / max(deep))
        if len(columns) > best[2] and k > best[0] * 1.2 or len(columns) == best[2] and k > best[0] * 1.001:
            shifts, x = away.copy(), 0.0
            for c, w in zip(columns, wide):
                shifts[c] += (x - low[c, 0].min()) * right - low[c, 1].min() * up
                x += w + gap
            best = k, shifts, len(columns)
    return best[1], best[0], best[2]


def _apart(boxes, above, axis, right, up) -> np.ndarray:
    """So far from each other that no group stands before another one, whatever their form."""
    way = np.array([right[axis], up[axis]])
    pace = float(np.linalg.norm(way))
    corners = _corners(boxes)
    along = (corners @ right * way[0] + corners @ up * way[1]) / pace
    offsets, end = np.zeros(len(boxes)), None
    for k in _order(above, boxes[:, :, axis].mean(axis=1)):
        offsets[k] = 0.0 if end is None else (end - along[k].min()) / pace
        end = along[k].max() + offsets[k] * pace + 0.03 * float(np.ptp(along))
    return offsets


def _spots(seen: Exploded, most: int = 5, count: int = 160) -> dict:
    """{kind: [(points of it that are seen, how much of it that is in mm2 of the view)]} for a few of its copies."""
    scene, toward = seen.scene, np.cross(seen.right, seen.up)
    by: dict = {}
    for i, p in enumerate(scene.placed):
        by.setdefault(p.kind, []).append(i)
    clear, out = scene.mesh.seen_from(seen.right, seen.up), {}
    for kind, all_ in by.items():
        out[kind] = []
        for i in sorted({all_[int(round(t))] for t in np.linspace(0, len(all_) - 1, most)}):
            t = scene.mesh.triangles[scene.owner == i]
            facing = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]) @ toward > 1e-12
            if not facing.any():
                continue
            points, which, _ = _spread(t[facing], count)
            flat = t[facing] - (t[facing] @ toward)[..., None] * toward
            area = np.linalg.norm(np.cross(flat[:, 1] - flat[:, 0], flat[:, 2] - flat[:, 0]), axis=1).sum() / 2
            ok = clear(points)
            if ok.any():
                out[kind].append((points[ok], float(area * ok.mean())))
    return out


def numbered(bodies: list, placed: list, numbers: list, *, frame: tuple) -> tuple:
    """(what to draw in ``frame`` = (x0, y0, x1, y1), the ``Exploded``) with a number for every kind."""
    x0, y0, x1, y1 = frame
    inset = 2 * ROUND + 12
    inner = (x1 - x0 - 2 * inset, y1 - y0 - 6)
    seen = explode(bodies, placed, inner)
    lines = seen.scene.lines(seen.right, seen.up)
    points = np.concatenate([line.points for line in lines])
    low, high = points.min(axis=0), points.max(axis=0)
    seen.k = min(inner[0] / (high - low)[0], inner[1] / (high - low)[1])
    seen.spot = np.array([(x0 + x1) / 2, (y0 + y1) / 2]) - (low + high) / 2 * seen.k
    items = [page._shift(_drawn(line, seen.k, 'PICTURE'), seen.spot) for line in lines]
    pieces = np.concatenate([np.concatenate([i.points[:-1], i.points[1:]], axis=1) for i in items])
    ends = {}
    for kind in sorted(seen.spots):
        best = None
        for points, _ in seen.spots[kind]:
            flat = np.stack([points @ seen.right, points @ seen.up], axis=1) * seen.k + seen.spot
            room = np.minimum(_from_lines(flat, pieces), CLEAR * 2)
            side = np.minimum(flat[:, 0] - x0, x1 - flat[:, 0])  # near a margin, for a short line
            worth = room * 100 - side
            j = int(np.argmax(worth))
            if best is None or worth[j] > best[0]:
                best = float(worth[j]), flat[j]
        ends[kind] = best[1]
    spots = _around(ends, frame)
    for kind, (at, way) in spots.items():
        tip, start = ends[kind], np.array([at[0] + way * ROUND, at[1]])
        items.append(Stroke(np.array([start, tip]), 'DIMENSION'))
        block = layout.Block(None, 1.0)
        block.arrow(tip, tip - start)
        items += block.items
        text = str(numbers[kind])
        items += [Circle(tuple(at), ROUND, 'DIMENSION'), Text(at[0], at[1] - 1.5, text, 3.0 if len(text) < 3 else 2.4, 'center')]
        seen.ends[numbers[kind]] = tip
    return items, seen


def _from_lines(points, pieces) -> np.ndarray:
    """How far every point is from the nearest line."""
    a, d = pieces[:, :2], pieces[:, 2:] - pieces[:, :2]
    long = np.maximum((d ** 2).sum(axis=1), 1e-12)
    out = np.empty(len(points))
    for k, p in enumerate(points):
        t = np.clip(((p - a) * d).sum(axis=1) / long, 0, 1)
        out[k] = np.sqrt(((a + d * t[:, None] - p) ** 2).sum(axis=1).min())
    return out


def capacity(tall: float) -> int:
    """How many numbers go around a picture that is so tall."""
    return 2 * int((tall - 2 * ROUND) / APART + 1)


def _around(ends: dict, frame: tuple) -> dict:
    """{kind: (where its number goes, 1 when the picture is to its right)}: at either side, in an order in which no two lines cross."""
    x0, y0, x1, y1 = frame
    kinds = sorted(ends, key=lambda k: (ends[k][0], ends[k][1]))
    most = capacity(y1 - y0) // 2
    left = sum(ends[k][0] < (x0 + x1) / 2 for k in kinds)
    left = min(max(left, len(kinds) - most, len(kinds) // 3), most, len(kinds) - len(kinds) // 3)
    out = {}
    for mine, x, way in ((kinds[:left], x0 + ROUND, 1), (kinds[left:], x1 - ROUND, -1)):
        mine = sorted(mine, key=lambda k: ends[k][1])
        ys = _evenly([float(ends[k][1]) for k in mine], y0 + ROUND, y1 - ROUND)
        better = True
        while better:  # two lines that cross change places, which makes them shorter together, so this ends
            better = False
            for i in range(len(mine)):
                for j in range(i + 1, len(mine)):
                    a, b, start = ends[mine[i]], ends[mine[j]], x + way * ROUND
                    now = math.hypot(a[0] - start, a[1] - ys[i]) + math.hypot(b[0] - start, b[1] - ys[j])
                    then = math.hypot(a[0] - start, a[1] - ys[j]) + math.hypot(b[0] - start, b[1] - ys[i])
                    if then < now - 1e-9:
                        mine[i], mine[j], better = mine[j], mine[i], True
        out |= {k: (np.array([x, y]), way) for k, y in zip(mine, ys)}
    return out


def _evenly(wanted: list, low: float, high: float) -> list:
    """The places closest to those wanted, in their order, with ``APART`` between them."""
    out = []
    for w in wanted:
        out.append(max(w, low, out[-1] + APART if out else low))
    for k in reversed(range(len(out))):
        out[k] = min(out[k], high if k == len(out) - 1 else out[k + 1] - APART)
    return out


# ------------------------------------------------------------------ the parts list

COLUMNS = (('NO.', 10.0), ('PART', 46.0), ('QTY', 12.0), ('MATERIAL', 40.0), ('FILE', 42.0))
LIST = sum(w for _, w in COLUMNS)


def rows_in(tall: float) -> int:
    return int(tall / ROW) - 1


def listed(sheet: Sheet, kinds: list, first: int, x: float, top: float) -> None:
    """The rows of the list, numbered from ``first``, hanging from ``top``."""
    def line(*points):
        sheet.add(Stroke(np.array(points, float), 'FRAME'))
    bottom = top - ROW * (len(kinds) + 1)
    for k in range(len(kinds) + 2):
        line((x, top - ROW * k), (x + LIST, top - ROW * k))
    edge = x
    for name, wide in COLUMNS:
        line((edge, top), (edge, bottom))
        sheet.add(Text(edge + 1.5, top - ROW + 2.0, name, 2.2, bold=True))
        edge += wide
    line((edge, top), (edge, bottom))
    for k, kind in enumerate(kinds):
        edge, y = x, top - ROW * (k + 2) + 1.9
        what = kind.note or printable(kind.given.material) or NOT_GIVEN
        for (_, wide), value in zip(COLUMNS, (str(first + k), kind.name, str(kind.count), what, kind.file)):
            text, height = fitted(value, wide - 3, 2.6)
            sheet.add(Text(edge + 1.5, y, text, height, bold=value == NOT_GIVEN))
            edge += wide


def fitted(text: str, room: float, height: float) -> tuple:
    """(the text, how tall) so that it stays in its box."""
    text = printable(text)
    while width(text, height) * 1.06 > room and height > 1.7:
        height -= 0.1
    if width(text, height) * 1.06 > room:
        while text and width(text + '...', height) * 1.06 > room:
            text = text[:-1]
        text += '...'
    return text, height


# ------------------------------------------------------------------ all of it

@dataclass
class Assembly:
    sheets: list
    scale: float  # of the first sheet
    exploded: Exploded
    drawn: dict  # {index of a kind: its ``Drawing``}
    left_out: list  # (index of a kind, why it has no drawing of its own)

    @property
    def sizes(self) -> dict:
        return self.sheets[0].sizes


def size_for(kinds: int, paper: str) -> str:
    family = FAMILY.get(paper, (paper,))
    for k, name in enumerate(family):
        if kinds <= (12, 34, 70, 10_000)[k] and kinds <= capacity(SIZES[name][1] - 2 * MARGIN - FOOT - 6) or name == family[-1]:
            return name


def draw(kinds: list, placed: list, apart: list, moves: list, *, title: str, model: str, date: str = '', maker: str = 'Mirum',
         given: Given | None = None, paper: str = 'letter', first_angle: bool = False, say=lambda text: None,
         more=lambda: True) -> Assembly:
    """``placed``: where the parts are drawn on the first sheet. ``apart``: the same parts, in the same order, where they are
    before they are pulled apart: with the hinges and slides closed. ``more`` says whether there is time for one more part."""
    given = given or Given()
    size = size_for(len(kinds), paper)
    diagonal = max(float(np.linalg.norm(np.subtract(*reversed(solid.box(k.shape))))) for k in kinds)
    say('Drawing the whole assembly')
    bodies = [Body(k.shape, diagonal) for k in kinds]
    first, scale = whole(bodies, placed, moves, size=size, first_angle=first_angle)
    about = {'model': model, 'date': date, 'maker': maker, 'first_angle': first_angle}
    outer = replace(given, material='SEE PARTS LIST', threads=(), fits=())
    total = sum(k.count for k in kinds)
    counted = f'{total} PART{"S" * (total != 1)}, {len(kinds)} DIFFERENT. THE PARTS LIST IS ON SHEET 2.'
    first.title = printable(title)
    page.foot(first, outer, [counted, *(m.says for m in moves), *(printable(n) for n in given.notes)], title=title,
              scale=page.scale_text(round(scale, 9)), **about)
    say('Drawing it pulled apart')
    w, h = SIZES[size]
    top, bottom = h - MARGIN - 3, MARGIN + FOOT + 3
    beside = len(kinds) <= rows_in(top - bottom) and w - 2 * MARGIN - LIST - 6 >= 95
    second = Sheet(SIZES[size], printable(title))
    numbers = list(range(1, len(kinds) + 1))
    frame = MARGIN + 3, bottom, w - MARGIN - 3 - (LIST + 3 if beside else 0), top
    items, seen = numbered(bodies, apart, numbers, frame=frame)
    second.add(*items)
    lists = [second]
    if beside:
        listed(second, kinds, 1, w - MARGIN - 3 - LIST, top)
    else:
        deep, across = rows_in(top - bottom), int((w - 2 * MARGIN - 3) // (LIST + 3))
        lists = []
        for k in range(0, len(kinds), deep):
            if k // deep % across == 0:
                lists.append(Sheet(SIZES[size], printable(title)))
            listed(lists[-1], kinds[k:k + deep], k + 1, MARGIN + 3 + (k // deep % across) * (LIST + 3), top)
    boards = [n for n, k in zip(numbers, kinds) if k.board]
    said = ['NUMBERS ARE THOSE OF THE PARTS LIST.' if beside else 'NUMBERS ARE THOSE OF THE PARTS LIST ON THE NEXT SHEET.']
    if seen.columns > 1:
        said.append('EACH COLUMN IS READ FROM THE BOTTOM UP, AND THE FIRST ONE IS AT THE LEFT.')
    if boards:
        said.append(f'NO. {", ".join(map(str, boards))}: CIRCUIT BOARD{"S" * (len(boards) > 1)}, MADE FROM THE FILES IN THE FOLDER NAMED IN THE LIST.')
    if bought := [n for n, k in zip(numbers, kinds) if k.bought]:
        said.append(f'NO. {", ".join(map(str, bought))}: BOUGHT, NOT MADE. NO DRAWING.')
    for k, sheet in enumerate([second, *(s for s in lists if s is not second)]):
        page.foot(sheet, outer, said if k == 0 else [], title=title, scale='NONE', **about)
    sheets, drawn, left = [first, second, *(s for s in lists if s is not second)], {}, []
    for k, kind in enumerate(kinds):
        if kind.board or kind.bought:
            continue
        if not more():
            left.append((k, 'there was no time left for it'))
            continue
        say(f'Drawing part {numbers[k]} of {len(kinds)}: {kind.name}')
        from . import draw as one
        try:
            made = one(kind.shape, title=f'{numbers[k]}. {kind.name}', model=kind.file, given=kind.given, date=date, maker=maker,
                       paper=paper, first_angle=first_angle)
        except (solid.CannotDraw, layout.Crowded) as exc:
            left.append((k, str(exc)))
            continue
        drawn[k] = made
        sheets.append(made.placed.sheet)
    for k, sheet in enumerate(sheets, 1):
        sheet.number.text = f'{k} OF {len(sheets)}'
    return Assembly(sheets, scale, seen, drawn, left)


def write(made: Assembly, folder, name: str, parts: dict) -> list:
    """The files, as (name, what it is). ``parts``: {index of a kind: the name its own files take, with the folder}."""
    from . import sheet
    (folder / f'{name}.pdf').write_bytes(sheet.pdf(*made.sheets))
    sheet.dxf(made.sheets[0], made.scale, folder / f'{name}.dxf')
    for k, one in made.drawn.items():
        path = folder / f'{parts[k]}.dxf'
        path.parent.mkdir(parents=True, exist_ok=True)
        sheet.dxf(one.placed.sheet, one.placed.scale, path)
    return [(f'{name}.pdf', f'the drawing: the whole, the parts list and each part, on {len(made.sheets)} sheets'),
            (f'{name}.dxf', 'the whole at true size, for CAD')]
