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
            data = {k: x for k, x in data.items() if k != 'solved'} | {'plan': {**data['plan'], 'engine': engine.key}, 'engine': engine.card['engine']}  # another engine can change the skin, and with it the air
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

    def solve(car, fast, short=False):
        say(f'{"Short " if short else ""}3D air, {"top speed" if fast else "track"}')
        with tempfile.TemporaryDirectory() as folder:
            return flow.solve(car, Path(folder) / 'air', fast=fast, cores=cores or os.cpu_count() or 2, **(flow.SORTING if short else flow.SETTLED))
    return solve


def remembered(solve, log: Path | None):
    """``solve`` that also writes every solution down in ``air.jsonl`` beside the log, as the learned air can take it up later (``cars.tools.fit_air fit --log``)."""
    if solve is None or log is None:
        return solve
    from cars.search import lesson

    def both(car, fast, **how):
        found = solve(car, fast, **how)
        x, drag, down, turn, _ = lesson(car, fast, found)
        log.mkdir(parents=True, exist_ok=True)
        with (log / 'air.jsonl').open('a', encoding='utf-8') as file:
            file.write(json.dumps({'x': [round(q, 6) for q in x], 'fast': fast, 'drag': drag, 'down': down, 'turn': turn, 'swing': found.get('swing', 0.0), 'short': bool(how.get('short')), 'from': f'{car.plan.words()} of a search'}) + '\n')
        return found
    return both


def near(paths) -> list:
    """Numbers of cars to begin near: from saved cars, and from the best of every kind in the log of an earlier search."""
    use_backend()
    from cars.car import NAMES, encode, moved
    from cars.car import read as known
    out = []
    for path in paths or ():
        file = path / 'ladder.npz'
        if path.is_dir() and file.is_file():
            import numpy as np
            ranges = json.loads((path / 'ranges.json').read_text(encoding='utf-8')) if (path / 'ranges.json').is_file() else None
            with np.load(file, allow_pickle=False) as arrays:
                out += [moved(arrays[name], ranges) for name in arrays.files if name.endswith(':best') and len(arrays[name]) == len(NAMES)]
        else:
            out.append(encode(known(read(path)).v))
    return out


SLIDES = {'quick': 0, 'normal': 1, 'deep': 2}  # how often the best of every kind goes down its slopes before the 3D air chooses


def search(brief, *, engines: list | None = None, effort: str, seed: int, cores: int | None, air: bool, say, log: Path | None = None, go_on: bool = False, starts=(), lag: bool = False) -> tuple[dict, dict]:
    """(the best car as ``car.json`` has it, what is known of the search: how it went, its finalists, its trade-offs). ``lag``: laps of a hybrid finalist wait for its turbochargers, and it may have motors on their shafts."""
    use_backend()
    from cars.car import NAMES, Built, decode
    from cars.deliver import record
    from cars.search import evolve, lesson, qualify, refine, slide, stiffened
    with _many(cores) as pool:
        try:
            found = evolve(brief, engines=engines, effort=effort, seed=seed, pool=pool, say=say, keep=log, go_on=go_on, library=near(starts) or None)
        except (ValueError, OSError) as exc:
            raise SizeError(str(exc)) from None
        solve, lessons, leaders = remembered(solver(cores, say) if air else None, log), [], [g for g in found['leaders'] if g.value < 1e5]
        if not leaders:
            raise SizeError('No car in which everything has room turned up. Give it more effort (--effort normal)')
        herd = [g for g in found['herd'] if g.value < 1e5]
        for again in range(SLIDES[effort] if solve else min(SLIDES[effort], 1)):
            say('Down the slopes with the best car of every kind, the parked ones too')
            herd = slide(herd, pool=pool, solved=({'extra': tuple(lessons)},) * 2 if lessons else None, count=24 * (1 + SLIDES[effort]), say=say)
            leaders = herd[:len(leaders)]
            if again + 1 < SLIDES[effort] and solve:  # the leaders teach the learned air how cars like them behave, and then every kind goes down its slopes again
                for one in (Built(g.plan, decode(g.numbers)) for g in leaders[:5]):
                    lessons += [lesson(one, fast, solve(one, fast, short=True)) for fast in (False, True)]
        few, sorted_ = qualify(leaders, solve, len(found['finalists']), pool=pool, say=say)
        ladder = found['ladder']
        told = {'designs': {'scored': ladder.log.count, 'to the end': ladder.log.full, 'cannot exist': ladder.log.impossible, 'left early': ladder.log.left}, 'seed': ladder.seed, 'kinds': len(ladder.bag), 'history': found['history'],
                'leaders': [{'plan': r['plan'].words(), 'value': round(r['value'], 2), 'on a harder day': round(r['harder'], 1), 'believed': round(r['believed'], 2), 'goes on': r['goes on']} for r in sorted_],
                'trade-offs': [{'plan': key, 'lap_s': round(float(g[0]), 2), 'to_400_and_back_s': round(float(g[1]), 2), 'kerb_kg': round(float(g[2]), 1), **{n: round(float(x), 5) for n, x in decode(u).items()}} for key, _, g, u in found['front'] if len(u) == len(NAMES)]}
        if solve:
            done = [refine(g, solve, pool=pool, lessons=lessons, say=say, lag=lag, rounds={'quick': 1, 'normal': 2, 'deep': 5}[effort]) for g in few]
            best = min(done, key=lambda d: d['value'])
            return record(Built(best['plan'], decode(best['numbers'])), best['solved']), told
    best = min(few, key=lambda g: g.value)
    if best.value >= 1000:
        raise SizeError('No car that keeps its limits turned up. Give it more effort (--effort normal)')
    say('Finite elements for the tub')
    best = stiffened({'plan': best.plan, 'numbers': best.numbers})
    return record(Built(best['plan'], decode(best['numbers']))), told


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
            trades = history.get('trade-offs')
            if trades:
                saving.table(stage / 'trade-offs.csv', trades)
                files.append(('trade-offs.csv', f'{len(trades)} other cars that keep every limit, by the quick score: none of them is beaten in lap, sprint and weight at once'))
            (stage / 'search.json').write_text(json.dumps({k: x for k, x in history.items() if k != 'trade-offs'}, indent=1), encoding='utf-8')
            files.append(('search.json', 'how the car grew, which others came far, and what became of them'))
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
        if args.go_on and not (args.log and (args.log / 'ladder.json').is_file()):
            raise SizeError('--go-on needs --log with the folder of a search that Mirum kept')
        use_backend()
        from cars import motor
        from cars.search import Brief
        engines = motor.named([engine(path) for path in args.engine or ()])
        screen.line('\nGrowing whole cars from random ones: ' + ('' if engines else 'their engines first, then ') + 'engine, its place, seats, body, wheels, all at once. Press Ctrl+C to stop.')
        data, history = search(Brief(drive=args.drive, fan=args.fan, passenger=args.passenger, **({'race': True, 'straight': True, 'carbon': True, 'tyres': 'both'} if args.race else {})), engines=engines, effort=args.effort, seed=args.seed, cores=args.cores, air=not args.no_air, say=screen.progress, log=args.log, go_on=args.go_on, starts=args.near, lag=args.lag)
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
