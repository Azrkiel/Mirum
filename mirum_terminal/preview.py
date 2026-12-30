"""The 3D view: one HTML file with the mesh inside it. It needs no server and no network, and can be kept or sent."""
from __future__ import annotations

import base64
import json
import zlib
from pathlib import Path

from . import use_backend

TEMPLATE = Path(__file__).with_name('view.html')
MARK = '"MIRUM_VIEW_DATA"'
SLICING = '/*MIRUM_SLICING*/'


def _template() -> str:
    """The page without its part: view.html with the slicing code in it."""
    use_backend()
    from slicing import script
    page = TEMPLATE.read_text(encoding='utf-8')
    if page.count(MARK) != 1 or page.count(SLICING) != 1:
        raise RuntimeError('view.html has no single mark for its data or for the slicing code')
    return page.replace(SLICING, script())


def _pack(array) -> str:
    return base64.b64encode(zlib.compress(array.tobytes(), 6)).decode('ascii')


def view_data(title: str, meshes, *, sizes=(), checks=(), facts=(), notes=(), files=(), cut=None,
              simplified=False, steps=(), placed=None, joints=(), colors=()) -> dict:
    """``meshes`` are the different parts, each in its own place. ``placed`` says where each of them goes in an assembly:
    {name, mesh (its number), group (what is shown and hidden together; a word is also its name in the list), place (3 rows of 4: turn and move)},
    and ``joints`` what turns and slides there, as ``worker._joints`` has it. ``colors`` has the color of each mesh that asks for one."""
    import numpy as np
    parts = []
    colors = [*colors, *[None] * (len(meshes) - len(colors))]
    for (name, points, faces), color in zip(meshes, colors):
        low, high = points.min(axis=0).astype(np.float64), points.max(axis=0).astype(np.float64)
        span = np.maximum(high - low, 1e-6)
        grid = np.rint((points - low) / span * 65535).astype('<u2')
        parts.append({'name': name, 'low': low.tolist(), 'span': span.tolist(), 'points': _pack(grid), 'faces': _pack(faces.astype('<u4')), **({'color': color} if color else {})})
    lows, highs = [], []
    for name, points, _ in meshes if placed is None else ():
        lows.append(points.min(axis=0))
        highs.append(points.max(axis=0))
    for p in placed or ():
        m = np.array(p['place']).reshape(3, 4)
        at = meshes[p['mesh']][1] @ m[:, :3].T + m[:, 3]
        lows.append(at.min(axis=0))
        highs.append(at.max(axis=0))
    low = np.min(lows, axis=0).astype(np.float64)
    span = np.maximum(np.max(highs, axis=0) - low, 1e-6)
    return {'title': title, 'low': low.tolist(), 'span': span.tolist(), 'parts': parts, 'placed': placed, 'sizes': list(sizes),
            'checks': list(checks), 'facts': list(facts), 'notes': list(notes), 'files': list(files), 'cut': cut,
            'simplified': simplified, 'steps': list(steps), 'joints': list(joints)}


def read_view(path: Path) -> dict | None:
    """The data of a view, or None when another version of Mirum wrote it."""
    start, end = _template().split(MARK)
    page = path.read_text(encoding='utf-8')
    if not (page.startswith(start) and page.endswith(end)):
        return None
    return json.loads(page[len(start):len(page) - len(end)])


def about(path: Path) -> dict:
    """The data of a view that any version of Mirum wrote, for its title and notes. Empty when it cannot be read."""
    try:
        page = path.read_text(encoding='utf-8')
        data = json.JSONDecoder().raw_decode(page, page.index('const data = ') + len('const data = '))[0]
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def add_files(path: Path, files) -> None:
    """Lists files that were made after the page was."""
    data = read_view(path)
    if data is None:
        return
    start, end = _template().split(MARK)
    data['files'] = with_files(data['files'], files)
    path.write_text(start + safe(data) + end, encoding='utf-8')


def with_files(there: list, files) -> list:
    """``there`` and ``files``, where a name that both have says what ``files`` says of it."""
    new = {name: what for name, what in files}
    return [[name, new.pop(name, what)] for name, what in there] + [[name, what] for name, what in new.items()]


def safe(data: dict) -> str:
    # Names and notes can come from a model or a file: nothing in the data may end the script element.
    text = json.dumps(data, allow_nan=False)
    return text.replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')


def write_view(path: Path, title: str, meshes, **about) -> None:
    data = safe(view_data(title, meshes, **about))
    path.write_text(_template().replace(MARK, data), encoding='utf-8')
