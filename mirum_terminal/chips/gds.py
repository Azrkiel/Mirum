"""GDSII, the file format of chip layouts, read and written. Lengths are whole nanometers throughout.

A library is ``{name: Cell}``. Only what digital layouts use is known: polygons, paths, texts and placed cells. Boxes and arrays are refused,
so nothing in a file is ever left out silently.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

HEADER, BGNLIB, LIBNAME, UNITS, ENDLIB, BGNSTR, STRNAME, ENDSTR, BOUNDARY, PATH, SREF, AREF, TEXT, LAYER, DATATYPE = range(0x0F)
XY, ENDEL, SNAME = 0x10, 0x11, 0x12
TEXTTYPE, STRING, STRANS, ANGLE, BOX, NODE = 0x16, 0x19, 0x1A, 0x1C, 0x2D, 0x15
MAG, WIDTH, PATHTYPE = 0x1B, 0x0F, 0x21
WHEN = (2026, 1, 1, 0, 0, 0)  # the same chip gives the same bytes


class Unreadable(Exception):
    pass


@dataclass
class Cell:
    shapes: list = field(default_factory=list)  # (layer, datatype, ((x, y), ...)) without the first point again
    texts: list = field(default_factory=list)  # (layer, texttype, (x, y), text)
    places: list = field(default_factory=list)  # (name, (x, y), mirrored about x first, quarter turns)

    def rect(self, layer: tuple, x0: int, y0: int, x1: int, y1: int) -> None:
        self.shapes.append((*layer, ((x0, y0), (x1, y0), (x1, y1), (x0, y1))))


def _real(value: float) -> bytes:
    """An 8 byte number to base 16, as the format has them."""
    if value == 0:
        return bytes(8)
    sign, value, exponent = (0x80 if value < 0 else 0), abs(value), 64
    while value >= 1:
        value, exponent = value / 16, exponent + 1
    while value < 1 / 16:
        value, exponent = value * 16, exponent - 1
    return bytes([sign | exponent]) + int(round(value * 2 ** 56)).to_bytes(7, 'big')


def _number(data: bytes) -> float:
    return (-1 if data[0] & 0x80 else 1) * int.from_bytes(data[1:8], 'big') / 2 ** 56 * 16.0 ** ((data[0] & 0x7F) - 64)


def write(cells: dict, library: str = 'MIRUM') -> bytes:
    out = []

    def put(kind: int, form: int, data: bytes = b'') -> None:
        out.append(struct.pack('>HBB', 4 + len(data), kind, form) + data)
    text = lambda s: s.encode('ascii') + b'\0' * (len(s) % 2)
    short = lambda *v: struct.pack(f'>{len(v)}h', *v)
    points = lambda ps: struct.pack(f'>{2 * len(ps)}i', *(c for p in ps for c in p))
    put(HEADER, 2, short(600))
    put(BGNLIB, 2, short(*WHEN, *WHEN))
    put(LIBNAME, 6, text(library))
    put(UNITS, 5, _real(1e-3) + _real(1e-9))
    for name, cell in cells.items():
        put(BGNSTR, 2, short(*WHEN, *WHEN))
        put(STRNAME, 6, text(name))
        for layer, kind, ps in cell.shapes:
            put(BOUNDARY, 0)
            put(LAYER, 2, short(layer))
            put(DATATYPE, 2, short(kind))
            put(XY, 3, points([*ps, ps[0]]))
            put(ENDEL, 0)
        for inner, at, mirrored, turns in cell.places:
            put(SREF, 0)
            put(SNAME, 6, text(inner))
            if mirrored or turns:
                put(STRANS, 1, struct.pack('>H', 0x8000 if mirrored else 0))
                if turns:
                    put(ANGLE, 5, _real(90.0 * turns))
            put(XY, 3, points([at]))
            put(ENDEL, 0)
        for layer, kind, at, said in cell.texts:
            put(TEXT, 0)
            put(LAYER, 2, short(layer))
            put(TEXTTYPE, 2, short(kind))
            put(XY, 3, points([at]))
            put(STRING, 6, text(said))
            put(ENDEL, 0)
        put(ENDSTR, 0)
    put(ENDLIB, 0)
    return b''.join(out)


def read(data: bytes, only=None) -> dict:
    """``only``: the names of the cells that count. Nothing else is looked at."""
    cells, cell, now, at, unit = {}, None, None, 0, 1.0
    while at + 4 <= len(data):
        size, kind = struct.unpack_from('>HB', data, at)
        if size < 4 or at + size > len(data):
            raise Unreadable('This is no GDSII file')
        body, at = data[at + 4:at + size], at + size
        if cell is None and kind not in (UNITS, BGNSTR, STRNAME, ENDLIB):
            continue
        if kind == UNITS:
            unit = _number(body[8:16]) / 1e-9
            if abs(unit - round(unit)) > 1e-6 or round(unit) != 1:
                raise Unreadable('Its unit is not one nanometer')
        elif kind == BGNSTR:
            cell = Cell()
        elif kind == STRNAME:
            name = body.rstrip(b'\0').decode('ascii')
            if only is None or name in only:
                cells[name] = cell
            else:
                cell = None
        elif kind in (BOUNDARY, PATH, SREF, TEXT):
            now = {'kind': kind, 'layer': 0, 'type': 0, 'mirrored': False, 'turns': 0, 'ends': 0, 'width': 0}
        elif kind in (AREF, BOX, NODE):
            raise Unreadable('It has boxes or arrays, which Mirum does not read')
        elif kind == WIDTH:
            now['width'] = struct.unpack('>i', body)[0]
        elif kind == PATHTYPE:
            now['ends'] = struct.unpack('>h', body)[0]
        elif kind == LAYER:
            now['layer'] = struct.unpack('>h', body)[0]
        elif kind in (DATATYPE, TEXTTYPE):
            now['type'] = struct.unpack('>h', body)[0]
        elif kind == SNAME:
            now['name'] = body.rstrip(b'\0').decode('ascii')
        elif kind == STRANS:
            now['mirrored'] = bool(struct.unpack('>H', body)[0] & 0x8000)
        elif kind == MAG and now is not None and now['kind'] == SREF and _number(body) != 1:
            raise Unreadable('It places a cell in another size')
        elif kind == ANGLE and now is not None and now['kind'] == SREF:
            turns = _number(body) / 90
            if abs(turns - round(turns)) > 1e-9:
                raise Unreadable('It turns a cell by something else than a quarter')
            now['turns'] = round(turns) % 4
        elif kind == STRING:
            now['text'] = body.rstrip(b'\0').decode('ascii', 'replace')
        elif kind == XY:
            flat = struct.unpack(f'>{len(body) // 4}i', body)
            now['at'] = tuple(zip(flat[::2], flat[1::2]))
        elif kind == ENDEL and now is not None:
            if now['kind'] == BOUNDARY:
                ps = now['at'][:-1] if now['at'][0] == now['at'][-1] else now['at']
                cell.shapes.append((now['layer'], now['type'], ps))
            elif now['kind'] == PATH:
                half, rest = divmod(now['width'], 2)
                if rest or half <= 0 or now['ends']:
                    raise Unreadable('It has a path with round or longer ends')
                last = len(now['at']) - 2
                for k, ((ax, ay), (bx, by)) in enumerate(zip(now['at'], now['at'][1:])):  # each straight piece, longer by half its width where it turns
                    if (ax != bx) == (ay != by):
                        raise Unreadable('It has a slanted path')
                    (x0, back), (x1, on) = sorted([(ax + ay, half if k else 0), (bx + by, half if k < last else 0)])
                    if ax == bx:
                        cell.rect((now['layer'], now['type']), ax - half, min(ay, by) - back, ax + half, max(ay, by) + on)
                    else:
                        cell.rect((now['layer'], now['type']), min(ax, bx) - back, ay - half, max(ax, bx) + on, ay + half)
            elif now['kind'] == SREF:
                cell.places.append((now['name'], now['at'][0], now['mirrored'], now['turns']))
            else:
                cell.texts.append((now['layer'], now['type'], now['at'][0], now['text']))
            now = None
        elif kind == ENDLIB:
            return cells
    raise Unreadable('It ends in the middle')


def moved(points, at: tuple, mirrored: bool, turns: int) -> tuple:
    out = []
    for x, y in points:
        if mirrored:
            y = -y
        for _ in range(turns):
            x, y = -y, x
        out.append((x + at[0], y + at[1]))
    return tuple(out)


def flat(cells: dict, name: str, wanted=None):
    """Every shape under a cell: (layer, datatype, points, the numbers of the places that lead to it). ``wanted``: a set of (layer, datatype)."""
    def go(inner: str, move, path: tuple, depth: int):
        if depth > 16:
            raise Unreadable('Its cells hold each other')
        cell = cells[inner]
        for layer, kind, ps in cell.shapes:
            if wanted is None or (layer, kind) in wanted:
                yield layer, kind, move(ps), path
        for k, (below, at, mirrored, turns) in enumerate(cell.places):
            yield from go(below, lambda ps, at=at, m=mirrored, t=turns: move(moved(ps, at, m, t)), (*path, k), depth + 1)
    yield from go(name, lambda ps: tuple(ps), (), 0)


def rects(points) -> list:
    """A polygon with straight sides along x and y as rectangles (x0, y0, x1, y1) that do not overlap, cut at every height where a corner is."""
    n = len(points)
    if n == 4 and points[0][0] in (points[1][0], points[3][0]) and points[2][0] in (points[1][0], points[3][0]):
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        return [(min(xs), min(ys), max(xs), max(ys))]
    sides = []
    for (ax, ay), (bx, by) in zip(points, [*points[1:], points[0]]):
        if ax == bx:
            sides.append((ax, min(ay, by), max(ay, by)))
        elif ay != by:
            raise Unreadable('A shape has a slanted side')
    out, open_ = [], {}
    heights = sorted({y for _, a, b in sides for y in (a, b)})
    for low, high in zip(heights, heights[1:]):
        xs = sorted(x for x, a, b in sides if a <= low and b >= high)
        spans = {}
        for a, b in zip(xs[::2], xs[1::2]):
            if a < b:
                spans[(a, b)] = open_.pop((a, b), low)  # goes on upwards
        out += [(a, y, b, low) for (a, b), y in open_.items()]
        open_ = spans
    out += [(a, y, b, heights[-1]) for (a, b), y in open_.items()]
    return out
