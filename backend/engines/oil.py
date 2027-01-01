"""The oil film in the crankshaft's bearings at every speed, from idling to 5 % over the top, pulling hard and rolling along.

``life.py`` asks a quick question for the search: how thin is the film at the few speeds of a duty, in bearings so narrow that oil only leaves them sideways (Ocvirk). This asks the finalists again, at a dozen speeds, and adds what that leaves out:

- **bearings of their true width**: Raimondi and Boyd's table says how much less load a real bearing carries at the same film than a narrow one; at thin films that is a factor of two;
- **the groove** that feeds the main bearings runs round their upper half. When the load points there, two narrow lands carry it instead of one wide one;
- **a corner**, where the oil in the sump moves away from the pump and only part of its pressure is left: less oil goes through, so it gets hotter and thinner.

Not in it: bearings and rods that give way under the load, which makes real films thicker in some places and thinner in others; a bent crankshaft; dirt; a cold start; the few degrees in which the hole in the pin passes under the load."""
from __future__ import annotations

import numpy as np

from . import dyno, life
from .layout import Layout

# Raimondi and Boyd 1958, full bearing: Sommerfeld's number by eccentricity (columns) and width over diameter (rows)
ECCENTRIC = np.array([0.1, 0.2, 0.4, 0.6, 0.8, 0.9, 0.97])
ASPECTS = np.array([0.25, 0.5, 1.0])
SOMMERFELD = np.array([[16.2, 7.57, 2.83, 1.07, 0.261, 0.0736, 0.0101], [4.31, 2.03, 0.779, 0.319, 0.0923, 0.0313, 0.00609], [1.33, 0.631, 0.264, 0.121, 0.0446, 0.0188, 0.00474]])
GROOVE = 0.15  # of a main bearing's width, over its upper half
CORNER = 0.4  # of the oil's pressure is left in a long corner; an assumption
SPEEDS = 12
PULLS = 0.20  # of full speed: below it nobody asks an engine for everything
ROLLS = 0.15  # of full load: rolling along, when almost only pistons and rods pull at the bearings
LIMIT = 0.38e-6  # m: the thinnest film of ten real engines that last is 0.43 to 0.69 thousandths of a mm by this same sum, less a tenth; see docs/engines/oil.md


def narrow(e, aspect):
    """Sommerfeld's number of a bearing so narrow that oil only leaves it sideways (Ocvirk's closed answer)."""
    e2 = np.asarray(e, float) ** 2
    return (1 - e2) ** 2 / (np.pi * np.sqrt(e2) * np.sqrt(np.pi**2 * (1 - e2) + 16 * e2)) / np.asarray(aspect, float) ** 2


_EASE = np.log(SOMMERFELD / narrow(ECCENTRIC[None], ASPECTS[:, None]))
_AT = np.log(1 - ECCENTRIC)


_FINE = np.linspace(0, -np.log(5e-4), 400)  # of -log(1 - eccentricity)


def easing(aspect):
    """For bearings of these widths over their diameters (n): a function of their eccentricities (n) that says how many times less load they carry than narrow ones at the same film. 1 for no width at all, more the wider the bearing and the thinner the film."""
    rows = [np.zeros_like(_FINE)]
    for row in _EASE:  # past the table on a straight line, as a film that vanishes asks for
        rows.append(np.where(_FINE > -_AT[-1], row[-1] + (_FINE + _AT[-1]) * (row[-1] - row[-2]) / (_AT[-2] - _AT[-1]), np.interp(_FINE, -_AT, row)))
    rows, a = np.array(rows), np.clip(np.atleast_1d(np.asarray(aspect, float)), 0.0, ASPECTS[-1])
    known = np.concatenate([[0.0], ASPECTS])
    k = np.clip(np.searchsorted(known, a, side='right') - 1, 0, len(known) - 2)
    t = ((a - known[k]) / (known[k + 1] - known[k]))[:, None]
    of, each = np.exp(rows[k] * (1 - t) + rows[k + 1] * t), np.arange(len(a))

    def at(e):
        x = -np.log(1 - np.clip(e, 0.0, 0.9995)) / _FINE[1]
        i = np.minimum(x.astype(int), len(_FINE) - 2)
        return of[each, i] + (x - i) * (of[each, i + 1] - of[each, i])
    return at


