"""Many parts and how they go together, as one SolidWorks macro with a folder of steps.

A macro with the steps of an engine in it would be far longer than Basic takes. So ``<name>.swb`` holds the routines and a
reader, and the folder ``steps`` beside it a file for each part: the calls that a script of that part alone would have, one
on each line. ``engine.bas`` has the reader, and what saves the parts, puts them together and keeps what is done.
"""
from __future__ import annotations

import hashlib
import re
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from multiprocessing import get_context
from pathlib import Path

from . import OLDEST, RUNTIME, _Writer, measures
from .formulas import number

ENGINE = Path(__file__).with_name('engine.bas')
HEADER = """' {title}, rebuilt step by step in SolidWorks: {parts} parts, and {pieces} pieces put together. Written by Mirum.
'
' To run it: take everything out of the zip into one folder. In SolidWorks, open Tools > Macro > Run, choose this file and
' press Open. It makes new parts and assemblies in a folder "SolidWorks" beside it and changes nothing else. It needs
' {oldest} or newer.
' To stop it, close SolidWorks. Running it again goes on where it was.
{lost}
Option Explicit
"""
GREYS = (('carbon', '0.12 0.12 0.13'), ('wire', '0.15 0.15 0.16'), ('viton', '0.1 0.1 0.1'), ('electronics', '0.16 0.18 0.2'),
         ('motor', '0.2 0.2 0.22'), ('nylon', '0.85 0.84 0.78'), ('ceramic', '0.93 0.92 0.88'), ('peek', '0.72 0.6 0.44'),
         ('copper', '0.75 0.48 0.3'), ('bronze', '0.72 0.53 0.3'), ('magnesium', '0.55 0.54 0.48'), ('silicon nitride', '0.25 0.25 0.27'),
         ('titanium', '0.58 0.56 0.54'), ('inconel', '0.6 0.52 0.44'), ('aluminium', '0.8 0.81 0.83'), ('screw', '0.3 0.3 0.32'),
         ('tungsten', '0.4 0.4 0.43'), ('steel', '0.62 0.64 0.67'))
PLAIN = '0.7 0.71 0.73'


def colour(material: str) -> str:
    """Red, green and blue for a material, so that an engine does not come out all one grey."""
    return next((c for word, c in GREYS if word in material), PLAIN)


@dataclass(frozen=True)
class Assembly:
    """A name and its pieces: (file without its ending, whether that is an assembly, where it goes as 4 rows of 4, in mm)."""
    name: str
    pieces: tuple


@dataclass
class Folder:
    """What ``write`` puts on disk."""
    title: str
    parts: dict  # name: (steps, the lines of its file, colour)
    assemblies: list
    left_out: dict = field(default_factory=dict)  # part: what is not the same as in Mirum
    held: dict = field(default_factory=dict)  # part: sketches that are drawn in place without sizes
    early: int = 0  # how many parts come first because they have every kind of step between them

    def pieces(self) -> int:
        """How many parts stand in the last assembly, counted one by one."""
        count = dict.fromkeys(self.parts, 1)
        for a in self.assemblies:
            count[a.name] = sum(count[name] for name, _, _ in a.pieces)
        return count[self.assemblies[-1].name]

    def script(self) -> str:
        runtime = RUNTIME.read_text(encoding='ascii')
        used = {line.split('\t')[0] for _, lines, _ in self.parts.values() for line in lines}
        notes = [f'{part}: {line}' for part, lines in self.left_out.items() for line in lines]
        lost = ''.join(f"'\n' Not the same as in Mirum: {line}\n" for line in notes)
        main = ('Sub main()\n    On Error GoTo Broken\n'
                f'    Engine "{self.title}"\n    Exit Sub\nBroken:\n    EngineBroke Err.Description\nEnd Sub\n')
        # Basic takes no declaration after the first Sub, so those of the engine go before everything else.
        above, mark, below = ENGINE.read_text(encoding='ascii').partition('\nSub ')
        return '\n'.join([HEADER.format(title=self.title, parts=len(self.parts), pieces=self.pieces(), oldest=OLDEST, lost=lost),
                          above, runtime, _reader(runtime, used), mark + below, main])

    def write(self, out: Path) -> Path:
        steps = out / 'steps'
        steps.mkdir(parents=True)
        text = self.script()
        rows = [f'engine\t{_tag(text)}\t{len(self.parts)}\t{self.pieces()}']
        for name, (count, lines, shade) in self.parts.items():
            _save(steps / f'{name}.txt', '\n'.join(lines) + '\n')
            rows.append(f'part\t{name}\t{count}\t{_tag("".join(lines))}\t{shade}')
            if len(rows) - 1 == self.early:
                rows.append('pause')
        for a in self.assemblies:
            pieces = []
            for name, nested, at in a.pieces:
                # SolidWorks has where each axis goes as a row, and then the place.
                turn = [at[j][i] for i in range(3) for j in range(3)]
                place = [at[i][3] for i in range(3)]
                pieces.append('\t'.join(['piece', f'{name}.{"SLDASM" if nested else "SLDPRT"}',
                                         *(number(round(float(x), 12) + 0.0) for x in turn), *(number(round(float(x), 7) + 0.0) for x in place)]))
            rows += [f'assembly\t{a.name}\t{_tag("".join(pieces))}', *pieces, 'end']
        _save(steps / 'parts.txt', '\n'.join(rows) + '\n')
        _save(out / f'{self.title}.swb', text)
        return out / f'{self.title}.swb'


