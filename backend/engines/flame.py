"""Does the flame reach all of the mixture, and in time? The flame as a growing ball inside the real chamber.

The chamber is a roof (two slopes, as four valves need, or flat), a round bore and the piston, which may have a dome, all as heights over a grid of
points. A ball of flame grows from each spark plug; what of it lies between roof, wall and piston is counted for every radius and piston position. It
swallows fresh gas at the speed of the turbulence plus the flame's own, and what it swallowed burns up eddy by eddy (Blizard and Keck 1974;
Tabaczynski, Ferguson and Radhakrishnan, SAE 770647). Pressure and both temperatures follow with the same two zones as ``cycle.py``.

What it says: when 10, 50 and 90 % have burned, whether the flame can tear, what is left when the exhaust opens, and where the flame is at every
angle. What it does not do: solve the flow. The strength of the turbulence is taken from the piston's speed and the tumble, a range is given for it."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .gas import FUELS, Burned, fresh_cv, fresh_r, fresh_u, fuel_share, released

TUMBLE = 0.75  # rms turbulence near top dead centre over the mean piston speed: 0.5 without tumble, up to about 1 with strong tumble
KERNEL = 1.2e-3  # m: radius of the first flame that the spark leaves


def laminar(T, p, phi, spent, fuel=0):
    """Speed of a calm flame, m/s: petrol after Metghalchi and Keck (1982, as Rhodes and Keck 1985 thin it), E85 after Guelder's ethanol (1984)."""
    if FUELS[fuel] == 'petrol':
        calm = 0.2758 - 0.7834 * (phi - 1.13) ** 2
        speed = calm * (T / 298.0) ** (2.18 - 0.8 * (phi - 1)) * (p / 1.013e5) ** (-0.16 + 0.22 * (phi - 1))
    else:
        speed = 0.465 * phi**0.25 * np.exp(-6.34 * (phi - 1.075) ** 2) * (T / 300.0) ** 1.75 * (p / 1e5) ** (-0.17 / np.sqrt(phi))
    return np.maximum(speed * (1 - 2.06 * np.minimum(spent, 0.38) ** 0.77), 0.0)


@dataclass(frozen=True)
class Chamber:
    """Heights in m over a grid across the bore: ``roof`` above the head's face, ``crown`` above the piston's edge. ``plugs``: (x, y) of each."""
    x: np.ndarray
    y: np.ndarray
    roof: np.ndarray
    crown: np.ndarray
    gap: float  # between the piston's edge and the head's face at the top
    plugs: tuple = ((0.0, 0.0),)

    @property
    def cell(self) -> float:
        return float(self.x[1, 0] - self.x[0, 0])

    def height(self, way: float) -> np.ndarray:
        return np.maximum(self.roof + self.gap + way - self.crown, 0.0)

    def volume(self, way: float = 0.0) -> float:
        return float(self.height(way).sum()) * self.cell**2

    def burned(self, radius: np.ndarray, way: float) -> np.ndarray:
        """Volume inside the ball(s) of flame for each radius, m3."""
        high, low = self.roof + self.gap, self.crown - way
        tops, bottoms = [], []
        for px, py in self.plugs:
            z0 = self._roof_at(px, py) + self.gap - 1.5e-3
            z0 = max(z0, float(self.crown.max()) - way + 0.3e-3)
            reach = radius[:, None, None] ** 2 - ((self.x - px) ** 2 + (self.y - py) ** 2)[None]
            root = np.sqrt(np.maximum(reach, 0))
            tops.append(np.where(reach > 0, np.minimum(z0 + root, high), -1e9))
            bottoms.append(np.where(reach > 0, np.maximum(z0 - root, low), 1e9))
        if len(tops) == 1:
            spans = np.maximum(tops[0] - bottoms[0], 0)
        else:  # balls side by side: what both hold counts once
            each = sum(np.maximum(t - b, 0) for t, b in zip(tops, bottoms))
            both = np.maximum(np.minimum(tops[0], tops[1]) - np.maximum(bottoms[0], bottoms[1]), 0)
            spans = each - both
        return spans.sum(axis=(1, 2)) * self.cell**2

    def _roof_at(self, px, py):
        k = np.argmin((self.x - px) ** 2 + (self.y - py) ** 2)
        return float(self.roof.flat[k])

    def farthest(self) -> float:
        """The longest way that a flame has to go across the bore, m."""
        inside = self.roof >= 0
        return float(np.sqrt(np.min([(self.x - px) ** 2 + (self.y - py) ** 2 for px, py in self.plugs], axis=0)[inside & (self.height(0) > 0)].max()))


