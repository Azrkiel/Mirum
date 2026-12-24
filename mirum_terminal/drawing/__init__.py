"""A drawing that a shop can make the part from: PDF to read and print, DXF for CAD and CAM. See docs/drawings.md."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .page import Given
from .solid import CannotDraw

__all__ = ['CannotDraw', 'Drawing', 'Given', 'draw']


@dataclass
class Drawing:
    part: object = field(repr=False)
    views: list = field(repr=False)
    dims: list = field(repr=False)
    placed: object = field(repr=False)
    open_sizes: int = 0  # unknowns that no dimension settles

    @property
    def complete(self) -> bool:
        return not self.open_sizes and not self.part.loose


def draw(shape, *, title: str, model: str, given: Given | None = None, date: str = '', maker: str = 'Mirum',
         paper: str = 'letter', first_angle: bool = False) -> Drawing:
    """``shape`` is one solid of the CAD kernel, or a compound that holds one."""
    from . import features, page, scheme, solid
    given = given or Given()
    read = solid.read(shape)
    part = features.read(read)
    part.threads = given.threads
    for t in given.threads:
        if not any(abs(2 * s.r - t.hole) < 6e-3 for r in part.rounds for s in r.steps):
            raise CannotDraw(f'The part has no round hole of Ø{t.hole:g} mm for the {t.name} thread')
        if any(abs(2 * s.r - t.hole) < 6e-3 and s.high - s.low < t.deep for r in part.rounds for s in r.steps):
            raise CannotDraw(f'A hole of Ø{t.hole:g} mm is not deep enough for {t.deep:g} mm of thread')
    kept = scheme.Views(read)
    views, dims, missing = scheme.choose(part, kept)
    lines = [line for line in solid.project(read.shape, kept.mesh, read.edges, *scheme.corner(part, kept, views[0]))
             if not line.hidden]
    part.picture = lambda: lines
    placed = page.arrange(part, views, dims, given, title=title, model=model, date=date, maker=maker,
                          paper=paper, first_angle=first_angle, open_sizes=missing)
    if lost := [t for t in given.threads if not any(t in d.threads for d in placed.dims)]:
        raise CannotDraw(f'The {lost[0].name} thread could not be put on the drawing. Give it as a note instead')
    return Drawing(part, placed.views, placed.dims, placed, missing)


def write(drawing: Drawing, folder: Path, name: str) -> list:
    """The files, as (name, what it is)."""
    from . import sheet
    (folder / f'{name}.pdf').write_bytes(sheet.pdf(drawing.placed.sheet))
    sheet.dxf(drawing.placed.sheet, drawing.placed.scale, folder / f'{name}.dxf')
    return [(f'{name}.pdf', 'the drawing, to print or send to a shop'), (f'{name}.dxf', 'the drawing at true size, for CAD and CAM')]
