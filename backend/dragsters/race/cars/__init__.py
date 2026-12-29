"""The cars that Mirum's own search found, one for each season's rules. ``docs/dragsters/race.md`` says how."""
from __future__ import annotations

import json
from pathlib import Path

from ..car import CarSpec

SEASONS = ('2025', '2026', '2027')


def load(season: str) -> CarSpec:
    return CarSpec.read(json.loads(Path(__file__).with_name(f'{season}.json').read_text(encoding='utf-8'))['car'])
