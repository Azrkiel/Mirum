"""Does the fuel arrive? From the tank to every injector, through each line and joint, in the time that there is.

The system is a chain of parts, each named and joined to the next: tank, lift pump, filter, supply line, high-pressure pumps on a cam, a rail for every bank and an injector for every cylinder.
``design`` sizes it for an engine, ``connected`` walks every joint, and ``simulate`` runs it over turns of the engine: pump strokes push fuel in, injectors let it out, and the
rail's pressure follows from how little petrol can be squeezed. What each cylinder got is counted.

Not simulated: waves inside the rail, injector needle bounce, vapour in a hot line (the margin to boiling is given), spray on the walls."""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from .gas import AFR, DENSITY, FUELS
from .layout import Layout, turning

STIFF = 1.0e9  # Pa: how petrol at 60 C resists being squeezed at 200 bar
THIN = {'petrol': 0.45e-3, 'e85': 0.95e-3}  # Pa s
BOILS = {'petrol': 1.6e5, 'e85': 1.0e5}  # Pa: pressure below which it boils in a line at 70 C
RAIL_BAR = 350.0  # what Bosch's HDEV 5.2 and 6 are made for
LARGEST = 2000 / 60e3 * np.sqrt(700 / 684)  # kg/s at 100 bar: the largest HDEV 5.2 (2,000 g/min of n-heptane)
PUMP_CC = 1.1e-6  # m3 a stroke: Bosch's HDP 5


@dataclass(frozen=True)
class Part:
    name: str
    kind: str
    after: str  # what it is joined to, upstream; '' for the tank
    bore: float = 0.0  # m
    long: float = 0.0  # m
    rating: float = 0.0  # Pa it stands
    size: float = 0.0  # m3, kg/s or m3 a stroke, by kind


def _wall(flow, bore, density, thin, long, bends=4):
    """Pa lost along a line: Darcy with Blasius' friction, and its bends."""
    speed = flow / density / (np.pi / 4 * bore**2)
    re = max(density * speed * bore / thin, 1.0)
    f = 64 / re if re < 2300 else 0.316 / re**0.25
    return (f * long / bore + 0.4 * bends) * 0.5 * density * speed**2, speed


def design(q: Layout, *, fuel: str, per_cycle: float, rpm: float, tank_to_engine: float = 1.6, bank_length: float = 0.5, bar: float = RAIL_BAR) -> dict:
    """The parts for an engine that burns ``per_cycle`` kg per cylinder and cycle at ``rpm``."""
    rho, turns = DENSITY[FUELS.index(fuel)], 60.0 if q.two_stroke else 120.0
    flow = per_cycle * q.cylinders * rpm / turns
    window = (150.0 if q.two_stroke else 260.0) / (6 * rpm)  # s in which fuel may go in: valves closed to the spark in a two-stroke, intake stroke and half of the compression in a four-stroke
    need = per_cycle / (0.85 * window - 0.4e-3) if 0.85 * window > 0.5e-3 else np.inf  # 0.4 ms to open and close
    rated = need / np.sqrt(max(bar - 80, 20) / 100)  # against the pressure in the cylinder, as flow at 100 bar
    each = int(np.ceil(rated / LARGEST)) if np.isfinite(rated) else 99
    banks = q.spokes * (q.shafts if q.kind == 'crank' else 1) if q.kind != 'ring' else 1
    lobes, cam = 3, rpm if q.two_stroke else rpm / 2
    lobes = 2 if cam > 6000 else lobes
    pumps = int(np.ceil(flow * 1.35 / (PUMP_CC * 0.80 * rho * lobes * cam / 60)))
    line = max(0.006, np.sqrt(flow * 1.35 / rho / (np.pi / 4 * 2.2)))  # 2.2 m/s
    parts = [Part('tank', 'tank', '', size=0.08), Part('lift pump', 'lift', 'tank', bore=line, rating=8e5, size=flow * 1.6), Part('filter', 'filter', 'lift pump', bore=line, rating=8e5),
             Part('supply line', 'line', 'filter', bore=line, long=tank_to_engine, rating=10e5)]
    parts += [Part(f'high-pressure pump {k + 1}', 'pump', 'supply line', bore=0.008, rating=500e5, size=PUMP_CC) for k in range(pumps)]
    small = max(0.004, np.sqrt(flow * 1.35 / max(pumps, 1) / rho / (np.pi / 4 * 6.0)))
    volume = max(8.0e-5, 640 * per_cycle / rho)  # one injection takes the rail's pressure down by about 5 %, two that overlap by 10, the pumps fill it up meanwhile
    for b in range(banks):
        fed = [f'high-pressure pump {k + 1}' for k in range(pumps) if k % banks == b] or [f'high-pressure pump {b % max(pumps, 1) + 1}']
        parts.append(Part(f'rail {b + 1}', 'rail', fed[0], bore=np.sqrt(volume / bank_length / (np.pi / 4)), long=bank_length, rating=500e5, size=volume))
        parts += [Part(f'pipe from {p} to rail {b + 1}', 'line', p, bore=small, long=0.35, rating=500e5) for p in fed]
    for c in range(q.cylinders):
        bank = c * banks // q.cylinders if q.kind != 'crank' else (c % q.spokes) + q.spokes * (c // (q.spokes * q.rows))
        parts += [Part(f'injector {c + 1}{chr(97 + k) if each > 1 else ""}', 'injector', f'rail {bank + 1}', bore=0.006, rating=350e5, size=min(rated / max(each, 1), LARGEST)) for k in range(min(each, 4))]
    return {'fuel': fuel, 'bar': bar, 'flow': flow, 'window_ms': window * 1e3, 'injectors_each': each, 'pumps': pumps, 'lobes': lobes, 'cam_per_turn': 1.0 if q.two_stroke else 0.5, 'banks': banks,
            'parts': parts, 'supply_bar': 6.0, 'per_cycle': per_cycle, 'rpm': rpm}


