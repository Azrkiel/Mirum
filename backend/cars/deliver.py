"""What a proven car is saved as: the car as numbers to change and judge again, a scorecard, tables of parts, speeds, wires and suspension, and every part as a solid."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from . import crash, flex, harsh, rivals
from .tyres import SHOWN

NOTE = ('A prediction, not a measurement, and not a car that is ready to build or to drive on a road. Not simulated: a crash at an angle, from the side or into a pole, and injuries, tyres above the speed that their makers test, how the air changes where the body bends, flutter, '
        'gusts and other cars, noise, exhaust clean-up, wear, and everything that comfort asks for. Seats, dash, pedals, lamps, pumps and control units are stand-in shapes with a sensible size and weight.')
MADE = {'designed': 'designed: its shape was searched or worked out part by part', 'sized': 'sized by a rule that fits real parts', 'stand-in': 'a stand-in shape and weight'}
GROUPS = ('Body', 'Glass and lamps', 'Wheels and brakes', 'Suspension and steering', 'Engine', 'Gearbox and drive', 'Turbos and charge air', 'Exhaust', 'Water, oil and radiators', 'Fuel', 'Tub, frames and crash tubes', 'Cabin', 'Battery, relays and wires', 'Motors, traction battery and high voltage')
COLORS = {'paint': [0.42, 0.03, 0.05], 'glass': [0.09, 0.11, 0.14], 'carbon': [0.12, 0.12, 0.13], 'black': [0.06, 0.06, 0.07], 'lens': [0.85, 0.90, 0.95], 'red': [0.80, 0.06, 0.05], 'metal': [0.68, 0.70, 0.73], 'gold': [0.72, 0.52, 0.18], 'rubber': [0.07, 0.07, 0.07], 'steel': [0.55, 0.57, 0.60],
          'titanium': [0.60, 0.55, 0.50], 'liner': [0.75, 0.75, 0.72], 'cast': [0.50, 0.52, 0.55], 'cover': [0.55, 0.08, 0.08], 'hot': [0.55, 0.38, 0.25], 'tub': [0.17, 0.18, 0.20], 'fins': [0.36, 0.37, 0.39], 'tank': [0.24, 0.27, 0.36], 'seat': [0.28, 0.13, 0.10], 'blue': [0.12, 0.33, 0.75], 'battery': [0.13, 0.42, 0.24],
          'board': [0.04, 0.34, 0.15], 'relay': [0.10, 0.10, 0.11], 'fuse': [0.90, 0.58, 0.10], 'wire': [0.93, 0.52, 0.05], 'cable': [0.98, 0.38, 0.02], 'wheel': [0.30, 0.30, 0.32], 'disc': [0.40, 0.40, 0.42], 'spring': [0.75, 0.10, 0.10]}


def group(name: str, colour: str) -> str:
    """Which of ``GROUPS`` a part belongs to."""
    n = name
    if colour == 'cable' or 'electric loop' in n or n.startswith(('traction battery', 'front motor', 'motor at the gearbox', 'inverter', 'generator on')):
        return 'Motors, traction battery and high voltage'
    if n.startswith(('floor', 'diffuser')) or colour == 'paint':
        return 'Body'
    if n.startswith('engine,') and 'manifold' not in n and 'inlet box' not in n:
        return 'Engine'
    if n.startswith('oil '):
        return 'Water, oil and radiators'
    if colour in ('glass', 'lens') and 'screen' != n or n in ('tail lamp',):
        return 'Glass and lamps'
    if any(k in n for k in ('wiring loom', 'knot of', 'battery', 'relay', 'fuse', 'control unit', 'starter', 'generator', 'drive of the', 'pump of the nose', 'actuators', 'climate')):
        return 'Battery, relays and wires'
    if n.startswith(('front ', 'rear ')) and any(k in n for k in ('tyre', 'rim', 'disc', 'caliper', 'pad', 'wheel nut', 'wheel bearing', 'hub')) or n.startswith(('brake line', 'brake duct')) or n.startswith('ABS'):
        return 'Wheels and brakes'
    if any(k in n for k in ('wishbone', 'pushrod', 'rocker', 'damper', 'spring', 'upright', 'track rod', 'roll bar', 'steering rack', 'bracket')):
        return 'Suspension and steering'
    if any(k in n for k in ('gear', 'clutch', 'differential', 'half shaft', 'pinion', 'bevel', 'output shaft', 'main shaft', 'input shaft', 'shaft along', 'propeller')):
        return 'Gearbox and drive'
    if any(k in n for k in ('silencer', 'catalyst', 'tail pipe', 'open exhaust pipe', 'exhaust manifold', 'turbo to catalyst')):
        return 'Exhaust'
    if any(k in n for k in ('turbo', 'turbine', 'compressor', 'bearing housing', 'charge cooler', 'air filter', 'inlet box')):
        return 'Turbos and charge air'
    if any(k in n for k in ('water', 'radiator')):
        return 'Water, oil and radiators'
    if any(k in n for k in ('fuel', 'filler', 'injectors')):
        return 'Fuel'
    if 'engine' in n:
        return 'Engine'
    if any(k in n for k in ('tub', 'frame', 'crash', 'hoop', 'roof bar', 'bumper')):
        return 'Tub, frames and crash tubes'
    if any(k in n for k in ('seat', 'steering wheel', 'steering column', 'dash', 'screen', 'pedal')):
        return 'Cabin'
    return 'Body'


def words(car) -> str:
    text = car.plan.words()
    return text[0].upper() + text[1:]


def others() -> list:
    """Laps of Mirum's own track by real cars, driven by the same simulator: (name, s), the fastest first."""
    from . import published, road
    s, bend = road.track(road.RING)
    return sorted(((q.name, float(road.lap(q.runner, s, bend))) for q in published.CARS if q.name.startswith(('Czinger', 'Mercedes', 'Rimac', 'Bugatti'))), key=lambda q: q[1])


