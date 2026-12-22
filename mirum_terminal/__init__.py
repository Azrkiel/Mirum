"""Mirum in the terminal: pick or describe a part, set its sizes, get the CAD file. See docs/terminal.md."""
from __future__ import annotations

import sys
from pathlib import Path

__version__ = '0.1.0'

_HERE = Path(__file__).resolve().parent


def use_backend() -> None:
    """Make Mirum's design code importable: the copy inside the installed package, or this checkout's own."""
    installed = _HERE / '_backend'
    roots = [installed] if installed.is_dir() else [_HERE.parent / 'backend', _HERE.parent]
    for root in reversed(roots):
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
