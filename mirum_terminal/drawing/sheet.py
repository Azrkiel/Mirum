"""One page of lines and text, in millimetres on the paper, and how it becomes a PDF or a DXF file."""
from __future__ import annotations

import math
import unicodedata
import zlib
from dataclasses import dataclass, field

import numpy as np

# name -> (line width in mm, dashes in mm). Two widths, thick and thin, as drafting practice has it.
LAYERS = {'VISIBLE': (0.5, ()), 'SMOOTH': (0.18, ()), 'HIDDEN': (0.25, (2, 1)), 'CENTER': (0.18, (8, 1.5, 1.5, 1.5)),
          'DIMENSION': (0.18, ()), 'HATCH': (0.13, ()), 'SECTION': (0.5, (8, 1.5, 1.5, 1.5)),
          'PHANTOM': (0.18, (9, 1.2, 1.2, 1.2, 1.2, 1.2)), 'TEXT': (0.25, ()), 'FRAME': (0.35, ()),
          'PICTURE': (0.25, ())}
SIZES = {'letter': (279.4, 215.9), 'tabloid': (431.8, 279.4), 'ansi-c': (558.8, 431.8), 'ansi-d': (863.6, 558.8),
         'a4': (297.0, 210.0), 'a3': (420.0, 297.0), 'a2': (594.0, 420.0), 'a1': (841.0, 594.0)}

_WIDTHS = dict(zip(map(chr, range(32, 127)), (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, *[556] * 10, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944,
    667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584)))
_WIDTHS.update({'Ø': 778, '°': 400, '±': 584, '×': 584, 'µ': 556, '·': 278, '–': 556})
# Drafting signs that no standard PDF font has, as strokes in a square of one letter height: counterbore, countersink, depth.
SIGNS = {'⌴': (((0.05, 0.62), (0.05, 0.08), (0.95, 0.08), (0.95, 0.62)),),
         '⌵': (((0.05, 0.85), (0.5, 0.05), (0.95, 0.85)),),
         '↧': (((0.1, 0.92), (0.9, 0.92)), ((0.5, 0.92), (0.5, 0.05)), ((0.25, 0.38), (0.5, 0.05), (0.75, 0.38)))}
CAP = 0.718  # height of a Helvetica capital as a share of the font size


def printable(text: str) -> str:
    """``text`` with only letters that the PDF's font has; an accent it lacks is dropped, another script becomes "?"."""
    out = []
    for char in ' '.join(str(text).split()):
        if char in SIGNS or char in _WIDTHS:
            out.append(char)
            continue
        try:
            char.encode('cp1252')
            out.append(char)
        except UnicodeEncodeError:
            plain = unicodedata.normalize('NFKD', char).encode('ascii', 'ignore').decode()
            out.append(plain if plain.strip() else '?')
    return ''.join(c for c in ''.join(out) if c.isprintable())


def width(text: str, height: float) -> float:
    """How wide ``text`` is when its capitals are ``height`` tall."""
    size, total = height / CAP, 0.0
    for char in text:
        if char in SIGNS:
            total += 1.15 * height
        else:
            base = unicodedata.normalize('NFD', char)[0]
            total += _WIDTHS.get(char, _WIDTHS.get(base, 667)) / 1000 * size
    return total


@dataclass
class Stroke:
    points: np.ndarray
    layer: str = 'VISIBLE'


@dataclass
class Circle:
    centre: tuple
    r: float
    layer: str = 'VISIBLE'
    sweep: tuple = ()

    @property
    def points(self) -> np.ndarray:
        first, last = self.sweep or (0.0, 2 * math.pi)
        t = np.linspace(first, last, max(8, int(abs(last - first) / 0.05)))
        return np.stack([self.centre[0] + self.r * np.cos(t), self.centre[1] + self.r * np.sin(t)], axis=1)


@dataclass
class Text:
    x: float
    y: float  # of the line that the letters stand on
    text: str
    height: float = 3.0  # of a capital
    align: str = 'left'
    bold: bool = False
    layer: str = 'TEXT'
    turned: bool = False  # reads from the right side of the page

    @property
    def box(self) -> tuple:
        w = width(self.text, self.height) * (1.06 if self.bold else 1.0)
        start = -{'left': 0.0, 'center': w / 2, 'right': w}[self.align]
        if self.turned:
            return self.x - self.height, self.y + start, self.x + 0.25 * self.height, self.y + start + w
        return self.x + start, self.y - 0.25 * self.height, self.x + start + w, self.y + self.height


@dataclass
class Fill:
    points: np.ndarray
    layer: str = 'DIMENSION'


