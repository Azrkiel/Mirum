"""Which parts of an engine ring, and whether its running rings them: valve springs, connecting rods, pistons' crowns and the crankshaft between two bearings. ``twist.py`` has the shaft's twist.

Every part is asked for its own frequency and then run through all speeds with the load it really gets, taken apart into orders, as one mass on one spring with a little loss. What counts is how much higher the load gets
than the part was sized for. docs/engines/vibration.md says what this was checked with and what is assumed. SI units."""
from __future__ import annotations

import numpy as np

from . import motion, parts, twist
from .layout import Layout

YOUNG = {parts.STEEL: 206e9, parts.TITANIUM: 114e9}
SPRING_G = 79.3e9  # Pa, of spring steel in shear
SPRING_SWING = 650e6  # Pa between a closed and an open valve: what nitrided and peened spring wire stands for long; an assumption
SPRING_ORDERS = 8.0  # turns of the cam that the spring's own frequency has to lie above: 8 to 13 is the usual rule
LOSS = 0.03  # of rods, pistons and shaft in their oil, loss factor; an assumption
SPRING_LOSS = 0.01  # of a spring with something that rubs on it; bare ones were measured at 0.007 and less


# ---------------------------------------------------------------- valve springs
def coil(wire: float, across: float, turns: float):
    """Hz of a coil spring between two plates: wire and mean diameter of the coil, m, and its working turns."""
    return wire / (2 * np.pi * across**2 * turns) * np.sqrt(SPRING_G / 2 / parts.STEEL)


def spring(lift, swing=SPRING_SWING):
    """Hz of the steel spring whose stress swings by ``swing`` over the valve's ``lift``. Wire, coil and turns drop out: a spring that is made of less steel rings higher and is pushed harder just as much."""
    return swing / (2 * lift * np.sqrt(2 * SPRING_G * parts.STEEL))


def surge(lift, period: float, rpm, hz: float, *, loss=SPRING_LOSS) -> np.ndarray:
    """How far the force at a spring's still end swings, over its swing in slow running, for every ``rpm`` of the shaft. ``lift``: the valve's over ``period`` degrees of the shaft, at even steps. The exact answer of an even
    spring whose one end is moved: the order n at z = pi n f / hz passes on z / sin z."""
    c = np.fft.rfft(lift)
    n = np.arange(len(c))
    z = np.pi * n * (np.atleast_1d(rpm)[:, None] * 6 / period) / hz * (1 - 0.5j * loss)
    z[:, 0] = 1e-9
    gain = np.where(n * 2 > len(lift) * 0.5, 0, z / np.sin(np.where(abs(z.imag) > 300, 1, z)))  # the highest orders are only the steps of the table
    force = np.fft.irfft(c * gain, len(lift), axis=1)
    return (force.max(1) - force.min(1)) / (lift.max() - lift.min())


# ---------------------------------------------------------------- rods, crowns, shaft
def rod_section(shank, width, bore) -> dict:
    """The H of a rod's shank: as wide along the shaft as its big end, as high across it as ``complete/crank.py`` draws it, and with flanges as thick as the area asks."""
    high, web = 0.32 * bore, 0.62 * width
    flange = np.maximum((shank - web * high) / (2 * (width - web)), 0.003)
    return {'area': web * high + 2 * flange * (width - web), 'swing': width * high**3 / 12 - (width - web) * (high - 2 * flange) ** 3 / 12, 'along': 2 * flange * width**3 / 12 + (high - 2 * flange) * web**3 / 12}


def beam(inertia, area, length, young, density):
    """Hz of a beam that both ends hold but let lean."""
    return np.pi / 2 / length**2 * np.sqrt(young * inertia / density / area)


def plate(thick, radius, young=72e9, density=2770.0, *, clamped: bool = True):
    """Hz of a round plate, clamped or only supported at its edge (Leissa)."""
    return (10.216 if clamped else 4.935) / (2 * np.pi * radius**2) * np.sqrt(young * thick**2 / (12 * (1 - 0.3**2) * density))


