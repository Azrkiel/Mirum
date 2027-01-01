"""Teaches the quick estimate what 3D air does to car bodies.

    python -m cars.tools.fit_air solve 40 --seed 5 --cores 4   # 40 random cars that hold together, solved by OpenFOAM, added to the cases
    python -m cars.tools.fit_air fit                           # learns from every case and writes ../fitted.json
    python -m cars.tools.fit_air fit --log FOLDER              # adds what a search solved (mirum car --log FOLDER) to the cases, then learns
    python -m cars.tools.fit_air fit --walled                  # the same for cars with a fan, skirts and a wall under the nose: cases-walled.jsonl and ../fitted-walled.json

``cases.jsonl`` beside this file holds one line for each solution: the traits of the shape, the setting, and drag, downforce and its moment in m2."""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import numpy as np

CASES = Path(__file__).with_name('cases.jsonl')
WALLED = Path(__file__).with_name('cases-walled.jsonl')


def fits_together(seed: int, engines: list, walled=False):
    """A random car whose parts have room in it: (car, what is still missed)."""
    from engines.evolve import Evolution

    from ..car import NAMES, Built, decode
    from ..judge import places, weighs
    from ..search import Brief, random_plan
    rng = np.random.default_rng(1000 + seed)
    np.seterr(all='ignore')
    plan = random_plan(rng, Brief(race=True, fan='yes') if walled else Brief(), engines)

    def bad(u):
        try:
            car = Built(plan, decode(u))
            return sum(min(max(m, 0), 3) for m in {**places(car), **weighs(car)}.values())
        except (ValueError, FloatingPointError, np.linalg.LinAlgError):
            return 99.0
    first = rng.random((16, len(NAMES)))
    walk = Evolution(first[int(np.argmin([bad(u) for u in first]))], sigma=0.22, many=12, seed=seed)
    for _ in range(40):
        walk.tell(np.array([bad(u) for u in walk.ask()]))
        if walk.value < 0.25:
            break
    return Built(plan, decode(walk.best)), walk.value


def case(car, fast: bool, *, cores=4, origin='random') -> dict:
    from ..flow import ROUGH, solve
    from ..air import walled
    from ..learned import shut_traits, traits
    with tempfile.TemporaryDirectory() as folder:
        found = solve(car, Path(folder) / 'run', fast=fast, cores=cores, **ROUGH)
    return {'x': (shut_traits(car) if walled(car, fast) else traits(car, fast)).round(6).tolist(), 'fast': fast, 'drag': found['drag'], 'down': found['down'], 'turn': found['turn'], 'swing': found['swing'], 'from': origin}


def read_cases(path=CASES) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


CALM = 0.06  # m2 by which a solution still swings at its end; those that swing more have not settled, and nothing is learned from them


def learn(cases: list[dict]) -> dict:
    from ..learned import GIVES, SHUT, TRAITS, fit
    cases = [c for c in cases if c['swing'] < CALM]
    x = np.array([c['x'] for c in cases], float)
    models = {name: fit(x, np.array([c[name] for c in cases], float)) for name in GIVES}
    return {'traits': [*TRAITS, *SHUT][:x.shape[1]], 'cases': len(cases), 'x': x.tolist(), 'models': models}


def kept(log: Path, walled: bool) -> list[dict]:
    """What a search solved in 3D, from ``air.jsonl`` in the folder of its log: the settings with skirts and a wall, or the others. A solution that is among the cases already is left out."""
    from ..learned import SHUT, TRAITS
    long = len(TRAITS) + (len(SHUT) if walled else 0)
    old = {(tuple(c['x']), c['fast'], round(c['drag'], 4)) for c in read_cases(WALLED if walled else CASES)}
    return [c for c in read_cases(log / 'air.jsonl') if len(c['x']) == long and (tuple(c['x']), c['fast'], round(c['drag'], 4)) not in old]


def main():
    ask = argparse.ArgumentParser(description=__doc__)
    ask.add_argument('what', choices=('solve', 'fit'))
    ask.add_argument('count', type=int, nargs='?', default=10)
    ask.add_argument('--seed', type=int, default=0)
    ask.add_argument('--cores', type=int, default=4)
    ask.add_argument('--walled', action='store_true')
    ask.add_argument('--log', type=Path, metavar='FOLDER')
    q = ask.parse_args()
    file = WALLED if q.walled else CASES
    if q.what == 'solve':
        from concurrent.futures import ProcessPoolExecutor

        from ..motor import grow
        with ProcessPoolExecutor(q.cores) as pool:
            engines = grow(effort='quick', seed=q.seed, pool=pool, say=print)
        for seed in range(q.seed, q.seed + q.count):
            car, _ = fits_together(seed, engines, q.walled)
            row = case(car, bool(seed % 2) and not q.walled, cores=q.cores)
            with file.open('a', encoding='utf-8') as f:
                f.write(json.dumps(row) + '\n')
            print(seed, {k: round(row[k], 3) for k in ('drag', 'down', 'turn')}, flush=True)
    else:
        from ..learned import FILE
        from ..learned import WALLED as OTHER
        if q.log:
            with file.open('a', encoding='utf-8') as f:
                f.writelines(json.dumps(c) + '\n' for c in kept(q.log, q.walled))
        data = learn(read_cases(file))
        (OTHER if q.walled else FILE).write_text(json.dumps(data) + '\n', encoding='utf-8')
        print({k: (round(m['missed'], 3), round(m['knew'], 2)) for k, m in data['models'].items()}, data['cases'], 'cases')


if __name__ == '__main__':
    main()
