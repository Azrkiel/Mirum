"""Build, exercise or benchmark the optional search accelerator from this checkout."""
import hashlib
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'backend/cars/vehicle.rs'
OUTPUT = ROOT / '.vehicle-native'


def build():
    suffix = {'win32': '.dll', 'darwin': '.dylib'}.get(sys.platform, '.so')
    OUTPUT.mkdir(exist_ok=True)
    # Include source identity in the name so a running Windows worker never
    # needs to unload a DLL to allow a different revision to build.
    name = 'vehicle-' + hashlib.sha256(SOURCE.read_bytes()).hexdigest()[:16] + suffix
    lib = OUTPUT / name
    if not lib.is_file():
        from tempfile import TemporaryDirectory
        with TemporaryDirectory(dir=OUTPUT) as folder:
            temp = Path(folder) / name
            subprocess.run(['rustc', '--edition=2021', '-Dwarnings', '-O', '--crate-type=cdylib',
                            str(SOURCE), '-o', str(temp)], check=True)
            temp.replace(lib)
    return lib


def benchmark(path):
    import numpy as np
    from cars import accelerator, search
    from cars.car import NAMES, encode, read

    if accelerator.kernel() is None:
        raise RuntimeError('The benchmark needs the Rust library')
    if path:
        # Use the car definition only, not its historical CFD or grades.
        car = read(json.loads(Path(path).read_text(encoding='utf-8')))
        idea, centre = car.plan, encode(car.v)
    else:
        from tests.made_engines import plan
        idea, centre = plan('w15'), np.full(len(NAMES), 0.5)
    rng = np.random.default_rng(7)
    for case, names in [('different bodies', NAMES), ('same body', search.INSIDE)]:
        rows = np.tile(centre, (8, 1))
        rows[:, [NAMES.index(n) for n in names]] += rng.normal(0, 0.01, (len(rows), len(names)))
        rows = np.clip(rows, 0, 1)
        timings = [[], []]
        scores = [None, None]
        for repeat in range(6):
            for i in (repeat % 2, 1 - repeat % 2):
                start = time.perf_counter()
                scores[i] = search.score_many(idea, rows) if i else np.array([search.score(idea, u) for u in rows])
                if repeat:
                    timings[i].append((time.perf_counter() - start) * 1000)
            np.testing.assert_allclose(*scores, rtol=1e-11, atol=1e-10)
            np.testing.assert_array_equal(*(np.argsort(x, kind='stable') for x in scores))
        if np.any(scores[0] >= 1e5):
            raise RuntimeError('Choose a centre with room for all the parts; early rejection would skew timings')
        scalar, batch = map(statistics.median, timings)
        print(json.dumps(dict(case=case, count=len(rows), scalar_ms=scalar, batch_ms=batch,
                              speedup=scalar / batch, max_abs_error=float(np.max(np.abs(scores[0]-scores[1]))))))


def main():
    args = sys.argv[1:]
    if not args or args[0] not in ('build', 'bench', 'car', 'test'):
        raise SystemExit('Usage: vehicle_scoring.py build | bench [car.json] | car [options] | test')
    lib = build()
    print(lib, flush=True)
    os.environ['MIRUM_VEHICLE_LIB'] = str(lib)
    sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
    if args[0] == 'bench':
        benchmark(args[1] if len(args) > 1 else None)
    elif args[0] == 'car':
        from mirum_terminal.cli import main as cli
        return cli(args)
    elif args[0] == 'test':
        import pytest
        return pytest.main(['-q', str(ROOT / 'backend/tests/test_vehicle_batch.py')])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