def ring_up(load: np.ndarray, period: float, rpm: float, hz: float, *, loss=LOSS) -> np.ndarray:
    """The load that one mass on one spring of ``hz`` passes on when ``load`` comes over every ``period`` degrees of the shaft."""
    c = np.fft.rfft(load)
    ratio = np.arange(len(c)) * (rpm * 6 / period) / hz
    return np.fft.irfft(c / (1 - ratio**2 + 1j * loss), len(load))


def knock_hz(bore, T=2500.0):
    """Hz at which the gas of a knocking chamber rings from side to side (Draper)."""
    return 1.841 * np.sqrt(1.25 * 290.0 * T) / np.pi / bore


def _piston_load(q: Layout, found: dict, k: int, points: int = 2048) -> dict:
    """Over one cycle from the firing top, for engine ``k``: the gas on a piston (N), its speeding up over the square of the shaft's speed (m), and how the rod's push shares out along the throw."""
    def one(x):
        x = np.ravel(x)
        return float(x[k if len(x) > 1 else 0])
    e, t, period = {n: one(found['chamber'][n]) for n in ('bore', 'stroke', 'rod')}, found['cycle']['trace'], 360.0 if q.two_stroke else 720.0
    lead = one(found['chamber']['lead']) / 2 if q.kind == 'opposed' else 0.0
    x = np.arange(points) * period / points
    order = np.argsort(t['angle'][k] % period, kind='stable')
    p = np.interp(x, (t['angle'][k] % period)[order], t['p'][k][order], period=period)
    a, r = np.radians(x + lead), e['stroke'] / 2
    lean = np.arcsin(r * np.sin(a) / e['rod'])
    leg = e['rod'] * np.cos(lean)
    out = r * np.cos(a) + r * r * np.cos(2 * a) / leg + (r * r * np.sin(a) * np.cos(a)) ** 2 / leg**3  # the piston's way from its top, twice taken apart
    return {'x': x, 'period': period, 'gas': (p - 1.013e5) * np.pi / 4 * e['bore'] ** 2, 'goes': out, 'along': -np.cos(a + lean) / np.cos(lean)}