class Balls:
    """The volume inside the flame for every radius and piston position, worked out once for a chamber."""

    def __init__(self, chamber: Chamber, farthest_way: float, ways: int = 26, radii: int = 70):
        self.ways = np.linspace(0, 1, ways) ** 2 * farthest_way
        self.radii = np.linspace(0, 1, radii) ** 1.3 * np.hypot(chamber.farthest(), farthest_way + float(chamber.height(0).max()))
        self.held = np.array([chamber.burned(self.radii, w) for w in self.ways])

    def at(self, way: float) -> np.ndarray:
        k = int(np.clip(np.searchsorted(self.ways, way) - 1, 0, len(self.ways) - 2))
        t = np.clip((way - self.ways[k]) / (self.ways[k + 1] - self.ways[k]), 0, 1)
        return self.held[k] * (1 - t) + self.held[k + 1] * t


def pent_roof(bore: float, clear: float, angle: float, *, gap: float = 0.8e-3, plugs=((0.0, 0.0),), cells: int = 45) -> Chamber:
    """A chamber of ``clear`` m3 at the top with valves ``angle`` degrees apart. A dome fills what the compression ratio leaves no room for; a bowl makes room."""
    line = np.linspace(-bore / 2, bore / 2, cells)
    x, y = np.meshgrid(line, line, indexing='ij')
    inside = x**2 + y**2 < (bore / 2) ** 2
    slope = np.tan(np.radians(angle / 2))
    roof = np.where(inside, np.maximum(bore / 2 * 0.98 - np.abs(x), 0) * slope, -1.0)
    # the roof falls to the head's face at the sides of the bore too
    edge = np.sqrt(np.maximum((bore / 2) ** 2 - y**2, 0))
    roof = np.where(inside, np.clip(np.minimum(roof, np.maximum(edge * 0.98 - np.abs(x), 0) * max(slope, 1e-9) * 1.0 + 0), 0, None), -1.0)
    area = inside.sum() * (line[1] - line[0]) ** 2
    room = float(roof[inside].sum()) * (line[1] - line[0]) ** 2 + gap * area
    # dome as a share of the roof (positive) or a round bowl (negative)
    if room > clear:
        share = (room - clear) / (room - gap * area)
        crown = np.where(inside, roof * share, 0.0)
    else:
        bowl = np.where(inside, np.maximum(1 - (x**2 + y**2) / (0.42 * bore) ** 2, 0) ** 0.5, 0.0)
        crown = -bowl * (clear - room) / (bowl.sum() * (line[1] - line[0]) ** 2)
    return Chamber(x, y, np.where(inside, roof, -1e3), np.where(inside, crown, 0.0), gap, tuple(plugs))


