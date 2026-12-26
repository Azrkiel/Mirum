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
              simplified=False, steps=()) -> dict:
    import numpy as np
    low = np.min([p.min(axis=0) for _, p, _ in meshes], axis=0).astype(np.float64)
    high = np.max([p.max(axis=0) for _, p, _ in meshes], axis=0).astype(np.float64)
    span = np.maximum(high - low, 1e-6)
    parts = []
    for name, points, faces in meshes:
        grid = np.rint((points - low) / span * 65535).astype('<u2')
        parts.append({'name': name, 'points': _pack(grid), 'faces': _pack(faces.astype('<u4'))})
    return {'title': title, 'low': low.tolist(), 'span': span.tolist(), 'parts': parts, 'sizes': list(sizes),
            'checks': list(checks), 'facts': list(facts), 'notes': list(notes), 'files': list(files), 'cut': cut,
            'simplified': simplified, 'steps': list(steps)}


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
    names = {name for name, _ in files}
    data['files'] = [*(f for f in data['files'] if f[0] not in names), *files]
    path.write_text(start + _safe(data) + end, encoding='utf-8')


def _safe(data: dict) -> str:
    # Names and notes can come from a model or a file: nothing in the data may end the script element.
    text = json.dumps(data, allow_nan=False)
    return text.replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')


def write_view(path: Path, title: str, meshes, **about) -> None:
    data = _safe(view_data(title, meshes, **about))
    path.write_text(_template().replace(MARK, data), encoding='utf-8')
