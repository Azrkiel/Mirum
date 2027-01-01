"""``mirum race``: lets Mirum search for the fastest CO2 car that a season's rules allow, on all of this computer's cores."""
from __future__ import annotations

import json
from pathlib import Path

from . import build, use_backend
from .engines import _many
from .shapes import SizeError


def search(season: str, minutes: float, *, cores: int | None = None, seed: int = 1, say=lambda text: None, log: Path | None = None) -> list[dict]:
    """The record of every start that ended with a legal car, the fastest first."""
    use_backend()
    from dragsters.race.search import search as race
    with _many(cores) as pool:
        found = race(season, minutes=minutes, seed=seed, pool=pool, say=say, keep=log)['cars']
    if not found:
        raise SizeError('No car that keeps to the rules turned up in this time. Give it more minutes.')
    return found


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
