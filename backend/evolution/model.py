"""A model of one island's own past, which says which of many candidates are worth scoring. Nothing is learned across kinds and nothing is saved."""
from __future__ import annotations

import numpy as np

LEAST = 40  # scored designs before the model has a say
LONG, LINE, ROUGH = 2.0, 0.6, 0.35  # length of the bent part over the square root of the numbers, share of the straight part, noise


def screen(island, times):
    """``times`` as many candidates as a generation has; those go on that the model likes best. The strategy never learns of the others."""
    walk = island.walk
    if island.seen is None or len(island.seen[1]) < LEAST:
        return walk.ask()
    many = walk.many
    walk.many = times * many
    points = walk.ask()
    walk.many = many
    guess = predict(walk, *island.seen, points)
    take = np.argsort(guess, kind='stable')[:many]
    walk._steps, walk._points = walk._steps[take], walk._points[take]
    return points[take]


def predict(walk, x, y, points):
    """Ranks, learned by a Gaussian process in the coordinates in which the strategy sees the world."""
    turn = walk._axes / walk._root / walk.sigma
    a, b = (x - walk.middle) @ turn, (points - walk.middle) @ turn
    n = a.shape[1]
    near = np.argsort((a**2).sum(1))[:320]
    a, y = a[near], np.asarray(y)[near]
    rank = np.argsort(np.argsort(y, kind='stable'), kind='stable')
    from scipy.special import ndtri
    t = ndtri((rank + 0.5) / len(y))

    def kernel(p, q):
        d = np.maximum((p**2).sum(1)[:, None] + (q**2).sum(1)[None] - 2 * p @ q.T, 0)
        return np.exp(-d / (2 * LONG**2 * n)) + LINE * (1 + p @ q.T / n)
    k = kernel(a, a) + ROUGH * np.eye(len(a))
    return kernel(b, a) @ np.linalg.solve(k, t)
