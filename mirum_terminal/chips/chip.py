"""A chip from its source to the file that a factory reads: ``mirum chip processor.mir``.

The source says registers and formulas (``engineering/language/chip.py``). ``meaning.py`` runs them and the tests. ``gates.py`` turns them into cells of an open factory library,
``place.py`` puts these into rows, ``route.py`` lays the wires, ``layout.py`` draws everything. Then the finished file is read again: ``rules.py`` measures it, follows its metal,
and ``speed.py`` works out how fast it is. No model is asked for any of this, and nothing is sent anywhere.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .. import build, use_backend
from ..circuits.simulate import show
from ..reverie import DesignError
from ..shapes import SizeError, plain
from . import gates, gds, layout, library, meaning, netfiles, place, route, rules, speed

FULLS = (place.FULL, 0.5, 0.4)  # more and more air when the wires do not fit
NOT_NAMES = {'con', 'prn', 'aux', 'nul', *(f'{a}{k}' for a in ('com', 'lpt') for k in range(1, 10))}


@dataclass
class Chip:
    source: bytes
    record: dict
    name: str
    trials: list = field(default_factory=list)
    made: dict = field(default_factory=dict)
    floor: place.Floor | None = None
    grid: route.Grid | None = None
    trees: dict = field(default_factory=dict)
    ports: dict = field(default_factory=dict)
    data: bytes = b''
    checks: list = field(default_factory=list)  # {name, passed}
    facts: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    speed: dict = field(default_factory=dict)
    power: dict = field(default_factory=dict)
    measured: bool = False  # the drawing keeps the rules, joins what it should, and no cell drives more than it can

    @property
    def good(self) -> bool:
        return all(c['passed'] for c in self.checks)


def load(path: Path) -> Chip:
    use_backend()
    from engineering.language.chip import compile_chip
    from engineering.language.diagnostics import ReverieError
    try:
        source = path.read_bytes()
    except OSError as exc:
        raise SizeError(f'Cannot read {plain(str(path), 200)}: {exc.strerror or exc}') from None
    try:
        compiled = compile_chip(source, source_id=path.name)
    except ReverieError as exc:
        d = exc.diagnostic
        raise DesignError(f'{plain(d.message, 400)} (line {d.span.start.line}, {d.code})', {'code': d.code, 'message': d.message, 'hint': d.hint, 'line': d.span.start.line}) from None
    if compiled.name.lower() in NOT_NAMES or compiled.name.lower().startswith('sky130'):
        raise SizeError(f'{compiled.name} cannot be the name of a chip: ' + ('the cells of the factory have such names' if compiled.name.lower() not in NOT_NAMES else 'Windows has no files with this name'))
    for name in (*compiled.record['inputs'], *compiled.record['outputs'], *compiled.record['registers']):
        if name.upper() in library.SUPPLIES:
            raise SizeError(f'{name} cannot be the name of a value: the supply of the chip is called {name.upper()}')
    return Chip(source, compiled.record, compiled.name)


def make(it: Chip, say=lambda text: None) -> Chip:
    """Everything from the gates to the finished drawing and its checks."""
    record = it.record
    say('Trying its tests')
    it.trials = meaning.trials(record)
    say('Turning the formulas into gates')
    plain_gates = gates.netlist(record)
    if not plain_gates['cells']:
        raise SizeError('Nothing in this chip needs a gate')
    clock = record['clock'] and record['clock']['name']
    tight = None
    for seed, full in enumerate(FULLS, 1):
        made = json.loads(json.dumps(plain_gates))
        floor = place.place(made, clock, full=full, seed=seed, say=say)
        try:
            router = route.Router(made, floor, say)
            trees = router.run()
        except route.Unroutable as exc:
            tight = exc
            say('The wires do not fit. Trying again with more room')
            continue
        it.made, it.floor, it.grid, it.ports, it.trees = made, floor, router.grid, router.ports, trees
        say('Drawing the layers')
        it.data = gds.write(layout.draw(it.name, made, floor, it.grid, it.trees, it.ports))
        say('Measuring the finished drawing')
        judge(it)
        if it.measured:  # nothing leaves with a fault in it that another arrangement would not have
            break
        say('Something in this arrangement is not right. Trying another one')
    if not it.data:
        raise SizeError(f'The wires of this chip do not fit: {tight}')
    return it


def judge(it: Chip) -> None:
    """What the finished file and the gates in it are worth."""
    record, made = it.record, it.made
    out = it.checks = []
    for t in it.trials:
        out.append({'name': f'Test {t["name"].replace("_", " ")}: {t["says"]}', 'passed': t['passed']})
    same = gates.same(record, made)
    out.append({'name': f'The gates do the same as the source: {same["says"]}', 'passed': same['passed']})
    faults = rules.measure(it.data, it.name)
    out.append({'name': f'The drawing keeps the rules of the process that Mirum measures ({len(rules.METALS) - 1} layers of metal and the contacts between them)' if not faults else
                f'The drawing breaks {len(faults)} rules. The first is {faults[0]["rule"]}: {faults[0]["says"]}, at {faults[0]["at"][0]}, {faults[0]["at"][1]} um', 'passed': not faults})
    broken = rules.connected(it.data, it.name, made, it.floor, place.MARGIN)
    it.measured = not faults and not broken
    nets = len({n for c in made['cells'].values() for n in c['pins'].values()} | set(made['ports'])) + 2
    out.append({'name': f'All {nets} nets hang together, and none touches another' if not broken else f'{len(broken)} faults in the wiring. The first: {broken[0]["says"]}', 'passed': not broken})
    it.speed = s = speed.judge(record, made, it.grid, it.trees)
    it.power = p = speed.power(record, made, s['loads'])
    if s['heavy']:
        it.measured = False
        net, got, most = s['heavy'][0]
        out.append({'name': f'{len(s["heavy"])} cells have more to drive than they can. The first drives {net} with {got * 1000:.3g} fF, and {most * 1000:.3g} fF is the most', 'passed': False})
    if record['clock']:
        hz, most = record['clock']['hz'], 1e9 / s['least']
        out.append({'name': f'It runs at {show(hz, "Hz")}: the slowest way takes {show(s["least"] * 1e-9, "s")}, which allows {show(most, "Hz")}', 'passed': s['slack'] >= 0})
        if s['early'][1]:
            out.append({'name': f'No value reaches a register too early: {show(s["early"][0] * 1e-9, "s")} to spare', 'passed': s['early'][0] >= 0})
    wide, high = it.grid.nx * library.SITE, it.floor.rows * library.ROW + 480
    area = wide * high / 1e6
    for c in record['checks']:
        if c['kind'] == 'area':
            out.append({'name': f'area <= {c["limit"]:g} um2: {area:.4g} um2', 'passed': area <= c['limit']})
        elif c['kind'] == 'power':
            out.append({'name': f'power <= {show(c["limit"], "W")}: {show(p["watts"], "W")}', 'passed': p['watts'] <= c['limit']})
    kinds = Counter(c['cell'] for c in made['cells'].values())
    transistors = sum(sum(1 for line in library.cell(k)['spice'].split('\n')[1:] if line[:1] == 'X') * n for k, n in kinds.items())
    metal = sum(layout.DX if a // it.grid.layer in (0, 2) else layout.DY * ((b - a) // it.grid.nx) for t in it.trees.values() for a, b in t.steps if b - a < it.grid.layer) / 1e6
    it.facts = [['Size', f'{wide / 1000:.1f} x {high / 1000:.1f} um'], ['Cells', f'{len(made["cells"])}, of {len(kinds)} kinds'], ['Transistors', f'{transistors}'],
                ['Registers', f'{sum(1 for c in made["cells"].values() if gates.registers(c))} bits'], ['Wires', f'{metal:.3g} mm on 4 layers of metal'],
                ['Power', f'about {show(p["watts"], "W")} at 1.8 V' + (f' and {show(record["clock"]["hz"], "Hz")}' if record['clock'] else ' and a million changes in a second')]]
    if not record['clock']:
        it.facts.insert(4, ['Delay', show(s['delay'] * 1e-9, 's')])
    it.notes = ['Speed is worked out from the tables of the factory, for its slow corner: 100 °C and 1.6 V. Inputs may change up to a quarter of a period after the clock, and outputs are there a quarter before the next tick.',
                'A factory runs its own rules and asks for more than this drawing has: a frame, pads or a place on a shared chip, filling and a look at antennas. Nothing was ordered or sent.']
    if not it.trials:
        it.notes.insert(0, 'The source has no test, so nobody has checked that it says what you mean.')


# ------------------------------------------------------------------ what is saved

def save(folder: Path, it: Chip) -> list:
    """Puts the files of the chip into the folder: [(name, what it is)]."""
    from . import page
    name = it.name
    top = gds.read(it.data)[name]
    made, record = it.made, it.record
    text = io.StringIO()
    table = csv.writer(text, lineterminator='\n')
    table.writerow(['cell', 'is', 'x (um)', 'y (um)', 'row'])
    for n, (row, site) in sorted(it.floor.cells.items()):
        table.writerow([n, library.PREFIX + made['cells'][n]['cell'], round((site + place.MARGIN) * library.SITE / 1000, 3), round(row * library.ROW / 1000, 3), row])
    notice = (f'{name}.gds and {name}.spice contain cells of the open library {library.load()["library"]}, (c) {library.load()["by"]}.\n'
              'They are licensed under the Apache License, Version 2.0: https://www.apache.org/licenses/LICENSE-2.0\nNothing in them was changed. What is around them is yours.\n')
    files = {f'{name}.gds': (it.data, 'the layout, for the factory'), f'{name}.v': (netfiles.verilog(name, made, record).encode(), 'the gates in Verilog'),
             f'{name}-source.v': (meaning.verilog(record).encode(), 'what it does in Verilog'), f'{name}.spice': (netfiles.spice(name, made, it.floor).encode(), 'every transistor in SPICE'),
             f'{name}.mir': (it.source, 'the source, to change and make again'), 'cells.csv': (text.getvalue().encode(), 'where each cell is'), 'LICENSE-CELLS.txt': (notice.encode(), 'the licence of the cells')}
    for file, (data, _) in files.items():
        (folder / file).write_bytes(data)
    s = it.speed
    report = {'chip': name, 'process': record['process'], 'library': {'name': library.load()['library'], 'sha256': library.sha256()}, 'source_sha256': hashlib.sha256(it.source).hexdigest(),
              'gds_sha256': hashlib.sha256(it.data).hexdigest(), 'checks': it.checks, 'facts': it.facts, 'notes': it.notes, 'tests': it.trials,
              'speed': {k: s[k] for k in ('period', 'slack', 'least', 'skew', 'delay') if k in s}, 'slowest_way': s['way'], 'power': it.power, 'places': len(top.places)}
    (folder / 'chip.json').write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8')
    (folder / 'chip.html').write_text(page.page(it), encoding='utf-8')
    return [('chip.html', 'the page with every layer'), *((f, what) for f, (_, what) in files.items()), ('chip.json', 'all of it for other programs')]


def chip(path: Path, *, root: Path | None = None, screen) -> tuple[Path, bool]:
    """``mirum chip``: (the folder, whether every check passed)."""
    it = make(load(path), screen.progress)
    folder = build._folder((root or build.default_root()).expanduser().resolve(), it.name.replace('_', '-'))
    folder.mkdir(parents=True)
    files = save(folder, it)
    tell(screen, it, folder, files)
    return folder, it.good


def tell(screen, it: Chip, folder: Path, files: list) -> None:
    screen.line(f'\n{screen.bold(it.name.replace("_", " ").capitalize())}')
    for label, value in it.facts:
        screen.line(f'  {label:<12} {value}')
    screen.line('')
    for c in it.checks:
        screen.line(f'  {screen.good("ok") if c["passed"] else screen.bad("no")}  {c["name"]}')
    for n in it.notes:
        screen.line(screen.dim(f'  {n}'))
    screen.line(f'\n{screen.bold("Saved in")} {folder}')
    for name, what in files:
        screen.line(f'  {name:<24} {screen.dim(what)}')
    if bad := [c for c in it.checks if not c['passed']]:
        screen.line(screen.bad(f'\n{len(bad)} of {len(it.checks)} checks did not pass.'))
