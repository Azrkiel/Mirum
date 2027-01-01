"""The quick estimate of what one chamber does: a whole cycle in steps of the shaft, for many engines and speeds at once.

The chamber comes as tables over the turn of the shaft (``motion.py``): volume, wet wall and open areas. Nothing here knows what moves the walls.

Gas exchange: chamber and ports fill and empty, and the gas in each pipe is one mass that swings, so a pipe's length pays or costs. Compression,
burning and expansion: two zones, fresh and burned, with dissociation. Heat goes to the walls as Woschni has it, the burn is a Wiebe curve whose length
was fitted to the flames of ``flame.py`` in a hundred random engines (``burn_length``), and the spark waits as long as the last gas would knock (Douaud and Eyzat). ``waves.py`` does the pipes
properly and ``flame.py`` the flame; finalists are judged by those."""
from __future__ import annotations

import threading

import numpy as np

from .gas import EVAPORATION, OCTANE, R_AIR, Burned, fresh_cv, fresh_r, fresh_u, fuel_share, released
from .heat import walls

AMBIENT_P, AMBIENT_T = 1.013e5, 298.0
BEST_CA50, LAST_CA50 = 8.0, 45.0  # degrees after top dead centre with half burned: best, and as late as any road engine goes
WASTE = 0.97  # of the fuel that finds air burns; the rest hides in crevices
KNOCK, HEAT, BURN = 1.0, 1.0, 1.0  # scales of the time to knock, the heat to the walls and the length of the burn; ``published.py`` says what sets them
TURBO = 0.75 * 0.72 * 0.97  # compressor, turbine and bearings of a good car turbocharger near its best point
MADE = 0.72 * 0.97 * 0.93  # of what the gas gives, as electricity: the same turbine and bearings, and a fast generator on the turbocharger's shaft with its inverter
CP_AIR, CP_SPENT = 1005.0, 1180.0

DEFAULTS = dict(phi=1.0, fuel=0, p_plenum=0.98 * AMBIENT_P, T_plenum=305.0, p_back=1.05 * AMBIENT_P, direct=1.0, burn=1.0, knock=1.0, stratify=1.0,
                head_area=1.15, crown_area=1.05, T_head=460.0, T_crown=520.0, T_liner=400.0, walls=1.0, jets=2.0, boost=0.0, through_turbine=1.0, harvest=0.0, spark=np.nan, knock_step=1.5)


def nozzle(up, down, T, R, area, exhaust=False):
    """kg/s through ``area`` from ``up`` to ``down``, choked where it is; the usual ellipse for the subsonic part."""
    critical, top = (0.546, 0.667) if exhaust else (0.528, 0.685)
    below = np.maximum((down / up - critical) / (1 - critical), 0)
    return area * up / np.sqrt(R * T) * top * np.sqrt(np.maximum(1 - below * below, 0))


def burn_length(e, rpm, spent, piston_speed):
    """Degrees from 10 to 90 % burned: a law fitted to 107 random engines burned in ``flame.py`` with strong tumble (it repeats them within 9 %, rms). A wide bore
    and a flat chamber take longer, a fast piston stirs more. Old gas and other fuels slow it by how much slower their calm flame is (Rhodes and Keck; Guelder)."""
    thinned = np.maximum(1 - 2.06 * np.minimum(spent, 0.4) ** 0.77, 0.12) / 0.90  # the random engines kept 2 % of old gas
    lean = np.where(e['phi'] < 1.0, np.maximum(1 - 3.0 * (1.0 - e['phi']), 0.2), 1.0)
    calm = thinned * lean * np.where(e['fuel'] > 0, 1.12, 1.0)
    return (3.947 * BURN * e['burn'] * e['bore'] ** 1.247 * rpm**0.322 * piston_speed**-0.513 * np.maximum(e['clear_height'], 1.5e-3) ** -0.706
            * np.maximum(e['p_plenum'] / 1e5, 0.3) ** 0.448 * np.maximum(e['phi'], 0.9) ** -0.301 * calm**-0.5)


def compressed(p):
    """K of the air when a compressor has brought it to ``p``."""
    return AMBIENT_T * (1 + (np.maximum(p / 0.99e5, 1) ** 0.2857 - 1) / 0.75)


