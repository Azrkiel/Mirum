"""Triangle meshes: bounded parsers, exact measurements and a small software renderer (numpy only)."""
from __future__ import annotations

import io
import math
import re
import zipfile
from functools import cache

import numpy as np

from .formats import ReferenceError

MAX_TRIANGLES = 1_000_000
MAX_3MF_XML_BYTES = 200 * 1024 * 1024
MAX_3MF_PLACEMENTS = 10_000
FILL_BUDGET = 60_000_000  # pixels per view filled one triangle at a time; about 1 to 3 seconds
_3MF_UNITS = {'micron': 0.001, 'millimeter': 1.0, 'centimeter': 10.0, 'inch': 25.4, 'foot': 304.8, 'meter': 1000.0}


def _finite(triangles: np.ndarray) -> np.ndarray:
    if len(triangles) == 0:
        raise ReferenceError('The mesh has no triangles.')
    if len(triangles) > MAX_TRIANGLES:
        raise ReferenceError(f'The mesh has more than {MAX_TRIANGLES:,} triangles. Export a coarser one.')
    if not np.isfinite(triangles).all() or np.abs(triangles).max() > 1e9:
        raise ReferenceError('The mesh has coordinates that are not usable numbers.')
    return triangles.astype(np.float64)


def parse_stl(data: bytes) -> np.ndarray:
    """(n, 3, 3) vertices of a binary or ASCII STL."""
    if len(data) >= 84 and len(data) == 84 + 50 * int.from_bytes(data[80:84], 'little'):
        count = int.from_bytes(data[80:84], 'little')
        if count > MAX_TRIANGLES:
            return _finite(np.empty((count, 0)))
        record = np.dtype([('normal', '<f4', 3), ('vertices', '<f4', (3, 3)), ('attribute', '<u2')])
        return _finite(np.frombuffer(data, dtype=record, offset=84, count=count)['vertices'])
    rows = re.findall(rb'\bvertex\s+(\S+)\s+(\S+)\s+(\S+)', data, re.I)
    if not rows or len(rows) % 3:
        raise ReferenceError('The STL file is damaged or cut short.')
    try:
        return _finite(np.array(rows, dtype='S32').astype(np.float64).reshape(-1, 3, 3))
    except ValueError:
        raise ReferenceError('The STL file is damaged or cut short.') from None


def parse_obj(data: bytes) -> np.ndarray:
    """(n, 3, 3) vertices. Polygons are fanned; materials and every file reference are ignored."""
    points: list[tuple[float, ...]] = []
    faces: list[tuple[int, int, int]] = []
    try:
        for line in data.split(b'\n'):
            if line.startswith(b'v '):
                points.append(tuple(float(x) for x in line.split()[1:4]))
            elif line.startswith(b'f '):
                corner = []
                for token in line.split()[1:]:
                    index = int(token.split(b'/', 1)[0])
                    index = index - 1 if index > 0 else len(points) + index
                    if not 0 <= index < len(points):
                        raise ReferenceError('The OBJ file names a corner that it does not define.')
                    corner.append(index)
                faces.extend((corner[0], corner[i], corner[i + 1]) for i in range(1, len(corner) - 1))
                if len(faces) > MAX_TRIANGLES:
                    break
        if len(faces) > MAX_TRIANGLES:
            return _finite(np.empty((len(faces), 0)))
        if not faces:
            return _finite(np.empty((0, 3, 3)))
        return _finite(np.array(points, dtype=np.float64)[np.array(faces)])
    except (ValueError, IndexError) as exc:
        if isinstance(exc, ReferenceError):
            raise
        raise ReferenceError('The OBJ file is damaged or cut short.') from None


def _matrix(text: str | None) -> np.ndarray:
    matrix = np.eye(4)
    if text:
        values = [float(x) for x in text.split()]
        if len(values) != 12:
            raise ValueError('3MF transforms have 12 numbers')
        matrix[:4, :3] = np.array(values).reshape(4, 3)
    return matrix  # row vectors: p' = p @ matrix


