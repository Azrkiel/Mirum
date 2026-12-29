"""The pipes of an engine with real pressure waves: one-dimensional gas dynamics, solved by finite volumes.

Mass, momentum, energy and the share of old gas in every cell, second order in space (limited slopes) and time, with HLL fluxes, wall friction, a smooth taper and heat
lost to the wall. At the valve and at the open end the wave that arrives there sets the pressure (the method of characteristics on one face). This is
the slow, independent check on ``cycle.Swing``: give ``pipes=Waves`` to ``cycle.run``. The step of the tables has to be short enough, see ``step_for``."""
from __future__ import annotations

import numpy as np

from .cycle import nozzle

CELL = 0.03  # m; 0.012 changes the filling by less than 0.3 % (docs/engines/checked.md)
CELLS = 8, 90  # least and most cells of one pipe
FASTEST = 1150.0  # m/s that gas and sound reach together


def step_for(rpm_low: float, *, cell: float | None = None) -> float:
    """Longest step in degrees that the waves of the slowest engine allow."""
    wanted = 0.8 * (cell or CELL) / FASTEST * 6 * rpm_low
    return next(s for s in (1.0, 0.75, 0.5, 0.375, 0.25, 0.125, 0.0625, 0.03125) if s <= wanted or s == 0.03125)


class Pipe:
    """Many pipes side by side, each with the same number of cells. x runs from the open end (0) to the valve (1)."""

    def __init__(self, length, open_d, valve_d, port, p, T, gamma, R, wall_T, wall_h, cells):
        self.gamma, self.R = gamma, R[:, None]
        n, x = len(length), (np.arange(cells + 1) / cells)[None]
        a0, a1 = np.pi / 4 * open_d**2, np.pi / 4 * valve_d**2
        long = length + port / a1 + 0.3 * open_d  # the port in the head goes on from the pipe; an open end acts a little longer than it is
        shape = 3 * x**2 - 2 * x**3
        self.face = a0[:, None] + (a1 - a0)[:, None] * shape
        self.area = 0.5 * (self.face[:, 1:] + self.face[:, :-1])
        self.dx = (long / cells)[:, None]
        self.vol = self.area * self.dx
        self.d = np.sqrt(4 * self.area / np.pi)
        rho = p / (R * T)
        self.rho, self.u, self.p = (np.repeat(q[:, None], cells, 1).astype(float) for q in (rho, np.zeros(n), p))
        self.y = np.zeros((n, cells))
        self.wall_T, self.wall_h = wall_T, wall_h

    def T(self):
        return self.p / (self.rho * self.R)

    def step(self, dt, valve_flux, end_flux):
        """``valve_flux`` and ``end_flux``: (mass, momentum with pressure, energy, old gas) through the faces at the valve and at the open end, along +x."""
        g, dt = self.gamma, dt[:, None]
        rho, u, p, y = self.rho, self.u, self.p, self.y

        def slope(q):
            left, right = q[:, 1:-1] - q[:, :-2], q[:, 2:] - q[:, 1:-1]
            s = np.zeros_like(q)
            same = left * right > 0
            s[:, 1:-1] = np.where(same, 2 * left * right / np.where(same, left + right, 1.0), 0)  # van Leer's
            return s
        dr, du, dp, dy = slope(rho), slope(u), slope(p), slope(y)
        # half a step ahead, then to the faces
        half = 0.5 * dt / self.dx
        grow = u * (self.face[:, 1:] - self.face[:, :-1]) / self.area
        rho_h = np.maximum(rho - half * (u * dr + rho * du + rho * grow), 0.05 * rho)
        u_h = u - half * (u * du + dp / rho)
        p_h = np.maximum(p - half * (u * dp + g * p * du + g * p * grow), 0.05 * p)
        y_h = y - half * u * dy
        rl, ul, pl, yl = rho_h[:, :-1] + dr[:, :-1] / 2, u_h[:, :-1] + du[:, :-1] / 2, p_h[:, :-1] + dp[:, :-1] / 2, y_h[:, :-1] + dy[:, :-1] / 2
        rr, ur, pr, yr = rho_h[:, 1:] - dr[:, 1:] / 2, u_h[:, 1:] - du[:, 1:] / 2, p_h[:, 1:] - dp[:, 1:] / 2, y_h[:, 1:] - dy[:, 1:] / 2
        rl, rr, pl, pr = np.maximum(rl, 1e-3), np.maximum(rr, 1e-3), np.maximum(pl, 1e2), np.maximum(pr, 1e2)
        cl, cr = np.sqrt(g * pl / rl), np.sqrt(g * pr / rr)
        sl, sr = np.minimum(np.minimum(ul - cl, ur - cr), 0), np.maximum(np.maximum(ul + cl, ur + cr), 0)
        el, er = pl / (g - 1) + 0.5 * rl * ul**2, pr / (g - 1) + 0.5 * rr * ur**2
        span = 1 / (sr - sl)

        def hll(fl, fr, ql, qr):
            return (sr * fl - sl * fr + sl * sr * (qr - ql)) * span
        # HLLC would keep contacts sharper; the waves, which matter here, are the same
        f_m, f_u = hll(rl * ul, rr * ur, rl, rr), hll(rl * ul**2 + pl, rr * ur**2 + pr, rl * ul, rr * ur)
        f_e = hll(ul * (el + pl), ur * (er + pr), el, er)
        f_y = np.where(f_m > 0, yl, yr) * f_m
        area = self.face[:, 1:-1]

        def close(first, inner, final):
            return np.concatenate([first[:, None], inner * area, final[:, None]], 1)
        fm, fu, fe, fy = (close(end_flux[k], q, valve_flux[k]) for k, q in enumerate((f_m, f_u, f_e, f_y)))
        lam = dt / self.vol
        E = p / (g - 1) + 0.5 * rho * u**2
        new = np.maximum(rho - lam * (fm[:, 1:] - fm[:, :-1]), 1e-3)
        mom = rho * u - lam * (fu[:, 1:] - fu[:, :-1] - p_h * (self.face[:, 1:] - self.face[:, :-1]))
        E = E - lam * (fe[:, 1:] - fe[:, :-1])
        mass_y = rho * y - lam * (fy[:, 1:] - fy[:, :-1])
        u_new = mom / new
        u_new = u_new / (1 + dt * 2 * 0.0075 * np.abs(u_new) / self.d)  # Fanning friction of a smooth pipe with bends
        if self.wall_h:
            T = np.maximum((g - 1) * (E - 0.5 * new * u_new**2), 1e3) / (new * self.R)
            E = E + dt * 4 / self.d * self.wall_h * new * (np.abs(u_new) + 15) * 1100 * (self.wall_T - T)
        self.rho, self.u = new, u_new
        self.p = np.clip((g - 1) * (E - 0.5 * new * u_new**2), 5e3, 3e7)
        self.y = np.clip(mass_y / new, 0, 1)


