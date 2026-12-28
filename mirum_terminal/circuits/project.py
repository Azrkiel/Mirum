"""Finds the files of a circuit. The engine opens none itself: it names the one that is missing, and this decides whether it
may have it."""
from __future__ import annotations

import json
import math
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .engine import CircuitError, Engine

DECKS = ('.cir', '.sp', '.spice', '.net', '.ckt')
ANALYSIS = re.compile(r'\s*\.(op|dc|ac|tran|noise|pz|sp|tf|sens|disto)\b', re.I)
EXTRA = re.compile(r'\s*\.(four|fft)\b', re.I)  # these work on the run over time before them
VARIABLE = re.compile(r'\$\{(\w+)\}|\$\((\w+)\)')
MOST_BYTES = 32 << 20
SERIES = ('any', 'E6', 'E12', 'E24', 'E48', 'E96', 'E192')


@dataclass
class Project:
    file: Path
    models: tuple = ()  # other folders that model files may come from
    texts: dict = field(default_factory=dict)

    @property
    def drawn(self) -> bool:
        return self.file.suffix.lower() == '.kicad_sch'

    @property
    def folder(self) -> Path:
        return self.file.parent

    def request(self) -> dict:
        """What the engine is told of the circuit, without the analyses."""
        if self.drawn:
            return {'schematic': self.file.name, 'files': self.texts}
        return {'deck': _text(self.file), 'files': self.texts}

    def ask(self, engine: Engine, analyses, **more) -> dict:
        """The engine's report, with every file that it asked for and may have."""
        while True:
            request = {**self.request(), **more}
            analyses = [c for a in analyses for c in commands(a)]
            if self.drawn:
                request['analyses'] = list(analyses)
            else:
                request['deck'] = with_analyses(request['deck'], analyses)
            report = engine.run(request)
            wanted = report.get('refusal', {}).get('file_wanted')
            if not wanted or wanted in self.texts:
                return report
            self.texts[wanted] = _text(self.allowed(wanted))

    def allowed(self, name: str) -> Path:
        """The file that the circuit calls ``name``. A circuit from somebody else could name any file of this computer, and
        what it names ends up in the page. So only its own folder, KiCad's models and ``models`` are open to it."""
        lost = None

        def place(m):
            nonlocal lost
            word = m[1] or m[2]
            found = str(self.folder) if word == 'KIPRJMOD' else os.environ.get(word) or _kicad(word)
            if not found:
                lost = word
            return found or ''
        path = Path(VARIABLE.sub(place, name).replace('\\', '/'))
        if lost:
            raise CircuitError(f'The circuit asks for {name}, and this computer does not say where {lost} is. Set it to the folder, '
                               'or copy the file beside the circuit and name it there')
        roots = [self.folder, *self.models, *filter(None, map(_kicad, ('KICAD_SYMBOL_DIR', 'KICAD_SPICE_DIR')))]
        roots += [Path(os.environ[v]) for v in re.findall(r'\w+', name) if v.upper().startswith('KICAD') and os.environ.get(v)]
        roots = [Path(r).expanduser().resolve() for r in roots]
        tries = [path] if path.is_absolute() else [r / path for r in roots]
        for one in tries:
            real = one.resolve()
            if real.is_file():
                if any(real.is_relative_to(r) for r in roots):
                    return real
                raise CircuitError(f'The circuit asks for {name}, which lies outside its folder. If you know that file, add '
                                   f'--models "{real.parent}"')
        raise CircuitError(f'The circuit needs the file {name}, which is not there. Copy it into {self.folder}, or give its folder '
                           'with --models')


def _kicad(word: str) -> str | None:
    """Where KiCad keeps the files that ``${KICAD9_SYMBOL_DIR}`` and the like stand for."""
    if not re.fullmatch(r'KICAD\d*_(SYMBOL|SPICE)_DIR', word):
        return None
    if sys.platform == 'win32':
        base = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'KiCad'
        homes = sorted(base.glob('*/share/kicad'), reverse=True) if base.is_dir() else []
    elif sys.platform == 'darwin':
        homes = [Path('/Applications/KiCad/KiCad.app/Contents/SharedSupport')]
    else:
        homes = [Path('/usr/share/kicad'), Path('/usr/local/share/kicad')]
    for home in homes:
        if (found := home / 'symbols').is_dir():
            return str(found)
    return None