def parse_3mf(data: bytes) -> tuple[np.ndarray, float]:
    """(triangles in the file's unit, millimetres per unit). Follows build items and components."""
    from defusedxml.ElementTree import fromstring  # entity expansion and external entities refused
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            models = [i for i in archive.infolist() if i.filename.lower().endswith('.model')]
            main = next((i for i in models if i.filename.lower() == '3d/3dmodel.model'), models[0])
            if len(models) > 1:
                raise ReferenceError('This 3MF is split over several model files. Export it as a single model or as STEP.')
            with archive.open(main) as stream:  # the declared size can lie, so the read itself is capped
                xml = stream.read(MAX_3MF_XML_BYTES + 1)
        if len(xml) > MAX_3MF_XML_BYTES:
            raise ReferenceError('The 3MF model is too large once unpacked.')
        root = fromstring(xml)
        ns = root.tag.split('}')[0] + '}' if root.tag.startswith('{') else ''
        scale = _3MF_UNITS[root.get('unit', 'millimeter')]
        objects = {o.get('id'): o for o in root.iter(f'{ns}object')}
        out: list[np.ndarray] = []
        total = placements = 0

        @cache  # an object can be placed thousands of times: read its XML once
        def content(object_id: str) -> tuple:
            node = objects[object_id]
            points, index = np.empty((0, 3)), np.empty((0, 3), dtype=int)
            if (mesh := node.find(f'{ns}mesh')) is not None:
                index = np.array([[int(t.get(a)) for a in ('v1', 'v2', 'v3')] for t in mesh.iter(f'{ns}triangle')])
                if len(index):
                    points = np.array([[float(v.get(a)) for a in 'xyz'] for v in mesh.iter(f'{ns}vertex')]).reshape(-1, 3)
                    if index.min() < 0 or index.max() >= len(points):
                        raise ReferenceError('The 3MF file names a corner that it does not define.')
            return points, index, [(p.get('objectid'), _matrix(p.get('transform'))) for p in node.iter(f'{ns}component')]

        def add(object_id: str | None, matrix: np.ndarray, depth: int) -> None:
            nonlocal total, placements
            placements += 1  # a small tree of components can unfold into billions, with no triangle in any of them
            if placements > MAX_3MF_PLACEMENTS:
                raise ReferenceError('The 3MF file places too many components. Export it as a single mesh or as STEP.')
            if depth > 16 or object_id not in objects:
                raise ReferenceError('The 3MF file has a broken component structure.')
            points, index, parts = content(object_id)
            if len(index):
                total += max(len(index), len(points) // 3)  # corners that no triangle uses are work too
                if total > MAX_TRIANGLES:
                    raise ReferenceError(f'The mesh has more than {MAX_TRIANGLES:,} triangles. Export a coarser one.')
                out.append((np.c_[points, np.ones(len(points))] @ matrix)[:, :3][index])
            for part, transform in parts:
                add(part, transform @ matrix, depth + 1)

        for item in root.iter(f'{ns}item'):
            add(item.get('objectid'), _matrix(item.get('transform')), 0)
        return _finite(np.concatenate(out) if out else np.empty((0, 3, 3))), scale
    except ReferenceError:
        raise
    except Exception:
        raise ReferenceError('The 3MF file is damaged or uses features that are not supported.') from None


def measure(triangles: np.ndarray, mm_per_unit: float = 1.0) -> dict:
    """Extents, area, and volume when the surface is closed. Exact for the mesh, not for the part it samples."""
    t = triangles * mm_per_unit
    low, high = t.reshape(-1, 3).min(axis=0), t.reshape(-1, 3).max(axis=0)
    cross = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    area = float(np.linalg.norm(cross, axis=1).sum() / 2)
    _, index = np.unique(triangles.reshape(-1, 3), axis=0, return_inverse=True)
    corners = index.reshape(-1, 3)
    keep = (corners[:, 0] != corners[:, 1]) & (corners[:, 1] != corners[:, 2]) & (corners[:, 0] != corners[:, 2])
    corners = corners[keep]
    edges = np.concatenate([corners[:, [0, 1]], corners[:, [1, 2]], corners[:, [2, 0]]]) if len(corners) else \
        np.empty((0, 2), dtype=int)
    n = int(corners.max()) + 1 if len(corners) else 1
    forward = np.unique(edges[:, 0] * n + edges[:, 1], return_counts=True)
    backward = np.unique(edges[:, 1] * n + edges[:, 0], return_counts=True)
    closed = bool(len(edges)) and np.array_equal(forward[0], backward[0]) and np.array_equal(forward[1], backward[1])
    centred = t - (low + high) / 2  # keeps the sum well conditioned far from the origin
    volume = float(np.einsum('ij,ij->i', centred[:, 0], np.cross(centred[:, 1], centred[:, 2])).sum() / 6)
    return dict(extents_mm=[float(x) for x in high - low], bbox_min_mm=[float(x) for x in low],
                surface_area_mm2=area, volume_mm3=abs(volume) if closed else None, closed=closed,
                triangles=int(len(triangles)))


def _view(name: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    right, up = {'front': ((1, 0, 0), (0, 0, 1)), 'top': ((1, 0, 0), (0, 1, 0)), 'right': ((0, 1, 0), (0, 0, 1)),
                 'iso': ((1, 1, 0), (-1, 1, 2))}[name]
    right, up = np.array(right, float), np.array(up, float)
    right, up = right / np.linalg.norm(right), up / np.linalg.norm(up)
    return right, up, np.cross(right, up)  # the third axis points at the viewer


def _paint(depth: np.ndarray, image: np.ndarray, cell: np.ndarray, z: np.ndarray, colour: np.ndarray) -> None:
    """Keep the nearest sample of every cell."""
    order = np.argsort(z, kind='stable')
    best = np.full(len(depth), -1)
    best[cell[order]] = order  # the last write to a cell is its largest depth
    hit = np.nonzero(best >= 0)[0]
    pick = best[hit]
    nearer = z[pick] > depth[hit]
    depth[hit[nearer]], image[hit[nearer]] = z[pick][nearer], colour[pick][nearer]


def render_view(triangles: np.ndarray, name: str, size: int = 760) -> np.ndarray:
    """Shaded orthographic picture as a (size, size) uint8 array, drawn into a depth buffer.

    Triangles of a few pixels are sampled in batches; larger ones are filled one at a time. A mesh of very many large,
    overlapping triangles is drawn smaller and enlarged, and at the smallest size only some of them are drawn.
    """
    right, up, toward = _view(name)
    flat = triangles.reshape(-1, 3)
    basis = np.stack([right, up, toward])
    p = (triangles - (flat.min(axis=0) + flat.max(axis=0)) / 2) @ basis.T
    span = max(float(np.ptp(p[..., 0])), float(np.ptp(p[..., 1])), 1e-12)
    p *= (size - 40) / span
    a, b = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    normal = np.cross(a, b)
    length = np.linalg.norm(normal, axis=1)
    keep = length > 0
    p, normal = p[keep], normal[keep] / length[keep, None]
    light = np.array([-0.35, 0.45, 0.82]) / math.sqrt(0.35 ** 2 + 0.45 ** 2 + 0.82 ** 2)
    shade = 70 + 165 * np.abs(normal @ light)
    p[..., 0] += size / 2
    p[..., 1] = size / 2 - p[..., 1]
    low, high = p[..., :2].min(axis=1), p[..., :2].max(axis=1)
    extent = (high - low).max(axis=1)
    large = np.nonzero(extent > 12)[0]
    # A triangle costs its bounding box, plus the fixed price of one step of the loop (about 5,000 pixels).
    cost = float((np.minimum(high[large], size) - np.maximum(low[large], 0)).prod(axis=1).sum()) + 5000.0 * len(large)
    if cost > FILL_BUDGET:
        if size > 200:
            return np.kron(render_view(triangles, name, size // 2), np.ones((2, 2), dtype=np.uint8))
        large = large[::math.ceil(cost / FILL_BUDGET)]
    depth, image = np.full(size * size, -np.inf), np.full(size * size, 255.0)

    def sample(rows: np.ndarray, weights: np.ndarray) -> None:
        chunk = max(1, 1_500_000 // len(weights))
        for start in range(0, len(rows), chunk):
            some = rows[start:start + chunk]
            points = np.einsum('kc,tcx->tkx', weights, p[some]).reshape(-1, 3)
            x, y = np.clip(points[:, 0].astype(int), 0, size - 1), np.clip(points[:, 1].astype(int), 0, size - 1)
            _paint(depth, image, y * size + x, points[:, 2], np.repeat(shade[some], len(weights)))

    tiny = extent <= 1
    if tiny.any():
        sample(np.nonzero(tiny)[0], np.full((1, 3), 1 / 3))
    for low_px, high_px in ((1, 2), (2, 4), (4, 12)):
        rows = np.nonzero((extent > low_px) & (extent <= high_px))[0]
        if len(rows):
            level = int(high_px * 1.5)
            i, j = np.meshgrid(np.arange(level + 1), np.arange(level + 1), indexing='ij')
            mask = i + j <= level
            u, v = i[mask] / level, j[mask] / level
            sample(rows, np.stack([1 - u - v, u, v], axis=1))
    buffer, picture = depth.reshape(size, size), image.reshape(size, size)
    for t in large:
        x0, y0 = np.maximum(np.floor(low[t]).astype(int), 0)
        x1, y1 = np.minimum(np.ceil(high[t]).astype(int) + 1, size)
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = p[t]
        area = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
        if abs(area) < 1e-9:
            continue  # seen edge-on
        x, y = np.arange(x0, x1) + 0.5, (np.arange(y0, y1) + 0.5)[:, None]
        u = ((x - ax) * (cy - ay) - (cx - ax) * (y - ay)) / area
        v = ((bx - ax) * (y - ay) - (x - ax) * (by - ay)) / area
        z = az + u * (bz - az) + v * (cz - az)
        window = buffer[y0:y1, x0:x1]
        front = (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9) & (z > window)
        window[front] = z[front]
        picture[y0:y1, x0:x1][front] = shade[t]
    # Lines where the surface steps or bends: without them a boss seen from above has the shade of its base.
    solid = np.where(np.isfinite(buffer), buffer, -size)
    line = np.zeros((size, size), dtype=bool)
    for axis in (0, 1):
        step = np.abs(np.diff(solid, 2, axis=axis)) > 4
        bend = np.abs(np.diff(picture, axis=axis)) > 24
        line |= np.pad(step, ((1, 1), (0, 0)) if axis == 0 else ((0, 0), (1, 1)))
        line |= np.pad(bend, ((1, 0), (0, 0)) if axis == 0 else ((0, 0), (1, 0)))
    picture[line & np.isfinite(buffer)] = 20
    return picture.astype(np.uint8)


def contact_sheet(triangles: np.ndarray):
    """One picture with front, right, top and isometric views, labelled."""
    from PIL import Image, ImageDraw
    size = 760
    sheet = Image.new('L', (2 * size, 2 * size), 255)
    draw = ImageDraw.Draw(sheet)
    for index, name in enumerate(('front', 'right', 'top', 'iso')):
        x, y = (index % 2) * size, (index // 2) * size
        sheet.paste(Image.fromarray(render_view(triangles, name, size)), (x, y))
        draw.rectangle((x, y, x + size - 1, y + size - 1), outline=160)
        draw.text((x + 12, y + 10), {'front': 'FRONT (seen along +Y)', 'right': 'RIGHT (seen along -X)',
                                     'top': 'TOP (seen along -Z)', 'iso': 'ISOMETRIC'}[name], fill=0)
    return sheet
