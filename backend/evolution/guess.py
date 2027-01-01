"""A guess before the score: which half of a generation is worth working out, learned from one island's own past. Nothing is learned across kinds of design.

The strategy draws its generation as always. The half that the guess likes is scored; the others take the rank that the guess, which by then knows the new scores too, gives them. So the strategy still learns from everything that it drew.
To draw more and hand over only the most promising looks better and is not: all those steps point the way the guess points, the strategy takes that for progress and keeps its steps long. Where few designs keep the limits, hardly one does then, and the island stands still (docs/evolution.md)."""
from __future__ import annotations

import numpy as np

LEAST = 40  # scored designs before the guess has a say
MOST = 480  # the newest designs that an island keeps for it, and the nearest 320 of those do the guessing
LONG, LINE, ROUGH = 2.0, 0.6, 0.35  # length of the bent part over the square root of the numbers, share of the straight part, noise


def half(walk, seen, points) -> np.ndarray:
    """Which of a generation to score: all of them as long as too little is known."""
    if seen is None or len(seen[1]) < LEAST:
        return np.arange(len(points))
    return np.sort(np.argsort(predict(walk, *seen, points), kind='stable')[:max(len(points) // 2, 1)])


def ranks(walk, seen, points, take, values) -> np.ndarray:
    """A whole generation in the order that the strategy is told, when only ``take`` of it was scored. ``seen`` has those already. The scored ones keep their true order among each other."""
    if len(take) == len(points):
        return np.asarray(values, float)
    out = predict(walk, *seen, points)
    out[take[np.argsort(values, kind='stable')]] = np.sort(out[take])
    return out


def predict(walk, x, y, points) -> np.ndarray:
    """Ranks, learned by a Gaussian process in the coordinates in which the strategy sees the world."""
    from scipy.special import ndtri
    turn = walk._axes / walk._root / walk.sigma
    a, b = (x - walk.middle) @ turn, (points - walk.middle) @ turn
    n = a.shape[1]
    near = np.argsort((a**2).sum(1))[:320]
    a, y = a[near], np.asarray(y)[near]
    rank = np.argsort(np.argsort(y, kind='stable'), kind='stable')
    t = ndtri((rank + 0.5) / len(y))

    def kernel(p, q):
        d = np.maximum((p**2).sum(1)[:, None] + (q**2).sum(1)[None] - 2 * p @ q.T, 0)
        return np.exp(-d / (2 * LONG**2 * n)) + LINE * (1 + p @ q.T / n)
    return kernel(b, a) @ np.linalg.solve(kernel(a, a) + ROUGH * np.eye(len(a)), t)
