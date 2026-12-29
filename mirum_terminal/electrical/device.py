"""A device: the assembly that a person designed, its components joined by wires (LANGUAGE-0.8.md).

``Device`` holds what the source says and where in the assembly each part is. ``plan`` chooses the wires: which terminals they join and how thick
they are. ``simulate`` runs the whole circuit with every wire in it as a resistance, and ``judge`` holds the result against what each part stands
and what the source asks. Pure but for the circuit engine: the ways of the wires are found by ``routes.py`` in the build process.
"""
from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .. import assembly, reverie, use_backend
from ..assembly import Model
from ..circuits.engine import CircuitError
from ..circuits.simulate import message, show
from ..shapes import SizeError, plain
from . import component, subcircuit, wires
from .component import Terminal
from .subcircuit import word

GROUND = 'GND'
COLORS = {'black': '#1d1e21', 'red': '#c0272d', 'blue': '#2456a6', 'yellow': '#e6c229', 'green': '#2f8f46', 'white': '#eceae4', 'orange': '#dd7422', 'brown': '#6b3f22',
          'purple': '#7a3fa0', 'gray': '#85898e'}
ORDER = ('red', 'yellow', 'blue', 'green', 'orange', 'white', 'purple', 'brown', 'gray')
MOST_NETS_BY_TRIAL = 7  # places on a net whose best order is found by trying all
SPARE = 20.0  # mm added to each wire in the list, for stripping and for the hands
LOSS = 0.02  # of the voltage of the supply may stay in the wires where the source asks for nothing else
MOST_PLANS = 40
SUPPLIES = ('battery', 'supply')
MOST_BY_ITSELF = 12.0  # A: what gives more into a short circuit needs something that stops it


def small(title: str) -> str:
    """A title inside a sentence: 'fan, 40 mm', and still 'LED, red'."""
    return title if title[1:2].isupper() else title[:1].lower() + title[1:]


@dataclass(frozen=True)
class Placed:
    """One part of the circuit, where the assembly has it."""
    name: str
    title: str
    kind: str
    terminals: dict  # name -> Terminal in the assembly. ``way`` is None where nobody knows
    pins: tuple
    model: str = field(repr=False)  # its sub-circuit, called after the part
    limits: dict
    facts: tuple
    where: str  # its place in the assembly
    typical: tuple = ()
    ah: float | None = None  # what a battery holds at the charge that was said


@dataclass(frozen=True)
class Wire:
    name: str  # PLUS_1
    net: str
    ends: tuple  # two (part, terminal)
    color: str
    gauge: int
    fixed: bool  # the source says how thick it is
    spare: float
    length: float  # mm: guessed until its way is known
    points: tuple = ()  # its way, once known
    beside: int = 1  # the most wires that lie together somewhere on it, itself included

    @property
    def ohms(self) -> float:
        return wires.ohms(self.gauge, self.length, 40.0)


def is_device(path: Path) -> bool:
    try:
        with open(path, 'rb') as f:
            return bool(re.match(rb'(?:\s|//[^\n]*\n)*language\s+mirum\s+"0\.8"\s*;', f.read(4096)))
    except OSError:
        return False


def compile_source(source: bytes):
    """The compiled device, or ``DesignError`` with the line."""
    use_backend()
    from engineering.language.device import compile_device
    from engineering.language.diagnostics import ReverieError
    if len(source) > reverie.MAX_SOURCE:
        raise SizeError('The design file is larger than 64 KB')
    try:
        return compile_device(source)
    except ReverieError as exc:
        d = exc.diagnostic
        raise reverie.DesignError(f'{plain(d.message, 400)} (line {d.span.start.line}, {d.code})', {
            'code': d.code, 'message': d.message, 'hint': d.hint, 'line': d.span.start.line, 'column': d.span.start.column}) from None