def _turbine(e, p_ex, T_out):
    """Pressure before the turbine that just drives the compressor, with ``through_turbine`` of the gas through it (the rest goes round by the wastegate), and that gives ``harvest`` J of electricity for every kg of gas."""
    lift = np.maximum(e['p_plenum'] * 1.04 / (AMBIENT_P * 0.98), 1.0)  # filter before and cooler after the compressor
    need = CP_AIR * AMBIENT_T * (lift**0.2857 - 1) / TURBO + e['harvest'] / MADE
    room = np.clip(1 - need / (CP_SPENT * np.clip(T_out, 700, 1350) * e['through_turbine']), 0.2, 1)
    return np.where(e['boost'] > 0, 0.4 * p_ex + 0.6 * e['p_back'] * room ** (-1.32 / 0.32), e['p_back'])


def _port_T(m, T, into, T_into, outof, T_outof, new, gamma):
    """Temperature of a port after gas came in and went out, each with its enthalpy."""
    return (m * T + gamma * into * T_into - gamma * outof * T_outof) / new


class Swing:
    """The pipes as one swinging mass of gas each, behind a port that holds half of the pipe's volume. ``waves.Waves`` is the same with real pressure waves."""

    def __init__(self, e, r_fresh, r_spent):
        self.e, self.r_fresh, self.r_spent = e, r_fresh, r_spent
        self.a_in, self.a_ex = np.pi / 4 * e['pipe_in'] ** 2, np.pi / 4 * e['pipe_ex'] ** 2
        self.v_in, self.v_ex = e['port_in'] + self.a_in * e['length_in'] / 2, e['port_ex'] + self.a_ex * e['length_ex'] / 2
        n = len(r_fresh)
        self.pi, self.Ti, self.yi = e['p_plenum'].copy(), e['T_plenum'].copy(), np.zeros(n)
        self.pe, self.Te = e['p_back'].copy(), np.full(n, 1000.0)
        self.wi, self.we = np.zeros(n), np.zeros(n)

    @property
    def p_in(self):
        return self.pi

    @property
    def p_out(self):
        return self.pe

    def through(self, p, T, r_mix, V, area_i, area_e, dt):
        """kg/s in through the intake valves and out through the exhaust valves, and the state of the gas that waits there."""
        pi, Ti, pe, Te = self.pi, self.Ti, self.pe, self.Te
        r_port = (1 - self.yi) * self.r_fresh + self.yi * self.r_spent
        into = outof = np.zeros(len(p))
        if (area_i > 0).any():
            high, low = np.maximum(pi, p), np.minimum(pi, p)
            into = np.where(pi >= p, nozzle(high, low, Ti, r_port, area_i), -nozzle(high, low, T, r_mix, area_i))
            even = 0.5 * (high - low) / (1.35 * (r_port * Ti / self.v_in + r_mix * T / V)) / dt  # no more than evens the pressures out within the step
            into = np.clip(into, -even, even)
        if (area_e > 0).any():
            high, low = np.maximum(pe, p), np.minimum(pe, p)
            outof = np.where(p >= pe, nozzle(high, low, T, r_mix, area_e, True), -nozzle(high, low, Te, self.r_spent, area_e, True))
            even = 0.5 * (high - low) / (1.33 * (self.r_spent * Te / self.v_ex + r_mix * T / V)) / dt
            outof = np.clip(outof, -even, even)
        return into, outof, Ti, self.yi, Te

    def move(self, mi_dot, me_dot, T_here, y_here, p_ex, dt):
        e, pi, Ti, yi, pe, Te, r_spent = self.e, self.pi, self.Ti, self.yi, self.pe, self.Te, self.r_spent
        r_port = (1 - yi) * self.r_fresh + yi * r_spent
        m_port, into, outof = pi * self.v_in / (r_port * Ti), self.wi * dt, mi_dot * dt
        new = np.maximum(m_port + into - outof, 1e-7)
        self.yi = np.clip((m_port * yi + np.where(into > 0, 0, into * yi) - outof * np.where(outof > 0, yi, y_here)) / new, 0, 1)
        self.Ti = np.clip(_port_T(m_port, Ti, into, np.where(into > 0, e['T_plenum'], Ti), outof, np.where(outof > 0, Ti, T_here), new, 1.38), 230, 1800)
        self.pi = new * ((1 - self.yi) * self.r_fresh + self.yi * r_spent) * self.Ti / self.v_in
        rho = self.pi / (r_port * self.Ti)
        fast = self.wi / (rho * self.a_in)
        self.wi = self.wi + dt * self.a_in / e['length_in'] * (e['p_plenum'] - self.pi - 0.5 * rho * np.abs(fast) * fast * np.where(self.wi > 0, 1.15, 0.7))
        m_port, into, outof = pe * self.v_ex / (r_spent * Te), me_dot * dt, self.we * dt
        new = np.maximum(m_port + into - outof, 1e-7)
        self.Te = np.clip(_port_T(m_port, Te, into, np.where(into > 0, T_here, Te), outof, Te, new, 1.32), 400, 2200)
        self.pe = new * r_spent * self.Te / self.v_ex
        rho = self.pe / (r_spent * self.Te)
        fast = self.we / (rho * self.a_ex)
        self.we = self.we + dt * self.a_ex / e['length_ex'] * (self.pe - p_ex - 0.5 * rho * np.abs(fast) * fast * np.where(self.we > 0, 1.2, 0.8))


