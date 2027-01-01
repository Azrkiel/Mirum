"""What a search leaves behind: every design that it ever scored, winner or loser, and the trade-offs between those that keep every limit.

Nothing is dropped without a trace. A design that was left before its last check is in here with its numbers, the check at which it was left and the floor under its score, so ``unfinished`` finds it and the search's own problem can finish it later."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

STEPS = 65535  # every number of a design is kept as one of so many steps between 0 and 1
PART = 25000  # designs in a file
WORST = 3  # limits that are named for each design, the most missed first


@dataclass
class Scored:
    """What a problem says about some points of one kind: values (a floor for those that were left early), the check after which each was left, misses by limit, and for those that keep every limit their goals."""
    values: np.ndarray
    stages: np.ndarray
    misses: list  # {limit: miss} for every point
    goals: list  # or None for every point


@dataclass
class Batch:
    """A generation, packed small so that it can travel between processes."""
    island: int
    numbers: np.ndarray
    values: np.ndarray
    stages: np.ndarray
    missed: np.ndarray  # (points, WORST) into names
    by: np.ndarray
    names: list

    @classmethod
    def of(cls, island: int, points, scored: Scored) -> Batch:
        n, names = len(points), []
        missed, by = np.zeros((n, WORST), np.uint8), np.zeros((n, WORST), np.float32)
        for k, miss in enumerate(scored.misses):
            worst = sorted(((m if np.isfinite(m) else 99.0, name) for name, m in miss.items() if not m <= 1e-6), reverse=True)[:WORST]
            for j, (m, name) in enumerate(worst):
                if name not in names:
                    names.append(name)
                missed[k, j], by[k, j] = names.index(name) + 1, m
        return cls(island, np.round(np.clip(np.asarray(points, float), 0, 1) * STEPS).astype(np.uint16), np.asarray(scored.values, np.float64), np.asarray(scored.stages, np.uint8), missed, by, names)


@dataclass
class Log:
    """Every design of a search. With a ``folder`` the designs go to disk part by part as the search runs; without one only the counts stay."""
    folder: Path | None = None
    checks: int = 1  # how many a design passes through when nothing leaves it
    count: int = 0
    full: int = 0  # worked out to the end
    impossible: int = 0  # ended because no such design can exist
    left: int = 0  # left early because their floor was above the better half of their generation
    _rows: list = field(default_factory=list)
    _names: dict = field(default_factory=dict)
    _held: int = 0
    _parts: int = 0

    def __post_init__(self):
        if self.folder is not None:
            self.folder = Path(self.folder)
            self.folder.mkdir(parents=True, exist_ok=True)
            self._parts = len(list(self.folder.glob('designs-*.npz')))
            if (self.folder / 'limits.json').is_file():
                self._names = {name: k + 1 for k, name in enumerate(json.loads((self.folder / 'limits.json').read_text(encoding='utf-8')))}

    def add(self, batch: Batch, impossible: float = 1e5) -> None:
        n, done = len(batch.values), batch.stages >= self.checks
        none = ~done & (batch.values >= impossible)
        self.count, self.full, self.impossible, self.left = self.count + n, self.full + int(done.sum()), self.impossible + int(none.sum()), self.left + int((~done & ~none).sum())
        if self.folder is None:
            return
        number = np.array([0] + [self._names.setdefault(name, len(self._names) + 1) for name in batch.names], np.uint8)
        self._rows.append((np.full(n, batch.island, np.uint32), batch.numbers, batch.values, batch.stages, number[batch.missed], batch.by))
        self._held += n
        if self._held >= PART:
            self.save()

    def save(self) -> None:
        """Whatever is not on disk yet."""
        if self.folder is None or not self._rows:
            return
        wide = max(r[1].shape[1] for r in self._rows)
        rows = [np.concatenate([np.pad(r[k], ((0, 0), (0, wide - r[k].shape[1]))) if k == 1 else r[k] for r in self._rows]) for k in range(6)]
        self._parts += 1
        np.savez_compressed(self.folder / f'designs-{self._parts:04d}.npz', **dict(zip(('island', 'numbers', 'value', 'stage', 'missed', 'by'), rows)))
        (self.folder / 'limits.json').write_text(json.dumps(list(self._names), indent=1), encoding='utf-8')
        self._rows, self._held = [], 0


def read(folder: Path) -> dict:
    """Every design in a folder: island, numbers (0 to 1), value, stage, missed (names), by."""
    parts = []
    for path in sorted(Path(folder).glob('designs-*.npz')):
        with np.load(path, allow_pickle=False) as part:
            parts.append({k: part[k] for k in part.files})
    if not parts:
        raise ValueError(f'{folder} has no designs in it')
    wide = max(p['numbers'].shape[1] for p in parts)
    out = {k: np.concatenate([np.pad(p[k], ((0, 0), (0, wide - p[k].shape[1]))) if k == 'numbers' else p[k] for p in parts]) for k in parts[0]}
    names = np.array(['', *json.loads((Path(folder) / 'limits.json').read_text(encoding='utf-8'))])
    return {**out, 'numbers': out['numbers'] / STEPS, 'missed': names[out['missed']]}


def unfinished(designs: dict, *, checks: int, below: float = np.inf, impossible: float = 1e5) -> np.ndarray:
    """Which designs were left before their last check though they can exist, the most promising first. ``below``: only those whose floor is under this value."""
    here = np.flatnonzero((designs['stage'] < checks) & (designs['value'] < min(below, impossible)))
    return here[np.argsort(designs['value'][here], kind='stable')]


class Front:
    """The designs that keep every limit and that no other one of their kind beats in everything. All goals are written so that less is better."""

    def __init__(self):
        self.kinds = {}

    def add(self, key: str, family, goals, numbers) -> None:
        row = self.kinds.setdefault(key, (family, []))[1]
        g = np.asarray(goals, float)
        if any(np.all(h <= g) for h, _ in row):
            return
        row[:] = [(h, w) for h, w in row if not np.all(g <= h)] + [(g, np.array(numbers, float))]

    def rows(self) -> list:
        """(kind, family, goals, numbers) of what is left when all kinds are held against each other, sorted by the first goal."""
        rows = [(key, family, g, u) for key, (family, row) in self.kinds.items() for g, u in row]
        return sorted((r for r in rows if not any(np.all(o[2] <= r[2]) and np.any(o[2] < r[2]) for o in rows)), key=lambda r: tuple(r[2]))
