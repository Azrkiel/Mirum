"""One car as files, each measured again after it was written: the assembly, the body to machine, the data and the scorecard."""
from __future__ import annotations

import json
from pathlib import Path

import cadquery as cq

from . import cars, solids, spread
from .car import CarSpec
from .rules import GUIDE, SEASONS
from .score import as_runner, score, standing

OVERLAP = 1e-3  # mm3 that two parts may share before it counts
KISS = 0.4  # mm that a wheel keeps from the wood at least


class CarFailed(ValueError):
    """The car was not made, in words for the person who asked for it."""


def _kind(name: str) -> str:
    return next((k for k in ('axle', 'bearing', 'wheel', 'eye') if k in name.lower()), name.lower())


def measure(car: CarSpec, parts: list) -> list[dict]:
    """What the finished solids themselves say: rows of name, passed and how much."""
    shapes, rows = dict(parts), []

    def row(name, passed, says=''):
        rows.append({'name': name, 'passed': bool(passed), 'says': says})
    body, weight = shapes['Body'], car.weigh()
    row('Every part is a closed, valid solid', all(s.isValid() and s.Volume() > 0 for s in shapes.values()), f'{len(shapes)} parts')
    made = body.Volume()
    row('The body weighs what the search counted on', abs(made - weight['body_volume_mm3']) < 0.01 * made, f'{made / 1000:.1f} cm3 against {weight["body_volume_mm3"] / 1000:.1f}')
    centre = body.Center()
    planned = weight['parts'][0]
    row('The body balances where the search counted on', abs(centre.x - planned['x']) < 0.5 and abs(centre.z - planned['z']) < 0.3 and abs(centre.y) < 0.01, f'{centre.x:.1f} mm from the nose, {centre.z:.1f} mm up')
    names = [n for n in shapes if n != 'Cartridge']
    hits, close = [], 99.0
    boxes = {n: shapes[n].BoundingBox() for n in shapes}
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            p, q = boxes[a], boxes[b]
            if p.xmin > q.xmax + 1 or q.xmin > p.xmax + 1 or p.ymin > q.ymax + 1 or q.ymin > p.ymax + 1 or p.zmin > q.zmax + 1 or q.zmin > p.zmax + 1:
                continue
            kinds = {_kind(a), _kind(b)}
            shared = shapes[a].intersect(shapes[b])
            volume = shared.Volume() if shared.Solids() else 0.0
            if volume > OVERLAP and kinds != {'body', 'eye'}:  # a screw eye is screwed into the wood
                hits.append(f'{a} and {b} share {volume:.2f} mm3')
            if kinds == {'body', 'wheel'}:
                close = min(close, shapes[a].distance(shapes[b]))
    row('No two parts are in each other', not hits, '; '.join(hits))
    row(f'Every wheel turns free of the body, at least {KISS} mm away', close >= KISS, f'{close:.2f} mm')
    lowest = {n: b.zmin for n, b in boxes.items() if 'wheel' in n}
    row('All four wheels stand on the track', max(abs(z) for z in lowest.values()) < 0.01, '')
    front = standing(car)
    row('It stands on all four wheels with a full cartridge', front > 0.02, f'{front:.0%} of the weight on the front wheels')
    planned_sizes, found = car.sizes(), measured(car, shapes)
    off = {k: v - planned_sizes[k] for k, v in found.items()}
    far = {k: d for k, d in off.items() if abs(d) > 0.1}
    limits = {r.key: r for r in SEASONS[car.season].limits}
    out_of = [limits[k].says for k, v in found.items() if (limits[k].low is not None and v < limits[k].low - 0.01) or (limits[k].high is not None and v > limits[k].high + 0.01)]
    row(f'{len(found)} sizes that the rules limit, measured on the solids, are within them', not out_of and not far, '; '.join([*out_of, *(f'{k} is {d:+.2f} mm off the plan' for k, d in far.items())]))
    row('Nothing but the wheels touches the track', min(b.zmin for n, b in boxes.items() if 'wheel' not in n) > 0.2, '')
    return rows


