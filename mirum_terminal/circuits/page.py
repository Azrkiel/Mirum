"""The pages of a circuit and of a board: one HTML file each, with all its data in it. They need no server and no network."""
from __future__ import annotations

import base64
import zlib
from pathlib import Path

from .. import preview

TEMPLATE = Path(__file__).with_name('page.html')
LOGIC = Path(__file__).with_name('logic.js')
MARK, LOGIC_MARK = '"MIRUM_CIRCUIT_DATA"', '/*MIRUM_CIRCUIT_LOGIC*/'


def write(path: Path, data: dict, engine: bytes) -> None:
    page, logic = TEMPLATE.read_text(encoding='utf-8'), LOGIC.read_text(encoding='utf-8')
    if page.count(MARK) != 1 or page.count(LOGIC_MARK) != 1 or '</script' in logic:
        raise RuntimeError('page.html has no single mark for its data or for its logic')
    data = {**data, 'engine': base64.b64encode(zlib.compress(engine, 9)).decode('ascii')}
    # The circuit's own text goes in last, so that nothing in it is taken for a mark.
    before, after = page.replace(LOGIC_MARK, logic).split(MARK)
    path.write_text(before + preview.safe(data) + after, encoding='utf-8')


def write_board(path: Path, data: dict) -> None:
    folder = TEMPLATE.parent
    page = (folder / 'board.html').read_text(encoding='utf-8')
    for mark, name in ((LOGIC_MARK, 'logic.js'), ('/*MIRUM_BOARD_LOGIC*/', 'board_logic.js')):
        script = (folder / name).read_text(encoding='utf-8')
        if page.count(mark) != 1 or '</script' in script:
            raise RuntimeError(f'board.html has no single mark for {name}')
        page = page.replace(mark, script)
    if page.count('"MIRUM_BOARD_DATA"') != 1:
        raise RuntimeError('board.html has no single mark for its data')
    before, after = page.split('"MIRUM_BOARD_DATA"')
    path.write_text(before + preview.safe(data) + after, encoding='utf-8')
