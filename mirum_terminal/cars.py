"""``mirum car``: lets Mirum grow a whole car from random ones, or judges one that somebody changed, and builds it part by part. See docs/cars/car.md."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from . import build, use_backend
from .engines import _many
from .shapes import SizeError


def read(path: Path, engine=None) -> dict:
    """The car in a ``car.json``, or in the folder that has one; with another ``engine`` where one is given."""
    file = path / 'car.json' if path.is_dir() else path
    try:
        data = json.loads(file.read_text(encoding='utf-8'))
        if engine:
            data = {k: x for k, x in data.items() if k not in ('solved', 'air_binding')} | {'plan': {**data['plan'], 'engine': engine.key}, 'engine': engine.card['engine']}  # another engine can change the skin, and with it the air
        if 'plan' in data and 'engine' not in data:
            raise SizeError(f'{file} names its engine, but its numbers are not in it. Give the engine too: --engine engine.json')
        use_backend()
        from cars.car import read as known
        known(data)
        return data
    except OSError as exc:
        raise SizeError(f'{file} cannot be read: {exc.strerror}') from None
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        raise SizeError(f'{file}: {exc}' if str(exc) and not isinstance(exc, json.JSONDecodeError) else f'{file} is not a car that Mirum saved') from None


def engine(path: Path):
    """The engine in an ``engine.json``, or in the folder that has one, proved and ready for a car."""
    file = path / 'engine.json' if path.is_dir() else path
    use_backend()
    from cars.motor import known
    try:
        return known(json.loads(file.read_text(encoding='utf-8')))
    except OSError as exc:
        raise SizeError(f'{file} cannot be read: {exc.strerror}') from None
    except (ValueError, TypeError, AttributeError) as exc:
        raise SizeError(f'{file}: {exc}' if not isinstance(exc, json.JSONDecodeError) else f'{file} is not an engine that Mirum saved') from None


def solver(cores: int | None, say):
    """The 3D air of ``cars.flow``, or None on a computer without OpenFOAM."""
    use_backend()
    import os
    import tempfile
    if not shutil.which('simpleFoam'):
        return None
    from cars import flow

    def solve(car, fast):
        say(f'3D air, {"top speed" if fast else "track"}')
        with tempfile.TemporaryDirectory() as folder:
            return flow.solve(car, Path(folder) / 'air', fast=fast, cores=cores or os.cpu_count() or 2, **flow.SETTLED)
    return solve


def search(brief, *, engines: list | None = None, effort: str, seed: int, cores: int | None, air: bool, say) -> tuple[dict, list]:
    """(the best car as ``car.json`` has it, how the herd grew)."""
    use_backend()
    from cars.car import Built, decode
    from cars.deliver import record
    from cars.search import evolve, refine, stiffened
    with _many(cores) as pool:
        try:
            found = evolve(brief, engines=engines, effort=effort, seed=seed, pool=pool, say=say)
        except ValueError as exc:
            raise SizeError(str(exc)) from None
        few, solve = found['finalists'], solver(cores, say) if air else None
        if solve:
            done = [refine(g, solve, pool=pool, say=say, rounds={'quick': 1, 'normal': 2, 'deep': 4}[effort]) for g in few]
            best = min(done, key=lambda d: d['value'])
            return record(Built(best['plan'], decode(best['numbers'])), best['solved']), found['history']
    if few[0].value >= 1000:
        raise SizeError('No car in which everything has room turned up. Give it more effort (--effort normal)')
    say('Finite elements for the tub')
    best = stiffened({'plan': few[0].plan, 'numbers': few[0].numbers})
    return record(Built(best['plan'], decode(best['numbers']))), found['history']


def deliver(data: dict, *, solids: bool, root: Path | None, say, history=(), air=None) -> tuple[Path, dict]:
    """Proves one car, builds its parts and saves everything about it. Returns the folder and the report."""
    use_backend()
    from cars import deliver as saving
    from cars import prove
    from .circuits.engine import CircuitError, Engine, find
    try:
        circuit = Engine(find(say)).run
    except CircuitError as exc:
        circuit, trouble = None, str(exc)
    proof = prove.prove(data, circuit=circuit, solver=air, say=say)
    if circuit is None:
        proof['checks'].append({'name': 'The wiring can be simulated', 'passed': False, 'says': trouble})
    root = (root or build.default_root()).expanduser().resolve()
    stage = build._stage(root)
    try:
        drawn = None
        more = []
        if solids:
            from cars.solids_inside import whole
            parts, drawn = whole(proof['car'], proof['detail'], say=say)
            say('Checking what touches what')
            from cars.fits import checks, write
            proof['checks'] += checks(proof['car'], parts, drawn)
            write(parts, stage / 'car.step')
            from cars import listing
            listed = listing.rows(parts)
            saving.table(stage / 'parts.csv', listed)
            (stage / 'parts.md').write_text(listing.text(listed), encoding='utf-8')
            more = [('parts.md', f'every part that is drawn, down to piston rings and fuses: {len(parts)} parts of {len(listed)} kinds, and what a real car has beside that'), ('parts.csv', 'the same as a table'), ('car.step', f'all {len(parts)} parts as solids, each with its name'), ('view.html', 'the car in 3D: turn it, hide its shell, pull it apart')]
            view(proof, parts, stage / 'view.html')
        files = saving.write(proof, stage) + more
        (stage / 'scorecard.md').write_text(saving.scorecard(proof, drawn), encoding='utf-8')
        if history:
            (stage / 'search.json').write_text(json.dumps(history, indent=1), encoding='utf-8')
            files.append(('search.json', 'how the car grew, generation by generation'))
        folder = build._folder(root, 'car')
        stage.rename(folder)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return folder, {'title': saving.words(proof['car']), 'facts': saving.facts(proof), 'checks': proof['checks'], 'files': files, 'note': saving.NOTE}


def view(proof: dict, parts: list, path: Path) -> None:
    """The page with the car in 3D."""
    import numpy as np
    from cars import deliver as saving

    from . import preview
    meshes, placed, colors = [], [], []
    for name, shape, colour in parts:
        big = max(shape.BoundingBox().DiagonalLength, 1.0)
        points, faces = shape.tessellate(0.4, 0.10) if colour in ('paint', 'glass', 'lens') else shape.tessellate(min(max(big * 0.0012, 0.08), 1.2), 0.35)  # a skin shows every facet
        if not faces:
            continue
        meshes.append((name, np.array([(p.x, p.y, p.z) for p in points], np.float32), np.array(faces, np.uint32)))
        colors.append(saving.COLORS.get(colour))
        placed.append({'name': name, 'mesh': len(meshes) - 1, 'group': saving.group(name, colour), 'place': [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]})
    preview.write_view(path, saving.words(proof['car']), meshes, facts=saving.facts(proof), checks=[{'name': c['name'], 'passed': bool(c['passed']), 'detail': str(c['says'])} for c in proof['checks']], notes=[saving.NOTE], placed=placed, colors=colors, simplified=True)


def car(screen, args) -> tuple[Path, bool]:
    """The command. (the folder, whether every check passed)."""
    history, air = (), None
    if args.car:
        if len(args.engine or ()) > 1:
            raise SizeError('A car that you give takes one engine, not several')
        data = read(args.car, engine(args.engine[0]) if args.engine else None)
        if args.air:
            air = solver(args.cores, screen.progress)
            if air is None:
                raise SizeError('--air needs OpenFOAM (the command simpleFoam), which is not on this computer')
    else:
        use_backend()
        from cars import motor
        from cars.search import Brief
        engines = motor.named([engine(path) for path in args.engine or ()])
        screen.line('\nGrowing whole cars from random ones: ' + ('' if engines else 'their engines first, then ') + 'engine, its place, seats, body, wheels, all at once. Press Ctrl+C to stop.')
        data, history = search(Brief(drive=args.drive, fan=args.fan), engines=engines, effort=args.effort, seed=args.seed, cores=args.cores, air=not args.no_air, say=screen.progress)
    folder, told = deliver(data, solids=not args.no_solid, root=args.out, say=screen.progress, history=history, air=air)
    screen.settle()
    screen.line(f'\n{screen.bold(told["title"])}')
    for name, value in told['facts']:
        screen.line(f'  {name:62s} {value}')
    failed = [c for c in told['checks'] if not c['passed']]
    screen.line(f'\n  {len(told["checks"]) - len(failed)} of {len(told["checks"])} checks passed')
    for c in failed:
        screen.line(screen.bad(f'  no  {c["name"]}{": " + c["says"] if c["says"] else ""}'))
    screen.line(f'\n  {screen.dim(told["note"])}')
    screen.line(f'\n{screen.bold("Saved in")} {folder}')
    for name, what in told['files']:
        screen.line(f'  {name}  {screen.dim(what)}')
    return folder, not failed