def _open_end(pipe, p_out, T_out, loss):
    """Fluxes along +x through the open end, from a room at rest with ``p_out`` and ``T_out``."""
    g, R, A = pipe.gamma, pipe.R[:, 0], pipe.face[:, 0]
    rho, u, p, y = pipe.rho[:, 0], pipe.u[:, 0], pipe.p[:, 0], pipe.y[:, 0]
    c = np.sqrt(g * p / rho)
    z = rho * c
    # the wave leaving to the left holds p - z u; inflow falls along Bernoulli's line, outflow meets the room's pressure
    room = p_out / (R * T_out)
    b = u - p / z
    k = 0.5 * room * (1 + loss)
    # p_out - k uf^2 = z (uf - b)  for uf > 0
    root = np.sqrt(np.maximum(z * z + 4 * k * (p_out + z * b), 0))
    inward = np.clip((-z + root) / (2 * k), 0, 0.95 * np.sqrt(g * R * T_out))
    pf_in = p_out - k * inward**2
    out = np.minimum(b + p_out / z, 0)
    out = np.maximum(out, -c)
    enters = (p_out + z * b) > 0
    uf = np.where(enters, inward, out)
    pf = np.where(enters, pf_in, p_out)
    rf = np.where(enters, room * (np.maximum(pf_in, 1e3) / p_out) ** (1 / g), rho * (p_out / p) ** (1 / g))
    m = rf * uf * A
    h = np.where(enters, g / (g - 1) * R * T_out, g / (g - 1) * pf / rf + 0.5 * uf**2)
    return m, m * uf + pf * A, m * h, m * np.where(enters, 0.0, y)