@dataclass
class Sheet:
    size: tuple
    title: str = ''
    items: list = field(default_factory=list)
    number: Text = None  # which sheet of how many this is, as it stands in the title block

    def add(self, *items) -> None:
        self.items += items

    def text_boxes(self) -> list:
        return [(t.box, t) for t in self.items if isinstance(t, Text)]


def _runs(text: str):
    """(is a sign, piece) in order."""
    start = 0
    for i, char in enumerate(text):
        if char in SIGNS:
            if i > start:
                yield False, text[start:i]
            yield True, char
            start = i + 1
    if start < len(text):
        yield False, text[start:]


def _pieces(t: Text):
    """The letters and drawn signs of a text: (origin, piece) for letters, (points, None) for strokes."""
    (x0, y0, _, _), size = t.box, t.height
    x = 0.0
    for sign, piece in _runs(t.text):
        if sign:
            for line in SIGNS[piece]:
                points = [(x + (0.05 + px) * size, py * size) for px, py in line]
                yield np.array([(t.x - q, y0 + p) if t.turned else (x0 + p, t.y + q) for p, q in points]), None
        else:
            yield ((t.x, y0 + x) if t.turned else (x0 + x, t.y)), piece
        x += width(piece, size) * (1.06 if t.bold and not sign else 1.0)


# ------------------------------------------------------------------ PDF