def burn(chamber: Chamber, state: dict, *, rpm: float, tumble: float = TUMBLE, step: float = 0.5, spark: float | None = None, balls=None) -> dict:
    """One burn from the closing of the valves on. ``state``: p, T, m, spent, phi, fuel at closing, ``angle`` (degrees, 0 is the top) and ``way`` as a function
    of the angle, ``area`` of the bore, ``opens`` (angle), ``piston_speed`` and the wall's temperature. Without ``spark`` the best one is looked for."""
    if balls is None:
        balls = Balls(chamber, state['way'](np.array([state['opens']])).max())
    if spark is None:
        tries = {}

        def late(s):
            if s not in tries:
                tries[s] = burn(chamber, state, rpm=rpm, tumble=tumble, step=1.0, spark=s, balls=balls)
            return tries[s]['ca50'] - state.get('ca50', 8.0)
        low, high = max(-90.0, state['angle'] + 5), 5.0
        for _ in range(7):
            mid = 0.5 * (low + high)
            low, high = (mid, high) if late(mid) < 0 else (low, mid)
        spark = 0.5 * (low + high)
    fuel, phi, spent, m = int(state['fuel']), float(state['phi']), float(state['spent']), float(state['m'])
    share = float(fuel_share(phi, fuel))
    gas = Burned([phi], [fuel])
    r_u = (1 - spent) * float(fresh_r(share, fuel)) + spent * float(gas.cool[0])
    chem = share * float(released(phi, fuel)) * (1 - spent)
    p, Tu, Tb = float(state['p']), float(state['T']), float(state['T'])
    dt = np.radians(step) / (rpm * np.pi / 30)
    angles = np.arange(state['angle'], state['opens'] + 1e-9, step)
    ways = state['way'](angles)
    v_clear, area = chamber.volume(0.0), state['area']
    volume = v_clear + area * ways
    radii = balls.radii
    stirred = np.interp(angles, *state['stir']) if 'stir' in state else None
    lit, m_e, m_b, turbulence = False, 0.0, 0.0, 0.0
    rows = []
    q = lambda f, *a: float(np.asarray(f(*a)).ravel()[0])  # noqa: E731
    for k in range(len(angles) - 1):
        V, V2 = volume[k], volume[k + 1]
        cv_u = (1 - spent) * q(fresh_cv, Tu, share, fuel) + spent * float(gas.cv_cool(np.array([Tu]))[0])
        k_u = r_u / (cv_u + r_u)
        rho_u = p / (r_u * Tu)
        S = q(laminar, Tu, p, phi, spent, fuel)
        height = volume[k] / area
        big = np.clip(0.22 * height, 0.8e-3, 0.06 * np.sqrt(area))  # the large eddies fit into the gap
        if stirred is not None:
            turbulence = tumble * stirred[k]
        else:
            turbulence = tumble * state['piston_speed'] * (rho_u / (m / v_clear)) ** (1 / 3) if angles[k] > -60 else tumble * state['piston_speed']
            turbulence *= np.exp(-max(angles[k] - 5, 0) / 60)  # it dies away as the piston goes down
        nu = 1.46e-5 * (Tu / 298) ** 0.7 * 1.185 / rho_u
        small = np.sqrt(15) * big / np.sqrt(max(turbulence * big / nu, 1))
        x_new = m_b / m
        radius = 0.0
        if angles[k] >= spark and S > 0.01:
            if not lit:
                lit = True
                m_e = max(rho_u * float(np.interp(KERNEL, radii, balls.at(ways[k]))) * 0.3, 1e-9)
                m_b = m_e * 0.5
            held = balls.at(ways[k])
            rho_b = p / (float(gas.cool[0]) * max(Tb, 1200))
            v_ball = m_b / rho_b + max(m_e - m_b, 0) / rho_u
            radius = float(np.interp(v_ball, held, radii))
            front = float(np.interp(radius, 0.5 * (radii[1:] + radii[:-1]), np.diff(held) / np.diff(radii)))
            young = 1 - np.exp(-radius / (1.0 * big + 1e-9))  # a small flame feels only small eddies
            m_e = min(m_e + rho_u * front * (turbulence * young + S) * dt, m)
            if held[-1] - v_ball < 1e-9:
                m_e = m
            m_b = min(m_b + ((m_e - m_b) / max(small / S, 1e-7) + rho_u * front * S) * dt, m_e)
            x_new = m_b / m
        x_old = rows[-1][1] if rows else 0.0
        x_new = max(x_new, x_old)
        # walls, then the balance of energy for the new pressure
        T_mean = p * V / (m * r_u)
        wet = 2.2 * area + np.pi * np.sqrt(4 * area / np.pi) * (ways[k] + 0.002)
        w = 2.28 * state['piston_speed'] + (3.24e-3 * area * ways.max() * state['T'] / (state['p'] * volume[0]) * max(p - state['p'] * (volume[0] / V) ** 1.32, 0) if x_new > 0 else 0)
        loss = 3.26 * np.sqrt(4 * area / np.pi) ** -0.2 * (p / 1e3) ** 0.8 * T_mean**-0.55 * w**0.8 * wet * (T_mean - state.get('wall', 470.0)) * dt / m
        change = V2 - V
        if x_new <= 1e-7:
            T1 = Tu + (-loss - p * change / m) / cv_u
            p1 = m * r_u * T1 / V2
            Tu = Tu + (-loss - 0.5 * (p + p1) * change / m) / cv_u
            p = m * r_u * Tu / V2
            Tb = Tu
        else:
            u_f = (1 - spent) * q(fresh_u, Tu, share, fuel) + spent * float(gas.u_cool(np.array([Tu]))[0])
            u_b, _, r_b = (float(v[0]) for v in gas.state(np.array([Tb]), np.array([p])))
            level = (1 - x_old) * (u_f + chem) + x_old * u_b
            g = p
            for _ in range(5):
                Tu2 = Tu * (g / p) ** k_u
                Tb2 = (g * V2 - m * (1 - x_new) * r_u * Tu2) / (m * x_new * r_b)
                fair = min(max(Tb2, 300), 3600)
                u2, cv2, r_b = (float(v[0]) for v in gas.state(np.array([fair]), np.array([g])))
                miss = (1 - x_new) * (u_f + cv_u * (Tu2 - Tu) + chem) + x_new * (u2 + cv2 * (Tb2 - fair)) - level + loss + 0.5 * (p + g) * change / m
                slope = (1 - x_new) * cv_u * k_u * Tu2 / g + cv2 / r_b * (V2 / m - (1 - x_new) * r_u * k_u * Tu2 / g) + 0.5 * change / m
                g = min(max(g - miss / slope, 0.3 * p), 3 * p)
            Tu, Tb, p = Tu * (g / p) ** k_u, min(max(Tb2, 300), 3600), g
        ka = (turbulence / max(S, 1e-3)) ** 1.5 * np.sqrt(2 * nu / 0.7 / max(S, 1e-3) / big) if lit else 0.0
        rows.append((angles[k + 1], x_new, p, Tu, Tb, radius, S, turbulence, ka, m_e / m))
    col = np.array(rows).T
    x = col[1]

    def when(share_):
        return float(np.interp(share_, x, col[0])) if x[-1] >= share_ else float('inf')
    near = col[8][(x > 0.02) & (x < 0.9)]
    # the speed of the young flame, 3 mm from the plug
    ball = col[5]
    first = np.flatnonzero(ball > 3e-3)
    speed = float(np.gradient(ball, col[0])[first[0]] * 6 * rpm) if len(first) else 0.0
    return {'spark': float(spark), 'ca10': when(0.10), 'ca50': when(0.50), 'ca90': when(0.90), 'length': when(0.90) - when(0.10), 'delay': when(0.10) - spark, 'burned': float(x[-1]),
            'tears': float(near.max()) if len(near) else float('inf'), 'speed_at_3mm': speed, 'p_max': float(col[2].max()), 'rows': col,
            'names': ('angle', 'burned', 'p', 'T_fresh', 'T_burned', 'radius', 'laminar', 'turbulence', 'karlovitz', 'swallowed')}
