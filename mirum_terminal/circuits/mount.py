"""A circuit board as one part of an assembly: its solid, and what Mirum found out about the board.

The circuit engine says what the board looks like and whether it holds. That happens once, before the CAD work, and stays
with the assembly, so opening or building it again needs neither the engine nor a network.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from ..assembly import BoardRecord, Model
from ..build import BuildError
from ..shapes import SizeError, plain
from . import board as boards
from . import fit, solid
from .engine import VERSION

MOST_NOTES = 20


def _name(stem: str) -> str:
    return solid.word(stem, set(), 'board')


def beside(folder: Path, name: str) -> Path | None:
    """The board called ``name`` in ``folder``, in Reverie or of KiCad, also in a folder of its own."""
    places = [p for p in (folder, folder / name, folder / name.replace('_', '-')) if p.is_dir()]
    for ending in ('*.mir', '*.kicad_pcb'):
        found = [p for place in places for p in sorted(place.glob(ending))[:500]
                 if _name(p.stem) == name and (ending != '*.mir' or boards.is_board(p))]
        if found:
            return found[0]
    return None


def from_text(source: bytes, say=lambda text: None) -> tuple[Model, tuple]:
    """(the solid of a board in Reverie, what to say about it)."""
    boards.compile_source(source)  # a slip in the source is told before anything is fetched
    try:
        engine = boards.Engine(boards.find_engine(say))
        return _made(boards.from_reverie(source, engine), engine, say=say)
    except BuildError as exc:
        raise SizeError(str(exc)) from None


def from_file(path: Path, say=lambda text: None) -> tuple[Model, tuple]:
    """The same for a file or the folder of a KiCad project."""
    try:
        path = boards.find(path)
        if path.suffix.lower() == '.mir':
            model, notes = from_text(boards._source(path), say)
            return _placed_at(model, path), notes
        engine = boards.Engine(boards.find_engine(say))
        return _made(boards.from_kicad(path), engine, path=path, say=say)
    except BuildError as exc:
        raise SizeError(str(exc)) from None


def _placed_at(model: Model, path: Path) -> Model:
    (name, record), = model.boards
    return Model(model.units, ((name, BoardRecord.of({**record.record(), 'file': _home(path)})),))


def _home(path: Path) -> str:
    """The path as it is kept in a saved assembly: without the name of the person's folder."""
    try:
        return f'~/{path.resolve().relative_to(Path.home().resolve()).as_posix()}'
    except ValueError:
        return str(path)


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        while piece := f.read(1 << 20):
            digest.update(piece)
    return digest.hexdigest()


def changed(record: BoardRecord) -> bool:
    """Whether the file that a board came from says something else by now. False when it is not there."""
    said = record.record()
    if not said.get('file'):
        return False
    try:
        return file_hash(Path(said['file']).expanduser()) != said['sha256']
    except OSError:
        return False


def _made(it, engine, *, path: Path | None = None, say=lambda text: None) -> tuple[Model, tuple]:
    say(f'Checking the board {plain(it.name, 60)}')
    tried = boards.attempt(it, engine)
    report, checks = tried.report, tried.checks
    model, notes = solid.model(it.name, report['look'])
    record = record_of(it, report, checks, [*tried.shown, *it.notes, *report['notes'], *notes], path=path)
    return Model(model.units, ((model.root, record),)), tuple(notes)


def record_of(it, report: dict, checks: list, notes: list, *, path: Path | None = None) -> BoardRecord:
    """What an assembly keeps of a board: where it came from, how large it is and what the engine found."""
    rows, look = boards.verdicts(report, checks), report['look']
    if it.automatic and it.automatic['open']:
        rows = [*rows, {'text': 'every pin is joined', 'verdict': 'failed', 'says': f'{it.automatic["open"]} connections found no way'}]
    return BoardRecord.of({
        'title': re.sub(r'[_-]+', ' ', plain(it.name, 60)).strip().capitalize() or 'Board', 'engine': VERSION,
        'source': it.source.decode('utf-8') if it.source is not None else None, 'file': _home(path) if path else None,
        'sha256': hashlib.sha256(it.source).hexdigest() if it.source is not None else file_hash(path),
        'size': [*look['size'], look['thickness']], 'parts': len(look['parts']),
        'checks': [{'text': plain(r['text'], 200), 'verdict': r['verdict'], 'says': plain(r['says'], 300)} for r in rows],
        'notes': [plain(n, 400) for n in notes][:MOST_NOTES], 'fit': fit.of_look(look), 'sockets': solid.sockets(look)})


def again(record: BoardRecord, say=lambda text: None) -> Model:
    """The board of ``record`` made from its file as it is now."""
    said = record.record()
    if not said.get('file'):
        raise SizeError('Mirum does not know which file this board came from. Add it from its file')
    path = Path(said['file']).expanduser()
    if not path.is_file():
        raise SizeError(f'{plain(said["file"], 200)} is not there any more. Add the board from where it is now')
    return from_file(path, say)[0]