def pdf(*sheets) -> bytes:
    """The sheets at their true size: printed at 100 percent, a 1:1 view can be measured with a rule."""
    fonts = 3 + 2 * len(sheets)
    kids = ' '.join(f'{3 + 2 * k} 0 R' for k in range(len(sheets)))
    title = printable(sheets[0].title).encode('cp1252', 'replace').hex()
    font = '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica{} /Encoding /WinAnsiEncoding >>'
    objects = [b'<< /Type /Catalog /Pages 2 0 R /ViewerPreferences << /PrintScaling /None >> >>',
               f'<< /Type /Pages /Kids [{kids}] /Count {len(sheets)} >>'.encode()]
    for k, sheet in enumerate(sheets):
        content, (w, h) = _content(sheet), (v * 72 / 25.4 for v in sheet.size)
        objects += [(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w:.2f} {h:.2f}] /Contents {4 + 2 * k} 0 R '
                     f'/Resources << /Font << /F {fonts} 0 R /B {fonts + 1} 0 R >> >> >>').encode(),
                    f'<< /Length {len(content)} /Filter /FlateDecode >>\nstream\n'.encode() + content + b'\nendstream']
    objects += [font.format('').encode(), font.format('-Bold').encode(), f'<< /Title <{title}> /Creator (Mirum) >>'.encode()]
    data, places = b'%PDF-1.6\n%\xe2\xe3\xcf\xd3\n', []
    for k, body in enumerate(objects, 1):
        places.append(len(data))
        data += f'{k} 0 obj\n'.encode() + body + b'\nendobj\n'
    start = len(data)
    data += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode()
    data += b''.join(f'{p:010d} 00000 n \n'.encode() for p in places)
    return data + (f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info {len(objects)} 0 R >>\nstartxref\n{start}\n%%EOF\n').encode()


def _content(sheet: Sheet) -> bytes:
    unit = 72 / 25.4
    out = [f'{unit:.6f} 0 0 {unit:.6f} 0 0 cm 1 J 1 j']
    n = '{:.3f}'.format
    order = {name: k for k, name in enumerate(('HATCH', 'SMOOTH', 'PHANTOM', 'HIDDEN', 'CENTER', 'DIMENSION', 'PICTURE', 'FRAME', 'SECTION',
                                               'TEXT', 'VISIBLE'))}
    current = None
    for item in sorted((i for i in sheet.items if not isinstance(i, Text)), key=lambda i: order[i.layer]):
        if item.layer != current:
            current = item.layer
            thick, dashes = LAYERS[current]
            out.append(f'{thick} w [{" ".join(map(str, dashes))}] 0 d')
        if isinstance(item, Circle):
            out.append(_bezier(item, n))
            continue
        if len(dashes := LAYERS[current][1]) == 2:
            out.append(_dashed(item.points, dashes))
        path = ' '.join(f'{n(x)} {n(y)} {"l" if k else "m"}' for k, (x, y) in enumerate(item.points))
        out.append(f'{path} f' if isinstance(item, Fill) else f'{path} S')
    out.append('[] 0 d')
    for t in (i for i in sheet.items if isinstance(i, Text)):
        size = t.height / CAP
        for at, piece in _pieces(t):
            if piece is None:
                out.append(f'{0.09 * t.height:.3f} w ' + ' '.join(
                    f'{n(x)} {n(y)} {"l" if k else "m"}' for k, (x, y) in enumerate(at)) + ' S')
                continue
            safe = piece.encode('cp1252', 'replace').replace(b'\\', b'\\\\').replace(b'(', b'\\(').replace(b')', b'\\)')
            matrix = f'0 1 -1 0 {n(at[0])} {n(at[1])}' if t.turned else f'1 0 0 1 {n(at[0])} {n(at[1])}'
            out.append(f'BT /{"B" if t.bold else "F"} {size:.3f} Tf {matrix} Tm ({safe.decode("cp1252")}) Tj ET')
    return zlib.compress('\n'.join(out).encode('cp1252'), 9)


def _dashed(points, dashes) -> str:
    """Dashes stretched so that a line starts and ends with one, however short it is."""
    long = float(np.linalg.norm(np.diff(points, axis=0), axis=1).sum())
    dash, gap = dashes
    k = long / (max(1, round((long - dash) / (dash + gap))) * (dash + gap) + dash)
    return f'[{dash * k:.3f} {gap * k:.3f}] 0 d'


def _bezier(c: Circle, n) -> str:
    first, last = c.sweep or (0.0, 2 * math.pi)
    parts = max(1, math.ceil((last - first) / (math.pi / 4) - 1e-9))
    step = (last - first) / parts
    pull = 4 / 3 * math.tan(step / 4) * c.r
    x, y = c.centre
    out = [f'{n(x + c.r * math.cos(first))} {n(y + c.r * math.sin(first))} m']
    for k in range(parts):
        a, b = first + k * step, first + (k + 1) * step
        out.append(' '.join(map(n, (
            x + c.r * math.cos(a) - pull * math.sin(a), y + c.r * math.sin(a) + pull * math.cos(a),
            x + c.r * math.cos(b) + pull * math.sin(b), y + c.r * math.sin(b) - pull * math.cos(b),
            x + c.r * math.cos(b), y + c.r * math.sin(b)))) + ' c')
    return ' '.join(out) + (' S' if c.sweep else ' h S')


# ------------------------------------------------------------------ DXF

def dxf(sheet: Sheet, scale: float, path) -> None:
    """The same page for CAD and CAM programs, enlarged so that the views are at the part's true size in mm."""
    import ezdxf
    from ezdxf import units
    from ezdxf.enums import TextEntityAlignment
    doc = ezdxf.new('R2010')
    doc.units = units.MM
    doc.header['$MEASUREMENT'] = 1
    k = 1 / scale
    doc.linetypes.add('MIRUM_HIDDEN', [3 * k, 2 * k, -1 * k])
    doc.linetypes.add('MIRUM_CENTER', [12.5 * k, 8 * k, -1.5 * k, 1.5 * k, -1.5 * k])
    doc.linetypes.add('MIRUM_PHANTOM', [15 * k, 9 * k, *[-1.2 * k, 1.2 * k] * 2, -1.2 * k])
    doc.styles.add('MIRUM', font='arial.ttf')
    for name, (thick, dashes) in LAYERS.items():
        kind = {0: 'Continuous', 2: 'MIRUM_HIDDEN', 4: 'MIRUM_CENTER', 6: 'MIRUM_PHANTOM'}[len(dashes)]
        doc.layers.add(name, color=7, linetype=kind, lineweight=int(thick * 100))
    space = doc.modelspace()
    for item in sheet.items:
        on = {'layer': item.layer}
        if isinstance(item, Circle):
            centre = tuple(v * k for v in item.centre)
            if item.sweep:
                space.add_arc(centre, item.r * k, math.degrees(item.sweep[0]), math.degrees(item.sweep[1]), dxfattribs=on)
            else:
                space.add_circle(centre, item.r * k, dxfattribs=on)
        elif isinstance(item, Text):
            for at, piece in _pieces(item):
                if piece is None:
                    space.add_lwpolyline([tuple(p * k) for p in at], dxfattribs=on)
                else:
                    space.add_text(piece, height=item.height * k, rotation=90 if item.turned else 0, dxfattribs={
                        **on, 'style': 'MIRUM'}).set_placement(tuple(v * k for v in at), align=TextEntityAlignment.LEFT)
        elif isinstance(item, Fill):
            a, b, c = (tuple(p * k) for p in item.points[:3])
            space.add_solid([a, b, c, c], dxfattribs=on)
        elif len(item.points) == 2:
            space.add_line(*(tuple(p * k) for p in item.points), dxfattribs=on)
        else:
            space.add_lwpolyline([tuple(p * k) for p in item.points], dxfattribs=on)
    doc.saveas(path)
