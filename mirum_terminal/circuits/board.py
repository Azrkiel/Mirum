"""``mirum board``: makes a board from Reverie, or opens one that KiCad saved, checks it and saves a page to look at it."""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from .. import assembly, build, reverie, use_backend
from ..shapes import SizeError, plain, slug
from . import page, project, solid
from .engine import CircuitError, Engine
from .engine import find as find_engine
from .simulate import message, show

MAKE, BOARD = 'morpheus_make_v1', 'morpheus_board_v1'
PLACES = {'top': 'the top', 'bottom': 'the bottom', 'inner1': 'the first inner layer', 'inner2': 'the second inner layer'}
MOST_LINES = 8  # of one kind on the screen; the page has them all
UNITS = {'voltage': 'V', 'current': 'A', 'power': 'W'}


@dataclass
class Board:
    name: str
    files: dict  # what KiCad calls its files -> their text
    drawn: bool = True  # whether its circuit is there
    project: str | None = None
    compiled: object = None  # the Reverie source, compiled
    source: bytes | None = None
    automatic: dict | None = None  # what the engine placed and laid by itself
    areas: list = field(default_factory=list)  # how much copper each area of the source got
    notes: list = field(default_factory=list)
    own: project.Project | None = None  # a KiCad board on this computer: more of its files can be read


def compile_source(source: bytes):
    """The compiled board, or ``DesignError`` with the line."""
    use_backend()
    from engineering.language.board import compile_board
    from engineering.language.diagnostics import ReverieError
    try:
        return compile_board(source)
    except ReverieError as exc:
        raise _said(exc.diagnostic) from None


def _said(d) -> reverie.DesignError:
    return reverie.DesignError(f'{plain(d.message, 400)} (line {d.span.start.line}, {d.code})', {
        'code': d.code, 'message': d.message, 'hint': d.hint, 'line': d.span.start.line, 'column': d.span.start.column})


def from_reverie(source: bytes, engine: Engine) -> Board:
    use_backend()
    from engineering.language.board import engine_refusal
    compiled = compile_source(source)
    made = engine.run({'protocol': MAKE, 'board': compiled.description})
    if made['status'] != 'pass':
        raise _said(engine_refusal(compiled, made['refusal']['message']))
    name = compiled.name
    return Board(name, made['files'], project=f'{name}.kicad_pro', compiled=compiled, source=source, automatic=made.get('automatic'), areas=made.get('areas', []),
                 notes=list(made['notes']))


def from_kicad(path: Path, models=()) -> Board:
    texts = {path.name: project._text(path)}
    pro, sheet = path.with_suffix('.kicad_pro'), path.with_suffix('.kicad_sch')
    board = Board(path.stem, texts, drawn=sheet.is_file(), project=pro.name if pro.is_file() else None)
    if board.project:
        texts[pro.name] = project._text(pro)
    board.own = project.Project(sheet if board.drawn else path, tuple(models), texts)
    if board.drawn:
        texts[sheet.name] = project._text(sheet)
    else:
        board.notes.append(f'There is no {sheet.name} beside it, so its circuit was not simulated.')
    return board


def find(path: Path) -> Path:
    """The board in a file or in the folder of a KiCad project."""
    path = path.expanduser().resolve()
    if path.is_dir():
        found = sorted(path.glob('*.kicad_pcb')) or [p for p in sorted(path.glob('*.mir')) if is_board(p)]
        if len(found) != 1:
            raise CircuitError(f'There are {len(found)} boards in {path}. Give the file itself: ' + ', '.join(p.name for p in found) if found else
                               f'There is no board in {path}. Give a .kicad_pcb file, or a board in Reverie (.mir)')
        return found[0]
    if path.suffix.lower() in ('.kicad_pro', '.kicad_sch'):
        path = path.with_suffix('.kicad_pcb')
    if not path.is_file():
        raise CircuitError(f'{path} is not there')
    if path.suffix.lower() not in ('.kicad_pcb', '.mir'):
        raise CircuitError(f'{path.name} is not a board. Give a .kicad_pcb file, or a board in Reverie (.mir)')
    return path


def is_board(path: Path) -> bool:
    try:
        with open(path, 'rb') as f:
            return assembly.is_board(f.read(4096))
    except OSError:
        return False


# ------------------------------------------------------------------ what the engine says of it

def ask(board: Board, engine: Engine, request: dict) -> dict:
    """The engine's report. A board of KiCad may need more files, and gets those that it may have."""
    while True:
        report = engine.run({**request, 'files': board.files})
        wanted = report.get('refusal', {}).get('file_wanted')
        if not wanted or wanted in board.files or board.own is None:
            return report
        board.files[wanted] = project._text(board.own.allowed(wanted))