def _text(path: Path) -> str:
    """A text file as UTF-8, as UTF-16 the way LTspice writes it, or in the Latin alphabet of old libraries."""
    try:
        if path.stat().st_size > MOST_BYTES:
            raise CircuitError(f'{path.name} is larger than {MOST_BYTES >> 20} MB')
        data = path.read_bytes()
    except OSError as exc:
        raise CircuitError(f'{path} cannot be read: {exc.strerror}') from None
    if data[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return data.decode('utf-16', 'replace')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return data.decode('latin-1')


def find(path: Path, models=()) -> Project:
    """The circuit in a file or in the folder of a KiCad project."""
    path = path.expanduser().resolve()
    if path.is_dir():
        found = sorted(p.with_suffix('.kicad_sch') for p in path.glob('*.kicad_pro'))
        found = [p for p in found if p.is_file()] or sorted(path.glob('*.kicad_sch'))
        found = found or sorted(p for p in path.iterdir() if p.suffix.lower() in DECKS)
        if len(found) != 1:
            raise CircuitError(f'There are {len(found)} circuits in {path}. Give the file itself: ' + ', '.join(p.name for p in found)
                               if found else f'There is no circuit in {path}. Give a KiCad project, a .kicad_sch or a .cir file')
        path = found[0]
    if path.suffix.lower() == '.kicad_pro':
        path = path.with_suffix('.kicad_sch')
    if not path.is_file():
        raise CircuitError(f'{path} is not there')
    if path.suffix.lower() != '.kicad_sch' and path.suffix.lower() not in DECKS:
        raise CircuitError(f'{path.name} is not a circuit. Give a KiCad project, a .kicad_sch or a .cir file')
    return Project(path, tuple(models))


# ------------------------------------------------------------------ what to run and to show

@dataclass
class Setup:
    analysis: str = ''
    signals: list = field(default_factory=list)
    values: dict = field(default_factory=dict)
    series: str = 'E24'
    source: str = ''


def _json(path: Path):
    try:
        return json.loads(_text(path))
    except (ValueError, RecursionError):
        raise CircuitError(f'{path.name} cannot be read. It is not the file that Mirum or KiCad wrote') from None


def setup_name(project: Project) -> str:
    return f'{project.file.stem}.mirum-circuit.json'


def saved_setup(project: Project) -> Setup | None:
    """What the page saved under "Setup"."""
    path = project.folder / setup_name(project)
    if not path.is_file():
        return None
    said = _json(path)
    try:
        if said['mirum_circuit'] != 1:
            raise CircuitError(f'{path.name} is from a newer Mirum. Run "mirum update"')
        values = {str(k): float(v) for k, v in dict(said['values']).items()}
        setup = Setup(str(said['analysis']), [str(s) for s in list(said['signals'])[:8]], values, str(said['series']), path.name)
    except (KeyError, TypeError, ValueError):
        raise CircuitError(f'{path.name} is damaged. Move it away and save the setup again') from None
    if not ANALYSIS.match(setup.analysis) or setup.series not in SERIES or not all(map(math.isfinite, values.values())):
        raise CircuitError(f'{path.name} is damaged. Move it away and save the setup again')
    return setup


def workbook(project: Project) -> Setup | None:
    """What KiCad's own simulator was last set to: its first tab with an analysis that Mirum knows, and the signals of it."""
    names = [project.file.with_suffix('.wbk')]
    pro = project.file.with_suffix('.kicad_pro')
    if pro.is_file():
        said = _json(pro)
        name = said.get('schematic', {}).get('ngspice', {}).get('workbook_filename', '') if isinstance(said, dict) else ''
        if isinstance(name, str) and name:
            names.insert(0, project.folder / Path(name.replace('\\', '/')).name)
    path = next((p for p in names if p.is_file()), None)
    if path is None:
        return None
    said = _json(path)
    tabs = said.get('tabs') if isinstance(said, dict) else None
    for tab in tabs if isinstance(tabs, list) else ():
        if not isinstance(tab, dict):
            continue
        lines = [line.strip() for c in _list(tab, 'commands') if isinstance(c, str) for line in c.splitlines()]
        if found := [line for line in lines if ANALYSIS.match(line)]:
            signals = [t['signal'] for t in _list(tab, 'traces') if isinstance(t, dict) and isinstance(t.get('signal'), str)]
            # KiCad shows the size and the angle of one signal as two.
            signals = [re.sub(r' \((gain|phase|amplitude)\)$', '', s) for s in signals]
            return Setup(found[0], list(dict.fromkeys(signals))[:8], source=path.name)
    return None


def _list(said: dict, key: str) -> list:
    return said.get(key) if isinstance(said.get(key), list) else []


def commands(wish: str) -> list:
    """``.tran 1u 10m .four 1k V(out)`` is one wish of two commands. The page does the same (``commands`` in logic.js)."""
    return re.split(r'\s+(?=\.(?:four|fft)\b)', wish.strip(), flags=re.I)


def with_analyses(deck: str, wanted) -> str:
    """The deck with other analyses in the place of its own. The page does the same (``withAnalyses`` in logic.js)."""
    lines = re.split(r'\r?\n', deck)
    out, dropped, end = lines[:1], False, None
    for line in lines[1:]:
        if dropped and re.match(r'\s*\+', line):
            continue
        dropped = bool(ANALYSIS.match(line) or EXTRA.match(line))
        if dropped:
            continue
        if end is None and re.fullmatch(r'\s*\.end\s*', line, re.I):
            end = len(out)
        out.append(line)
    end = len(out) if end is None else end
    return '\n'.join([*out[:end], *(c for w in wanted for c in commands(w)), *out[end:]])


def analyses_in(deck: str) -> list:
    """The analyses that a deck asks for, each with what works on it. Its first line is a title."""
    return together(deck.splitlines()[1:])


def together(lines) -> list:
    out = []
    for line in lines:
        if ANALYSIS.match(line):
            out.append(line.strip())
        elif EXTRA.match(line) and out and out[-1].lower().startswith('.tran'):
            out[-1] += f' {line.strip()}'
    return out


def worth_showing(report: dict, most: int = 4) -> list:
    """The first signals to plot: nets that somebody gave a name, the outputs among them first."""
    picture = report.get('picture')
    if picture:
        named = {t['text'].rpartition('/')[2].lower() for s in picture['sheets'] for t in s['labels']}
        nets = [n for n in picture['nets'] if n != 'GND']
    else:
        named, nets = set(), [n for n in report.get('nets', ()) if n != '0' and '.' not in n]
    known = [n for n in nets if n.rpartition('/')[2].lower() in named] or [n for n in nets if not n.startswith(('Net-(', 'unconnected-('))] or nets
    return [f'V({n})' for n in sorted(known, key=lambda n: ('out' not in n.lower(), 'in' not in n.lower()))[:most]]
