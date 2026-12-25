"""Slicing, weight and strength of a part. The work is in ``core.js``, which runs where the person moves the sliders:
in the 3D view that Mirum saves with a part, with no server. Any other page can include ``script()`` too.
How it works, its sources and its limits: docs/slicing.md."""
from __future__ import annotations

import json
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def materials() -> list[dict]:
    return json.loads((_HERE / 'materials.json').read_text(encoding='utf-8'))['materials']


def script() -> str:
    """JavaScript that defines ``MirumSlicing``, safe to put inside a script element."""
    core = (_HERE / 'core.js').read_text(encoding='utf-8')
    if core.count('"MIRUM_MATERIALS"') != 1 or '</script' in core.lower() or '<!--' in core:
        raise RuntimeError('core.js does not fit in a page')
    # a page has no use for the addresses of the sources, and Mirum's saved page holds none
    known = [{k: v for k, v in m.items() if k != 'url'} for m in materials()]
    return core.replace('"MIRUM_MATERIALS"', json.dumps(known).replace('<', '\\u003c'))
