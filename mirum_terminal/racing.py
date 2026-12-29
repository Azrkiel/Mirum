"""``mirum race``: lets Mirum search for the fastest CO2 car that a season's rules allow, on all of this computer's cores."""
from __future__ import annotations

import json
import os
import queue
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import build, use_backend
from .shapes import SizeError

THREADS = ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS')


def _hunt(season: str, front: bool, rear: bool, seed: int, minutes: float, start, box) -> dict:
    use_backend()
    from dragsters.race.search import Layout, hunt

    def tell(round_, tried, value):
        if round_ % 10 == 0:
            box.put((front, rear, seed, tried, value))
    return hunt(Layout(season, front, rear), seed, minutes=minutes, start=start, tell=tell)


def search(season: str, minutes: float, *, cores: int | None = None, seed: int = 1, say=lambda text: None) -> list[dict]:
    """Every search's record, the fastest car first. Half the time goes to all wheel layouts from random cars, half to the best of them."""
    use_backend()
    import multiprocessing
    from dragsters.race.search import layouts
    cores = cores or max(1, (os.cpu_count() or 2) - (1 if (os.cpu_count() or 2) > 4 else 0))
    before = {k: os.environ.get(k) for k in THREADS}
    os.environ.update({k: '1' for k in THREADS})  # one search per core is faster than many threads that wait for each other
    try:
        ways = multiprocessing.get_context('spawn')
        with ways.Manager() as manager, ProcessPoolExecutor(cores, mp_context=ways) as pool:
            box, done, seen = manager.Queue(), [], {}

            def go(jobs):
                running = [pool.submit(_hunt, *job, box) for job in jobs]
                while running:
                    try:
                        front, rear, number, tried, value = box.get(timeout=1.0)
                        seen[front, rear, number] = max(seen.get((front, rear, number), (0, 0)), (tried, value))
                        legal = [v for _, v in seen.values() if v < 2.5]
                        say(f'{sum(t for t, _ in seen.values()):,} cars tried' + (f', best so far {min(legal):.3f} s' if legal else ', none legal yet'))
                    except queue.Empty:
                        pass
                    for one in [r for r in running if r.done()]:
                        done.append(one.result())
                        seen[(*done[-1]['layout'][1:], done[-1]['seed'])] = (done[-1]['tried'], done[-1]['value'])
                        running.remove(one)
            every = layouts(season)
            rounds = max(1, -(-len(every) // cores))
            go([(season, q.front_inside, q.rear_inside, seed + k, minutes / 2 / rounds, None) for k, q in enumerate(every)])
            legal = sorted((d for d in done if d['car']), key=lambda d: d['value'])
            if not legal:
                raise SizeError('No car that keeps to the rules turned up in this time. Give it more minutes.')
            go([(season, *legal[k % min(2, len(legal))]['layout'][1:], seed + 100 + k, minutes / 2, legal[k % min(2, len(legal))]['u']) for k in range(cores)])
    finally:
        for key, value in before.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
    return sorted((d for d in done if d['car']), key=lambda d: d['value'])


def read(path: Path) -> dict:
    """The car in a ``race-car.json``, or in the folder that has one."""
    path = path / 'race-car.json' if path.is_dir() else path
    try:
        record = json.loads(path.read_text(encoding='utf-8'))['car']
        use_backend()
        from dragsters.race.car import CarSpec
        CarSpec.read(record).sizes()
        return record
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SizeError(f'{path} is not a race car that Mirum saved ({type(exc).__name__})') from None


def make(record: dict, *, root: Path | None, beat: float | None, say) -> tuple[Path, dict]:
    return build.run({'title': 'CO2 race car', 'race': record, 'beat': beat, 'sizes': [['Rules of the season', record['season']]]}, name='race-car', timeout_s=600, root=root, say=say)




def make_best(found: list[dict], *, root: Path | None, beat: float | None, say, line) -> tuple[Path, dict]:
    """The fastest car of a search that also passes every check on its finished solids. A long search is not lost over its first car."""
    for k, one in enumerate(found):
        try:
            return make(one['car'], root=root, beat=beat, say=say)
        except build.BuildError as exc:
            if k == len(found) - 1:
                raise
            line(f'\n  The car with {one["value"]:.3f} s was refused. {exc}\n  Making the next one instead.')
    raise SizeError('No car to make')
