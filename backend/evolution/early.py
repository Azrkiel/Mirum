"""Working out a generation with as little as its strategy needs.

An evolution strategy only asks which designs are the better half and how they rank. So every design goes through its checks the cheapest first, and is left as soon as the floor under its score lies above the whole better half: it is surely not in it, whatever the rest would say.
Without a guess the search goes exactly the way that it would have gone otherwise; with one (``guess``) the better half of the scored ones is exact, and the rest counts as worse than those. A design that is left keeps its floor as its value and can be finished at any time."""
from __future__ import annotations

import numpy as np

ERRORS = (ValueError, FloatingPointError, ZeroDivisionError, np.linalg.LinAlgError)


def onward(trial, none: float) -> None:
    """One step; a design that no numbers can be found for ends there."""
    try:
        trial.step()
    except ERRORS:
        trial.value, trial.floor, trial.why = none, none, 'nothing can be worked out'


def sift(trials: list, need: int | None, none: float = 1e6) -> np.ndarray:
    """Values: exact for the ``need`` best, a floor that lies above all of those for what was left. None: exact for all."""
    while True:
        order = sorted(trials, key=lambda q: q.floor) if need else trials
        todo = next((q for q in order[:need] if q.value is None), None)
        if todo is None:
            return np.array([q.floor for q in trials])
        onward(todo, none)