class Device:
    def __init__(self, compiled, model: Model, source: bytes = b'', notes=()):
        """``model`` is the assembly that the device wires."""
        self.compiled, self.record, self.model, self.source, self.notes = compiled, compiled.record, model, source, list(notes)
        self.name = compiled.name
        self.body = assembly.compile_model(model)
        self.parts = {p['name']: self._part(p) for p in self.record['parts']}
        self.nets = {net: [self._terminal(net, pin) for pin in pins] for net, pins in self.record['nets'].items()}
        if not any(p.kind in SUPPLIES for p in self.parts.values()):
            raise SizeError(f'Nothing feeds {assembly.label(self.name)}. A device has a battery, a socket for a supply, or a part with a voltage')
        self._reach()

    def _refuse(self, key: tuple, text: str):
        span = self.compiled.places.get(key) or self.compiled.places.get(key[:2])
        line = f' (line {span.start.line})' if span else ''
        return reverie.DesignError(f'{text}{line}', {'message': text, 'line': span.start.line if span else None})

    # -------------------------------------------------------------- where things are

    def _find(self, said: dict):
        """(what is placed there, how it lies in the assembly, its name in the assembly)."""
        from engineering.program import assembly_tree as tree
        top, _ = tree.load(self.body.graph)
        node, t, way, called = top, tree.IDENTITY, list(said['at']), []
        while way:
            if not isinstance(node, tree.Assembly):
                raise self._refuse(('part', said['name']), f'{assembly.label("_".join(called))} is one part, and holds no {plain(way[0], 40)}')
            word = way.pop(0)
            item = next((i for i in node.items if i.name == word), None)
            if item is None:
                there = ', '.join(i.name for i in node.items[:12])
                raise self._refuse(('part', said['name']), f'{said["name"]}: there is no {plain(word, 40)} in {self.body.names[node.content_sha256]}. It holds {there}')
            called.append(word)
            element = None
            if item.pattern is not None:
                count = item.count
                if not way or not way[0].isdigit() or not 1 <= int(way[0]) <= count:
                    raise self._refuse(('part', said['name']), f'{said["name"]}: {word} stands {count} times. Say which, like {word}.1')
                k = int(way.pop(0)) - 1
                called.append(str(k + 1))
                element = k
                if 'grid' in item.pattern:
                    element = list(itertools.product(*(range(n) for n in item.shape())))[k]
            t = tree.compose(t, item.element(element) if item.pattern is not None else item.base)
            node = item.child
        return node, t, '.'.join(called)

    def _part(self, said: dict) -> Placed:
        from engineering.program import assembly_tree as tree
        node, t, where = self._find(said)
        design, name, use = self.body.names[node.content_sha256], said['name'], said['says']
        turned = lambda way: None if way is None else tuple(round(sum(float(t[0][i][k]) * way[k] for k in range(3)), 9) + 0.0 for i in range(3))
        put = lambda terminals: {n: Terminal(tuple(float(v) for v in tree.apply(t, s.at)), turned(s.way)) for n, s in terminals.items()}
        if design in dict(self.model.boards):
            return self._board(said, design, put, where)
        found = component.in_model(self.model, design)
        if found is None:
            return self._unknown(said, node, design, put, where)
        try:
            model = found.lines(name.lower(), use)
        except SizeError as exc:
            raise self._refuse(('part', name), f'{name}: {exc}') from None
        ah = next((float(v) for what, v in found.facts if what == 'ah'), None)
        return Placed(name, found.title, found.kind, put(found.terminals), found.pins, model, found.limits, tuple(f for f in found.facts if f[0] != 'ah'), where, found.typical,
                      ah * use.get('charge', found.uses['charge'][0]) if ah else None)

    def _board(self, said: dict, design: str, put, where: str) -> Placed:
        """A circuit board: a sub-circuit between the pins of its connectors."""
        from ..circuits import board
        name, record = said['name'], dict(self.model.boards)[design].record()
        if said['says']:
            raise self._refuse(('part', name), f'{name} is a circuit board. What it does comes from its own source')
        if not record.get('source'):
            raise self._refuse(('part', name), f'{name}: this board comes from KiCad, and Mirum simulates only boards in Reverie together with the rest')
        if 'sockets' not in record:
            raise self._refuse(('part', name), f'{name}: this board was made by an older Mirum. Make it again from its source')
        try:
            model, pins, unknown = subcircuit.of(board.compile_source(record['source'].encode()).description, name.lower())
        except SizeError as exc:
            raise self._refuse(('part', name), f'{name}: {exc}') from None
        if unknown:
            self.notes.append(f'{name}: {_and(unknown)} {"is" if len(unknown) == 1 else "are"} not simulated, as if {"it was" if len(unknown) == 1 else "they were"} not on the board.')
        there = {pin: Terminal(tuple(s['at']), tuple(s['way'])) for pin, s in record['sockets'].items()}
        return Placed(name, assembly.board_title(design), 'board', put(there), pins, model, {}, (('Parts', str(record['parts'])),), where)

    def _unknown(self, said: dict, node, design: str, put, where: str) -> Placed:
        """Something that Mirum has no model of: its exported points are its terminals, and the source says what it is to a circuit."""
        from fractions import Fraction
        name, use = said['name'], said['says']
        points = {e['name']: Terminal(tuple(float(Fraction(v)) for v in e['point']), None) for e in self.body.unit(design).interface['exports'] if e['kind'] == 'point'}
        pins = list(dict.fromkeys(pin.partition('.')[2] for net in self.record['nets'].values() for pin in net if pin.partition('.')[0] == name))
        if odd := sorted(set(use) - {'resistance', 'inductance', 'voltage', 'gives'}):
            raise self._refuse(('part', name, odd[0]), f'{name}: Mirum does not know {assembly.label(design)} as a component, so {odd[0]} means nothing for it. '
                               'Say its resistance, or its voltage if it feeds the rest')
        if 'resistance' not in use and 'voltage' not in use:
            raise self._refuse(('part', name), f'{name}: Mirum does not know what {assembly.label(design)} is to a circuit. Say its resistance, or its voltage if it feeds the rest')
        if len(pins) != 2:
            raise self._refuse(('part', name), f'{name} has {len(pins)} terminals in the nets. A part with a resistance or a voltage has two')
        a, b = pins
        if 'voltage' in use:
            plus = next((p for p in pins if re.search(r'plus|pos|\+|vcc|red', p)), a)
            minus = b if plus == a else a
            lines, kind = f'V1 inner {minus} {use["voltage"]:.9g}\nR1 inner {plus} {use.get("resistance", 0.05):.9g}', 'supply'
            pins = [plus, minus]
        else:
            coil = use.get('inductance')
            lines, kind = f'R1 {a} {"mid" if coil else b} {use["resistance"]:.9g}' + (f'\nL1 mid {b} {coil:.9g}' if coil else ''), 'load'
        return Placed(name, assembly.label(design), kind, put(points), tuple(pins), f'.subckt {name.lower()} {" ".join(pins)}\n{lines}\n.ends {name.lower()}\n',
                      {'gives': use['gives']} if 'gives' in use else {}, (), where)

    def _terminal(self, net: str, pin: str) -> tuple:
        name, _, terminal = pin.partition('.')
        part = self.parts[name]
        if terminal not in part.terminals:
            raise self._refuse(('net', net), f'{name} is a {small(part.title)} and has no terminal called {plain(terminal, 40)}. It has {", ".join(list(part.terminals)[:12]) or "none"}')
        if part.pins and terminal not in part.pins:
            raise self._refuse(('net', net), f'{name}: {terminal} is there, but it takes no part in the circuit. Use {", ".join(part.pins)}')
        return name, terminal

    def _reach(self) -> None:
        """Every pin of a part that the simulation has must be in a net, and every net has to lead to GND somehow."""
        joined = {t for net in self.nets.values() for t in net}
        for p in self.parts.values():
            free = [pin for pin in p.pins if (p.name, pin) not in joined]
            if len(free) == len(p.pins) and p.pins:
                raise self._refuse(('part', p.name), f'{p.name} is in no net, so nothing is wired to it')

    # -------------------------------------------------------------- which wires

    def wires(self) -> list:
        """The wires as they are before anything is known about them: each net is a chain through its terminals, the shortest there is."""
        out, colors, hot = [], {}, {self._net_of(p.name, p.pins[0]) for p in self.parts.values() if p.kind in SUPPLIES}
        free = [c for c in ORDER if c not in {w.get('color') for w in self.record['wires'].values()}] or list(ORDER)
        for net in self.nets:
            said = self.record['wires'].get(net, {})
            colors[net] = said.get('color') or ('black' if net == GROUND else 'red' if net in hot and 'red' in free else self._next(free, colors))
            chain = shortest([self.parts[p].terminals[t].at for p, t in self.nets[net]])
            for k, (a, b) in enumerate(zip(chain, chain[1:]), 1):
                ends = self.nets[net][a], self.nets[net][b]
                far = math.dist(*(self.parts[p].terminals[t].at for p, t in ends))
                gauge = int(said['size'].split()[0]) if 'size' in said else wires.THINNEST
                out.append(Wire(f'{net}_{k}', net, ends, colors[net], gauge, 'size' in said, said.get('spare', SPARE), 1.35 * far + 10))
        return out

    @staticmethod
    def _next(free: list, colors: dict) -> str:
        """The color that the fewest nets have so far."""
        some = [c for c in free if c != 'red'] or free
        return min(some, key=lambda c: (list(colors.values()).count(c), some.index(c)))

    def _net_of(self, part: str, terminal: str) -> str | None:
        return next((n for n, there in self.nets.items() if (part, terminal) in there), None)

    def plan(self, engine, found=None) -> tuple[list, dict]:
        """(the wires, thick enough for what goes through them, the simulation with them). ``found`` are wires whose way is known."""
        there = list(found or self.wires())
        want = next((c['limit'] for c in self.record['checks'] if c['kind'] == 'lost' and not c['subjects']), None)
        for _ in range(MOST_PLANS):
            result = self.simulate(there, engine)
            guards = self.guards()
            grown = []
            for w in there:
                need = max(result.amps(w.name), guards.get(w.net, 0.0))
                beside = w.beside if found else min(len(there), 4)
                gauge = min(w.gauge, wires.thinnest(need, beside))
                grown.append(w if w.fixed or gauge == w.gauge else replace(w, gauge=gauge))
            if grown == there:
                lost, most = result.lost(), want if want is not None else LOSS * result.volts_of_supply()
                worst = max((w for w in there if not w.fixed and wires.thicker(w.gauge)), key=lambda w: result.lost_in(w.name), default=None)
                if lost <= most or worst is None:
                    return there, result
                grown = [replace(w, gauge=wires.thicker(w.gauge)) if w is worst else w for w in there]
            there = grown
        return there, self.simulate(there, engine)

    # -------------------------------------------------------------- what stops a short circuit

    def shorts(self) -> dict:
        """{supply: how many amps can go into a short circuit in the device before something stops it, or None when nothing does}"""
        out = {}
        for p in self.parts.values():
            if p.kind not in SUPPLIES:
                continue
            net = self._net_of(p.name, p.pins[0])
            others = [(q, t) for q, t in self.nets.get(net, ()) if q != p.name]
            fuses = [self.parts[q] for q, _ in others if self.parts[q].kind == 'fuse']
            if others and len(fuses) == len(others):
                out[p.name] = max(f.limits['amps'] for f in fuses)
            elif 'cuts' in p.limits:
                out[p.name] = p.limits['cuts']
            else:  # a supply holds its current by itself, and so does a battery that is too weak to give more
                stop = p.limits.get('gives' if p.kind == 'supply' else 'short')
                out[p.name] = stop if stop is not None and stop <= MOST_BY_ITSELF else None
        return out

    def guards(self) -> dict:
        """{net: the amps that its wires have to stand until something stops a short circuit}"""
        stop = max((v for v in self.shorts().values() if v is not None), default=0.0)
        return dict.fromkeys(self.nets, stop)

    # -------------------------------------------------------------- the simulation

    def deck(self, there: list) -> str:
        """The whole circuit. Every terminal is a net of its own, with an ammeter into the part, and each wire is a resistor between two."""
        zero = self._zero()
        node = lambda t: '0' if t == zero else f't_{t[0]}_{word(t[1])}'.lower()
        lines, joined = [plain(self.name, 60)], {t for net in self.nets.values() for t in net}
        for p in self.parts.values():
            if p.pins:
                lines.append(p.model.strip())
        for p in self.parts.values():
            if not p.pins:
                continue
            lines.append(f'X{p.name} ' + ' '.join(f'i_{p.name}_{word(pin)}'.lower() for pin in p.pins) + f' {p.name.lower()}')
            for pin in p.pins:
                at = node((p.name, pin)) if (p.name, pin) in joined else f'free_{p.name}_{word(pin)}'.lower()
                lines.append(f'Vm_{p.name}_{word(pin)} {at} i_{p.name}_{word(pin)} 0'.lower())
                if at.startswith('free'):
                    lines.append(f'Rf_{p.name}_{word(pin)} {at} 0 1e9'.lower())
        lines += [f'Rw_{w.name} {node(w.ends[0])} {node(w.ends[1])} {w.ohms:.9g}'.lower() for w in there]
        for kind, s in self.record['simulate'].items():
            lines.append('.op' if kind == 'op' else f'.tran {s["step"]!r} {s["stop"]!r}')
        if not self.record['simulate']:
            lines.append('.op')
        return '\n'.join([*lines, '.end', ''])

    def _zero(self) -> tuple:
        """Where voltages are measured from: the end of the first supply that is on GND, or else the first terminal there."""
        return next(((p.name, pin) for p in self.parts.values() if p.kind in SUPPLIES for pin in p.pins if (p.name, pin) in self.nets[GROUND]), self.nets[GROUND][0])

    def simulate(self, there: list, engine) -> 'Result':
        said = engine.run({'deck': self.deck(there)})
        if said['status'] != 'pass':
            raise CircuitError(f'The circuit of {assembly.label(self.name)} cannot be worked out: {message(said["refusal"])}')
        return Result(self, there, said)

    # -------------------------------------------------------------- the verdict

    def judge(self, result: 'Result') -> list:
        """[{name, passed}]: what each part stands, how warm the wires get, and the checks of the source."""
        rows = []
        for p in self.parts.values():
            rows += [{'name': text, 'passed': ok} for ok, text in self._stands(p, result)]
        warm = max(((wires.warmth(w.gauge, result.amps(w.name), w.beside), w) for w in result.wires), default=None, key=lambda x: x[0])
        if warm:
            c, w = warm
            rows.append({'name': f'Wires: {"no wire gets warmer than" if c <= wires.WARMEST else f"{w.name} would get to"} {_warm(c)} with {wires.AROUND:.0f} °C around it', 'passed': c <= wires.WARMEST})
        rows += [{'name': text, 'passed': ok} for ok, text in self._protected(result)]
        for c in self.record['checks']:
            if c['kind'] == 'wiring':
                continue  # all of the above, and that every wire has a way
            worst, unit = result.worst(c)
            slack = 1e-9 * max(abs(c['limit']), abs(worst) if math.isfinite(worst) else 0)
            ok = worst <= c['limit'] + slack if c['op'] == '<=' else worst >= c['limit'] - slack
            rows.append({'name': f'{c["text"].removeprefix("check ").rstrip(";")}: {_time(worst) if c["kind"] == "runtime" else show(worst, unit)}', 'passed': ok})
        return rows

    def _stands(self, p: Placed, result: 'Result') -> list:
        out, lim = [], p.limits
        amps, volts = max((result.peak(p.name, pin) for pin in p.pins), default=0.0), result.across(p)
        said = lambda ok, text: out.append((ok, f'{p.name}, {small(p.title)}: {text}'))
        if 'gives' in lim:
            said(amps <= lim['gives'] * (1 + 1e-9), f'gives {show(amps, "A")} of the {show(lim["gives"], "A")} that it may')
        if 'amps' in lim and p.kind not in SUPPLIES:
            said(amps <= lim['amps'] * (1 + 1e-9), f'{show(amps, "A")} of the {show(lim["amps"], "A")} that it stands')
        if 'supply' in lim:
            low, high = lim['supply']
            said(low <= volts <= high * (1 + 1e-9), f'gets {show(volts, "V")}, and takes ' + (f'up to {show(high, "V")}' if not low else f'{show(low, "V")} to {show(high, "V")}'))
        if 'volts' in lim and abs(volts) > 0.01 * lim['volts']:  # of a closed switch there is nothing to say
            said(abs(volts) <= lim['volts'] * (1 + 1e-9), f'{show(abs(volts), "V")} of the {show(lim["volts"], "V")} that it stands')
        if 'one_way' in lim:
            said(volts >= -1e-6, 'its plus is on the higher side' if volts >= -1e-6 else 'it is the wrong way round')
        if 'back' in lim and volts < 0:
            said(-volts <= lim['back'], f'{show(-volts, "V")} against its direction, of the {show(lim["back"], "V")} that it stands')
        if 'watts' in lim:
            watts = result.watts(p)
            said(watts <= lim['watts'] * (1 + 1e-9), f'{show(watts, "W")} of the {show(lim["watts"], "W")} that it stands')
        return out

    def _protected(self, result: 'Result') -> list:
        out = []
        for name, stop in self.shorts().items():
            p = self.parts[name]
            if stop is None:
                out.append((False, f'{name}: nothing stops a short circuit. {p.title} can give far more than the wires stand, so put a fuse right behind {p.pins[0]}'))
                continue
            weak = [w for w in result.wires if wires.stands(w.gauge, w.beside, 80.0) < stop * (1 - 1e-9)]
            by = 'a fuse of ' if any(self.parts[q].kind == 'fuse' for q, _ in self.nets.get(self._net_of(name, p.pins[0]), ())) else 'its own limit of '
            out.append((not weak, f'{name}: {by}{show(stop, "A")} stops a short circuit' + (
                ' before any wire gets too hot' if not weak else f', and that is more than {_and([w.name for w in weak[:4]])} stand{"s" * (len(weak) == 1)}')))
        return out


