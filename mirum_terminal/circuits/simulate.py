"""``mirum circuit``: simulates a circuit, prints what came out and saves a page to look at it."""
from __future__ import annotations

import csv
import math
import re
import time
from pathlib import Path

from .. import build
from ..shapes import slug
from . import page, project
from .engine import CircuitError, Engine
from .engine import find as find_engine
from .project import Project, Setup

LONG_S = 5  # a page does not start a run by itself that took longer than this
MOST_NETS = 12
PREFIXES = ((1e12, 'T'), (1e9, 'G'), (1e6, 'M'), (1e3, 'k'), (1, ''), (1e-3, 'm'), (1e-6, 'µ'), (1e-9, 'n'), (1e-12, 'p'), (1e-15, 'f'))


def show(value: float, unit: str = '') -> str:
    """0.0047 A is 4.7 mA. The page writes numbers the same way (``show`` in logic.js)."""
    if not math.isfinite(value):
        return 'no value'
    size = abs(value)
    if size < 1e-15:
        return f'0 {unit}'.strip()
    k = next((i for i, (f, _) in enumerate(PREFIXES) if size >= f * (1 - 1e-12)), len(PREFIXES) - 1)
    if k and abs(float(f'{value / PREFIXES[k][0]:.4g}')) >= 1000:
        k -= 1
    factor, letter = PREFIXES[k]
    return f'{float(f"{value / factor:.4g}"):.10g} {letter}{unit}'.strip()


def message(refusal: dict) -> str:
    where = f' ({refusal["file"] + ", " if refusal.get("file") else ""}line {refusal["line"]})' if refusal.get('line') else ''
    return f'{refusal["message"]}{where}'


def choose(circuit: Project, report: dict, wanted: str | None) -> tuple[Setup, list, list]:
    """(what to run and show, the analyses to offer, notes). What the person says now comes first, then what they saved on the
    page, then what the circuit asks for, then KiCad's own workbook."""
    notes, own = [], project.analyses_in(project._text(circuit.file)) if not circuit.drawn else [
        line.strip() for s in (report.get('picture') or {}).get('sheets', ()) for t in s['texts']
        for line in t['text'].splitlines() if project.ANALYSIS.match(line)]
    saved, kicad = project.saved_setup(circuit), project.workbook(circuit) if circuit.drawn else None
    setup = saved or Setup()
    if saved:
        notes.append(f'It starts from the setup in {saved.source}.')
    if not setup.analysis:
        setup.analysis = own[0] if own else kicad.analysis if kicad else '.op'
        if not own and kicad:
            notes.append(f'The analysis comes from KiCad\'s workbook {kicad.source}.')
    if not setup.signals and kicad:
        setup.signals = kicad.signals
    if wanted:
        if not project.ANALYSIS.match(wanted):
            raise CircuitError(f'"{wanted}" is not an analysis. Write one like ".tran 1u 10m", ".ac dec 20 10 1meg", ".dc V1 0 5 0.1" or ".op"')
        setup.analysis = wanted.strip()
    offered = list(dict.fromkeys([setup.analysis, *own, *([kicad.analysis] if kicad else []), '.op']))
    return setup, offered, notes


def usable(circuit: Project, engine: Engine, setup: Setup, notes: list) -> list:
    """The signals of the setup that this circuit has."""
    good = []
    for signal in setup.signals:
        trouble = ''
        # KiCad once left the path away from the names of the first sheet: V(out) is V(/out) now.
        for name in dict.fromkeys((signal, re.sub(r'(?<=\()(?=[^/()]+\))', '/', signal))):
            said = circuit.ask(engine, ['.op'], watch=[name])
            if said['status'] == 'pass':
                good.append(name)
                break
            trouble = trouble or message(said['refusal'])
        else:
            notes.append(f'{signal} is left out: {trouble}.')
    return good