def look_at(board: Board, engine: Engine) -> dict:
    """The rule check, the check of the drawing, what the board looks like and, where its circuit runs, the voltage test."""
    request = {'protocol': BOARD, 'board': f'{board.name}.kicad_pcb', 'check': True, 'look': True, **({'project': board.project} if board.project else {})}
    drives = board.compiled is None or board.compiled.description['analyses']
    if board.drawn and drives:
        report = ask(board, engine, {**request, 'schematic': f'{board.name}.kicad_sch', 'conditions': {'maps': True}})
        if report['status'] == 'pass':
            return {**report, 'tested': True}
        board.notes.append(f'Its circuit was not simulated: {message(report["refusal"])}.')
        board.drawn = board.drawn and board.compiled is not None
    report = ask(board, engine, request)
    if report['status'] != 'pass':
        raise CircuitError(message(report['refusal']))
    return {**report, 'tested': False}


def measure(board: Board, engine: Engine, report: dict) -> list:
    """Each check of the source with what came out: ``{id, text, verdict, says}``. The verdict is passed, failed or undecided."""
    if board.compiled is None:
        return []
    faults = len(report['checked']['board']) + len(report['checked'].get('drawing') or ())
    ways = {'voltage': lambda s: f'V({s[0]})' if len(s) == 1 else f'V({s[0]})-V({s[1]})', 'current': lambda s: f'I({s[0]})', 'power': lambda s: f'P({s[0]})'}
    wanted = {c['id']: ways[c['kind']](c['subjects']) for c in board.compiled.checks if c['kind'] in ways}
    seen: dict = {}  # signal -> [(smallest, largest, mean)] of each analysis
    trouble = None
    for analysis in board.compiled.description['analyses'] if wanted else ():
        if analysis.startswith('.ac'):
            continue
        said = ask(board, engine, {'schematic': f'{board.name}.kicad_sch', 'analyses': [analysis], 'watch': sorted(set(wanted.values()))})
        if said['status'] != 'pass':
            trouble = message(said['refusal'])
            break
        result = said['results'][0]
        times = (result.get('x') or {}).get('values')
        for signal in result['signals']:
            seen.setdefault(signal['name'], []).append((times, signal['values']))
    out = []
    for c in board.compiled.checks:
        if c['kind'] == 'rules':
            verdict, says = ('failed' if faults else 'passed'), _count(report)
        elif c['kind'] == 'works':
            answer = report['answer'] if report['tested'] else 'cannot_be_told'
            verdict = {'works': 'passed', 'fails': 'failed'}.get(answer, 'undecided')
            says = report['text'] if report['tested'] else 'its circuit was not simulated'
        elif trouble is not None:
            verdict, says = 'undecided', trouble
        else:
            worst = _worst(c, seen[wanted[c['id']]])
            slack = 1e-9 * max(abs(c['limit']), abs(worst))
            holds = worst <= c['limit'] + slack if c['op'] == '<=' else worst >= c['limit'] - slack
            verdict, says = ('passed' if holds else 'failed'), show(worst, UNITS[c['kind']])
        out.append({'id': c['id'], 'text': c['text'].removeprefix('check ').rstrip(';'), 'verdict': verdict, 'says': says})
    if faults and not any(c['kind'] == 'rules' for c in board.compiled.checks):  # nobody asked, and it still matters
        out.append({'id': None, 'text': 'rules', 'verdict': 'failed', 'says': _count(report)})
    return out


def _worst(check: dict, runs: list) -> float:
    """The value of a check that is hardest on it, over every simulation."""
    if check['kind'] == 'power':
        return max(_mean(x, y) for x, y in runs)
    values = []
    for _, y in runs:
        if check['kind'] == 'current':  # its size, whichever way it flows; between plus and minus lies zero
            values += [abs(v) for v in y] + ([0.0] if min(y) < 0 < max(y) else [])
        else:
            values += y
    return max(values) if check['op'] == '<=' else min(values)


def _mean(x, y) -> float:
    if not x or len(y) < 2 or x[-1] == x[0]:
        return y[-1]
    return math.fsum((x[i + 1] - x[i]) * (y[i + 1] + y[i]) / 2 for i in range(len(x) - 1)) / (x[-1] - x[0])


# ------------------------------------------------------------------ the command

