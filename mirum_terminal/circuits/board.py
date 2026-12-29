"""``mirum board``: makes a board from Reverie, or opens one that KiCad saved, checks it and saves a page to look at it."""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from itertools import count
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
UNITS = {'voltage': 'V', 'current': 'A', 'power': 'W', 'swing': 'V', 'frequency': 'Hz', 'pulse': 's'}
MOVING = ('swing', 'frequency', 'pulse')  # what a check asks of the simulation over time
STILL = 1e-4  # of a volt, or of the voltage where that is more: less than this is not a movement
NOT_SIMULATED = {'chip': 'chip', 'potentiometer': 'potentiometer', 'crystal': 'crystal', 'fuse': 'fuse', 'button': 'button'}
MODELLED = ('diode', 'zener', 'led', 'npn', 'pnp', 'nmos', 'pmos')
TRANSISTORS = ('npn', 'pnp', 'nmos', 'pmos')
SIMULATED = ('resistor', 'capacitor', 'polarized_capacitor', 'inductor', *MODELLED)
MOST_TOLD = 6  # nets that are told one by one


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
    plugged: dict | None = None  # the files of the same circuit with what is plugged into its connectors, where the source gives that a resistance

    @property
    def circuit(self) -> dict:
        """The files that a simulation starts from."""
        return self.files if self.plugged is None else self.plugged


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
    notes = list(made['notes'])
    if compiled.description['analyses'] and (left := left_out(compiled)):
        notes.append(f'{_and(left)} {"is" if len(left) == 1 else "are"} not simulated: the simulation runs as if {"it was" if len(left) == 1 else "they were"} not on the '
                     f'board. So nothing here says whether the board does its job with {"it" if len(left) == 1 else "them"}.')
    return Board(name, made['files'], project=f'{name}.kicad_pro', compiled=compiled, source=source, automatic=made.get('automatic'), areas=made.get('areas', []),
                 notes=notes, plugged=_plugged(compiled, engine))


def resistances(compiled) -> dict:
    """{connector: what stands in the simulation for the thing that is plugged into it}"""
    taken = {p['name'] for p in compiled.description['parts']}
    names = (f'R{k}' for k in count(900) if not {f'R{k}', f'L{k}'} & taken)
    return {load['on']: next(names) for load in compiled.loads if 'between' in load}


