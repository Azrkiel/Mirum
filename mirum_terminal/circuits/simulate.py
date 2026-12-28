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
    notes, own = [], project.analyses_in(project._text(circuit.file)) if not circuit.drawn else project.together(
        line for s in (report.get('picture') or {}).get('sheets', ()) for t in s['texts'] for line in t['text'].splitlines())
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
            raise CircuitError(f'"{wanted}" is not an analysis. Write one like ".tran 1u 10m", ".ac dec 20 10 1meg", ".dc V1 0 5 0.1", ".noise V(out) V1 dec 10 10 100k", ".sens V(out)" or ".op"')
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
        # A net of digital parts alone has levels and no voltage. Those are shown by themselves.
        there = {s['name'].lower() for s in rest['results'][0]['signals']}
        names = {shown.lower(): deck for deck, shown in (rest.get('drawing') or {}).get('nets', {}).items()}
        setup.signals = usable(circuit, engine, setup, notes) or [
            s for s in project.worth_showing(rest, 99) if f'v({names.get(s[2:-1].lower(), s[2:-1]).lower()})' in there][:4]
        if not setup.analysis.lower().startswith('.op'):
            screen.progress(f'Simulating {setup.analysis}. Press Ctrl+C to stop')
            began = time.monotonic()
            # These say themselves what they show. The page does the same (``ALONE`` in logic.js).
            own = re.match(r'\.(noise|pz|sp|tf|sens)\b', setup.analysis, re.I)
            main = circuit.ask(engine, [setup.analysis], tune=setup.values, **({} if own else {'watch': setup.signals, 'measure': True}))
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
        files += tables(folder, report['results'][0], (report.get('drawing') or {}).get('nets', {}))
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
    digital = [(nets.get(d['name'], d['name']), level(d['changes'][-1][1])) for d in rest['results'][0].get('digital', ())]
    if main is None:
        for name, state in [d for d in digital if d[0] not in dict(volts)][:MOST_NETS]:
            screen.line(f'    {name:<20} {state}')
        return
    screen.line(f'\n  {setup.analysis}:')
    result = main['results'][0]
    row = lambda name, text: screen.line(f'    {name:<20} {text}')
    if 'poles' in result:
        for what in ('pole', 'zero'):
            for re_, im in sorted(result[what + 's'], key=lambda p: math.hypot(*p)):
                if im >= 0:
                    place = f'{show(re_)} ± {show(im)}j' if im else show(re_)
                    row(f'{what} at {show(math.hypot(re_, im) / math.tau, "Hz")}', place + (', not stable' if what == 'pole' and re_ >= 0 else ''))
        if not result['poles'] and not result['zeros']:
            screen.line('    no poles and no zeros')
        return
    if result.get('analysis') == 'tf':
        for what, value, unit in transfer(result):
            row(what, 'no current' if value is None else show(value, unit))
        return
    if 'slopes' in result:
        strongest = [w for w in weights(result) if w[1]]
        screen.line(screen.dim(f'    1 % more of a value moves {result["output"]} by {"at most " if "x" in result else ""}this much' if strongest else
                               f'    No value moves {result["output"]}' + ('' if 'x' in result else '. Behind a capacitor, ask over frequency: add ac dec 10 10 1meg')))
        for name, percent in strongest[:MOST_NETS]:
            row(name, ('+' if percent > 0 and 'x' not in result else '') + show(percent, result['unit']))
        if len(strongest) > MOST_NETS:
            screen.line(screen.dim(f'    and {len(strongest) - MOST_NETS} more in slopes.csv'))
        return
    if 'products' in result:
        first = {s['name']: _sizes(s) for s in result['products'][0]['signals']}
        for p in result['products']:
            if p['name'] in MIXTURES:
                for s in p['signals']:
                    parts = [a / b for a, b in zip(_sizes(s), first[s['name']]) if b > 0]
                    if parts:
                        row(s['name'], f'{MIXTURES[p["name"]]} at most {100 * max(parts):.3g} % of f1')
        return
    if 'totals' in result:
        whole = {t['name']: t for t in result['totals']}
        row('noise at the output', f'{show(whole["onoise"]["value"], whole["onoise"]["unit"])} RMS')
        row('as if at the source', f'{show(whole["inoise"]["value"], whole["inoise"]["unit"])} RMS')
        parts = sorted((t for n, t in whole.items() if '(' in n), key=lambda t: -t['value'])
        for t in parts[:MOST_NETS]:
            row(f'  from {t["name"].partition("(")[2][:-1]}', show(t['value'], t['unit']))
        return
    for s in result['signals']:
        if result['analysis'] == 'sp' and not s['name'].startswith('S_'):
            continue
        if s.get('imaginary'):
            sizes = [math.hypot(a, b) for a, b in zip(s['values'], s['imaginary'])]
            if result['analysis'] == 'sp':
                low, high = (20 * math.log10(max(f(sizes), 1e-15)) for f in (min, max))
                text = f'{low:.1f} dB to {high:.1f} dB'.replace('-0.0 ', '0.0 ')
            else:
                text = f'{show(min(sizes), s["unit"])} to {show(max(sizes), s["unit"])}'
        else:
            text = f'{show(min(s["values"]), s["unit"])} to {show(max(s["values"]), s["unit"])}'
            if s.get('measures'):
                text += f', mean {show(s["measures"]["mean"], s["unit"])}, RMS {show(s["measures"]["rms"], s["unit"])}'
        row(s['name'], text)
    for f in result.get('fourier', ()):
        first = next((h for h in f['harmonics'] if h['frequency'] > 0), None)
        if first:
            row('harmonics', f'{f["name"]} has {show(first["size"], f["unit"])} at {show(first["frequency"], "Hz")}, distortion {100 * f["thd"]:.3g} %')
    digital = result.get('digital', ())
    for d in digital[:MOST_NETS]:
        times = len(d['changes']) - 1
        row(nets.get(d['name'], d['name']), f'{"no change" if not times else "1 change" if times == 1 else f"{times} changes"}, {level(d["changes"][-1][1])} at the end')
    if len(digital) > MOST_NETS:
        screen.line(screen.dim(f'    and {len(digital) - MOST_NETS} more digital nets on the page'))