def connected(system: dict) -> list[str]:
    """What is wrong with the joints; empty when fuel can go from the tank to every injector and nothing carries more than it stands."""
    parts = {p.name: p for p in system['parts']}
    wrong = []
    if len(parts) != len(system['parts']):
        wrong.append('Two parts have the same name')
    for p in system['parts']:
        seen, at = set(), p
        while at.after:
            if at.after not in parts:
                wrong.append(f'{p.name}: {at.name} is joined to {at.after}, which is not there')
                break
            if at.name in seen:
                wrong.append(f'{p.name}: its way back to the tank runs in a circle')
                break
            seen.add(at.name)
            at = parts[at.after]
        else:
            if at.kind != 'tank':
                wrong.append(f'{p.name} has no way back to the tank')
        carries = system['bar'] * 1e5 * 1.1 if p.kind in ('rail', 'injector', 'pump') or ' to rail ' in p.name else (system['supply_bar'] * 1e5 if p.kind in ('line', 'filter', 'lift') else 0)
        if p.rating and p.rating < carries - 1 and not (p.kind == 'injector' and p.rating >= system['bar'] * 1e5):
            wrong.append(f'{p.name} stands {p.rating / 1e5:.0f} bar and carries {carries / 1e5:.0f}')
    return wrong


def simulate(system: dict, q: Layout, *, rpm: float | None = None, per_cycle: float | None = None, cycles: int = 12, blocked: tuple = (), step: float = 1.0) -> dict:
    """The rails over ``cycles`` cycles. ``blocked``: names of parts that pass nothing, to see what a fault does."""
    rpm, per_cycle = rpm or system['rpm'], per_cycle or system['per_cycle']
    fuel, rho = system['fuel'], DENSITY[FUELS.index(system['fuel'])]
    period = 360.0 if q.two_stroke else 720.0
    parts = {p.name: p for p in system['parts']}
    cut = set(blocked)

    def open_way(p):
        while True:
            if p.name in cut:
                return False
            if not p.after:
                return p.kind == 'tank'
            if p.after not in parts:
                return False
            p = parts[p.after]
    line = parts['supply line']
    flow = per_cycle * q.cylinders * rpm / (60 if q.two_stroke else 120)
    lost, speed = _wall(flow, line.bore, rho, THIN[fuel], line.long)
    arrives = (system['supply_bar'] * 1e5 - lost - 0.3e5) if open_way(line) else 0.0
    rails = [p for p in system['parts'] if p.kind == 'rail']
    pipes = [(p, parts[p.after], int(p.name.rsplit(' ', 1)[1]) - 1) for p in system['parts'] if ' to rail ' in p.name]
    feeds = [(pump, r) for pipe, pump, r in pipes if arrives > BOILS[fuel] + 0.5e5 and open_way(pump) and pipe.name not in cut]
    fires = np.array(turning(q).fires)
    fires = np.concatenate([(fires + s * period / max(q.cylinders, 1)) % period for s in range(q.shafts)]) if q.shafts > 1 and q.kind == 'crank' else fires
    want = system['bar'] * 1e5
    p_rail = np.full(len(rails), want)
    dt = step / (6 * rpm)
    got = np.zeros((cycles, q.cylinders))
    injectors = [[p for p in system['parts'] if p.kind == 'injector' and p.name.rstrip('abcd') == f'injector {c + 1}'] for c in range(q.cylinders)]
    low, high, trail = np.inf, 0.0, []
    begins = fires - 300.0 if not q.two_stroke else fires - 170.0  # start of injection: early in the intake stroke
    ends = np.full(q.cylinders, np.nan)
    longest = system['window_ms'] / 1e3 * system['rpm'] / rpm
    trim = np.ones(q.cylinders)  # what the control unit has learnt from each cylinder's exhaust
    for cycle in range(cycles):
        # the control unit asks for a time from the pressure that it measures
        times = np.zeros(q.cylinders)
        for c, own in enumerate(injectors):
            rail = _rail_of(own, rails)
            rate = sum(i.size for i in own) * np.sqrt(max(p_rail[rail] - 40e5, 1e5) / 100e5)
            times[c] = trim[c] * per_cycle / max(rate, 1e-9) + 0.0002 if own else 0
        times = np.minimum(times, longest)
        for k in range(int(period / step)):
            at = k * step
            push = np.zeros(len(rails))
            # each pump gives a hump of flow for every lobe; the control valve holds back what the rail does not need
            for n, (pump, r) in enumerate(feeds):
                phase = np.radians((at * system['cam_per_turn'] * system['lobes'] + 360.0 * n / max(len(feeds), 1)) % 360)
                rate = pump.size * 0.80 * system['lobes'] * system['cam_per_turn'] * rpm / 60 * max(np.pi * np.sin(phase), 0) if np.sin(phase) > 0 else 0.0
                share = sum(1 for other, _ in feeds if other is pump)
                push[r] += rate / share * np.clip((want * 1.02 - p_rail[r]) / (0.03 * want), 0, 1)
            out = np.zeros(len(rails))
            for c, own in enumerate(injectors):
                since = ((at - begins[c]) % period) / (6 * rpm)
                if since < times[c]:
                    rail = _rail_of(own, rails)
                    inside = 2e5 + 38e5 * (since / max(longest, 1e-6)) ** 4
                    rate = sum(i.size for i in own if open_way(i)) * np.sqrt(max(p_rail[rail] - inside, 0) / 100e5) * min(since / 0.0002, (times[c] - since) / 0.0002, 1)
                    out[rail] += rate / rho
                    got[cycle, c] += rate * dt
                    ends[c] = (begins[c] + since * 6 * rpm) - fires[c]
            for r, rail in enumerate(rails):
                p_rail[r] = max(p_rail[r] + STIFF / rail.size * (push[r] - out[r]) * dt, 0.0)
            if cycle >= cycles - 2:
                low, high = min(low, p_rail.min()), max(high, p_rail.max())
                if k % 4 == 0:
                    trail.append((at + (cycle - cycles + 2) * period, *(p_rail / 1e5)))
        trim = np.clip(trim * (1 + 0.7 * (1 - got[cycle] / per_cycle)), 0.75, 1.25)
    last = got[-3:].mean(axis=0)
    checks = [('Every joint leads from the tank to an injector and stands its pressure', not connected(system) and not cut, '; '.join(connected(system))),
              ('Fuel reaches the high-pressure pumps without boiling in the line', arrives > BOILS[fuel] + 0.5e5, f'{arrives / 1e5:.1f} bar arrives, it boils below {BOILS[fuel] / 1e5:.1f}'),
              ('Every cylinder gets its fuel, within 2 %', bool(np.all(np.abs(last / per_cycle - 1) < 0.02)), f'{(last / per_cycle - 1).min():+.1%} to {(last / per_cycle - 1).max():+.1%}'),
              ('The rail stays within 10 % of its pressure', low > 0.90 * want and high < 1.10 * want, f'{low / 1e5:.0f} to {high / 1e5:.0f} bar'),
              ('The injectors have closed before the spark', bool(np.all(ends < -25)), f'the last closes {-np.nanmax(ends):.0f} degrees before the top' if np.isfinite(ends).any() else 'none opened')]
    return {'delivered': last, 'wanted': per_cycle, 'low_bar': low / 1e5, 'high_bar': high / 1e5, 'arrives_bar': arrives / 1e5, 'line_speed': speed, 'trail': trail, 'ends': ends,
            'checks': [{'name': a, 'passed': bool(b), 'says': c} for a, b, c in checks]}


def _rail_of(own, rails) -> int:
    return next((k for k, r in enumerate(rails) if own and r.name == own[0].after), 0)


def table(system: dict) -> list[dict]:
    """The parts as plain rows, to print or save."""
    return [asdict(p) for p in system['parts']]


def air_for(fuel_kg: float, phi: float, fuel: str) -> float:
    return fuel_kg * AFR[FUELS.index(fuel)] / phi