def grooved(load, q: Layout) -> np.ndarray:
    """(n, m): how many times less a main bearing carries at every degree because of the groove over its upper half. Engines with cylinders all round have no half that is never under load, so theirs is fed through the shaft."""
    n, m, _ = load.shape
    if q.kind != 'crank' or q.spokes > 3:
        return np.ones((n, m))
    first = np.radians(q.directions()[0])
    up = np.array([-np.sin(first), np.cos(first)])  # in the loads' own axes, in which the first cylinder points along the second
    land = (1 - GROOVE) / 2
    less = 1 / (2 * land**3)  # what narrow bearings carry grows with the cube of their width
    return np.where(load @ up > 0, less, 1.0)


def films(q: Layout, s: dict, e: dict, pressure, rpm, *, feed: float = 1.0) -> dict:
    """Thinnest film in m and the oil's K, for big end and main bearing, at every ``rpm`` (n) with ``pressure`` (n, m) over the cycle."""
    period, out = 360.0 if q.two_stroke else 720.0, {}
    star = q.kind == 'crank' and q.spokes > 3
    for name, main, d, w in (('big end', False, s['pin'], s['pin_width'] if star else s['rod_width']), ('main', True, s['main'], s['main_width'])):
        load = life.pin_load(q, s, e, pressure, rpm, main=main)
        cut = grooved(load, q) if main else 1.0
        out[name] = life.film(load, rpm, d, w, period=period, eases=easing(w / d), cut=cut, feed=feed)
    return out


def speeds(rpm_full: float) -> np.ndarray:
    """From idling to 5 % over the speed of full power."""
    return np.linspace(max(800.0, 0.10 * rpm_full), 1.05 * rpm_full, SPEEDS)


def sweep(q: Layout, sized: dict, k: int, run) -> dict | None:
    """Films of engine ``k`` at every speed. ``run(rpm, load)``: what ``dyno.pull`` gives at these speeds and that share of full load. None for a ring of cylinders, whose plate has no such bearings."""
    if q.kind == 'ring':
        return None
    out = {}
    for name, load in (('pulling', 1.0), ('rolling', ROLLS)):
        r = run(load)
        rpm, e = r['rpm'], r['chamber']
        n = len(rpm)
        s = {key: np.broadcast_to(np.ravel(sized[key])[k if np.size(sized[key]) > 1 else 0], n).astype(float) for key in ('pin', 'pin_width', 'rod_width', 'main', 'main_width', 'one_piston', 'one_rod')}
        out['rpm'] = rpm
        out[name] = films(q, s, e, r['cycle']['pressure'], rpm)
        if name == 'pulling':
            out['corner'] = films(q, s, e, r['cycle']['pressure'], rpm, feed=CORNER)
    return out


def study(tune, v: dict, k: int, q: Layout, turbo: bool, fuel: int, brief, sized: dict, rpm_full: float) -> dict | None:
    return sweep(q, sized, k, lambda load: dyno.pull(tune, v, k, q, turbo, fuel, brief, sized, load=load, rpm=speeds(rpm_full)))


def worst(found: dict) -> dict:
    """The thinnest film of all, full load counted from ``PULLS`` of the highest speed up: m, where, how the engine ran and at which speed; and the hottest oil."""
    rpm = found['rpm']
    rows = [(float(thin[i]), part, how, float(rpm[i])) for how in WORDS for part, (thin, _) in found[how].items() for i in range(len(rpm)) if how == 'rolling' or rpm[i] >= PULLS * rpm[-1]]
    thin, part, how, rpm = min(rows)
    return {'film': thin, 'part': part, 'how': how, 'rpm': rpm, 'hottest': float(max(T.max() for how in WORDS for _, T in found[how].values()))}


WORDS = {'pulling': 'at full load', 'rolling': 'rolling along', 'corner': 'at full load in a long corner'}


def check(found: dict) -> dict:
    w = worst(found)
    return {'name': 'Oil keeps the shaft off its bearings at every speed', 'passed': w['film'] >= LIMIT,
            'says': f'{w["film"] * 1e6:.2f} thousandths of a mm at the thinnest, in the {w["part"]} bearing at {w["rpm"]:,.0f} rpm {WORDS[w["how"]]}; limit {LIMIT * 1e6:.2f}'}


def table(found: dict) -> list[dict]:
    return [{'rpm': round(float(r)), **{f'{part.replace(" ", "_")}_{how}_um': round(float(found[how][part][0][i]) * 1e6, 2) for part in ('big end', 'main') for how in ('pulling', 'rolling', 'corner')}, 'oil_c': round(float(max(found['pulling'][p][1][i] for p in ('big end', 'main'))) - 273)} for i, r in enumerate(found['rpm'])]
