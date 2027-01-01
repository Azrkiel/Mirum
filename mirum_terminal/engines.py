"""``mirum engine``: lets Mirum grow a car engine from random ones, or judges one that somebody changed, on all of this computer's cores. See docs/engines/engine.md."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
from pathlib import Path

from . import build, use_backend
from .shapes import SizeError

THREADS = ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS')


@contextlib.contextmanager
def _many(cores: int | None):
    """A process for each core, each with Mirum's design code at hand and one thread of its own."""
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    count = os.cpu_count() or 2
    before = {k: os.environ.get(k) for k in THREADS}
    os.environ.update({k: '1' for k in THREADS})
    try:
        with ProcessPoolExecutor(cores or max(1, count - (1 if count > 2 else 0)), mp_context=multiprocessing.get_context('spawn'), initializer=use_backend) as pool:
            try:
                yield pool
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)
                raise
    finally:
        for key, value in before.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)


def read(path: Path) -> dict:
    """The engine in an ``engine.json``, or in the folder that has one."""
    file = path / 'engine.json' if path.is_dir() else path
    try:
        data = json.loads(file.read_text(encoding='utf-8'))
        use_backend()
        from engines import engine
        engine.read(data)
        return data
    except OSError as exc:
        raise SizeError(f'{file} cannot be read: {exc.strerror}') from None
    except (ValueError, TypeError, AttributeError) as exc:
        raise SizeError(f'{file}: {exc}' if str(exc) and not isinstance(exc, json.JSONDecodeError) else f'{file} is not an engine that Mirum saved') from None


def weights(text: str | None) -> tuple:
    """``weight=40,life=30`` as the brief has it."""
    from engines.engine import YARD, Brief
    if not text:
        return ()
    try:
        pairs = tuple((k.strip(), float(x)) for k, x in (part.split('=') for part in text.split(',')))
        if not all(0 <= x < 1e6 for _, x in pairs) or len({k for k, _ in pairs}) < len(pairs):
            raise ValueError
        Brief(weights=pairs).mix  # noqa: B018 - it looks at the names
    except ValueError:
        raise SizeError(f'--weights: like weight=40,life=30, with any of {", ".join(YARD)}, each once, 0 or more and not all 0') from None
    return pairs


def brief(args, engines: int | None = None):
    use_backend()
    from engines.engine import Brief
    if not 20 <= args.power < args.most <= 5000:
        raise SizeError('--power and --most: kW, from 20 to 5000, and --most the larger')
    return Brief(power=args.power * 1e3, most=args.most * 1e3, fuel=args.fuel, air=args.air, engines=engines or (0 if args.engines == 'any' else int(args.engines)), goal=args.goal, weights=weights(args.weights), duty=args.duty)


def search(wanted, *, effort: str, seed: int, cores: int | None, say, log: Path | None = None, go_on: bool = False) -> dict:
    use_backend()
    from engines.search import evolve
    with _many(cores) as pool:
        try:
            found = evolve(wanted, effort=effort, seed=seed, pool=pool, say=say, keep=log, go_on=go_on)
        except (ValueError, OSError) as exc:
            raise SizeError(str(exc)) from None
    if not found['finalists'][0]['bad'] <= 0.05:
        raise SizeError('No engine that keeps to the limits turned up. Give it more effort (--effort deep), or ask for less power')
    return found


