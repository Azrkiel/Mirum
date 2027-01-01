"""How hot the metal gets: heat from the gas through piston, head and liner into oil and coolant.

It is set up as SimScale and OpenFOAM set up a thermal simulation (docs/engines/heat.md): conduction in the solid, and on every face either the heat of the gas or a film with a coefficient and a
temperature, as in OpenFOAM's ``externalWallHeatFluxTemperature`` with ``mode coefficient`` and in SimScale's convective heat flux. What they would solve as a flow on the other side of the wall
is a formula here, named at its place.

Two answers. ``walls`` is quick and goes with every engine of a search: the crown as a disc that conducts outwards while it is heated above and cooled below (Bessel functions), the head and the liner as walls
with boiling behind them. ``Piston`` is slow: the piston's real section, round its axis, in cells of a finite volume grid. OpenFOAM's ``chtMultiRegionSimpleFoam`` checked that one, cell by cell (``tools/openfoam.py``)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

ALLOY_K = 150.0  # W/m K, piston alloy 2618 and the head's casting alloy when hot
OIL_T, COOLANT_T = 383.0, 378.0  # K
BOILS_T = 404.0  # K: water with half glycol at 2 bar
# oil: m2/s, W/m K, Prandtl number at 110 C
OIL_NU, OIL_KAPPA, OIL_PR = 8.0e-6, 0.135, 109.0
JET, JET_SPEED, JETS = 2.2e-3, 30.0, 2  # m, m/s and how many squirt at the piston
GROOVES = ((1000.0, 0.0012, 453.0), (400.0, 0.0012, 433.0), (400.0, 0.0020, 413.0))  # W/m2K, height in m and K of the ring in each groove, as SimScale's piston tutorial has them
LAND, SKIRT = 150.0, 650.0  # W/m2K, from the same tutorial
EDGE = 0.25  # what of the sum of rings and skirt the crown's edge feels: fitted to 60 random pistons in the slow model, which it repeats within 9 K (rms) on average and 7 K at the hottest place
LOW = 6.0  # K by which the quick crown reads low at its hottest place, on average over those 60
SPOT = 1.5  # heat between the exhaust valves over the mean of the head; an assumption


def oil_jet(radius, jets=JETS, bore=JET, speed=JET_SPEED):
    """W/m2K over a disc of ``radius`` under which ``jets`` of oil land (Stevens and Webb 1991, as Agarwal and Varghese use it for pistons), mean over the disc."""
    nu0 = 2.67 * (speed * bore / OIL_NU) ** 0.567 * OIL_PR**0.4 * 25.0**-0.0336 * (speed / bore) ** -0.237
    x = 0.23 * radius / np.sqrt(jets) / bore
    return nu0 * OIL_KAPPA / bore * 1.13 * 2 * (1 - (1 + x) * np.exp(-x)) / x**2


def coolant(speed=4.0, passage=0.008):
    """W/m2K of coolant without boiling: Dittus and Boelter, half glycol at 105 C."""
    return 0.023 * (speed * passage / 0.75e-6) ** 0.8 * 6.0**0.4 * 0.41 / passage


def behind(flux, film=None):
    """K of the wetted side of a wall that passes ``flux`` W/m2: a film, and above the boiling point bubbles that take ever more (Jens and Lottes 1951)."""
    film = coolant() if film is None else film
    flux = np.maximum(flux, 0.0)
    low, high = np.full(np.shape(flux), COOLANT_T), np.full(np.shape(flux), COOLANT_T + 400.0)
    for _ in range(40):
        T = 0.5 * (low + high)
        more = film * (T - COOLANT_T) + 1e6 * (np.maximum(T - BOILS_T, 0) / 25.0) ** 4 < flux
        low, high = np.where(more, T, low), np.where(more, high, T)
    return 0.5 * (low + high)


def crown_thickness(bore, p_max):
    return np.maximum(0.060 * bore * np.sqrt(np.maximum(p_max / 95e5, 0.75)), 0.004)


def _edge(bore, thick):
    """(W/K, K) between the crown's edge and what the rings and the skirt lie against."""
    round_ = np.pi * bore
    pairs = [(h * w * 2.2, T) for h, w, T in GROOVES] + [(LAND * 0.012, 433.0)]  # a ring touches its groove on one flank and lets gas and oil at the others
    long, wall = 0.35 * bore, 0.45 * thick
    m = np.sqrt((SKIRT + 300.0) / (ALLOY_K * wall))
    pairs.append((np.sqrt((SKIRT + 300.0) * ALLOY_K * wall) * np.tanh(m * long), 400.0))
    g = sum(a for a, _ in pairs)
    return EDGE * g * round_, sum(a * T for a, T in pairs) / g