def study(q: Layout, found: dict, k: int, grade: parts.Grade) -> list[dict]:
    """Every part of engine ``k`` of a judged lot (with its trace) that this module knows: ``hz``, ``turns`` (the same over the shaft's turns at the highest speed), ``rise`` (its greatest load with ringing over that without, at the
    worst speed ``rpm``), ``limit`` and whether it ``holds`` (None where nothing is asked), in words ``how``."""
    from .heat import Piston
    from .section import Section
    from .tools.throw import throw

    def one(x):
        x = np.ravel(x)
        return float(x[k if len(x) > 1 else 0])
    s, e = {n: one(x) for n, x in found['sized'].items()}, {n: one(x) for n, x in found['chamber'].items()}
    top = one(found['rpm']) * 1.05
    speeds = np.linspace(1 / 7, 1, 241) * top
    rows = []

    def add(part, hz, rise, how, *, limit=None, ok=True):
        rise = np.asarray(rise)
        worst = int(rise.argmax())
        rows.append({'part': part, 'hz': float(hz), 'turns': float(hz / (top / 60)), 'rise': float(rise[worst]), 'rpm': float(speeds[worst]), 'limit': limit, 'holds': None if limit is None else bool(ok and rise[worst] <= limit), 'how': how})

    def rises(load, hz):
        """Over the speeds: the greatest load with ringing, over the greatest without at any speed."""
        slow, with_ = zip(*((np.ptp(f), np.ptp(ring_up(f, L['period'], rpm, hz))) for rpm in speeds for f in (load((rpm * np.pi / 30) ** 2),)))
        return np.array(with_) / max(slow)
    # valve springs
    if q.kind != 'opposed':
        air = 'air springs' in found.get('weight', {}) and one(found['weight']['air springs']) > 0
        x = np.arange(0, 720, 0.5) - 360
        for name, way in (('inlet', 'in'), ('exhaust', 'ex')):
            lift, hz = e[f'lift_{way}'], spring(e[f'lift_{way}'])
            turns = hz / (top / 120)
            rise = surge(motion.lift_shape(x / (e[f'open_{way}'] / 2)) * lift, 720, speeds, hz)
            add(f'{name} valve spring, if of steel', hz, rise, f'{turns:.1f} turns of its cam at the highest speed, {SPRING_ORDERS:g} are asked' + ('; this engine has air springs, which have no coils to ring' if air else ''), limit=None if air else np.inf, ok=turns >= SPRING_ORDERS)
    # rods, with the piston on top of them
    L, young = _piston_load(q, found, k), YOUNG[grade.rod_density]
    goes = s['one_piston'] + 0.32 * s['one_rod']
    h = rod_section(s['shank'], s['rod_width'], e['bore'])

    def push(w2):
        return L['gas'] - goes * L['goes'] * w2
    hz = np.sqrt(young * h['area'] / (e['rod'] - 0.55 * s['pin'] - 0.5 * s['wrist']) / goes) / 2 / np.pi
    add('rod, longer and shorter with its piston', hz, rises(push, hz), 'pushed by gas and piston', limit=1.05)
    hz = beam(h['swing'], h['area'], e['rod'], young, grade.rod_density)
    add('rod, bending as it swings', hz, 1 / abs(1 - (3 * speeds / 60 / hz) ** 2), 'swung by the crank, up to three times a turn', limit=1.05)
    hz = beam(h['along'], h['area'], e['rod'], young, grade.rod_density)
    add('rod, bending along the shaft', hz, np.ones_like(speeds), 'nothing in this model pushes it that way')
    # the crown
    thick = one(found['metal']['crown_thick'])
    body = Piston(e['bore'], thick, height=max(0.55 * e['bore'], s['height'] + 0.003), cell=0.001)
    metal = Section(body.solid, body.cell, young=72e9, density=2770.0)
    hz, _ = metal.lowest(2 * metal.near(z=round(s['height'] / body.cell) * body.cell) + 1)
    add("piston's crown, like a drum", hz, rises(lambda w2: L['gas'] - 0 * w2, hz), f'pushed by the gas; knocking gas rings at about {knock_hz(e["bore"]):,.0f} Hz and could ring it', limit=1.05)
    # the shaft between two bearings
    if q.kind != 'ring':
        k_bend, moves = throw({**s, 'stroke': e['stroke']}, heavy=True, across=8, bend=True)
        hz = np.sqrt(k_bend / (moves + q.spokes * 0.68 * s['one_rod'])) / 2 / np.pi
        fires = np.round(np.array(twist.turning(q).fires[:q.spokes]) / L['period'] * len(L['x'])).astype(int)
        add('crankshaft, bending between two bearings', hz, rises(lambda w2: sum(np.roll(push(w2) * L['along'], n) for n in fires), hz),
            'the lowest that it can be: bearings that let it lean, and every throw in step with its neighbours. A hint, not a check')
    return rows


def main() -> None:
    """The table of real engines in docs/engines/vibration.md."""
    from . import engine, published
    print('| Engine | Springs, if of steel: turns of the cam at the highest speed, force with surge over that without | Rod, longer and shorter: Hz, more load | Rod, bending as it swings | Crown | Gas of a knock |\n|---|---|---|---|---|---|')
    for real in published.ENGINES:
        found = engine.judge(published._numbers(real, np.full((1, 9), 0.5)), real.layout, real.bar is not None, engine.Brief(grade=real.grade, fuel=real.fuel, power=1.0, room=(9, 9, 9)), second=False, detail=True, cycles=5, trace=True)
        print(table_row(real.name, study(real.layout, found, 0, parts.GRADES[real.grade]), float(np.ravel(found['chamber']['bore'])[0])), flush=True)


def table_row(name: str, rows: list[dict], bore: float) -> str:
    by = {r['part']: r for r in rows}
    springs = [by[f'{n} valve spring, if of steel'] for n in ('inlet', 'exhaust')]
    others = [by[n] for n in ('rod, longer and shorter with its piston', 'rod, bending as it swings', "piston's crown, like a drum")]
    return f'| {name} | ' + ' and '.join(f'{r["turns"] * 2:.1f} ({r["rise"]:.1f})' for r in springs) + ' | ' + ' | '.join(f'{r["hz"]:,.0f}, {max(r["rise"] - 1, 0) * 100:.1f} %' for r in others) + f' | {knock_hz(bore):,.0f} |'


if __name__ == '__main__':
    main()