def _plugged(compiled, engine: Engine) -> dict | None:
    """The drawing of the circuit with a resistor, and a coil if there is one, at the two pins of each connector that has a load of that kind. The engine
    simulates drawings, so it makes a second one. Its board has no tracks, and nobody sees it."""
    named = resistances(compiled)
    if not named:
        return None
    it = compiled.description
    nets, extra = {n: list(pins) for n, pins in it['nets'].items()}, []
    of = {pin: net for net, pins in it['nets'].items() for pin in pins}
    from engineering.language.board import _engineering
    for load in (one for one in compiled.loads if 'between' in one):
        r = named[load['on']]
        first, second = (of[pin] for pin in load['between'])
        extra.append({'name': r, 'kind': 'resistor', 'package': '0805', 'value': _engineering(load['resistance'])})
        nets[first].append(f'{r}.1')
        if 'inductance' in load:
            coil = f'L{r[1:]}'
            extra.append({'name': coil, 'kind': 'inductor', 'package': '0805', 'value': _engineering(load['inductance'])})
            nets[f'PLUGGED_{r[1:]}'] = [f'{r}.2', f'{coil}.1']
            nets[second].append(f'{coil}.2')
        else:
            nets[second].append(f'{r}.2')
    parts = [{**{k: v for k, v in p.items() if k not in ('at', 'turn', 'side')}, 'at': [60 + 120 * (k % 16), 60 + 120 * (k // 16)]} for k, p in enumerate([*it['parts'], *extra])]
    bare = {k: v for k, v in it.items() if k not in ('automatic', 'areas', 'limits', 'stack')}
    made = engine.run({'protocol': MAKE, 'board': {**bare, 'outline': {'size': [2000, 2000]}, 'holes': [], 'tracks': [], 'vias': [], 'parts': parts, 'nets': nets}})
    if made['status'] != 'pass':
        raise CircuitError(f'The circuit could not be simulated with what is plugged in: {message(made["refusal"])}')
    return made['files']


def left_out(compiled) -> list:
    """The parts that no simulation knows how to work out, as ``U1 (chip)``. The engine itself names a transistor without a model."""
    return [f'{p["name"]} ({NOT_SIMULATED[p["kind"]]})' for p in compiled.description['parts'] if p['kind'] in NOT_SIMULATED]


def _and(names: list) -> str:
    return ' and '.join(filter(None, [', '.join(names[:-1]), names[-1]]))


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
        report = engine.run({**request, 'files': board.files if 'board' in request else board.circuit})
        wanted = report.get('refusal', {}).get('file_wanted')
        if not wanted or wanted in board.files or board.own is None:
            return report
        board.files[wanted] = project._text(board.own.allowed(wanted))


def feeders(compiled) -> dict:
    """{source: the connector it is plugged into}, for each source where the board leaves no doubt: the one that a load says, or the only
    connector that has both ends and no load of its own."""
    it, loaded = compiled.description, {load['on'] for load in compiled.loads}
    plugs = {p['name'] for p in it['parts'] if p['kind'] == 'connector'}
    on = {net: {p.partition('.')[0] for p in pins} & plugs for net, pins in it['nets'].items()}
    out = {}
    for s in it['sources']:
        both = on[s['plus']] & on[s['minus']]
        said = {load['from'] for load in compiled.loads if load.get('from') in both and load['on'] in both}
        found = said or both - loaded
        if len(found) == 1:
            out[s['name']] = found.pop()
    return out


def flows(board: Board, engine: Engine) -> dict:
    """The ways of the currents in the nets where the engine cannot know them, because two connectors are on the net: ``{currents}`` for its voltage
    test. It then takes these and no others for that net, so what the parts of the board draw is in them beside what is plugged in. Each is the
    current that warms as much as the one of the simulation. A net stays out where the source does not say which connector feeds it.

    With something plugged in that has a resistance, every net gets its currents this way, and ``volts`` too: the engine tests the drawing of the board
    alone, where nothing is plugged in. If one of them stays unknown, nothing is returned, and ``look_at`` says so."""
    if board.compiled is None:
        return {}
    it, fed = board.compiled.description, feeders(board.compiled)
    parts = {p['name']: p for p in it['parts']}
    legs = _legs(board.files.get(f'{board.name}.kicad_sch', ''))
    named = resistances(board.compiled)
    first = {load['between'][0]: load['on'] for load in board.compiled.loads if 'between' in load}
    wanted, signals = {}, {f'I({s["name"]})' for s in it['sources']}
    for net in it['nets'] if named else dict.fromkeys(s[end] for s in it['sources'] for end in ('plus', 'minus')):
        at = [(part, _number(parts[part], pin, legs.get(part, {}))) for part, _, pin in (p.partition('.') for p in it['nets'][net])]
        sources = [s for s in it['sources'] if net in (s['plus'], s['minus'])]
        if not named and len({part for part, _ in at if parts[part]['kind'] == 'connector'}) < 2 or any(s['name'] not in fed for s in sources):
            if named:
                return {}
            continue
        drawn = []  # (pad, the signal of its current, 1 where that counts into the part and -1 where it counts out of it)
        for (part, pin), written in zip(at, it['nets'][net]):
            kind = parts[part]['kind']
            if part in named:
                drawn.append((f'{part}.{pin}', f'I({named[part]})', 1 if written in first else -1))
            if kind not in SIMULATED or kind in MODELLED and 'model' not in parts[part]:
                continue
            leg = legs.get(part, {}).get(pin, pin)
            drawn.append((f'{part}.{pin}', *((f'I{leg.lower()}({part})', 1) if kind in TRANSISTORS else (f'I({part})', 1 if leg in ('1', '+', 'A') else -1))))
        # Where each source enters the net. A net with GND has several, and the first takes up what the others leave.
        doors = [(s, next(f'{part}.{pin}' for part, pin in at if part == fed[s['name']])) for s in sources]
        if named and any(pin is None for _, pin in at):
            return {}
        if any(pin is None for _, pin in at) or not doors and not drawn:
            continue
        wanted[net] = drawn, doors
        signals |= {signal for _, signal, _ in drawn}
    if named:
        signals |= {f'V({net})' for net in it['nets'] if net != 'GND'}
    if not wanted:
        return {}
    analysis = next((a for a in it['analyses'] if a.startswith('.tran')), '.op')
    said = ask(board, engine, {'schematic': f'{board.name}.kicad_sch', 'analyses': [analysis], 'watch': sorted(signals)})
    if said['status'] != 'pass':
        return {}
    result = said['results'][0]
    times = (result.get('x') or {}).get('values')
    amps = {s['name']: _steady(times, s['values']) for s in result['signals']}
    out = []
    for net, (drawn, doors) in wanted.items():
        if not doors:  # a net inside the circuit: everything comes from the pin with the most, and what the others take away
            most = max(drawn, key=lambda d: abs(amps[d[1]]))
            out += [_flow(most[0], pad, sign * amps[signal]) for pad, signal, sign in drawn if pad != most[0]]
            continue
        main = doors[0][1]
        # What charges and empties a capacitor has no way of its own, so it counts as if it added to the rest.
        out += [_flow(main, pad, abs(amps[signal]) * (1 if doors[0][0]['plus'] == net else -1) if 'capacitor' in parts[pad.partition('.')[0]]['kind'] else
                      sign * amps[signal]) for pad, signal, sign in drawn]
        out += [_flow(door, main, amps[f'I({s["name"]})'] * (-1 if s['plus'] == net else 1)) for s, door in doors[1:] if door != main]
        out += [f for load in board.compiled.loads for f in load.get('flows', ()) if _net(it, f['from'], parts, legs) == net]
    volts = {n: [min(s['values']), max(s['values'])] for s in result['signals'] if s['name'].startswith('V(') for n in [s['name'][2:-1]]}
    return {**({'currents': out} if out else {}), **({'volts': volts} if volts else {})}


def _number(part: dict, pin: str, legs: dict) -> str | None:
    """The number of a pin that the source may give by its name. None for a name that is not known here."""
    named = {q['name']: q['number'] for q in part.get('pins', ())}
    if pin in named or pin.isdigit():
        return named.get(pin, pin)
    word = pin.lower()
    letter = {'anode': 'A', 'cathode': 'K', 'base': 'B', 'collector': 'C', 'emitter': 'E', 'gate': 'G', 'drain': 'D', 'source': 'S'}.get(word, pin.upper())
    return {'plus': '1', 'minus': '2', 'wiper': '2'}.get(word) or next((n for n, leg in legs.items() if leg == letter), None)


def _net(it: dict, pad: str, parts: dict, legs: dict) -> str | None:
    """The net of a pin given by its number."""
    part, _, number = pad.partition('.')
    return next((net for net, pins in it['nets'].items() for p in pins
                 if p.partition('.')[0] == part and _number(parts[part], p.partition('.')[2], legs.get(part, {})) == number), None)


def _flow(start: str, end: str, amps: float) -> dict:
    return {'from': start, 'to': end, 'amps': amps} if amps >= 0 else {'from': end, 'to': start, 'amps': -amps}


def _steady(x, y) -> float:
    """The steady current that warms copper as much as this one, with the sign of its mean."""
    if not x or len(y) < 2 or x[-1] == x[0]:
        return y[-1]
    return math.copysign(math.sqrt(_mean(x, [v * v for v in y])), _mean(x, y))


def _legs(sheet: str) -> dict:
    """{part: {number of a pin: what it is in the model, such as C}}, as the drawing that the engine made has them."""
    out = {}
    for piece in sheet.split('(property "Reference" "')[1:]:
        if found := re.search(r'"Sim\.Pins" "([^"]*)"', piece):
            out[piece.partition('"')[0]] = dict(pair.split('=', 1) for pair in found[1].split() if '=' in pair)
    return out


def look_at(board: Board, engine: Engine) -> dict:
    """The rule check, the check of the drawing, what the board looks like and, where its circuit runs, the voltage test."""
    request = {'protocol': BOARD, 'board': f'{board.name}.kicad_pcb', 'check': True, 'look': True, **({'project': board.project} if board.project else {})}
    drives = board.compiled is None or board.compiled.description['analyses']
    if board.drawn and drives:
        known = flows(board, engine)
        report = ask(board, engine, whole := {**request, 'schematic': f'{board.name}.kicad_sch', 'conditions': {'maps': True, **known}})
        if known and report['status'] != 'pass':  # the ways of the currents are a help, and must not cost the board its test
            report, known = ask(board, engine, {**whole, 'conditions': {'maps': True}}), {}
        if report['status'] == 'pass':
            if not known and board.plugged is not None and report['answer'] == 'works':  # it was tested without what is plugged in
                report = {**report, 'answer': 'cannot_be_told', 'text': 'Mirum cannot tell which way the current goes to what is plugged in, so it is not in the voltage test.'}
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
    ways = {'voltage': lambda s: f'V({s[0]})' if len(s) == 1 else f'V({s[0]})-V({s[1]})', 'current': lambda s: f'I({s[0]})', 'power': lambda s: f'P({s[0]})',
            **dict.fromkeys(MOVING, lambda s: f'V({s[0]})')}
    named = resistances(board.compiled)
    wanted = {c['id']: ways[c['kind']]([named.get(s, s) for s in c['subjects']] if c['kind'] == 'current' else c['subjects']) for c in board.compiled.checks if c['kind'] in ways}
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
            if worst is None:  # there is no number to hold against the limit, whichever way it goes
                verdict, says = 'failed', 'it does not go up and down again and again'
            else:
                slack = 1e-9 * max(abs(c['limit']), abs(worst))
                holds = worst <= c['limit'] + slack if c['op'] == '<=' else worst >= c['limit'] - slack
                verdict, says = ('passed' if holds else 'failed'), show(worst, UNITS[c['kind']])
        out.append({'id': c['id'], 'text': c['text'].removeprefix('check ').rstrip(';'), 'verdict': verdict, 'says': says})
    if faults and not any(c['kind'] == 'rules' for c in board.compiled.checks):  # nobody asked, and it still matters
        out.append({'id': None, 'text': 'rules', 'verdict': 'failed', 'says': _count(report)})
    return out


def _worst(check: dict, runs: list) -> float | None:
    """The value of a check that is hardest on it, over every simulation. None where a net that should repeat does not."""
    if check['kind'] in MOVING:
        found = movement(*next((x, y) for x, y in runs if x and len(x) > 1))
        if check['kind'] == 'swing':
            return found['high'] - found['low']
        if found['hertz'] is None:
            return None
        return found['hertz'] if check['kind'] == 'frequency' else found['pulse'][0 if check['op'] == '>=' else 1]
    if check['kind'] == 'power':
        return max(_mean(x, y) for x, y in runs)
    values = []
    for _, y in runs:
        if check['kind'] == 'current':  # its size, whichever way it flows; between plus and minus lies zero
            values += [abs(v) for v in y] + ([0.0] if min(y) < 0 < max(y) else [])
        else:
            values += y
    return max(values) if check['op'] == '<=' else min(values)


def movement(x, y) -> dict:
    """What a voltage does in the second half of a simulation, when the start is over: ``{low, high, hertz, pulse}``. ``hertz`` is how often it goes
    up again, and ``pulse`` the shortest and the longest time that it stays up. Both are None unless it goes through at least two whole
    rounds and has not stopped by the end. The first round is left out of the numbers: a circuit that starts late makes a short one. Up and
    down count from the middle, and a ripple of a tenth around it is not a round."""
    begin = (x[0] + x[-1]) / 2
    first = next(i for i, t in enumerate(x) if t >= begin)
    x, y = x[first:], y[first:]
    low, high = min(y), max(y)
    out = {'low': low, 'high': high, 'hertz': None, 'pulse': None}
    if high - low < STILL * max(1, abs(low), abs(high)):
        return out
    middle, up, down = ((1 - k) * low + k * high for k in (0.5, 0.6, 0.4))
    state = True if y[0] >= up else False if y[0] <= down else None
    crossed, turns = None, []  # when it was last at the middle; [(time, whether it went up)]
    for i in range(1, len(y)):
        if (y[i - 1] < middle) != (y[i] < middle):
            crossed = x[i - 1] + (x[i] - x[i - 1]) * (middle - y[i - 1]) / (y[i] - y[i - 1])
        now = True if y[i] >= up else False if y[i] <= down else state
        if now != state and state is not None and crossed is not None:
            turns.append((crossed, now))
        state = now
    rises = [t for t, rose in turns if rose]
    if len(rises) < 3:
        return out
    each = (rises[-1] - rises[1]) / (len(rises) - 2)
    stays = [b - a for (a, rose), (b, _) in zip(turns, turns[1:]) if rose and a >= rises[1]]
    if x[-1] - rises[-1] > 2 * each or not each > 0:
        return out
    return {**out, 'hertz': 1 / each, 'pulse': (min(stays), max(stays))}


def outside(board: Board, engine: Engine, report: dict) -> list:
    """What the simulation shows at the connectors, in words: the part of a board that a person is after. A check can hold on a board that does
    nothing, so this is said whatever the checks say. Only for a board in Reverie whose circuit was simulated."""
    if board.compiled is None or not report['tested']:
        return []
    it = board.compiled.description
    fed = {s[end] for s in it['sources'] for end in ('plus', 'minus')}
    plugs = {p['name'] for p in it['parts'] if p['kind'] == 'connector'}
    asked = [s for c in board.compiled.checks if c['kind'] in MOVING for s in c['subjects']]
    nets = list(dict.fromkeys([*(n for n, pins in it['nets'].items() if n not in fed and any(p.partition('.')[0] in plugs for p in pins)), *asked]))[:MOST_TOLD]
    over = next((a for a in it['analyses'] if a.startswith('.tran')), None)
    named = resistances(board.compiled)
    if not nets and not named:
        return []
    if over is None and not named:
        volts = {n['name']: n['volts'] for n in report['nets'] if n.get('volts')}
        return [f'{n} is at {show(volts[n][1], "V")}.' for n in nets if n in volts]
    said = ask(board, engine, {'schematic': f'{board.name}.kicad_sch', 'analyses': [over or '.op'], 'watch': [*(f'V({n})' for n in nets), *(f'I({r})' for r in named.values())]})
    if said['status'] != 'pass':
        return []
    result = said['results'][0]
    values = {s['name']: s['values'] for s in result['signals']}
    if over is None:
        return [*(f'{n} is at {show(values[f"V({n})"][-1], "V")}.' for n in nets), *(f'What is plugged into {on} gets {show(abs(values[f"I({r})"][-1]), "A")}.' for on, r in named.items())]
    times = result['x']['values']
    found = {name: movement(times, y) for name, y in values.items()}
    late = next(i for i, t in enumerate(times) if t >= (times[0] + times[-1]) / 2)
    return [*(f'{n} {_moves(found[f"V({n})"])}.' for n in nets),
            *(f'What is plugged into {on} gets {show(abs(_mean(times[late:], values[f"I({r})"][late:])), "A")} on average, and at most '
              f'{show(max(map(abs, values[f"I({r})"])), "A")}.' for on, r in named.items())]


def _moves(m: dict) -> str:
    if m['high'] - m['low'] < STILL * max(1, abs(m['low']), abs(m['high'])):
        return f'does not move. It stays at {show(m["high"], "V")}'
    text = f'goes between {show(m["low"], "V")} and {show(m["high"], "V")}'
    if m['hertz'] is None:
        return f'{text}, and does not repeat'
    short, long = m['pulse']
    each = show(short, 's') if long - short <= 0.005 * long else f'{show(short, "s")} to {show(long, "s")}'
    return f'{text} at {show(m["hertz"], "Hz")}, and is up for {each} each time'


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
    return finish(attempt(it, engine), path=path, root=root, with_solid=with_solid, screen=screen)


@dataclass
class Tried:
    """A board and all that the engine found out about it. Nothing is saved yet."""
    it: Board
    report: dict
    checks: list
    shown: list  # what the simulation shows at the connectors (``outside``)

    @property
    def good(self) -> bool:
        return stands(self.it, verdicts(self.report, self.checks))


def attempt(it: Board, engine: Engine) -> Tried:
    report = look_at(it, engine)
    return Tried(it, report, measure(it, engine, report), outside(it, engine, report))


def finish(tried: Tried, *, path: Path | None = None, title: str = '', told=(), root: Path | None = None, with_solid: bool = True, given: dict | None = None,
           screen) -> tuple[Path, bool]:
    """Builds the solid, saves everything and says what came out: (the folder, whether nothing speaks against the board). ``told`` are the notes
    that a person has read already."""
    it, report, checks = tried.it, tried.report, tried.checks
    look, notes = report['look'], [*it.notes, *report['notes']]
    title = title or plain(it.name.replace('_', ' ').replace('-', ' '), 60).capitalize() or 'Board'
    stem = slug(title) or 'board'
    folder, solids = None, []
    if with_solid:
        screen.progress('Building the solid')
        try:
            model, said = solid.model(it.name, look)
            job = {'title': title, 'notes': said, 'model': model.record(), 'name': f'{stem}-solid', 'shape': f'{stem}-solid', 'sizes': []}
            folder, built = build.run(job, name=stem, timeout_s=900, root=root, say=screen.progress, given=given)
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
    page.write_board(folder / 'board.html', page_data(title, it, report, checks, [*told, *tried.shown, *notes], any(n == 'view.html' for n, _ in solids)))
    good = tell(screen, it, report, checks, notes, tried.shown)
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


def tell(screen, it: Board, report: dict, checks: list, notes: list, shown: list = ()) -> bool:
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
    rows = verdicts(report, checks)
    tell_checks(screen, report, rows, shown)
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


def tell_checks(screen, report: dict, rows: list, shown: list) -> None:
    marks = {'passed': screen.good('ok'), 'failed': screen.bad('no'), 'undecided': screen.bad('? ')}
    if shown:
        screen.line('\n  In the simulation:')
        for line in shown:
            screen.line(f'    {line}')
    screen.line()
    for c in rows:
        screen.line(f'  {marks[c["verdict"]]}  {c["text"]}  {screen.dim(c["says"])}')
        if c['text'] == 'works' and c['verdict'] == 'undecided':
            for line in unsettled(report)[:MOST_LINES]:
                screen.line(f'        {screen.dim(line)}')


def unsettled(report: dict) -> list:
    """Why the voltage test could not decide, net by net."""
    return [f'{n["name"]}: {plain(n["why"][0], 300)}' for n in report.get('nets', ()) if report['tested'] and n.get('answer') in ('cannot_be_told', 'needs_an_expert') and n.get('why')]


def trouble(tried: Tried) -> list:
    """What is wrong with a board, for whoever wrote it, the worst first. Empty when nothing is, also where something could not be decided
    for a reason that lies outside the board."""
    it, found = tried.it, []
    if it.automatic and it.automatic['open']:
        found.append(f'{it.automatic["open"]} connections found no way on the board. Make it larger, or use fewer or smaller parts')
    if it.compiled.description['analyses'] and not tried.report['tested']:
        found.append(it.notes[-1].rstrip('.'))
    found += [f'{c["text"]} does not hold: {c["says"].rstrip(".")}' for c in tried.checks if c['verdict'] == 'failed']
    found += [f['text'].rstrip('.') for f in faults(tried.report)[:MOST_LINES]]
    return found and [*found, *(['In the simulation, ' + ' '.join(tried.shown).rstrip('.')] if tried.shown else [])]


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
