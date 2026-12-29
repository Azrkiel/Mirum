"""An evolution strategy for engines: CMA-ES (Hansen 2016, the standard settings) that scores a whole generation at once."""
from __future__ import annotations

import numpy as np


class Evolution:
    """Ask for a generation of points of the unit cube, tell their values (smaller is better), again and again."""

    def __init__(self, start: np.ndarray, *, sigma: float = 0.2, many: int | None = None, seed: int = 0):
        self.n = n = len(start)
        self.many = many or 4 + int(3 * np.log(n))
        self.rng = np.random.default_rng(seed)
        keep = self.many // 2
        w = np.log(keep + 0.5) - np.log(np.arange(1, keep + 1))
        self.w = w / w.sum()
        self.mu = mu = 1 / (self.w**2).sum()
        self.cs, self.cc = (mu + 2) / (n + mu + 5), (4 + mu / n) / (n + 4 + 2 * mu / n)
        self.c1 = 2 / ((n + 1.3) ** 2 + mu)
        self.cmu = min(1 - self.c1, 2 * (mu - 2 + 1 / mu) / ((n + 2) ** 2 + mu))
        self.damp = 1 + 2 * max(0, np.sqrt((mu - 1) / (n + 1)) - 1) + self.cs
        self.usual = np.sqrt(n) * (1 - 1 / (4 * n) + 1 / (21 * n * n))
        self.middle, self.sigma = np.asarray(start, float).copy(), sigma
        self.C, self.ps, self.pc, self.round = np.eye(n), np.zeros(n), np.zeros(n), 0
        self.best, self.value = self.middle.copy(), np.inf

    def ask(self) -> np.ndarray:
        values, self._axes = np.linalg.eigh((self.C + self.C.T) / 2)
        self._root = np.sqrt(np.maximum(values, 1e-14))
        self._steps = (self.rng.standard_normal((self.many, self.n)) * self._root) @ self._axes.T
        self._points = self.middle + self.sigma * self._steps
        return fold(self._points)

    def tell(self, values: np.ndarray) -> None:
        values = np.where(np.isfinite(values), values, 1e30)
        order = np.argsort(values, kind='stable')
        if values[order[0]] < self.value:
            self.best, self.value = fold(self._points[order[0]]), float(values[order[0]])
        chosen = self._steps[order[:len(self.w)]]
        move = self.w @ chosen
        self.middle = self.middle + self.sigma * move
        self.ps = (1 - self.cs) * self.ps + np.sqrt(self.cs * (2 - self.cs) * self.mu) * (self._axes @ ((self._axes.T @ move) / self._root))
        length = np.linalg.norm(self.ps)
        self.round += 1
        steady = length / np.sqrt(1 - (1 - self.cs) ** (2 * self.round)) / self.usual < 1.4 + 2 / (self.n + 1)
        self.pc = (1 - self.cc) * self.pc + steady * np.sqrt(self.cc * (2 - self.cc) * self.mu) * move
        self.C = ((1 - self.c1 - self.cmu) * self.C + self.c1 * (np.outer(self.pc, self.pc) + (1 - steady) * self.cc * (2 - self.cc) * self.C)
                  + self.cmu * (chosen.T * self.w) @ chosen)
        self.sigma = min(self.sigma * float(np.exp(min(1, self.cs / self.damp * (length / self.usual - 1)))), 0.5)

    @property
    def spread(self) -> float:
        """How far apart a generation still is; the search is over when this is tiny."""
        return float(self.sigma * np.sqrt(np.linalg.eigvalsh((self.C + self.C.T) / 2)[-1]))


def fold(points: np.ndarray) -> np.ndarray:
    """Points outside the unit cube are mirrored back into it, so that no wall stops the search."""
    away = np.abs(np.asarray(points)) % 2
    return np.where(away > 1, 2 - away, away)