def _bessel(x):
    """(I0, I1) by their series; x stays below about 8 here."""
    x = np.asarray(x, float)
    zero, one, term, q = np.ones_like(x), np.ones_like(x), np.ones_like(x), x * x / 4
    for k in range(1, 30):
        term = term * q / k**2
        zero = zero + term
        one = one + term / (k + 1)
    return zero, one * x / 2


def crown(h, T, bore, thick, *, jets=JETS):
    """(middle, mean and edge temperature of the crown's hot side, W into it, W out through the oil below) with the gas's ``h`` and ``T``."""
    R = 0.5 * bore
    under = oil_jet(0.86 * R, jets)
    under = under / (1 + under * thick / ALLOY_K)  # the oil sees the cold side
    both = h + under
    rest = (h * T + under * OIL_T) / both
    m = np.sqrt(both / (ALLOY_K * thick))
    zero, one = _bessel(m * R)
    g, outside = _edge(bore, thick)
    g = g / (2 * np.pi * R * thick)  # W/m2K at the edge
    edge = (ALLOY_K * m * one / zero * rest + g * outside) / (ALLOY_K * m * one / zero + g)
    middle, mean = rest + (edge - rest) / zero, rest + (edge - rest) * 2 * one / (m * R * zero)
    area = np.pi * R**2
    return middle, mean, edge, h * (T - mean) * area, under * (mean - OIL_T) * area


def walls(e: dict, h, T, p_max) -> dict:
    """Temperatures of all walls from the mean coefficient ``h`` of the gas over the cycle and the temperature ``T`` that belongs to it (the mean of h times T over the mean of h)."""
    bore = e['bore']
    thick = crown_thickness(bore, p_max) * e.get('crown_by', 1.0)
    middle, mean, edge, taken, oiled = crown(h, T, bore, thick, jets=e.get('jets', JETS))
    head, wet = np.full_like(h, 480.0), 0.0
    deck = np.maximum(0.085 * bore, 0.006)
    for _ in range(8):
        flux = h * np.maximum(T - head, 0)
        wet = behind(flux)
        head = 0.5 * head + 0.5 * (wet + flux * deck / ALLOY_K)
    flux = SPOT * h * np.maximum(T - head, 0)
    spot = behind(flux) + flux * deck / ALLOY_K
    liner = np.full_like(h, 410.0)
    for _ in range(6):
        flux = 0.35 * h * np.maximum(T - liner, 0)  # the wall is uncovered for part of the time, and then by cooler gas
        liner = 0.5 * liner + 0.5 * (behind(flux, 0.5 * coolant()) + flux * 0.004 / ALLOY_K)
    return {'crown_middle': middle, 'crown': mean, 'crown_edge': edge, 'head': head, 'head_spot': spot, 'liner': liner, 'crown_heat': taken, 'oil_heat': oiled, 'crown_thick': thick}


@dataclass
class Film:
    h: float
    T: float