def simulate(path: Path, *, analysis: str | None = None, models=(), root: Path | None = None, screen) -> tuple[Path, bool]:
    """(the finished folder, whether the circuit could be simulated)."""
    circuit = project.find(path, models)
    module = find_engine(screen.progress)
    engine = Engine(module)
    screen.progress(f'Reading {circuit.file.name}')
    rest = circuit.ask(engine, ['.op'], picture=True)
    setup, offered, notes = choose(circuit, rest, analysis)
    refusal, main, took = rest.get('refusal'), None, 0.0
    if refusal is None:
        setup.signals = usable(circuit, engine, setup, notes) or project.worth_showing(rest)
        if not setup.analysis.lower().startswith('.op'):
            screen.progress(f'Simulating {setup.analysis}. Press Ctrl+C to stop')
            began = time.monotonic()
            main = circuit.ask(engine, [setup.analysis], watch=setup.signals, tune=setup.values, measure=True)
            took = time.monotonic() - began
            refusal = main.get('refusal')
    screen.settle()
    report = main if main and refusal is None else rest

    title = circuit.file.stem
    folder = build._folder((root or build.default_root()).expanduser().resolve(), slug(title) or 'circuit')
    folder.mkdir(parents=True)
    files = [('circuit.html', 'the drawing, the plots and the sliders' if circuit.drawn else 'the plots and the sliders')]
    for note in notes:
        screen.line(f'  {note}')
    if refusal is None:
        tell(screen, setup, rest, main)
        for note in report['notes']:
            screen.line(f'  {note}')
        if circuit.drawn:
            (folder / 'circuit.cir').write_text(report['drawing']['deck'], encoding='utf-8')
            files.append(('circuit.cir', 'the same circuit as a SPICE deck'))
        table(folder / 'signals.csv', report['results'][0])
        files.append(('signals.csv', 'every point of the signals'))
    else:
        screen.line(screen.bad(f'  {message(refusal)}'))
    page.write(folder / 'circuit.html', {
        'title': title, 'name': slug(title) or 'circuit', 'setupName': project.setup_name(circuit), 'request': circuit.request(),
        'picture': rest.get('picture'), 'analyses': offered, 'notes': notes, 'long': took > LONG_S,
        # Without an operating point there is nothing to run, and the page says why.
        'refusal': {k: rest['refusal'].get(k) for k in ('message', 'line', 'file')} if 'refusal' in rest else None,
        'setup': {'analysis': setup.analysis, 'signals': setup.signals, 'values': setup.values, 'series': setup.series},
    }, module)
    screen.line(f'\n{screen.bold("Saved in")} {folder}')
    for name, what in files:
        screen.line(f'  {name}  {screen.dim(what)}')
    return folder, refusal is None


def tell(screen, setup: Setup, rest: dict, main: dict | None) -> None:
    nets = {**(rest.get('drawing') or {}).get('nets', {})}
    volts = [(nets.get(s['name'][2:-1], s['name'][2:-1]), s['values'][0]) for s in rest['results'][0]['signals'] if s['name'].startswith('v(')]
    named = [v for v in volts if not v[0].startswith(('Net-(', 'unconnected-(')) and '.' not in v[0]] or volts
    screen.line('\n  At rest:')
    for name, value in named[:MOST_NETS]:
        screen.line(f'    {name:<20} {show(value, "V")}')
    if len(named) > MOST_NETS:
        screen.line(screen.dim(f'    and {len(named) - MOST_NETS} more on the page'))
    if main is None:
        return
    screen.line(f'\n  {setup.analysis}:')
    for s in main['results'][0]['signals']:
        if s.get('imaginary'):
            sizes = [math.hypot(a, b) for a, b in zip(s['values'], s['imaginary'])]
            text = f'{show(min(sizes), s["unit"])} to {show(max(sizes), s["unit"])}'
        else:
            text = f'{show(min(s["values"]), s["unit"])} to {show(max(s["values"]), s["unit"])}'
            if s.get('measures'):
                text += f', mean {show(s["measures"]["mean"], s["unit"])}, RMS {show(s["measures"]["rms"], s["unit"])}'
        screen.line(f'    {s["name"]:<20} {text}')


def table(path: Path, result: dict) -> None:
    head, columns = [], []
    if x := result.get('x'):
        head.append(f'{x["name"]} ({x["unit"]})')
        columns.append(x['values'])
    for s in result['signals']:
        unit = f' ({s["unit"]})' if s['unit'] else ''
        if s.get('imaginary'):
            head += [f'{s["name"]} real{unit}', f'{s["name"]} imaginary{unit}']
            columns += [s['values'], s['imaginary']]
        else:
            head.append(s['name'] + unit)
            columns.append(s['values'])
    with open(path, 'w', encoding='utf-8', newline='') as out:
        rows = csv.writer(out)
        rows.writerow(head)
        rows.writerows(zip(*columns))