class Waves:
    """The same as ``cycle.Swing`` to the cycle, with waves."""

    def __init__(self, e, r_fresh, r_spent):
        self.e, self.r_spent, self.r_fresh = e, r_spent, r_fresh
        n = len(r_fresh)
        cells = [int(np.clip(np.ceil((e[f'length_{w}'] + e[f'port_{w}'] / (np.pi / 4 * e[f'pipe_{w}'] ** 2)).mean() / CELL), *CELLS)) for w in ('in', 'ex')]
        flare = e.get('flare', np.full(n, 1.0))
        self.inlet = Pipe(e['length_in'], e['pipe_in'] * flare, e['pipe_in'], e['port_in'], e['p_plenum'], e['T_plenum'], 1.39, r_fresh, 340.0, 0, cells[0])
        self.outlet = Pipe(e['length_ex'], e['pipe_ex'], e['pipe_ex'], e['port_ex'], e['p_back'], np.full(n, 1000.0), 1.32, r_spent, 850.0, 0.0035, cells[1])
        self.p_in = self.inlet.p[:, -1].copy()
        self.p_out = self.outlet.p[:, -1].copy()

    def _valve(self, pipe, p, T, r_mix, V, area, dt, exhaust):
        """(flow into the pipe's side from the cylinder: kg/s along +x is towards the valve), the face's pressure and the stagnant state there."""
        g, R, A = pipe.gamma, pipe.R[:, 0], pipe.face[:, -1]
        rho, u, pc = pipe.rho[:, -1], pipe.u[:, -1], pipe.p[:, -1]
        c = np.sqrt(g * pc / rho)
        z = rho * c
        T0 = pc / (rho * R) + 0.5 * u * u * (g - 1) / (g * R)
        m = np.zeros(len(p))
        if not (area > 0).any():
            return m, np.maximum(pc + z * u, 1e3), T0
        low_m, high_m = -np.full(len(p), 1.0) * 1e9, np.full(len(p), 1.0) * 1e9

        def flow(mass):  # along +x, out of the pipe into the cylinder when positive
            uf = mass / (rho * A)
            pf = np.maximum(pc + z * (u - uf), 2e3)
            stagnant = pf + 0.5 * rho * uf * uf * np.where(mass > 0, 1.0, 0.0)
            high, low = np.maximum(stagnant, p), np.minimum(np.where(stagnant >= p, stagnant, pf), p)
            low = np.where(stagnant >= p, p, np.minimum(pf, p))
            high = np.where(stagnant >= p, stagnant, p)
            return np.where(stagnant >= p, nozzle(high, low, T0, R, area, exhaust), -nozzle(high, low, T, r_mix, area, exhaust)), pf
        # the flow that the valve lets through falls as the flow itself rises: bisection between the greatest flows either way
        top = nozzle(np.maximum(pc + z * np.maximum(u, 0), p) * 1.05, np.full(len(p), 1.0), T0, R, area, exhaust)
        bottom = -nozzle(p, np.full(len(p), 1.0), T, r_mix, area, exhaust)
        low_m, high_m = np.minimum(bottom, 0), np.maximum(top, 0)
        for _ in range(14):
            m = 0.5 * (low_m + high_m)
            got, pf = flow(m)
            more = got > m
            low_m, high_m = np.where(more, m, low_m), np.where(more, high_m, m)
        m = np.where(area > 0, 0.5 * (low_m + high_m), 0)
        # no more than evens the pressures out within the step
        even = np.abs(pf - p) * 0.8 / (1.35 * r_mix * T / V) / dt
        m = np.clip(m, -even, even)
        return m, np.maximum(pc + z * (u - m / (rho * A)), 2e3), T0

    def through(self, p, T, r_mix, V, area_i, area_e, dt):
        self.mi, self.p_in, Ti = self._valve(self.inlet, p, T, r_mix, V, area_i, dt, False)
        me, self.p_out, Te = self._valve(self.outlet, p, T, r_mix, V, area_e, dt, True)
        return self.mi, -me, Ti, self.inlet.y[:, -1], Te

    def _face(self, pipe, m, pf, T_cyl, y_cyl, r_cyl):
        g, R, A = pipe.gamma, pipe.R[:, 0], pipe.face[:, -1]
        rho, u, p, y = pipe.rho[:, -1], pipe.u[:, -1], pipe.p[:, -1], pipe.y[:, -1]
        c_p = g / (g - 1) * R
        T0 = p / (rho * R) + 0.5 * u * u / c_p
        T_up = np.where(m > 0, T0, T_cyl)
        uf = np.clip(m * R * T_up / (pf * A), -900, 900)
        return m, m * uf + pf * A, m * c_p * T_up, m * np.where(m > 0, y, y_cyl)

    def move(self, mi_dot, me_dot, T_here, y_here, p_ex, dt):
        e = self.e
        for pipe, m, pf, y, room_p, room_T, loss in ((self.inlet, mi_dot, self.p_in, y_here, e['p_plenum'], e['T_plenum'], 0.08), (self.outlet, -me_dot, self.p_out, 1.0, p_ex, None, 0.5)):
            parts = int(np.ceil((dt * FASTEST / pipe.dx[:, 0]).max() / 0.85))  # a short pipe among long ones takes the step in parts
            for _ in range(parts):
                T_room = np.maximum(pipe.T()[:, 0], 600) if room_T is None else room_T
                pipe.step(dt / parts, self._face(pipe, m, pf, T_here, y, self.r_spent), _open_end(pipe, room_p, T_room, loss))