class Piston:
    """A piston's section round its axis on a grid of square cells, with a film on every open face. Steady; ``solve`` gives K in every cell."""

    def __init__(self, bore: float, thick: float, *, height: float | None = None, cell: float = 0.0005):
        R = bore / 2
        height = height or 0.55 * bore
        nr, nz = int(round(R / cell)), int(round(height / cell))
        self.cell, self.nr, self.nz = cell, nr, nz
        r, depth = (np.arange(nr) + 0.5) * cell, (np.arange(nz) + 0.5) * cell  # depth from the crown
        self.r, self.depth = r, depth
        belt = min(0.22 * bore, height)  # rings live here
        wall = np.where(depth < belt, 0.14 * R, 0.45 * thick)
        self.solid = (depth[None] < thick) | (r[:, None] > R - wall[None])
        self.R, self.thick, self.belt = R, thick, belt

    def films(self, gas: Film, *, jets=JETS) -> tuple:
        """(h, T) at the outer face of every cell: gas above, rings, lands and skirt outside, oil inside and below."""
        nr, nz, d = self.nr, self.nz, self.depth
        side_h, side_T = np.full(nz, SKIRT), np.full(nz, 400.0)
        side_h[d < self.belt], side_T[d < self.belt] = LAND, 433.0
        side_h[d < 0.07 * 2 * self.R], side_T[d < 0.07 * 2 * self.R] = 0.3 * gas.h, 0.5 * (gas.T + 433.0)  # gas in the gap above the first ring
        at = 0.07 * 2 * self.R
        for h, w, T in GROOVES:
            here = (d >= at) & (d < at + w)
            side_h[here], side_T[here] = h * 2.2, T
            at += w + 0.0035
        under = np.full(nr, float(oil_jet(0.86 * self.R, jets)))
        return (gas.h, gas.T), (side_h, side_T), (under, OIL_T), (300.0, OIL_T)

    def solve(self, gas: Film, *, jets=JETS, k: float = ALLOY_K, films: tuple | None = None) -> dict:
        from scipy.sparse import coo_matrix
        from scipy.sparse.linalg import spsolve
        top, side, under, inner = films or self.films(gas, jets=jets)
        c, solid, r = self.cell, self.solid, self.r
        number = np.full(solid.shape, -1)
        number[solid] = np.arange(solid.sum())
        rows, cols, data, right = [], [], [], np.zeros(solid.sum())
        centre = np.zeros(solid.sum())
        heat = {'gas': 0.0}
        faces = []

        def open_(cells, area, h, T, name):
            g = area / (1 / h + 0.5 * c / k)
            np.add.at(centre, cells, g)
            np.add.at(right, cells, g * T)
            faces.append((name, cells, g, np.broadcast_to(T, cells.shape)))
        for di, dj in ((1, 0), (0, 1)):
            a, b = number[: -di or None, : -dj or None], number[di:, dj:]
            both = (a >= 0) & (b >= 0)
            area = (2 * np.pi * (r[: -di or None] + 0.5 * c * di) * c)[:, None] * np.ones(a.shape[1])[None]
            g = k * area[both] / c
            i, j = a[both], b[both]
            rows += [i, j]
            cols += [j, i]
            data += [-g, -g]
            np.add.at(centre, i, g)
            np.add.at(centre, j, g)
        ring = 2 * np.pi * r * c  # area of a cell's top
        open_(number[:, 0][solid[:, 0]], ring[solid[:, 0]], *top, 'gas')
        outer = 2 * np.pi * self.R * c
        open_(number[-1], np.full(self.nz, outer), *side, 'side')
        i, j = np.nonzero(solid[:, :-1] & ~solid[:, 1:])  # looking down at oil: the crown's underside, and the step under the belt
        open_(number[i, j], ring[i], under[0][i], under[1], 'oil')
        i, j = np.nonzero(solid[1:] & ~solid[:-1])  # looking inwards
        open_(number[1:][i, j], 2 * np.pi * (i + 1) * c * c, *inner, 'oil')
        open_(number[:, -1][solid[:, -1]], ring[solid[:, -1]], 300.0, OIL_T, 'oil')
        n = len(centre)
        rows.append(np.arange(n))
        cols.append(np.arange(n))
        data.append(centre)
        T = spsolve(coo_matrix((np.concatenate(data), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n)).tocsr(), right)
        heat = {}
        for name, cells, g, out in faces:
            heat[name] = heat.get(name, 0.0) + float(np.sum(g * (out - T[cells])))
        field = np.full(solid.shape, np.nan)
        field[solid] = T
        hot = field[:, 0]
        # the face is hotter than the middle of its cell
        face = hot + (top[1] - hot) * (0.5 * c / k) / (1 / top[0] + 0.5 * c / k)
        at_ring = int(0.075 * 2 * self.R / c)
        return {'T': field, 'face': face, 'middle': float(face[0]), 'hottest': float(face.max()), 'mean': float((face * r).sum() / r.sum()), 'groove': float(field[-1, at_ring]), 'heat': heat}
