"""Everything electric at 12 V: what each part draws, where it sits, which fuse and relay it gets, how thick its wire has to be, and whether the battery can start the engine through all of it.

A carbon tub is no good conductor, so every wire has a wire back. ``netlist`` writes the whole net, relays with their coils included, for Mirum's circuit engine (``mirum circuit``)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

COPPER = 0.0193  # ohm mm2/m at 60 C
SIZES = (0.35, 0.5, 0.75, 1.0, 1.5, 2.5, 4.0, 6.0, 10.0, 16.0, 25.0, 35.0, 50.0, 70.0, 95.0, 120.0)  # mm2, as wires for cars are sold (ISO 6722)
FUSES = (3, 5, 7.5, 10, 15, 20, 25, 30, 40, 50, 60, 80, 100, 125, 150, 200, 300, 400, 500, 600, 750)  # A
VOLTS = 13.5


@dataclass(frozen=True)
class Load:
    name: str
    watts: float
    x: float  # m from the nose
    relay: str = ''  # what switches it: '' for a transistor in a control unit
    share: float = 1.0  # of the time at full power
    short: bool = False  # only for seconds


def carries(size) -> float:
    """A that a wire holds in a bundle at 60 C around it."""
    return 11.0 * size**0.62


def loads(car) -> list[Load]:
    from engines.car import electrics
    a, c, p = car.at, car.card, car.plan
    n = p.engines
    small, _ = electrics(c['cylinders'], c['fires'] / c['cylinders'], n)
    engine = sum(a.get('rear_engine', a.get('front_engine'))) / 2
    side = car.pods['x']
    tank = sum(a['tank']) / 2
    crank = c['crank'] * 26 / 0.55
    out = [Load('starter', crank, engine, 'starter relay', 0.0, True), Load('coils and injectors', small, engine, 'main relay'), Load('engine control unit', 60 * n, a['wall'], 'main relay'), Load('fuel pumps', 210 * n, tank, 'fuel pump relay'),
           Load('water pumps', 380 * n, engine, 'water pump relay', 0.8), Load('oil pump of the gearbox', 120, a['rear'], 'water pump relay'), Load('radiator fans', 480, side, 'fan relay', 0.3), Load('gear and clutch actuators', 260, a['rear'], 'main relay', 0.3),
           Load('brakes with ABS', 420, a['front'], 'brake relay', 0.1, True), Load('steering assistance', 380, a['front'], 'steering relay', 0.3), Load('headlamps', 130, 0.45, 'light relay'), Load('tail and brake lamps', 45, a['end'] - 0.1, 'light relay'),
           Load('wiper and washer', 90, a['hip'] - 0.5, 'wiper relay', 0.5), Load('climate', 520, a['feet'] + 0.2, 'climate relay', 0.6), Load('screen, radio, cameras', 95, a['feet'] + 0.4, 'comfort relay'), Load('doors, windows, horn', 160, a['hip'], 'comfort relay', 0.1, True),
           Load('flaps and diffuser drives', 240, a['rear'], 'aero relay', 0.3), Load('nose lift', 300, a['front'], 'aero relay', 0.0, True)]
    if car.wing:
        out.append(Load('wing drive', 280, a['end'] - 0.2, 'aero relay', 0.2))
    if p.hybrid:
        out.append(Load('pump of the electric loop', 250, side, 'water pump relay', 0.8))
    if p.fan:
        out.append(Load('fan control', 40, a['rear'], 'main relay'))
    return out


def harness(car) -> dict:
    """Every circuit with its wire, fuse and relay; and what all of it weighs."""
    a = car.at
    box = a['feet'] + 0.75  # battery and fuse box under the driver's legs, behind the crash structure
    rows, relays = [], {}
    for q in loads(car):
        amps = q.watts / (VOLTS if q.name != 'starter' else 10.5)
        long = abs(q.x - box) * 1.12 + 0.7
        lost = 0.5 if q.name == 'starter' else 0.025 * VOLTS
        need = 2 * long * amps * COPPER / lost
        size = next((s for s in SIZES if s >= need and carries(s) * (3.0 if q.short else 1.0) >= amps * 1.15), SIZES[-1])
        fuse = next((f for f in FUSES if f >= amps * 1.3), FUSES[-1])
        if not q.short and carries(size) < fuse:  # the fuse goes before the wire gets hot
            size = next((s for s in SIZES if carries(s) >= fuse), size)
        rows.append({'name': q.name, 'watts': q.watts, 'amps': amps, 'long': long, 'size': size, 'fuse': fuse, 'relay': q.relay, 'drop': 2 * long * amps * COPPER / size, 'kg': 2 * long * size * 8.96e-3 * 1.28, 'steady': q.watts * q.share, 'x': q.x})
        if q.relay:
            relays.setdefault(q.relay, 0.0)
            relays[q.relay] += amps
    steady = sum(r['steady'] for r in rows)
    start = rows[0]['amps']
    signals = 6.5  # kg of thin wires for sensors and data
    battery = max(5.2, 0.0125 * start * 1.5 + 1.0)  # lithium iron phosphate: some 80 A of cold start for a kilogram
    return {'rows': rows, 'relays': relays, 'steady': steady, 'start': start, 'wires_kg': sum(r['kg'] for r in rows) + signals, 'relays_kg': 0.045 * len(relays) + 0.9, 'battery_kg': battery, 'box': box, 'longest': max(r['long'] for r in rows)}


KEY, CRANK, LET_GO, OFF = 0.02, 0.06, 0.11, 0.14  # s: the key closes, the starter button is pressed and let go, the key opens


def netlist(car) -> str:
    """The net as a SPICE deck. Battery, key and starter button; every relay has a coil that pulls its contact, with a diode across it; every load has its fuse, its wire there and its wire back."""
    w = harness(car)
    inner = 0.0035 * 5.2 / w['battery_kg']  # ohm of the battery
    lines = ['* Everything at 12 V in the car: battery, fuses, relays, wires and loads, made by Mirum', 'VBAT raw 0 13.2', f'RBAT raw bus {inner:.6f}', f'VKEY turn 0 PWL(0 0 {KEY} 0 {KEY + 1e-4} 5 {OFF} 5 {OFF + 1e-4} 0)', f'VPUSH push 0 PWL(0 0 {CRANK} 0 {CRANK + 1e-4} 5 {LET_GO} 5 {LET_GO + 1e-4} 0)',
             'SKEY bus key turn 0 hand', 'RKEY key 0 10k', 'SGO key go push 0 hand', 'RGO go 0 10k', '.model hand SW(VT=2.5 VH=0.5 RON=0.02 ROFF=1e7)', '.model contact SW(VT=6.2 VH=2.0 RON=0.0015 ROFF=1e7)', '.model free D(IS=1e-9 N=1.4)']
    names = {}
    for k, relay in enumerate(sorted(w['relays'])):
        from_ = 'go' if relay == 'starter relay' else 'key'
        names[relay] = f'r{k}'
        lines += [f'* {relay}', f'RC{k} {from_} c{k} 1', f'LC{k} c{k} d{k} 0.25', f'RD{k} d{k} 0 85', f'DC{k} 0 {from_} free' if k == 0 or relay == 'starter relay' else f'RX{k}b {from_} 0 100k', f'S{k} bus r{k} d{k} 0 contact', f'RX{k} r{k} 0 1e6']
    for k, r in enumerate(w['rows']):
        volts = 10.5 if r['name'] == 'starter' else VOLTS
        wire = r['long'] * COPPER / r['size']
        lines += [f'* {r["name"]}: {r["size"]:g} mm2, {r["long"]:.1f} m there and back, fuse {r["fuse"]:g} A', f'RF{k} {names[r["relay"]] if r["relay"] else "bus"} f{k} {0.09 / r["fuse"]:.6f}', f'RA{k} f{k} p{k} {wire:.6f}', f'RL{k} p{k} m{k} {volts**2 / max(r["watts"], 1):.5f}', f'RB{k} m{k} 0 {wire:.6f}']
    lines += ['.tran 0.0002 0.17', '.end']
    return '\n'.join(lines) + '\n'


def check(car, run) -> tuple[list[dict], dict]:
    """The whole net in the circuit engine (``run``: ``mirum_terminal.circuits.engine.Engine.run``): do the relays pull and hold, what arrives at every load, and what does the starter leave for the rest?"""
    rows = harness(car)['rows']
    report = run({'deck': netlist(car), 'watch': ['V(bus)', 'V(key)', *(f'V(p{k},m{k})' for k in range(len(rows)))], 'measure': True})
    if 'refusal' in report or not report.get('results'):
        return [{'name': 'The wiring can be simulated', 'passed': False, 'says': str(report.get('refusal', {}).get('message', ''))}], {}
    result = report['results'][0]
    t = np.array(result['x']['values'], float)
    bus, key, *at = (np.array(s['values'], float) for s in result['signals'])
    calm, crank, off = (t > KEY + 0.02) & (t < CRANK - 0.002), (t > CRANK + 0.02) & (t < LET_GO - 0.002), t > OFF + 0.02
    share = [float((v[calm] / bus[calm]).min()) if r['name'] != 'starter' else 1.0 for v, r in zip(at, rows)]
    worst = int(np.argmin(share))
    pulled = max((float(t[np.argmax(v > 0.8 * bus)]) - KEY for v, r in zip(at, rows) if r['relay'] and r['name'] != 'starter'), default=0.0)
    held = min(float((v[crank] / bus[crank]).min()) for v, r in zip(at, rows) if r['name'] != 'starter')
    left = max(float(np.abs(v[off]).max()) for v, r in zip(at, rows) if r['relay'])
    starter, unit = at[0][crank], float(bus[crank].min())
    found = {'time': t, 'bus': bus, 'loads': {r['name']: v for r, v in zip(rows, at)}, 'starter_volts': float(starter.min()), 'bus_low': unit}
    return [{'name': 'Every relay pulls when the key turns', 'passed': 0 < pulled < 0.015, 'says': f'the slowest after {pulled * 1e3:.1f} ms'},
            {'name': 'Every load gets at least 95 % of the voltage of the battery', 'passed': share[worst] > 0.95, 'says': f'least: {rows[worst]["name"]}, {share[worst]:.1%}'},
            {'name': 'The starter gets its 9.5 V through its wires', 'passed': float(starter.min()) > 9.5, 'says': f'{starter.min():.1f} V at {starter.min() / (10.5**2 / rows[0]["watts"]):.0f} A'},
            {'name': 'While it turns, the control units keep 9 V and no relay lets go', 'passed': unit > 9.0 and held > 0.9, 'says': f'{unit:.1f} V'},
            {'name': 'With the key off every relay lets go, and its coil does no harm', 'passed': left < 0.2 and float(key[off].min()) > -2.0 and float(np.abs(key).max()) < 20, 'says': f'{left:.2f} V left, {key.min():.1f} V on the key wire at the least'}], found
