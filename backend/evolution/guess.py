"""A guess before the score: which of many candidates are worth working out, learned from one island's own past. Nothing is learned across kinds of design, and a strategy never learns of the candidates that were passed over."""
from __future__ import annotations

import numpy as np

LEAST = 40  # scored designs before the guess has a say
MOST = 480  # the newest designs that an island keeps for it, and the nearest 320 of those do the guessing
LONG, LINE, ROUGH = 2.0, 0.6, 0.35  # length of the bent part over the square root of the numbers, share of the straight part, noise


def screen(walk, seen, times: int) -> np.ndarray:
    """A generation of ``walk``, picked from ``times`` as many candidates."""
    if times <= 1 or seen is None or len(seen[1]) < LEAST:
        return walk.ask()
    many = walk.many
    walk.many = times * many
    points = walk.ask()
    walk.many = many
    take = np.argsort(predict(walk, *seen, points), kind='stable')[:many]
    walk._steps, walk._points = walk._steps[take], walk._points[take]
    return points[take]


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