def deliver(data: dict, wanted, *, tune: Path | None, solids: bool, root: Path | None, say, history=()) -> tuple[Path, dict]:
    """Proves one engine and saves everything about it. Returns the folder and the report."""
    use_backend()
    import dataclasses

    from engines import control, engine, prove
    from engines import deliver as saving
    v, q, turbo, fuel = engine.read(data)
    from engines import life
    duty = data.get('duty', wanted.duty)
    if duty not in life.DUTIES:
        raise SizeError(f'duty: one of {", ".join(life.DUTIES)}')
    wanted = dataclasses.replace(wanted, duty=duty, engines=max(1, int(data.get('engines', 1))), fuel=data['fuel'], grade=data.get('grade', wanted.grade))
    maps = None
    if tune:
        try:
            maps = control.Tune.read(tune.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise SizeError(f'{tune}: {exc}') from None
    proof = prove.prove(v, q, turbo, wanted, fuel, tune=maps, say=say)
    say('Running the ignition circuit')
    from .circuits.engine import CircuitError, Engine, find
    try:
        proof['checks'] += control.check_coil(Engine(find(say)).run, rpm=float(proof['found']['rpm'][0]), two_stroke=q.two_stroke)
    except CircuitError as exc:
        proof['checks'].append({'name': 'The ignition circuit can be simulated', 'passed': False, 'says': str(exc)})
    root = (root or build.default_root()).expanduser().resolve()
    stage = build._stage(root)
    try:
        files = []
        if solids:
            say('Building the moving parts as solids')
            from engines import scene
            from engines import solids as shapes
            _, more = shapes.write(scene.scene(q, proof['found']), stage / 'moving-parts.step')
            proof['checks'] += more
            files.append(('moving-parts.step', 'crankshaft, rods, pistons and bores as solids'))
        say('Trying other maps')
        files = saving.write(proof, v, q, turbo, wanted, fuel, stage) + files
        if history:
            (stage / 'search.json').write_text('[\n' + ',\n'.join(json.dumps(round_) for round_ in history) + '\n]\n', encoding='utf-8')
            files.append(('search.json', 'how the engine grew, generation by generation'))
        folder = build._folder(root, 'engine')
        stage.rename(folder)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return folder, {'title': saving.words(q, turbo, wanted.engines), 'facts': saving.facts(proof, v, q, wanted), 'checks': proof['checks'], 'files': files, 'note': saving.NOTE}


def engine(screen, args) -> tuple[Path, bool]:
    """The command. (the folder, whether every check passed)."""
    history = ()
    if args.engine:
        data, wanted = read(args.engine), brief(args, 1)
    else:
        if args.go_on and not (args.log and (args.log / 'ladder.json').is_file()):
            raise SizeError('--go-on needs --log with the folder of a search that Mirum kept')
        wanted = brief(args)
        from engines.deliver import aim
        screen.line(f'\nGrowing engines from random ones, for {aim(wanted)}, {args.power:g} to {args.most:g} kW. Press Ctrl+C to stop.')
        found = search(wanted, effort=args.effort, seed=args.seed, cores=args.cores, say=screen.progress, log=args.log, go_on=args.go_on)
        screen.line('\nThe finalists, by the slow method:')
        for f in found['finalists']:
            screen.line(f'  {f["idea"].words()}: ' + ('' if f.get('score') is None else f'score {f["score"]:.0f}, ') + f'{f["per_kg"] / 1e3:.2f} kW per kg, {f["power"] / 1e3:.0f} kW' + ('' if f['bad'] <= 0.02 else ', misses a limit: ' + ', '.join(f['misses'])))
        best = next((f for f in found['finalists'] if f['bad'] <= 0.02), found['finalists'][0])
        from engines import engine as judging
        idea = best['idea']
        data = {**judging.record(judging.decode(best['numbers'], idea.layout, wanted, idea.turbo), 0, idea.layout, idea.turbo, wanted, idea.fuel), 'engines': idea.engines}
        history = found['history']
    folder, told = deliver(data, wanted, tune=args.tune, solids=not args.no_solid, root=args.out, say=screen.progress, history=history)
    screen.settle()
    screen.line(f'\n{screen.bold(told["title"])}')
    for name, value in told['facts']:
        screen.line(f'  {name:36s} {value}')
    failed = [c for c in told['checks'] if not c['passed']]
    screen.line(f'\n  {len(told["checks"]) - len(failed)} of {len(told["checks"])} checks passed')
    for c in failed:
        screen.line(screen.bad(f'  no  {c["name"]}{": " + c["says"] if c["says"] else ""}'))
    screen.line(f'\n  {screen.dim(told["note"])}')
    screen.line(f'\n{screen.bold("Saved in")} {folder}')
    for name, what in told['files']:
        screen.line(f'  {name}  {screen.dim(what)}')
    return folder, not failed