def _save(path: Path, text: str) -> None:
    path.write_bytes(text.encode('ascii').replace(b'\n', b'\r\n'))


def _tag(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _reader(runtime: str, used: set) -> str:
    """The Sub that makes a call out of a line, for every routine that the lines call."""
    turn = {'String': 'w({})', 'Double': 'Val(w({}))', 'Long': 'CLng(Val(w({})))', 'Boolean': '(w({}) = "True")'}
    out = ["' One line of a file of steps: the name of a routine and what it is given, with a tab between them.",
           'Sub Obey(ByVal text As String)', '    Dim w As Variant', '    w = Split(text, vbTab)']
    for k, name in enumerate(sorted(used)):
        kinds = re.findall(r'ByVal \w+ As (\w+)', re.search(rf'^Sub {name}\((.*)\)$', runtime, re.M)[1])
        args = ', '.join(turn[kind].format(n) for n, kind in enumerate(kinds, 1))
        out += [f'    {"ElseIf" if k else "If"} w(0) = "{name}" Then', f'        {name} {args}']
    return '\n'.join([*out, '    Else', '        Halt "this script does not know " & w(0)', '    End If', 'End Sub', ''])


def _line(name: str, *args) -> str:
    out = [name]
    for a in args:
        out.append(str(a) if isinstance(a, (bool, str)) else number(a))
    line = '\t'.join(out)
    if not line.isascii() or line.count('\t') != len(args) or '\n' in line:
        raise ValueError(f'{name} cannot be written on a line')
    return line


def steps(ir: dict, source: bytes, measured: dict) -> tuple[int, list, list, list]:
    """(how many steps, the lines, what is not the same, which sketches have no sizes) of one part."""
    writer = _Writer(ir, source, measured)
    lines = [_line(*line) for _, block in writer.blocks() for line in block]
    return len(writer.steps), lines, writer.left_out, writer.held


def _measure(source: bytes) -> dict | str:
    from .. import reverie
    try:
        return measures(reverie.compile_design(source).ir.model_dump(mode='json', exclude_none=True))
    except Exception as error:  # as text, because not every error of the kernel gets through to another process
        return f'{type(error).__name__}: {error}'


def measure(tree, *, workers: int = 4, say=lambda text: None) -> dict:
    """What ``whole`` needs to know of every part, from Mirum's own build of each. Needs the CAD kernel, and takes a while."""
    parts = {name: part.text().encode() for name, part in tree.parts().items()}
    with ProcessPoolExecutor(workers, mp_context=get_context('spawn')) as pool:
        jobs = {pool.submit(_measure, source): name for name, source in parts.items()}
        found = dict.fromkeys(parts)
        for count, job in enumerate(as_completed(jobs), 1):
            found[jobs[job]] = job.result()
            say(f'Built {count} of {len(parts)} parts')
    wrong = [f'{name}: {said}' for name, said in found.items() if isinstance(said, str)]
    if wrong:
        raise ValueError('Mirum could not build ' + '; '.join(wrong))
    return found


def whole(tree, title: str, measured: dict, *, only=None) -> Folder:
    """The folder for a tree of ``engines.complete.mir`` groups. ``measured`` has what ``measure`` gives. ``only`` names the groups to put together instead of everything, and then only their parts are made."""
    from .. import reverie
    groups = tree.groups()
    tops = [groups[name] for name in only] if only else [tree]
    order: list = []

    def visit(group):
        for _, thing, _ in group.items:
            if hasattr(thing, 'items'):
                visit(thing)
        if group.name not in [a.name for a in order]:
            order.append(Assembly(title if group is tree else group.name, tuple(
                (thing.name, hasattr(thing, 'items'), frame.tolist()) for _, thing, frame in group.items)))
    for group in tops:
        visit(group)
    needed = {name for a in order for name, nested, _ in a.pieces if not nested}
    made = Folder(title, {}, order)
    for name, part in tree.parts().items():
        if name not in needed:
            continue
        source = part.text().encode()
        ir = reverie.compile_design(source).ir.model_dump(mode='json', exclude_none=True)
        count, lines, left_out, held = steps(ir, source, measured[name])
        made.parts[name] = count, lines, colour(part.material)
        if left_out:
            made.left_out[name] = left_out
        if held:
            made.held[name] = held
    # A few that have every kind of step between them come first, and then the quick ones before the long ones. So what goes
    # wrong everywhere shows soon, and a stop in a long one costs only that one.
    quick = sorted(made.parts, key=lambda name: (made.parts[name][0], name))
    kinds = {name: {line.split('\t')[0] for line in made.parts[name][1]} for name in quick}
    first: list = []
    missing = set().union(*kinds.values())
    while missing:
        first.append(max(quick, key=lambda name: len(kinds[name] & missing) / (5 + made.parts[name][0])))
        missing -= kinds[first[-1]]
    made.parts = {name: made.parts[name] for name in (*first, *(name for name in quick if name not in first))}
    made.early = len(first) if len(first) < len(quick) else 0
    return made