def board(path: Path, *, models=(), root: Path | None = None, with_solid: bool = True, screen) -> tuple[Path, bool]:
    """(the finished folder, whether nothing speaks against the board)."""
    path = find(path)
    if path.suffix.lower() == '.mir':
        source = _source(path)
        compile_source(source)  # a slip in the source is told before anything is fetched
    module = find_engine(screen.progress)
    engine = Engine(module)
    screen.progress(f'{"Making" if path.suffix.lower() == ".mir" else "Reading"} {path.name}. Press Ctrl+C to stop')
    it = from_reverie(source, engine) if path.suffix.lower() == '.mir' else from_kicad(path, models)
    screen.progress('Checking the board')
    report = look_at(it, engine)
    checks = measure(it, engine, report)
    look, notes = report['look'], [*it.notes, *report['notes']]

    title = plain(it.name.replace('_', ' ').replace('-', ' '), 60).capitalize() or 'Board'
    stem = slug(title) or 'board'
    folder, solids = None, []
    if with_solid:
        screen.progress('Building the solid')
        try:
            model, said = solid.model(it.name, look)
            job = {'title': title, 'notes': said, 'model': model.record(), 'name': f'{stem}-solid', 'shape': f'{stem}-solid', 'sizes': []}
            folder, built = build.run(job, name=stem, timeout_s=900, root=root, say=screen.progress)
            solids, notes = built['files'], [*notes, *said]
            from . import mount  # which needs this module
            (folder / 'board.json').write_bytes(assembly.kept_board(model, model.root, mount.record_of(it, report, checks, notes, path=path)))
        except (CircuitError, SizeError, build.BuildError) as exc:
            notes.append(f'There is no solid of this board: {str(exc).rstrip(".")}.')
    if folder is None:
        folder = build._folder((root or build.default_root()).expanduser().resolve(), stem)
        folder.mkdir(parents=True)
    screen.settle()
    files = save(folder, it, solids)
    page.write_board(folder / 'board.html', page_data(title, it, report, checks, notes, any(n == 'view.html' for n, _ in solids)))
    good = tell(screen, it, report, checks, notes)
    screen.line(f'\n{screen.bold("Saved in")} {folder}')
    for name, what in files:
        screen.line(f'  {name}  {screen.dim(what)}')
    return folder, good


def _source(path: Path) -> bytes:
    try:
        if path.stat().st_size > reverie.MAX_SOURCE:
            raise SizeError('The design file is larger than 64 KB')
        return path.read_bytes()
    except OSError as exc:
        raise CircuitError(f'{path} cannot be read: {exc.strerror}') from None


def save(folder: Path, it: Board, solids: list) -> list:
    """Puts the board's files into the folder. (name, what it is) of each, for the screen."""
    files = [('board.html', 'the board, its checks and its nets')]
    if it.source is not None:
        kicad = folder / 'kicad'
        for name, text in it.files.items():
            place = kicad / name
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_text(text, encoding='utf-8', newline='\n')
        files.append((f'kicad/{it.name}.kicad_pro', 'the project, for KiCad 8 or newer'))
        (folder / f'{it.name}.mir').write_bytes(it.source)
        files.append((f'{it.name}.mir', 'the board in Reverie'))
        if it.automatic:
            found = {k: it.automatic[k] for k in ('parts', 'tracks', 'vias')}
            (folder / 'automatic.json').write_text(json.dumps(found, indent=1) + '\n', encoding='utf-8')
            files.append(('automatic.json', 'the places and tracks that were found'))
    if solids:
        files.append(('board.json', 'what an assembly needs to know about it'))
    return files + [tuple(f) for f in solids]


def page_data(title: str, it: Board, report: dict, checks: list, notes: list, has_view: bool) -> dict:
    return {'title': title, 'look': report['look'], 'checks': checks, 'faults': faults(report), 'tested': report['tested'],
            'answer': report['answer'] if report['tested'] else None, 'says': report['text'] if report['tested'] else None,
            'nets': report['nets'] if report['tested'] else [], 'rests_on': report['rests_on'] if report['tested'] else [], 'notes': notes,
            'automatic': {k: it.automatic[k] for k in ('finished', 'open', 'narrow')} if it.automatic else None, 'view': has_view,
            'fills': fills(report), 'warmest': report.get('warmest')}


