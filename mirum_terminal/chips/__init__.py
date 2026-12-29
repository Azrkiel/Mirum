"""Chips: from a source in Reverie 0.9 to the drawing that a factory reads (docs/chips.md)."""
from __future__ import annotations

import re
from pathlib import Path

MOST_BYTES = 64 * 1024


def is_chip(path: Path) -> bool:
    try:
        with open(path, 'rb') as f:
            return bool(re.match(rb'(?:\s|//[^\n]*\n)*language\s+mirum\s+"0\.9"\s*;', f.read(MOST_BYTES)))
    except OSError:
        return False