def facts(proof: dict) -> list:
    car, d = proof['car'], proof['detail']
    s, back, c = proof['spread']['top_kmh'], d['back_run'], car.card
    n = car.plan.engines
    hp = 1 / 0.7457
    up = back['run']['speed']
    free = f'{d["top"] * 3.6:.0f} km/h, likely range {s[0]:.0f} to {s[2]:.0f} km/h'
    return [['Top speed', f'{min(d["top"], car.make.rated) * 3.6:.0f} km/h' + (', where the tyres set the end' if d['top'] >= car.make.rated * 0.999 else '')], ['what power, air and gears would allow', free], ['Fastest measured car that is sold (Yangwang U9 Xtreme, one way)', f'{SHOWN * 3.6:.1f} km/h'], ['Rating of its tyres' if car.make.sold else 'Rating that its tyres would need', f'{car.make.rated * 3.6:.0f} km/h, {car.make.words}'],
            ['0 to 100, 200, 300, 400 km/h', ', '.join(f'{up[k]:.1f}' for k in (100, 200, 300, 400) if k in up) + ' s'], ['0 to 400 to 0 km/h', f'{back["time"]:.1f} s'], ['Lap of the test track', f'{d["lap"]:.1f} s'], ['the same lap, real cars in the same simulator', ', '.join(f'{name} {t:.1f} s' for name, t in others())],
            *([['with a passenger', f'{d["laden"]["back"]:.1f} s to 400 km/h and back, {d["laden"]["lap"]:.1f} s for the lap, every limit kept too' if all(m <= 0.005 for n, m in d['misses'].items() if n.endswith('with a passenger')) else 'not all limits are kept, see below']] if 'laden' in d else []),
            ['Power, likely', f'{c["power"] * n / 1e3:.0f} kW ({c["power"] * n / 1e3 * hp:.0f} hp)'], ['likely range', f'{c["low"] * n / 1e3:.0f} to {c["high"] * n / 1e3:.0f} kW'], ['Weight, full of fuel, no driver', f'{car.kerb:.0f} kg'], ['with driver and half a tank', f'{car.mass:.0f} kg'],
            ['On the front wheels', f'{car.on_front:.0%}'], ['Drag area at top speed', f'{d["fast"]["drag"]:.3f} m2'], ['Drag area on the track', f'{d["slow"]["drag"]:.3f} m2'], ['Pressed down at 250 km/h on the track', f'{0.6 * (250 / 3.6)**2 * (d["slow"]["front"] + d["slow"]["rear"]) / 9.81 + (car.fan["force"] / 9.81 if car.plan.fan else 0):.0f} kg' + (f', {car.fan["force"] / 9.81:.0f} of them by the fan' if car.plan.fan else '')],
            ['Length, width, height', f'{car.at["end"]:.2f} x {car.v["wide"]:.2f} x {d["slow"]["size"]["height"]:.2f} m'], ['Tub, finite elements', f'{proof["twist"]["stiff"]:,.0f} Nm per degree']]