def measured(car: CarSpec, shapes: dict) -> dict:
    """The sizes that the rules ask for, taken from the finished solids and not from the numbers they were made from."""
    body, rolling = shapes['Body'], [s for n, s in shapes.items() if 'wheel' in n]
    box, around = body.BoundingBox(), [s.BoundingBox() for s in (body, *rolling)]
    out = {'length': box.xlen, 'height': max(b.zmax for b in around), 'total_width': max(b.ymax for b in around) - min(b.ymin for b in around)}
    seat = car.hardware.bearing_outer / 2
    for axle in ('front', 'rear'):
        ring, wheel = shapes[f'{axle.capitalize()} bearing right'].BoundingBox(), shapes[f'{axle.capitalize()} wheel right'].BoundingBox()
        x = ring.center.x
        out[f'{axle}_wheel_diameter'], out[f'{axle}_wheel_width'] = wheel.zlen, wheel.ylen
        # The body's outside just before and behind the bearing's seat, and its underside there. Two cuts further out tell how it
        # curves, and with that what it is at the axle itself, where the seat has taken the wood away.
        near, far = seat + 0.4, 1.6 * (seat + 0.4)

        def at_axle(size, low, high):
            close, wide = (sum(size(body.intersect(cq.Solid.makeBox(0.02, 200, high - low, cq.Vector(x + side * away - 0.01, -100, low))).BoundingBox())
                               for side in (-1, 1)) / 2 for away in (near, far))
            return close + (close - wide) * near**2 / (far**2 - near**2)
        middle = wheel.center.z
        out[f'{axle}_body_width'] = at_axle(lambda cut: cut.ylen, middle - 0.01, middle + 0.01)
        out[f'{axle}_hole_height'] = ring.zmin - at_axle(lambda cut: cut.zmin, -50, 150)
    out['front_axle_from_nose'] = shapes['Front bearing right'].BoundingBox().xmin - box.xmin
    out['rear_axle_from_tail'] = box.xmax - shapes['Rear bearing right'].BoundingBox().xmax
    out['wheelbase'] = shapes['Rear axle'].BoundingBox().center.x - shapes['Front axle'].BoundingBox().center.x
    # The cartridge's hole is the largest straight round hole that is open at the tail
    hole = max((f for f in body.Faces() if f.geomType() == 'CYLINDER' and abs(f.BoundingBox().xmax - box.xmax) < 0.01 and f.BoundingBox().ylen > 10), key=lambda f: f.Area()).BoundingBox()
    out.update(pocket_diameter=hole.ylen, pocket_depth=hole.xlen, pocket_height=hole.zmin)
    eyes = [shapes[f'Screw eye {n}'].BoundingBox() for n in ('front', 'rear')]
    out.update(eyes_apart=eyes[1].xmax - eyes[0].xmin, eye_above_track=min(e.zmin for e in eyes))
    return out


def write(car: CarSpec, out: Path, *, beat: float | None = None, name: str = 'race-car', say=lambda text: None) -> dict:
    """Files in ``out`` and the record of them. Raises ``CarFailed`` for a car that may not race or cannot be made."""
    rules = car.judge()
    if broken := [f'{r["says"]} ({r["value"]}{" " + r["unit"] if r["unit"] else ""})' for r in rules if not r['passed']]:
        raise CarFailed('This car breaks the rules: ' + '; '.join(broken))
    say('Cutting the body from its skin and making the wheels, axles and bearings')
    parts = solids.parts(car)
    checks = measure(car, parts)
    if failed := [c['name'] + (f': {c["says"]}' if c['says'] else '') for c in checks if not c['passed']]:
        raise CarFailed('The finished car failed its own check: ' + '; '.join(failed))
    whole = cq.Assembly(name=name)
    for part, shape in parts:
        whole.add(shape, name=part.replace(' ', '_').lower(), color=cq.Color(*COLOURS.get(_kind(part), (.75, .77, .8))))
    whole.export(str(out / f'{name}.step'))
    cq.exporters.export(cq.Workplane(dict(parts)['Body']), str(out / f'{name}-body.step'))
    say('Reading the files back')
    again = cq.importers.importStep(str(out / f'{name}.step')).solids().vals()
    volume = sum(s.Volume() for _, s in parts)
    if len(again) != sum(len(s.Solids()) for _, s in parts) or abs(sum(s.Volume() for s in again) - volume) > 1e-4 * volume:
        raise CarFailed('The file does not hold every part of the car')
    say('Working out the air, the balance and the race')
    record = card(car, beat=beat)
    record['rules'], record['checks'] = rules, checks
    (out / f'{name}.json').write_text(json.dumps({'car': car.record(), 'score': record}, indent=1, allow_nan=False) + '\n', encoding='utf-8')
    (out / 'scorecard.md').write_text(text(record), encoding='utf-8')
    return {**record, 'solids': parts}