def fills(report: dict) -> list:
    """The filled areas that carry a current, with their pictures: ``{net, layer, at, lost, amps_per_mm, warmer, map}``. The layer is
    its number on the page, and places are counted from the lower left corner of the board."""
    if not report['tested']:
        return []
    ox, oy = report['look']['origin']
    place = lambda p: [round(p[0] - ox, 6), round(oy - p[1], 6)]
    short = lambda values: [None if v is None else float(f'{v:.3g}') for v in values]  # the page has no use for more digits
    layers = {c['name']: i for i, c in enumerate(report['look']['copper'])}
    out = []
    for net in report['nets']:
        for f in net.get('fills', ()):
            map_ = f.get('map')
            out.append({'net': net['name'], 'layer': layers[f['layer']], 'at': place(f['at']), **{k: f[k] for k in ('lost', 'amps_per_mm', 'warmer')},
                        'map': {'from': place(map_['from']), 'step': map_['step'], 'columns': map_['columns'],
                                **{k: short(map_[k]) for k in ('below', 'amps_per_mm')}} if map_ else None})
    return out


def faults(report: dict) -> list:
    """Every fault with its place on the board, where it has one: ``{text, at}``."""
    ox, oy = report['look']['origin']
    at = lambda p: [round(p[0] - ox, 6), round(oy - p[1], 6)]
    out = [{'text': f['text'], 'at': at(f['at'])} for f in report['checked']['board']]
    out += [{'text': f'In the drawing: {f["text"]}', 'at': None} for f in report['checked'].get('drawing') or ()]
    if report['tested']:
        out += [{'text': f['text'], 'at': at(f['at']) if f.get('at') else None} for f in report['faults']]
    return out


def tell(screen, it: Board, report: dict, checks: list, notes: list) -> bool:
    """Prints what came out. True when nothing speaks against the board."""
    look = report['look']
    tracks = sum(p['of'] == 'track' for s in look['copper'] for p in s['pieces'])
    screen.line(f'\n  {look["size"][0]:g} x {look["size"][1]:g} mm, {len(look["copper"])} layer{"s" * (len(look["copper"]) != 1)}, {len(look["parts"])} parts, {tracks} pieces of track')
    if it.automatic:
        n = it.automatic['open']
        screen.line('  Every part has a place, and every pin is joined.' if not n else screen.bad(f'  {n} connections found no way. The page shows them.'))
        for net, long in sorted(it.automatic['narrow'].items()):
            screen.line(f'  {net} is narrower than you asked for {long:g} mm of its way.')
    for a in it.areas:
        many = f', in {a["pieces"]} pieces' if a['pieces'] > 1 else ''
        screen.line(f'  {a["net"]} covers {a["square_mm"]:,.0f} mm2 of {PLACES[a["layer"]]}{many}.')
    marks = {'passed': screen.good('ok'), 'failed': screen.bad('no'), 'undecided': screen.bad('? ')}
    screen.line()
    rows = verdicts(report, checks)
    for c in rows:
        screen.line(f'  {marks[c["verdict"]]}  {c["text"]}  {screen.dim(c["says"])}')
    planes = sorted(fills(report), key=lambda f: -f['lost'])
    if planes:
        screen.line('\n  Filled copper:')
        for f in planes[:MOST_LINES]:
            screen.line(f'    {f["net"]} on {look["copper"][f["layer"]]["name"]:<8} loses {show(f["lost"], "V")}, at most {show(f["amps_per_mm"], "A")} per mm of width, {f["warmer"]:.2g} K warmer')
    found = faults(report)
    if found:
        screen.line()
        for f in found[:MOST_LINES]:
            screen.line(f'  {f["text"]}')
        if len(found) > MOST_LINES:
            screen.line(screen.dim(f'  and {len(found) - MOST_LINES} more on the page'))
    for note in notes:
        screen.line(f'  {note}')
    return stands(it, rows)


def verdicts(report: dict, checks: list) -> list:
    """The checks of the source. A board that has none, as one of KiCad, is still checked for its rules and its voltages."""
    return checks or [
        {'verdict': 'passed' if _count(report) == 'no fault' else 'failed', 'text': 'rules', 'says': _count(report)},
        *([{'verdict': {'works': 'passed', 'fails': 'failed'}.get(report['answer'], 'undecided'), 'text': 'works', 'says': report['text']}] if report['tested'] else [])]


def stands(it: Board, rows: list) -> bool:
    """Whether nothing speaks against the board."""
    return all(c['verdict'] == 'passed' for c in rows) and not (it.automatic and it.automatic['open'])


def _count(report: dict) -> str:
    n = len(report['checked']['board']) + len(report['checked'].get('drawing') or ())
    return 'no fault' if not n else '1 fault' if n == 1 else f'{n} faults'