_here = threading.local()  # the table at which this thread sits, if any


class Table:
    """Where engines of different layouts sit down to one run of the cycle. A thousand engines at once take hardly three times as long as sixty-four, and a search has only so many of one layout.

    Every caller is a thread of its own inside ``sit``, and waits in ``run`` until all the others have come too or have left. Then one of them runs the cycle for all, and each gets back its own rows."""

    def __init__(self, count: int):
        self.left, self.waiting, self.turn = count, [], threading.Condition()

    def sit(self, call):
        """``call()`` with every ``run`` inside it shared."""
        _here.table = self
        try:
            return call()
        finally:
            _here.table = None
            with self.turn:
                self.left -= 1
                self._serve()

    def run(self, tables, e, rpm, **options):
        n = len(tables['V'])
        seat = {'tables': tables, 'e': {k: np.broadcast_to(np.asarray(v, float), n) for k, v in {**DEFAULTS, **e}.items()}, 'rpm': np.broadcast_to(np.asarray(rpm, float), n), 'options': options}
        with self.turn:
            self.waiting.append(seat)
            self._serve()
            while 'found' not in seat:
                self.turn.wait()
        if isinstance(seat['found'], Exception):
            raise seat['found']
        return seat['found']

    def _serve(self):
        if not self.waiting or len(self.waiting) < self.left:
            return
        rows, self.waiting = self.waiting, []
        alike = {}
        for q in rows:  # only what has the same steps and asks for the same things fits into one run
            key = q['tables']['V'].shape[1], q['tables']['step'], q['tables']['period'], tuple(sorted(q['tables'])), tuple(sorted(q['e'])), tuple(sorted((k, str(v)) for k, v in q['options'].items()))
            alike.setdefault(key, []).append(q)
        mine, _here.table = getattr(_here, 'table', None), None
        for group in alike.values():
            try:
                t = {k: np.concatenate([q['tables'][k] for q in group]) if isinstance(v, np.ndarray) and np.ndim(v) == 2 else v for k, v in group[0]['tables'].items()}
                found = run(t, {k: np.concatenate([q['e'][k] for q in group]) for k in group[0]['e']}, np.concatenate([q['rpm'] for q in group]), **group[0]['options'])
                at = 0
                for q in group:
                    n = len(q['rpm'])
                    q['found'], at = {k: x[at:at + n] for k, x in found.items()}, at + n
            except Exception as error:  # noqa: BLE001 - every thread has to hear of it
                for q in group:
                    q['found'] = error
        _here.table = mine
        self.turn.notify_all()


