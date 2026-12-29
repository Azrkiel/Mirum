"""Builds a device: chooses its wires, finds their ways, and saves the assembly with the wires in it, a list to cut them by and a page about the wiring."""
from __future__ import annotations

import csv
import io
import json
import shutil
from dataclasses import replace
from pathlib import Path

from .. import assembly, build, preview, solids
from ..assembly import Model
from ..shapes import SizeError, plain, slug
from . import device as devices
from . import wires
from .device import COLORS, Device, Wire

ROUTE_S, BUILD_S = 900, 900
ROUNDS = 3  # a wire that has to be thicker than it was taken for gets its way once more


def load(path: Path, say=lambda text: None) -> Device:
    """The device in a file, with the assembly that it wires from beside it."""
    try:
        source = path.expanduser().resolve().read_bytes()
    except OSError as exc:
        raise SizeError(f'Cannot read {plain(path, 200)}: {exc.strerror}') from None
    compiled = devices.compile_source(source)
    model, notes = body(path.expanduser().resolve(), compiled, say)
    return Device(compiled, model, source, notes)


def body(path: Path, compiled, say) -> tuple[Model, tuple]:
    said = compiled.record['body']
    if said['by'] == 'hash':
        raise SizeError('Name the assembly by its name here, such as use assembly body = desk_fan_body;')
    for folder in (path.parent, path.parent / assembly.PARTS):
        for file in sorted(folder.glob('*.mir'))[:500] if folder.is_dir() else ():
            if file != path and assembly.head(assembly._read(file)) == (said['unit'], said['target']):
                if said['unit'] == 'assembly':
                    return assembly.load(file, say)
                return Model(((said['target'], assembly._read(file)),)), ()
    raise SizeError(f'{path.name} wires the {said["unit"]} {said["target"]}, and there is no design of that name beside it')


def make(path: Path, *, root: Path | None = None, say=lambda text: None, given: dict | None = None, engine=None) -> tuple[Path, dict]:
    """(the finished folder, the result record)."""
    from ..circuits.engine import Engine
    from ..circuits.engine import find as find_engine
    it = load(path, say)
    return finish(it, engine or Engine(find_engine(say)), root=root, say=say, given=given)


def ways(it: Device, there: list, *, root: Path, say) -> list:
    """The wires with their ways, each kept as a STEP file by what is in it: [(wire, the hash of its file)]."""
    stage = build._stage(root)
    try:
        out = stage / 'ways'
        out.mkdir()
        job = {'model': it.model.record(), 'out': str(out), 'routes': [
            {'name': w.name, 'across': wires.across(w.gauge), 'bare': wires.bare(w.gauge), 'ends': [
                {'name': f'{p}.{t}', 'at': list(it.parts[p].terminals[t].at), 'way': it.parts[p].terminals[t].way and list(it.parts[p].terminals[t].way)} for p, t in w.ends]} for w in there]}
        found = {w['name']: w for w in build._work(job, stage=stage, root=root, timeout_s=ROUTE_S, say=say, what='search for the ways of the wires')['wires']}
        done = []
        for w in there:
            f = found[w.name]
            done.append((replace(w, length=f['length'], points=tuple(map(tuple, f['corners'])), beside=f['beside']), solids.keep((out / f['file']).read_bytes())))
        return done
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def finish(it: Device, engine, *, root: Path | None = None, say=lambda text: None, given: dict | None = None) -> tuple[Path, dict]:
    root = (root or build.default_root()).expanduser().resolve()
    say('Working out the currents')
    there, result = it.plan(engine)
    for _ in range(ROUNDS):
        found = ways(it, there, root=root, say=say)
        laid = [w for w, _ in found]
        there, result = it.plan(engine, laid)
        if all(a.gauge == b.gauge for a, b in zip(there, laid)):
            break
        there = [replace(w, points=()) for w in there]
    else:
        there, result = laid, it.simulate(laid, engine)
    model, joined = wired(it, found)
    stem, title = slug(it.name), assembly.label(it.name)
    checks = [{'name': f'All {len(there)} wires have a way, and none bends around less than {_two([wires.across(w.gauge) * 2.5 for w in there])} mm', 'passed': True}, *it.judge(result)]
    notes = [*it.notes, *_typical(it)]
    if not any(c['kind'] == 'wiring' for c in it.record['checks']):
        notes.append('The source does not ask for check wiring; the wiring was checked all the same.')
    total = sum(w.length for w in there)
    facts = [['Wires', f'{len(there)}, together {total / 1000:.3g} m'], ['Supply', ', '.join(f'{p.name} gives {devices.show(abs(result.mean(p.name, p.pins[0])), "A")} at '
              f'{devices.show(abs(result.across(p)), "V")}' for p in it.parts.values() if p.kind in devices.SUPPLIES)]]
    if (left := result.runtime()) < float('inf'):
        facts.append(['Runs for', devices._time(left)])
    job = {'title': title, 'notes': [], 'model': model.record(), 'name': stem, 'shape': stem, 'sizes': [], 'wires': [], 'joined': joined, 'more': {'checks': checks, 'facts': facts, 'notes': notes}}
    folder, made = build.run(job, name=stem, timeout_s=BUILD_S, root=root, say=say, given=given)
    extra = save(folder, it, there, result, title, made['checks'])
    made['files'] = preview.with_files(made['files'], extra)
    preview.add_files(folder / 'view.html', extra)
    return folder, made


