"""What can be placed in an assembly from a file: another part, another assembly, or a circuit board."""
from __future__ import annotations

import re
from pathlib import Path

from . import assembly, reverie, shapes, solids, use_backend
from .assembly import Model
from .shapes import SizeError, plain, slug

MOST = 24  # folders in the list
STEP = solids.STEP
BOARD_FILES = ('.kicad_pcb', '.kicad_pro', '.kicad_sch')


def find(what, root: Path, say=lambda text: None) -> Model:
    """The design that ``what`` names, with everything it needs: a folder that Mirum made, a .mir file, a board of KiCad, the
    STEP file of a bought part or a ready-made shape."""
    if not isinstance(what, str) or not what.strip() or len(what) > 1000 or '\0' in what:
        raise SizeError('Say which file or folder it is')
    what = what.strip().strip('"')
    path = Path(what).expanduser()
    if not path.exists() and Path(what).name == what:
        from .electrical import component
        if shape := next((s for s in shapes.catalog() if s.id == what), None) or component.shape(what):
            spec = shape.spec({})
            if isinstance(spec, bytes):
                return _part(spec, what)
            if isinstance(spec, Model):
                return spec
            raise SizeError(f'{shape.title} is shaped by fixed code, so it cannot be placed in an assembly')
        path = root / what
    if path.is_dir():
        return _folder(path.resolve(), say)
    if not path.is_file():
        raise SizeError(f'There is no file or folder at {plain(what, 200)}')
    return _file(path.resolve(), say)


def _folder(folder: Path, say) -> Model:
    solid = sorted(folder.glob('*-solid.mir'))
    if (folder / 'board.json').is_file() and len(solid) == 1:
        model, _ = assembly.load(solid[0], say, as_board=True)
        if model.boards:
            return model
    found = [p for p in sorted(folder.glob('*.mir')) if not p.name.endswith(('-solid.mir', '-source.mir'))]
    boards = [p for p in found if _is_board(p)] or sorted(folder.glob('*.kicad_pcb'))
    if len(boards) == 1:
        return _board(boards[0], say)
    if not found and len(files := sorted(p for p in folder.glob('*') if p.suffix.lower() in STEP)) == 1:
        return _file(files[0], say)
    if len(found) != 1:
        raise SizeError(f'There are {len(found)} designs in {folder}. Give the file itself' if found else
                        f'There is no design in {folder}. Parts that you describe have one, and so do circuit boards')
    return _file(found[0], say)


def _file(path: Path, say) -> Model:
    kind = path.suffix.lower()
    if kind in BOARD_FILES or kind == '.mir' and _is_board(path):
        return _board(path, say)
    if kind in STEP:
        return solids.from_file(path, say)
    if kind != '.mir':
        mesh = ' It is a mesh, which has no exact shape; ask its maker for a STEP file.' if kind in ('.stl', '.obj', '.3mf') else ''
        raise SizeError(f'{plain(path.name, 80)} cannot be placed.{mesh} Give a part or an assembly that Mirum made (its folder or its .mir file), '
                        'a circuit board (.mir or .kicad_pcb), or the STEP file of a bought part (.step or .stp)')
    source = assembly._read(path)
    if len(assembly.split(source)) > 1 or assembly.is_assembly(source):
        model, _ = assembly.load(path, say)
        assembly.compile_model(model)
        return model
    return _part(source, path.stem)


def _is_board(path: Path) -> bool:
    try:
        with open(path, 'rb') as f:
            return assembly.is_board(f.read(4096))
    except OSError:
        return False


def _board(path: Path, say) -> Model:
    from .circuits import mount
    return mount.from_file(path, say)[0]


def _part(source: bytes, stem: str) -> Model:
    """A design of one part. An assembly takes parts in Reverie 0.5, and an older design becomes one where that changes nothing."""
    use_backend()
    before = reverie.compile_design(source)
    found = assembly.head(source)
    if found and found[0] == 'part':
        return Model(((found[1], source),))
    if re.search(rb'(?m)^\s*require\b', source):
        raise SizeError(f'{plain(stem, 80)} has a "require" block, and a part in an assembly cannot have one. Open it with "mirum edit", '
                        'delete that block in the Reverie code and save it')
    later = re.sub(rb'^((?:\s|//[^\n]*\n)*language\s+mirum\s+)"0\.[234]"(\s*;(?:\s|//[^\n]*\n)*)design\b', rb'\1"0.5"\2part', source, count=1)
    try:
        after = reverie.compile_design(later)
        same = before.ir.model_dump()['construction'] == after.ir.model_dump()['construction']
    except SizeError:
        same = False
    if not same:
        raise SizeError(f'{plain(stem, 80)} is written in a way that only works for a part on its own')
    return Model(((assembly.head(later)[1], later),))


def offers(root: Path) -> list:
    """What was made lately, and the ready-made shapes that have steps: [{path, title, kind, when}]."""
    out = []
    try:
        folders = {p.parent: p.stat().st_mtime for p in root.glob('*/*.mir') if not p.parent.name.startswith('.')}
    except OSError:
        folders = {}
    for folder in sorted(folders, key=folders.get, reverse=True)[:MOST]:
        found = [p for p in sorted(folder.glob('*.mir')) if not p.name.endswith('-source.mir')]
        if (folder / 'board.json').is_file() or any(_is_board(p) for p in found):
            title, kind = found[0].stem.removesuffix('-solid'), 'circuit board'
        elif len(found) == 1:
            title = found[0].stem
            kind = 'assembly' if (folder / assembly.LOCK).is_file() else 'part'
        else:
            continue
        out.append({'path': str(folder), 'title': assembly.label(slug(title).replace('-', '_')), 'kind': kind, 'when': int(folders[folder])})
    for shape in shapes.catalog():
        if isinstance(spec := shape.spec({}), (bytes, Model)):
            out.append({'path': shape.id, 'title': shape.title, 'kind': 'assembly' if isinstance(spec, Model) else 'part', 'when': None})
    for _, group in shapes.components():
        out += [{'path': s.id, 'title': s.title, 'kind': 'component', 'when': None} for s in group]
    return out
