"""The cars that Mirum's own search found, one for each season's rules. ``docs/dragsters/race.md`` says how."""
from __future__ import annotations

import json
from pathlib import Path

from ..car import CarSpec

SEASONS = ('2025', '2026', '2027')


def _file(season: str) -> dict:
    return json.loads(Path(__file__).with_name(f'{season}.json').read_text(encoding='utf-8'))


def load(season: str) -> CarSpec:
    return CarSpec.read(_file(season)['car'])


def solved(car: CarSpec) -> dict | None:
    """What a 3D flow solution said of this car, if it is one of these and unchanged."""
    if car.season not in SEASONS:
        return None
    known = _file(car.season)
    return known.get('solved') if CarSpec.read(known['car']) == car else None