@dataclass(frozen=True)
class Result:
    """What the simulation says, terminal by terminal and wire by wire."""
    device: Device = field(repr=False)
    wires: list
    said: dict = field(repr=False)

    def _runs(self, name: str) -> list:
        """[(times or None, values)] of a signal, one for each analysis."""
        name = name.lower()
        out = [((r.get('x') or {}).get('values'), s['values']) for r in self.said['results'] for s in r['signals'] if s['name'].lower() == name]
        if not out:
            raise CircuitError(f'The simulation has no {name}')
        return out

    def at(self, part: str, pin: str) -> list:
        """The voltage of a terminal."""
        if (part, pin) == self.device._zero():
            return [(x, [0.0] * len(y)) for x, y in self._runs(f'i(vm_{part}_{word(pin)})')]
        joined = any((part, pin) in net for net in self.device.nets.values())
        return self._runs(f'v({"t" if joined else "free"}_{part}_{word(pin)})')

    def into(self, part: str, pin: str) -> list:
        return self._runs(f'i(vm_{part}_{word(pin)})')

    def peak(self, part: str, pin: str) -> float:
        return max(abs(v) for _, y in self.into(part, pin) for v in y)

    def mean(self, part: str, pin: str) -> float:
        x, y = self.into(part, pin)[-1]
        return _mean(x, y)

    def across(self, p: Placed) -> float:
        """The largest voltage between its first and its last terminal, with its sign."""
        if len(p.pins) < 2:
            return 0.0
        a, b = self.at(p.name, p.pins[0]), self.at(p.name, p.pins[-1])
        return max((u - v for (_, ya), (_, yb) in zip(a, b) for u, v in zip(ya, yb)), key=abs)

    def watts(self, p: Placed) -> float:
        """The power that it takes, on average."""
        total = 0.0
        for pin in p.pins:
            (x, v), (_, i) = self.at(p.name, pin)[-1], self.into(p.name, pin)[-1]
            total += _mean(x, [a * b for a, b in zip(v, i)])
        return total

    def wire(self, name: str) -> Wire:
        return next(w for w in self.wires if w.name == name)

    def amps(self, name: str) -> float:
        """The current that warms the wire as much as the one that goes through it."""
        return max(math.sqrt(_mean(x, [v * v for v in y])) for x, y in self._runs(f'i(rw_{name})'))

    def lost_in(self, name: str) -> float:
        return self.amps(name) * self.wire(name).ohms

    def volts_of_supply(self) -> float:
        return max(abs(self.across(p)) for p in self.device.parts.values() if p.kind in SUPPLIES)

    def lost(self, net: str | None = None) -> float:
        """The voltage that stays in the wires of a net, between its two ends that are furthest apart. Of the whole device: what the current of the supplies
        loses on its way out and back, which is the power in all wires for each amp of it."""
        if net is not None:
            ends = [self.at(*t) for t in self.device.nets[net]]
            return max(max(vs) - min(vs) for run in zip(*ends) for vs in zip(*(y for _, y in run)))
        amps = sum(abs(self.mean(p.name, p.pins[0])) for p in self.device.parts.values() if p.kind in SUPPLIES)
        return sum(self.amps(w.name) ** 2 * w.ohms for w in self.wires) / amps if amps > 1e-12 else 0.0

    def runtime(self) -> float:
        """Seconds until the first battery is empty."""
        out = [p.ah * 3600 / i for p in self.device.parts.values() if p.ah is not None and (i := -self.mean(p.name, p.pins[0])) > 1e-12]
        return min(out, default=math.inf)

    def worst(self, c: dict) -> tuple[float, str]:
        kind, names = c['kind'], c['subjects']
        if kind == 'runtime':
            return self.runtime(), 's'
        if kind == 'lost':
            return self.lost(*names), 'V'
        if kind == 'power':
            return abs(self.watts(self.device.parts[names[0]])), 'W'
        if kind == 'current':
            p = self.device.parts[names[0]]
            values = [abs(v) for _, y in self.into(p.name, p.pins[0]) for v in y]
            return (max if c['op'] == '<=' else min)(values), 'A'
        # A net has another voltage at each of its terminals. The one that is hardest on the check counts.
        first = [self.at(*t) for t in self.device.nets[names[0]]]
        second = [self.at(*t) for t in self.device.nets[names[1]]] if len(names) == 2 else [[(x, [0.0] * len(y)) for x, y in first[0]]]
        values = [u - v for a in first for b in second for (_, ya), (_, yb) in zip(a, b) for u, v in zip(ya, yb)]
        return (max if c['op'] == '<=' else min)(values), 'V'


