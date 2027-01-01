"""The last stretch of a search: down the slopes, along the limits.

A design near its best stands against many limits at once, and a strategy that throws random steps there nearly always breaks one of them. Here every number is moved a little on its own, which gives the slope of the value and of every limit. The best step that all of these slopes allow is a linear program.
It is taken if the design is better for it. Many limits are the worst of several things, like the load of four tyres, and have another slope on the other side of an edge. So slopes that were measured stay known for some steps, and a step that fails has its own measured where it ended.
A hundred designs a step. The hybrid race car of January 2027 went from 92.7 to 91.3 s with 700 designs; the random steps before had stood still for twenty thousand.

It only finds the bottom of the valley that it starts in, so it comes after the search, never in its place."""
from __future__ import annotations

import warnings
from collections import deque

import numpy as np
from scipy.optimize import minimize

HEAVY = 1000.0  # what one whole limit missed counts for, as in the searches


def worth(value: float, misses) -> float:
    return float(value + HEAVY * np.maximum(misses, 0).sum())


def step(here, planes, u, far: float, free=None, even: float = 0.0, spare=0.0, ends=(0.0, 1.0)) -> np.ndarray:
    """The best step from ``u`` (all 0 to 1) that is about ``far`` in the number with the steepest slope, and shorter in the others as theirs is less steep; with ``even`` 1 all of them go as far, since many that help a little help a lot together.
    ``here``: (value, misses) at ``u``. ``planes``: what was measured, (point, value, its slope, misses, their slopes), the newest at ``u`` itself. The value is never thought better than any plane says, and every limit has to be kept as each of them sees it.
    If that can't be, they are missed by as little as can be. ``free``: which numbers may move. ``spare``: how much better than its limit each miss has to look. ``ends``: how low and how high the numbers may go."""
    n = len(u)
    low, high = np.maximum(-2 * far, ends[0] - u), np.minimum(2 * far, ends[1] - u)
    if free is not None:
        low, high = np.where(free, low, 0), np.where(free, high, 0)
    steep = [slope for point, _, slope, _, _ in planes if np.array_equal(point, u)][-1]
    most = max(np.sort(np.abs(steep))[-3:].mean(), 1e-9)
    pull = far / most
    easy = np.clip(np.abs(steep) / most, 1e-3, 1) ** (-even / 2)  # how far a number goes for the same effort
    A, b, which, rise = [np.zeros((0, n))], [np.zeros(0)], [np.zeros(0, int)], []
    for point, value, slope, misses, slopes in planes:
        rise.append((min(value + slope @ (u - point) - here[0], 0.0), slope))  # a plane that says more than is true here is let down to it
        now = np.minimum(misses + slopes @ (u - point), here[1]) + spare
        near = now + np.abs(slopes) @ np.maximum(-low, high) > 0  # the others can't be reached
        A.append(slopes[near])
        b.append(-now[near])
        which.append(np.where(near)[0])
    A, b, which, up, G = np.vstack(A), np.concatenate(b), np.concatenate(which), np.array([q for q, _ in rise]), np.array([q for _, q in rise])
    broken = np.unique(which[b < 0])  # each of these may stay missed by something of its own, and the rest together
    own = np.zeros((len(b), len(broken) + 1))
    place = {k: i for i, k in enumerate(broken)}
    own[np.arange(len(b)), [place.get(k, len(broken)) for k in which]] = 1
    heavy, m = 50 * far, len(broken) + 1
    # what is looked for: the numbers, the value, how far limits are missed
    bars = np.vstack([np.hstack([-G * easy, np.ones((len(up), 1)), np.zeros((len(up), m))]), np.hstack([-A * easy, np.zeros((len(b), 1)), own])])
    room = np.concatenate([-up, b])
    start = np.concatenate([np.zeros(n + 1), [max(0.0, float(-b[which == k].min())) for k in broken], [0.0]])
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')  # it may look past a bound by a rounding error, and says so each time
        found = minimize(lambda q: 0.5 * q[:n] @ q[:n] + pull * q[n] + heavy * q[n + 1:].sum(), start, jac=lambda q: np.concatenate([q[:n], [pull], np.full(m, heavy)]), method='SLSQP',
                         bounds=[*zip(low / easy, high / easy), (None, None), *[(0, None)] * m], constraints={'type': 'ineq', 'fun': lambda q: room + bars @ q, 'jac': lambda q: bars}, options={'maxiter': 100, 'ftol': 1e-12})
    return np.clip(found.x[:n] * easy, low, high)