def wired(it: Device, found: list) -> tuple[Model, list]:
    """The assembly with every wire in its place, as one more part each, and [(wire, what it ends on, the connector there)] with their names in it."""
    from engineering.language.syntax import CheckDecl, ExportDecl, ImportDecl, JointDecl

    from .. import steps
    from ..placing import _parsed
    model = it.model
    if model.kind(model.root) != 'assembly':
        name = 'thing' if model.root != 'thing' else 'thing_1'
        model = assembly.make_model([f'language mirum "0.5";\nassembly {it.name} {{\n  use part {name} = {model.root};\n  place {model.root} = {name};\n}}\n'.encode(), *(s for _, s in model.units)])
    program = assembly._parse(model.sources[model.root])
    items, taken = list(program.items), {i.name for i in program.items if hasattr(i, 'name')} | set(model.sources)
    names = []
    for w, _ in found:
        name = f'wire_{w.name.lower()}'
        while name in taken:
            name += '_w'
        taken.add(name)
        names.append(name)
    at = next((k for k, i in enumerate(items) if not isinstance(i, ImportDecl)), len(items))
    items[at:at] = [_parsed(f'use part {n}_cut = {n};')[0] for n in names]
    last = next((k for k, i in enumerate(items) if isinstance(i, (JointDecl, CheckDecl, ExportDecl))), len(items))
    items[last:last] = [_parsed(f'place {n} = {n}_cut;')[0] for n in names]
    units = [(n, steps._write(program, items) if n == model.root else s) for n, s in model.units]
    for (w, digest), name in zip(found, names):
        units.append((name, f'language mirum "0.7";\n// color {COLORS[w.color]}\nsolid {name} {{\n  file = sha256:{digest};\n  number = "Wire {w.gauge} AWG, {w.color}, cut {cut(w):.0f} mm";\n}}\n'.encode()))
    at = {p['name']: p['at'][0] if p['at'] else model.root for p in it.record['parts']}
    joined = [[name, at[part], terminal.partition('.')[0]] for (w, _), name in zip(found, names) for part, terminal in w.ends]
    return Model(tuple(units), model.boards), joined


def cut(w: Wire) -> float:
    """How long to cut it: its way and something to spare, up to the next 5 mm."""
    return -(-(w.length + w.spare) // 5) * 5


def _two(values: list) -> str:
    low, high = min(values), max(values)
    return f'{low:.2g}' if high - low < 0.05 else f'{low:.2g} to {high:.2g}'


def _typical(it: Device) -> list:
    out = [f'{p.name}, {devices.small(p.title)}: {devices._and(list(p.typical))}' for p in it.parts.values() if p.typical]
    return [f'These differ from maker to maker, and Mirum took typical values. Check them in the data sheets of what you buy. {"; ".join(out)}.'] if out else []


# ------------------------------------------------------------------ what is saved

def rows(it: Device, there: list, result) -> list:
    """One row for each wire, for the list and the page."""
    end = lambda t: f'{t[0]}.{t[1]}'
    return [{'wire': w.name, 'net': w.net, 'from': end(w.ends[0]), 'to': end(w.ends[1]), 'size': f'{w.gauge} AWG', 'color': w.color, 'cut_mm': int(cut(w)), 'way_mm': round(w.length, 1),
             'amps': result.amps(w.name), 'lost': result.lost_in(w.name), 'warm': wires.warmth(w.gauge, result.amps(w.name), w.beside), 'stands': wires.stands(w.gauge, w.beside),
             'beside': w.beside} for w in there]


def save(folder: Path, it: Device, there: list, result, title: str, checks: list) -> list:
    """Puts the files about the wiring into the folder. (name, what it is) of each."""
    from . import wiring
    listed = rows(it, there, result)
    text = io.StringIO()
    table = csv.writer(text, lineterminator='\n')
    table.writerow(['wire', 'from', 'to', 'size', 'color', 'cut to (mm)', 'cut to (in)', 'strip each end (mm)', 'its way (mm)', 'current (A)'])
    for r in listed:
        table.writerow([r['wire'], r['from'], r['to'], r['size'], r['color'], r['cut_mm'], f'{r["cut_mm"] / 25.4:.1f}', 5, r['way_mm'], f'{r["amps"]:.4g}'])
    (folder / 'wires.csv').write_text(text.getvalue(), encoding='utf-8')
    (folder / 'wiring.html').write_text(wiring.page(title, it, listed, checks), encoding='utf-8')
    (folder / 'circuit.cir').write_text(it.deck(there), encoding='utf-8', newline='\n')
    record = {'device': it.name, 'parts': {p.name: {'is': p.title, 'at': p.where, 'terminals': {n: list(t.at) for n, t in p.terminals.items()}} for p in it.parts.values()},
              'nets': {n: [f'{a}.{b}' for a, b in ends] for n, ends in it.nets.items()},
              'wires': [{**r, 'way': [list(p) for p in w.points]} for r, w in zip(listed, there)], 'checks': checks}
    (folder / 'device.json').write_text(json.dumps(record, indent=1) + '\n', encoding='utf-8')
    into = folder / 'device'  # the source, and the assembly without wires that it is about: what a person changes and builds again
    if it.source:
        into.mkdir()
        (into / f'{slug(it.name)}.mir').write_bytes(it.source)
        for name, data in assembly.files(assembly.compile_model(it.model), slug(it.model.root)).items():
            (into / name).parent.mkdir(parents=True, exist_ok=True)
            (into / name).write_bytes(data)
    return [('wiring.html', 'how it is wired: the diagram, the wires and the checks'), ('wires.csv', 'the wires to cut: from, to, size, color and length'),
            ('circuit.cir', 'the circuit with its wires, for any SPICE'), ('device.json', 'all of it for another program'),
            *([('device/', 'the source of the device, to change and build again')] if it.source else [])]