def run(tables: dict, e: dict, rpm, *, cycles: int = 8, trace: bool = False, pipes=None) -> dict:
    """What a chamber gives. ``tables``: from ``motion``. ``e``: SI numbers or arrays (bore, stroke, pipes, ports and ``DEFAULTS``). ``rpm``: shaft speed.

    Per element: ``imep`` (net), ``pmep``, ``filling`` (air trapped over what the swept volume holds outside), ``air`` and ``fuel`` (kg per cycle),
    ``p_max``, ``ca50`` (from the knock limit, or from ``spark``, degrees before the top, where that is given), ``spent`` (share of old gas), ``T_exhaust``, ``heat`` (J per cycle to the walls), ``knock`` and more."""
    with_others = getattr(_here, 'table', None)
    if with_others and not trace:
        return with_others.run(tables, e, rpm, cycles=cycles, trace=trace, pipes=pipes)
    pipes = pipes or Swing
    n = len(tables['V'])
    rpm = np.broadcast_to(np.asarray(rpm, float), n)
    e = {k: np.broadcast_to(np.asarray(v, float), n) for k, v in {**DEFAULTS, **e}.items()}
    fuel = e['fuel'].astype(int)
    volumes, liners, areas_i, areas_e = (tables[k] for k in ('V', 'liner', 'area_in', 'area_ex'))
    step, period = tables['step'], tables['period']
    steps, fire = volumes.shape[1] - 1, period // 2
    d = np.radians(step)
    dt = d / (rpm * np.pi / 30)
    a_piston = np.pi / 4 * e['bore'] ** 2
    v_clear, swept = volumes.min(axis=1), volumes.max(axis=1) - volumes.min(axis=1)
    e['clear_height'] = v_clear / a_piston
    share = fuel_share(e['phi'], fuel)
    burned = Burned(e['phi'], fuel)
    r_fresh, r_spent = fresh_r(share, fuel), burned.cool
    q_fresh = share * released(e['phi'], fuel) * WASTE  # J per kg of fresh mixture
    travel = np.abs(np.diff(tables['way'], axis=1)).sum(axis=1) if 'way' in tables else 2 * e['stroke'] * period / 360
    piston_speed = travel * rpm / 60 * 360 / period
    # the closed part round the firing point
    mid = int(fire / step)
    shut = (areas_i[:, :-1] <= 0) & (areas_e[:, :-1] <= 0)
    closes = mid - np.argmax(~shut[:, mid::-1], axis=1) + 1
    opens = mid + np.argmax(~shut[:, mid:], axis=1)
    p_ex = e['p_back'].copy()
    chill = e['direct'] * share * EVAPORATION[fuel] * np.where(fuel == 0, 0.75, 0.6)  # J per kg that directly injected fuel takes from the charge
    p, T = np.full(n, 1.1e5), np.full(n, 900.0)
    y = np.full(n, 0.95)
    m = p * volumes[:, 0] / (r_spent * T)
    air = pipes(e, r_fresh, r_spent)
    ca50, knock, length = np.full(n, BEST_CA50 + 6), np.zeros(n), np.full(n, 30.0)
    wall = e['head_area'] * a_piston, e['crown_area'] * a_piston
    told, pulled = np.isfinite(e['spark']), np.zeros(n)  # a spark by the map, and what the knock sensor takes away from it
    lines, pressure = [], np.zeros((n, int(period // 2)))  # Pa every other degree of the last cycle
    for cycle in range(cycles):
        last = cycle == cycles - 1
        work, pump, heat, out_m, out_h, induced, film, film_T = (np.zeros(n) for _ in range(8))
        p_max, at_max, end_T, burning_T = (np.zeros(n) for _ in range(4))
        xb, Tu, Tb, mu0, spent = np.zeros(n), T.copy(), T.copy(), m.copy(), y.copy()
        p0, V0, T0 = p.copy(), volumes[:, 0].copy(), T.copy()
        ignite = whole = np.full(n, 1e9)
        for k in range(steps):
            V, V2 = volumes[:, k], volumes[:, k + 1]
            change = V2 - V
            closed = (k >= closes) & (k < opens)
            starts = k == closes
            if starts.any():  # the valves have just closed: two zones from here
                Tu, Tb, mu0, spent = np.where(starts, T, Tu), np.where(starts, T, Tb), np.where(starts, m, mu0), np.where(starts, y, spent)
                p0, V0, T0 = np.where(starts, p, p0), np.where(starts, V, V0), np.where(starts, T, T0)
                length = np.where(starts, np.clip(burn_length(e, rpm, y, piston_speed), 8, 140), length)
                whole = length / 0.590  # a Wiebe curve with m=2, a=6.9: 10 to 90 % is 0.59 of its length, half burned at 0.465
                ignite = np.where(told, fire - e['spark'] + pulled, fire + ca50 - whole * 0.465)
                knock = np.where(starts, 0.0, knock)
            # heat to the walls
            fired = closed & (xb > 0)
            speed = np.where(closed, 2.28 * piston_speed, 6.18 * piston_speed)
            if fired.any():
                speed = speed + np.where(fired, 3.24e-3 * swept * T0 / (p0 * V0) * np.maximum(p - p0 * (V0 / V) ** 1.32, 0), 0)
            h = HEAT * 3.26 * e['bore'] ** -0.2 * (p / 1e3) ** 0.8 * T**-0.55 * speed**0.8
            dq = h * (wall[0] * (T - e['T_head']) + wall[1] * (T - e['T_crown']) + liners[:, k] * (T - e['T_liner'])) * dt
            heat += dq
            film += h * dt
            film_T += h * T * dt
            p_was = p
            r_mix = (1 - y) * r_fresh + y * r_spent
            mi_dot, me_dot, Ti, yi, Te = air.through(p, T, r_mix, V, areas_i[:, k], areas_e[:, k], dt)
            T_here, y_here = T, y
            gas = ~closed
            if gas.any():  # a valve is open: one zone
                cv = (1 - y) * fresh_cv(T, share, fuel) + y * burned.cv_cool(T)
                dmi, dme = mi_dot * dt, me_dot * dt
                h_own = (cv + r_mix) * T
                h_port = (1 - yi) * (CP_AIR * Ti - chill) + yi * CP_SPENT * Ti
                y_out = 1 - (1 - y) ** e['stratify']  # with 1 what leaves is what is there, well mixed; above 1 old gas leaves first
                m_new = m + dmi - dme
                T_new = T + (np.where(dmi > 0, h_port, h_own) * dmi - np.where(dme > 0, h_own, CP_SPENT * Te) * dme - dq - p * change - cv * T * (dmi - dme)) / (m * cv)
                y_new = np.clip((y * m + np.where(dmi > 0, yi, y) * dmi - np.where(dme > 0, y_out, 1.0) * dme) / m_new, 0, 1)
                T, m, y = np.where(gas, np.clip(T_new, 220, 3500), T), np.where(gas, m_new, m), np.where(gas, y_new, y)
                p = np.where(gas, m * ((1 - y) * r_fresh + y * r_spent) * T / V2, p)
                out_m += np.where(gas, dme, 0)
                out_h += np.where(gas, dme * np.where(dme > 0, CP_SPENT * T_here, CP_SPENT * Te), 0)
                induced += np.where(gas, dmi * (1 - np.where(dmi > 0, yi, y)), 0)
            if closed.any():
                after = np.clip(((k + 1) * step - ignite) / whole, 0, 1)
                x = np.maximum(np.where(after > 0, 1 - np.exp(-6.9 * after**3), 0.0), xb)
                m_b, m_u = m * x, 1 - x
                r_u = (1 - spent) * r_fresh + spent * r_spent
                cv_u = (1 - spent) * fresh_cv(Tu, share, fuel) + spent * burned.cv_cool(Tu)
                k_u = r_u / (cv_u + r_u)
                chem = q_fresh * (1 - spent)  # still in 1 kg of the unburned zone
                lit = x > 1e-6
                loss = dq / m
                T1 = Tu + (-loss - p * change / m) / cv_u  # before the spark: one zone, its pressure at the end of the step
                p1 = m * r_u * T1 / V2
                T1 = Tu + (-loss - 0.5 * (p + p1) * change / m) / cv_u
                p1 = m * r_u * T1 / V2
                g, Tu2, Tb2 = p1, T1, T1
                if lit.any():
                    u_b, _, r_b = burned.state(Tb, p)
                    u_f = (1 - spent) * fresh_u(Tu, share, fuel) + spent * burned.u_cool(Tu)
                    level = (1 - xb) * (u_f + chem) + xb * u_b
                    g = p * (V / V2) ** 1.32 * (1 + (x - xb) * chem / (1100 * np.maximum(T, 300)))
                    for _ in range(3):  # Newton on the balance of energy, for the pressure
                        Tu2 = Tu * (g / p) ** k_u
                        Tb2 = (g * V2 - m * m_u * r_u * Tu2) / (np.maximum(m_b, 1e-12) * r_b)
                        fair = np.clip(Tb2, 300, 3600)
                        u2, cv2, r_b = burned.state(fair, g)
                        miss = m_u * (u_f + cv_u * (Tu2 - Tu) + chem) + x * (u2 + cv2 * (Tb2 - fair)) - level + loss + 0.5 * (p + g) * change / m
                        slope = m_u * cv_u * k_u * Tu2 / g + cv2 / r_b * (V2 / m - m_u * r_u * k_u * Tu2 / g) + 0.5 * change / m
                        g = np.clip(g - miss / slope, 0.3 * p, 3 * p)
                    Tu2 = Tu * (g / p) ** k_u
                    Tb2 = np.clip((g * V2 - m * m_u * r_u * Tu2) / (np.maximum(m_b, 1e-12) * r_b), 300, 3600)
                    g, Tu2, Tb2 = np.where(lit, g, p1), np.where(lit, Tu2, T1), np.where(lit, Tb2, T1)
                late = closed & (x < 0.93)
                knock += np.where(late, dt / (17.68e-3 * KNOCK * e['knock'] * (OCTANE[fuel] / 100) ** 3.402 * (g / 1.013e5) ** -1.7 * np.exp(3800 / np.clip(Tu2, 250, 2000))), 0)
                end_T = np.where(late, Tu2, end_T)
                burning_T = np.maximum(burning_T, np.where(closed & lit, Tb2, 0))
                p, Tu, Tb, xb = np.where(closed, g, p), np.where(closed, Tu2, Tu), np.where(closed, Tb2, Tb), np.where(closed, x, xb)
                T = np.where(closed, (1 - x) * Tu2 + x * Tb2, T)
                y = np.where(closed, spent + (1 - spent) * x, y)
            half = 0.5 * (p + p_was) * change
            work += half
            if period == 720 and (k * step < 180 or k * step >= 540):
                pump += half
            higher = p > p_max
            p_max, at_max = np.where(higher, p, p_max), np.where(higher, (k + 1) * step - fire, at_max)
            air.move(mi_dot, me_dot, T_here, y_here, p_ex, dt)
            if last:
                pressure[:, int(k * step // 2)] = p_was  # of steps shorter than that, the last one
            if last and trace:
                lines.append((np.full(n, (k + 1) * step - fire), p, T, V2, np.where(closed, xb, 0.0), air.p_in, air.p_out, mi_dot, me_dot, Tu, Tb, closed))
        trapped = mu0 * (1 - spent)  # fresh mixture when the valves had closed
        T_out = out_h / np.maximum(out_m, 1e-9) / CP_SPENT
        if not last:  # the spark: as early as is best, later when the last gas would light itself; and the turbine that drives the compressor
            pull = np.log(np.maximum(knock, 1e-3))
            pulled = np.where(knock > 1, pulled + np.maximum(e['knock_step'], 4 * pull), np.maximum(pulled - 0.3, 0))
            ca50 = np.clip(ca50 + np.where(pull > 0, 7.0, 5.6) * np.maximum(pull, -1.7), BEST_CA50, LAST_CA50)
            p_ex = _turbine(e, p_ex, T_out)
            hot = walls(e, film / (dt * steps), film_T / np.maximum(film, 1e-12), p_max)  # the metal takes the temperature at which it passes on what it gets
            for key, found in (('T_head', 'head'), ('T_crown', 'crown'), ('T_liner', 'liner')):
                e[key] = np.where(e['walls'] > 0, 0.3 * e[key] + 0.7 * hot[found], e[key])
    ca50 = np.where(told, ignite + whole * 0.465 - fire, ca50)
    out = dict(imep=work / swept, pmep=-pump / swept, filling=trapped * (1 - share) * R_AIR * AMBIENT_T / (AMBIENT_P * swept), air=trapped * (1 - share),
               fuel=np.where(e['direct'] > 0, trapped, induced) * share, burned_fuel=trapped * share, p_max=p_max, at_max=at_max, ca50=ca50, length=length, spent=spent,
               T_exhaust=T_out, heat=heat, knock=knock, end_T=end_T, T_burned=burning_T, p_exhaust=p_ex, piston_speed=piston_speed, through=out_m, spark=ignite - fire, pulled=pulled, swept=swept,
               gas_in=induced * (1 - share), film=film / (dt * steps), film_T=film_T / np.maximum(film, 1e-12), energy=trapped * share * released(e['phi'], fuel), pressure=pressure)
    if trace:
        out['trace'] = dict(zip(('angle', 'p', 'T', 'V', 'burned', 'p_in', 'p_ex', 'in_kg_s', 'out_kg_s', 'T_fresh', 'T_burned', 'closed'), (np.array(c).T for c in zip(*lines))))
    return out