def down(judged, u, *, rounds: int = 30, far: float = 0.05, least: float = 5e-4, small: float = 5e-3, known: int = 8, mend: int = 2, again: int = 2, within: float = 1.0, free=None, spread=map, say=lambda text: None) -> dict:
    """``judged(u)`` gives (value, misses): what should be small, and by what share each limit is missed (below 0: kept with room). None where there is no such design.
    ``spread``: a ``map`` that may use many cores. ``rounds``: how often slopes are measured. ``within``: how far any number may end from where it began, for a value that is only trusted near there. Returns the best numbers, their worth, and the worth after every round."""
    u = np.array(u, float)
    here = judged(u)
    if here is None:
        raise ValueError('There is no design at the start')
    moves = np.array([k for k in range(len(u)) if free is None or free[k]])
    story, tried, planes, able = [worth(*here)], 1, deque(maxlen=known), np.zeros(len(u), bool)
    able[moves] = True
    start, usual, ends = far, small, (np.maximum(u - within, 0), np.minimum(u + within, 1))

    def measured(u, here):
        sign = np.where(u[moves] + small <= 1, small, -small)
        points = np.repeat(u[None], len(moves), axis=0)
        points[np.arange(len(moves)), moves] += sign
        value, slopes = np.zeros(len(u)), np.zeros((len(here[1]), len(u)))
        for k, s, got in zip(moves, sign, spread(judged, list(points))):
            if got is not None:
                value[k], slopes[:, k] = (got[0] - here[0]) / s, (got[1] - here[1]) / s
        planes.append((u, here[0], value, here[1], slopes))
    measured(u, here)
    for _ in range(rounds):
        tried += len(moves)
        lengths = [d for d in (far * 2, far, far / 2) for _ in range(3)]
        evens, spares, rows = 3 * (0.0, 0.6, 1.0), [np.zeros(len(here[1]))] * 9, []
        for _ in range(1 + mend):  # a limit that a step broke after all is given as much more room, and the step made again
            tried += 9
            points = [np.clip(u + step(here, list(planes), u, d, able, even, spare, ends), *ends) for d, even, spare in zip(lengths, evens, spares)]
            met = list(spread(judged, points))
            rows += [(worth(*got), d, point, got) for d, point, got in zip(lengths, points, met) if got is not None]
            spares = [q if got is None else q + np.maximum(got[1], 0) * 1.2 for q, got in zip(spares, met)]
        if not rows:
            far /= 8
            continue
        best = min(rows, key=lambda r: r[0])
        if best[0] < story[-1] - 2e-3:
            far, u, here = min(1.5 * best[1], 0.2), best[2], best[3]
            measured(u, here)
        else:  # not better anywhere: what it looks like from there is what was missing
            far /= 2
            if far < least:
                if not again:
                    break
                again -= 1  # once more with slopes over a longer way, which small jumps, as from one gear to the next, can't bend
                far, small = start, usual if small > usual else 4 * usual
                planes.clear()
                measured(u, here)
                story.append(worth(*here))
                continue
            mine = planes.pop() if np.array_equal(planes[-1][0], u) else next(q for q in planes if np.array_equal(q[0], u))
            measured(best[2], best[3])
            planes.append(mine)
        story.append(worth(*here))
        say(f'{story[-1]:.2f} after {tried:,} designs, steps of about {far:.4f}')
    return {'numbers': u, 'worth': story[-1], 'value': here[0], 'misses': here[1], 'story': story, 'tried': tried, 'planes': list(planes)}