MIXTURES = {'2f1': 'second harmonic', '3f1': 'third harmonic', 'f1+f2': 'sum f1+f2', 'f1-f2': 'difference f1-f2', '2f1-f2': 'third order 2f1-f2'}


def _sizes(signal: dict, values: str = 'values') -> list:
    return [math.hypot(a, b) for a, b in zip(signal[values], signal.get('imaginary') or [0] * len(signal[values]))]


def weights(result: dict) -> list:
    """(value, how far one percent more of it moves the output), the strongest first. Over frequency it is the most that it does.
    The page does the same (``weights`` in logic.js)."""
    rows = [(s['name'], (max(_sizes(s, 'slopes')) if 'x' in result else s['slopes'][0]) * s['value'] / 100) for s in result['slopes']]
    return sorted(rows, key=lambda r: -abs(r[1]))


def transfer(result: dict) -> list:
    """The gain and the two resistances. Nothing flows through one that is None."""
    return [(f'{result["output"]} for one more of {result["input"]}', result['gain'], result['unit']),
            (f'Resistance at {result["input"]}', result['input_ohms'], 'ohm'), (f'Resistance at {result["output"]}', result['output_ohms'], 'ohm')]


def level(state: str) -> str:
    """``1s`` is driven high, ``1r`` is held high by a resistor and ``z`` is driven by nothing. The page says the same (``level``)."""
    return 'not driven' if state.endswith('z') else {'0': 'low', '1': 'high'}.get(state[:1], 'unknown')


def tables(folder: Path, result: dict, nets: dict) -> list:
    """Saves every number of a result, and says what is in which file."""
    out = []

    def write(name: str, what: str, head: list, rows) -> None:
        with open(folder / name, 'w', encoding='utf-8', newline='') as file:
            page = csv.writer(file)
            page.writerow(head)
            page.writerows(rows)
        out.append((name, what))
    if 'signals' in result:
        write('signals.csv', 'every point of the signals', *_columns(result))
    if result.get('analysis') == 'tf':
        write('transfer.csv', 'the gain and the resistances', ['what', 'value', 'unit'], transfer(result))
    if 'slopes' in result:
        many = [{**s, 'unit': f'{result["unit"]} for one more', 'values': s['slopes']} for s in result['slopes']]
        if 'x' in result:
            write('slopes.csv', 'how far each value moves the output', *_columns({'x': result['x'], 'signals': many}))
        else:
            write('slopes.csv', 'how far each value moves the output', ['value', 'size', f'slope of {result["output"]} ({result["unit"]} for one more)'],
                  [(s['name'], s['value'], s['slopes'][0]) for s in result['slopes']])
    if 'products' in result:
        mixed = [{**s, 'name': f'{s["name"]} {p["name"]}'} for p in result['products'] for s in p['signals']]
        write('distortion.csv', 'the waves that the circuit adds', *_columns({'x': result['x'], 'signals': mixed}))
    if 'poles' in result:
        write('poles.csv', 'the poles and zeros', ['kind', 'real (rad/s)', 'imaginary (rad/s)'],
              [(what, *p) for what in ('pole', 'zero') for p in result[what + 's']])
    if result.get('spectrum'):
        write('spectrum.csv', 'what the signals are made of, by frequency', *_columns(result['spectrum']))
    if result.get('fourier'):
        write('harmonics.csv', 'the harmonics', ['signal', 'frequency (Hz)', 'size', 'phase (degrees)'],
              [(f['name'], h['frequency'], h['size'], h['phase']) for f in result['fourier'] for h in f['harmonics']])
    if result.get('digital'):
        x = result.get('x') or {'name': 'point', 'unit': ''}
        write('digital.csv', 'every change of the digital nets', ['net', f'{x["name"]} ({x["unit"]})' if x['unit'] else x['name'], 'level', 'state'],
              [(nets.get(d['name'], d['name']), when, level(state), state) for d in result['digital'] for when, state in d['changes']])
    return out


def _columns(result: dict) -> tuple[list, zip]:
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
    return head, zip(*columns)