def crashed(proof: dict) -> list:
    """The crash on the scorecard: what the weakest, the likely and the strongest carbon would do."""
    q, c = proof['crash'], proof['car'].crash
    out = ['## Crash', '', '| | Weakest carbon | Likely | Strongest |', '|---|---|---|---|']
    for end, title in (('front', 'Into a wall at 56 km/h'), ('rear', 'Hit from behind at 50 km/h by 1,100 kg of steel')):
        rows = [('length used', lambda r: f'{r["used"]:.0%} of {q[end]["length"]:.2f} m' if r['left_kmh'] == 0 else f'all {q[end]["length"]:.2f} m, {r["left_kmh"]:.0f} km/h left'), ('mean and peak pull until then', lambda r: f'{r["mean_g"]:.0f} and {r["peak_g"]:.0f} g'), ('the tubes stand up to', lambda r: f'{r["stands_kmh"]:.0f} km/h')]
        rows += [('on the belts of the people (25 is gentle, 40 is hard)', lambda r: f'{r["olc"]:.0f} g')] if end == 'front' else []
        out += [f'| {title}: {name} | ' + ' | '.join(say(r) for r in q[end]['cases']) + ' |' for name, say in rows]
    m = q['metal']
    return [*out, '', f'Front tubes of carbon with {c["front_wall"] * 1e3:.1f} mm of wall, rear ones with {c["rear_wall"] * 1e3:.1f} mm. How much a kilogram of carbon takes differs by a third from shape to shape and can only be measured: crush one tube before anybody relies on it. '
            f'Folding tubes of {m["of"]}, whose force can be worked out to within 15 %, would need {m["wall"] * 1e3:.1f} mm of wall and weigh {m["kg"]:.1f} kg instead of {c["front_kg"]:.1f} kg. The crash as a table is in crash.csv.', '']


def bends(proof: dict) -> list:
    """The body in the wind on the scorecard."""
    q = proof['bent']
    rows = flex.table(q)
    return ['## The body in the wind', '', f'At {q["speed"] * 3.6:.0f} km/h, each panel with the strongest suction that its place can see (high), and with the usual one.', '', '| Panel | Width x length, mm | Suction, kPa | Core, mm | Lines of stays | Moves, mm: usual, high | Plain skin would move, mm |', '|---|---|---|---|---|---|---|',
            *(f'| {r["panel"]}{" (each of two)" if r["how_many"] == 2 else ""} | {r["width_mm"]} x {r["length_mm"]} | {r["suction_kpa"]:.1f} | {r["core_mm"] if r["core_mm"] > 2 else 0:.0f} | {r["lines_of_stays"]} | {r["moves_mm_likely"]:.1f}, {r["moves_mm_high"]:.1f} | {r["plain_skin_moves_mm"]:.0f} |' for r in rows), '',
            f'Cores and stays weigh {q["kg"]:.1f} kg and are in the weight of the car. The floor comes down by {q["sinks"][1] * 1e3:.1f} mm on the mean, {q["sinks"][2] * 1e3:.1f} at most, which moves the top speed by {(q["top"] - q["was"]) * 3.6:+.1f} km/h. The suctions are a table and not measured: with 3D air they could be read from the car itself.', '']