COLOURS = {'body': (.78, .1, .12), 'wheel': (.12, .12, .13), 'axle': (.35, .36, .4), 'bearing': (.72, .73, .76), 'eye': (.8, .68, .3)}


def card(car: CarSpec, *, beat: float | None = None) -> dict:
    """Everything the score says of a car, as plain numbers."""
    found = score(car, solved=cars.solved(car))
    runner, weight, run = as_runner(car, found['aero']), found['weight'], found['run']
    times = spread.races(runner, rough=found['rough']['drag_area'], calm=found['calm']['drag_area'])
    total = weight['mass_g'] + 28.5
    cg = (weight['mass_g'] * weight['x'] + 28.5 * runner.cartridge_x) / total
    rear = (cg - car.front_axle_x) / runner.wheelbase
    season = SEASONS[car.season]
    return {'season': car.season, 'rules_from': GUIDE, 'unsure': season.unsure, 'time_s': found['time_s'], 'spread': spread.summary(times, beat), 'mass_g': weight['mass_g'],
            'density_g_cm3': car.density, 'material': car.material, 'rolling_mass_g': weight['rolling_mass_g'], 'parts': weight['parts'], 'drag_area_mm2': found['aero']['drag_area'],
            'drag_n_at_20': found['aero']['drag_area'] * 1e-6 * 0.602 * 400, 'lift_n_at_20': found['aero']['lift_area'] * 1e-6 * 0.602 * 400, 'drag_parts': found['rough']['parts'], 'air_from': '3D flow solution (OpenFOAM)' if found['solved'] else 'quick estimate',
            'rear_share_at_rest': rear, 'balance_point_mm': [weight['x'], weight['z']], 'least_front_n': run['least_front_n'], 'least_rear_n': run['least_rear_n'],
            'top_speed_m_s': run['top_speed_m_s'], 'top_acceleration_m_s2': run['top_acceleration_m_s2'], 'history': run['history'][::25]}


def text(r: dict) -> str:
    s = r['spread']
    lines = [f'# Scorecard, TSA {r["season"]}', '', f'Rules: {r["rules_from"]}. {r["unsure"]}'.strip(), '', '| | |', '|---|---|',
             f'| Predicted time over 20 m | {r["time_s"]:.3f} s, likely between {s["low_s"]:.3f} and {s["high_s"]:.3f} s |']
    if 'beat_s' in s:
        lines.append(f'| Against {s["beat_s"]:.3f} s | faster in {s["races_won"]:.1%} of simulated races; all of 10 races in {s["all_won"]:.1%} of simulated days |')
    lines += [f'| Mass without cartridge | {r["mass_g"]:.1f} g |', f'| Extra mass from turning wheels | {r["rolling_mass_g"]:.1f} g |',
              f'| Drag at 20 m/s | {r["drag_n_at_20"]:.3f} N ({r["drag_area_mm2"]:.0f} mm2 of drag area) |', f'| Lift at 20 m/s | {r["lift_n_at_20"]:+.3f} N |',
              f'| Weight on the rear axle, standing | {r["rear_share_at_rest"]:.0%} |', f'| Least load on the front / rear axle in the race | {r["least_front_n"]:.2f} / {r["least_rear_n"]:.2f} N |',
              f'| Top speed | {r["top_speed_m_s"]:.1f} m/s |', '', '## Rules', '', '| Rule | This car | Least | Most | Room |', '|---|---|---|---|---|']
    lines += [f'| {q["says"]} | {q["value"]} {q["unit"]} | {"" if q["low"] is None else q["low"]} | {"" if q["high"] is None else q["high"]} | {q["room"]} |' for q in r.get('rules', ())]
    lines += ['', '## Where the drag comes from', '', f'From: {r["air_from"]}.', '', '| | mm2 |', '|---|---|', *[f'| {k.capitalize()} | {v:.0f} |' for k, v in r['drag_parts'].items()],
              '', '## What it weighs', '', '| Part | g | from the nose, mm | above the track, mm |', '|---|---|---|---|', *[f'| {p["part"].capitalize()} | {p["mass_g"]:.2f} | {p["x"]:.0f} | {p["z"]:.1f} |' for p in r['parts']],
              '', 'The time is a prediction. The cartridge, the track and the finish of a real car decide the last hundredths, and only a race shows them.', '']
    return '\n'.join(lines)