def _mean(x, y) -> float:
    """Of the second half of a simulation, when the start is over."""
    if not x or len(y) < 2 or x[-1] == x[0]:
        return y[-1]
    k = next(i for i, t in enumerate(x) if t >= (x[0] + x[-1]) / 2)
    k = min(k, len(x) - 2)
    return math.fsum((x[i + 1] - x[i]) * (y[i + 1] + y[i]) / 2 for i in range(k, len(x) - 1)) / (x[-1] - x[k])


def shortest(spots: list) -> list:
    """The order in which a chain through all of these places is shortest: by trying all of a few, and else by going on to the nearest and undoing crossings."""
    n = len(spots)
    far = [[math.dist(a, b) for b in spots] for a in spots]
    long = lambda order: sum(far[a][b] for a, b in zip(order, order[1:]))
    if n <= MOST_NETS_BY_TRIAL:
        return list(min((o for o in itertools.permutations(range(n)) if o[0] <= o[-1]), key=lambda o: (round(long(o), 9), o)))
    best = None
    for start in range(n):
        order, left = [start], set(range(n)) - {start}
        while left:
            order.append(k := min(left, key=lambda q: (far[order[-1]][q], q)))
            left.remove(k)
        better = True
        while better:
            better = False
            for i in range(n - 1):
                for j in range(i + 2, n + 1):
                    turned = order[:i] + order[i:j][::-1] + order[j:]
                    if long(turned) < long(order) - 1e-9:
                        order, better = turned, True
        if best is None or long(order) < long(best) - 1e-9:
            best = order
    return best


def _warm(c: float) -> str:
    return f'{c:.0f} °C' if c < 200 else 'the temperature at which its insulation burns'


def _time(s: float) -> str:
    if not math.isfinite(s):
        return 'no battery gets empty'
    return f'{s / 3600:.3g} h' if s >= 3600 else f'{s / 60:.3g} min' if s >= 60 else f'{s:.3g} s'


def _and(names: list) -> str:
    return names[0] if len(names) == 1 else f'{", ".join(names[:-1])} and {names[-1]}'