def scorecard(proof: dict, drawn: dict | None = None) -> str:
    car, d = proof['car'], proof['detail']
    good = sum(c['passed'] for c in proof['checks'])
    lines = [f'# {words(car)}', '', NOTE, '', '| | |', '|---|---|', *(f'| {a} | {b} |' for a, b in facts(proof)), '', '## What sets the top speed', '', '| Alone | km/h |', '|---|---|', *(f'| {k} | {v:.0f} |' for k, v in sorted(proof['limits'].items(), key=lambda q: q[1])), '',
             f'Of {proof["spread"]["tries"]} cars with other power, drag and losses inside their likely ranges, {proof["spread"]["beats_measured"]:.0%} are faster than {SHOWN * 3.6:.1f} km/h and {proof["spread"]["reaches_rated"]:.0%} reach {car.make.rated * 3.6:.0f} km/h.', '',
             f'## Checks: {good} of {len(proof["checks"])} passed', '', '| Check | | |', '|---|---|---|', *(f'| {c["name"]} | {"ok" if c["passed"] else "**no**"} | {c["says"]} |' for c in proof['checks']), '', *(crashed(proof) if 'crash' in proof else []), *(bends(proof) if 'bent' in proof else []), *(harsh.table(proof['bad days']) if 'bad days' in proof else []), *(rivals.table(proof['rivals']) if 'rivals' in proof else []), '## Air, m2 of drag', '', '| Part | Track | Top speed |', '|---|---|---|',
             *(f'| {k} | {v:.3f} | {d["fast"]["parts"].get(k, 0):.3f} |' for k, v in d['slow']['parts'].items()), '', '## Weight', '', '| Part | kg | How |', '|---|---|---|', *(f'| {q.name} | {q.kg:.1f} | {MADE[q.how]} |' for q in car.parts), f'| All | {car.mass:.1f} | with driver and half a tank |', '']
    if drawn and drawn.get('lost'):
        lines += ['## Not drawn, because no room was found', '', *(f'- {k}' for k in drawn['lost']), '']
    return '\n'.join(lines)


def table(path: Path, rows: list[dict]) -> None:
    if rows:
        with open(path, 'w', encoding='utf-8', newline='') as handle:
            out = csv.DictWriter(handle, list(rows[0]))
            out.writeheader()
            out.writerows(rows)


def record(car, solved=None) -> dict:
    out = {'made_by': 'mirum car', **car.record()}
    if solved:
        out['solved'] = [{**{k: round(float(q[k]), 5) for k in ('drag', 'front', 'rear')}, **({'skirts': True} if q.get('skirts') else {})} for q in solved]
    return out


def write(proof: dict, out: Path) -> list[tuple[str, str]]:
    """Every file but the solids and the view, as (name, what it is)."""
    from .wires import netlist
    out.mkdir(parents=True, exist_ok=True)
    car, d = proof['car'], proof['detail']
    (out / 'car.json').write_text(json.dumps(record(car, proof['solved']), indent=1) + '\n', encoding='utf-8')
    table(out / 'weights.csv', [{'part': q.name, 'kg': round(q.kg, 2), 'x_m': round(q.x, 3), 'z_m': round(q.z, 3), 'group': q.group, 'how': q.how} for q in car.parts])
    table(out / 'wiring.csv', [{'circuit': r['name'], 'watts': round(r['watts']), 'amps': round(r['amps'], 1), 'wire_mm2': r['size'], 'metres': round(r['long'], 2), 'fuse_a': r['fuse'], 'relay': r['relay'] or 'transistor in a control unit', 'volts_lost': round(r['drop'], 3)} for r in car.wiring['rows']])
    (out / 'wiring.cir').write_text(netlist(car), encoding='utf-8')
    lap = d['lap_run']
    table(out / 'lap.csv', [{'metres': round(float(s), 1), 'kmh': round(float(v) * 3.6, 1)} for s, v in list(zip(np.concatenate([[0], np.cumsum(np.asarray(lap['v']) * np.asarray(lap['t']))]), lap['v']))[::4]])
    table(out / 'suspension.csv', [{'end': end, 'rod': name, 'outer_mm': round(r['outer'] * 1e3, 1), 'wall_mm': r['wall'] * 1e3, 'length_mm': round(r['long'] * 1e3), 'pull_kn': round(r['pull'] / 1e3, 1), 'push_kn': round(r['push'] / 1e3, 1), 'worst_case': r['by']} for end in ('front', 'rear') for name, r in proof['design'][end]['rods'].items()])
    table(out / 'crash.csv', crash.rows(proof['crash']))
    table(out / 'panels.csv', flex.table(proof['bent']))
    return [('scorecard.md', 'every number, check and weight'), ('car.json', 'the car as numbers, to change and judge again'), ('weights.csv', 'what every part weighs and where it sits'), ('wiring.csv', 'every circuit with its wire, fuse and relay'), ('wiring.cir', 'the whole 12 V net, for mirum circuit'),
            ('lap.csv', 'speed round the test track'), ('suspension.csv', 'every rod with its worst load'), ('crash.csv', 'speed, crushed length and pull in the crash, every millisecond'), ('panels.csv', 'how far every panel bends in the wind, and what holds it')]
