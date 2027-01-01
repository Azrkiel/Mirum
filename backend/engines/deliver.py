"""What a proven engine is saved as: the engine and its maps to change and try again, a scorecard, tables, and a page on which it runs and can be tuned."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from . import control, dyno, engine, fuel, life, motion, oil, scene
from .gas import LHV
from .layout import Layout, name

SPARKS = (-12, -8, -4, 0, 4, 8, 12)  # degrees earlier than the first map
MIXTURES = (-20, -10, 0, 10, 20)  # % more fuel
NOTE = ('A prediction, not a measurement. The parts are drawn from the sizes that the loads ask for: heads, cams, covers, cooling channels and turbochargers are weighed but not drawn. Not simulated: the flow inside '
        'the cylinder in 3D (two equations stand for it), how block, heads and valve gear shake, how the heat bends block, bores and valves, wear of valve gear and turbochargers, sealing, exhaust clean-up and noise. This engine is not ready to build.')


def _one(x) -> float:
    return float(np.ravel(x)[0])


def grid(proof: dict, v: dict, q: Layout, turbo: bool, brief, fuel_kind: int) -> dict:
    """Power over speed for changes of the spark and the fuel, in one go."""
    tune, given = proof['tune'], {**v, 'given': {**v.get('given', {}), 'burn': _one(proof['found']['chamber']['burn'])}}
    rpm = np.array(tune.rpm)
    at = {key: np.array([tune.at(key, r, 1.0) for r in rpm]) for key in ('spark', 'mixture', 'intake_cam', 'exhaust_cam')}
    cases = [(s, m) for s in SPARKS for m in MIXTURES]
    many = len(cases)
    extra = {'phi': np.concatenate([at['mixture'] * (1 + m / 100) for _, m in cases]), 'spark': np.concatenate([at['spark'] + s for s, _ in cases]), 'intake_cam': np.tile(at['intake_cam'], many), 'exhaust_cam': np.tile(at['exhaust_cam'], many),
             'knock_step': tune.knock_step}
    r = dyno._run(given, 0, q, turbo, fuel_kind, brief, proof['found']['sized'], np.tile(rpm, many), 1e5 * np.tile(tune.boost, many), extra, cycles=10)
    power = (r['power'] / 1e3 * brief.engines).reshape(len(SPARKS), len(MIXTURES), len(rpm))
    return {'rpm': rpm.tolist(), 'spark': list(SPARKS), 'mixture': list(MIXTURES), 'power': np.round(np.maximum(power, 0), 1).tolist()}


def likely(proof: dict, engines: int = 1) -> dict:
    """Power, weight and power per weight with the range in which real engines lay against the model."""
    f, b = proof['found'], proof['band']
    kw, kg = _one(f['power']) * engines / 1e3, _one(f['mass']) * engines + engine.JOIN * (engines - 1)
    return {'kw': kw, 'kg': kg, 'kw_per_kg': kw / kg, 'power': [kw * b['power'][k] for k in ('low', 'middle', 'high')], 'mass': [kg * b['mass'][k] for k in ('low', 'middle', 'high')], 'per_kg': [kw / kg * b['per_kg'][k] for k in ('low', 'middle', 'high')]}


def lasts(proof: dict) -> list:
    """Hours to a rebuild on its duty with the range in which real engines lay against the model: low, middle, high."""
    return [_one(proof['found']['use']['hours']) * proof['band']['hours'][k] for k in ('low', 'middle', 'high')]


def aim(brief) -> str:
    if brief.mix is None:
        return 'the most power for its weight'
    return ', '.join(f'{SHORT[k]} {w:.0%}' for k, w in brief.mix.items() if w)


SHORT = {'weight': 'power for its weight', 'curve': 'power curve', 'fuel': 'fuel at full power', 'use': 'fuel over a day', 'life': 'life'}
# every factor that engines are compared by, and how it counts here
COUNTS = (('Power for the weight', 'in the score'), ('Torque and power curve', 'in the score, as the mean power from 40 % of full speed up; at half speed also a limit'), ('Brake thermal efficiency and fuel consumption', 'in the score twice: at full power, and over a day of its duty'),
          ('Reliability', 'in the score, as hours to a rebuild on its duty; the crankshaft has to last for ever'), ('Mechanical stress', 'through the hours of bearings, rods and pistons; the crankshaft and the oil film are limits'),
          ('Thermal management', 'limits for piston, head, exhaust, radiators and charge coolers; a hot piston also costs hours'), ('Peak cylinder pressure', 'through the weight of the parts, their hours and knock. More of it is not better in itself'),
          ('Volumetric efficiency', 'through the power it makes'), ('Engine mass', 'through the power for the weight'), ('Displacement', 'through weight and room'), ('Operating limits', 'limits: piston speed, valve springs, knock, boost, twist, shaking, clearances, room in the car'))


def day(proof: dict, brief) -> str:
    """The score and what is behind it, as a part of the scorecard."""
    f, mix = proof['found'], brief.mix or engine.GOALS['all']
    use, got = f['use'], engine.factors(f)
    show = {'weight': ('W/kg', 1, '.0f'), 'curve': ('of full power', 1, '.2f'), 'fuel': ('of the heat in the fuel', 1, '.1%'), 'use': ('of the heat in the fuel', 1, '.1%'), 'life': (f'= h / (h + {engine.HOURS:.0f})', 1, '.2f')}
    lines = [f'## Score: {_one(engine.score(f, mix)):.0f}', '', '100 is an engine that is as good as every yardstick. The weight says what a share is worth.' + (' This engine was searched for power for weight alone.' if brief.mix is None else ''), '', '| | Predicted | Yardstick | Weight |', '|---|---|---|---|',
             *(f'| {SHORT[k][0].upper() + SHORT[k][1:]} | {_one(got[k]):{show[k][2]}} {show[k][0]} | {engine.YARD[k]:{show[k][2]}} | {w:.0%} |' for k, w in mix.items()), '', '| Factor | How it counts |', '|---|---|', *(f'| {a} | {b} |' for a, b in COUNTS), '']
    duty = life.DUTIES[brief.duty]
    low, middle, high = lasts(proof)
    lines += ['## How long it lasts', '', f'As {duty.name}: ' + ', '.join(f'{w * 100:g} % of the time at {s * 100:g} % of full speed and {load * 100:g} % of full load' for w, s, load in duty.points) + f'. Cold starts an hour: {duty.starts:g}.', '',
              f'Hours to a rebuild: likely {middle:,.0f} ({low:,.0f} to {high:,.0f}), about {middle * duty.kmh:,.0f} km at {duty.kmh:.0f} km/h. The range is how the published hours of real engines lay against this model; a new kind of engine can lie further off.', '',
              '| Part | Hours, predicted |', '|---|---|', *(f'| {k[0].upper() + k[1:]} | {"more than 100,000" if _one(x) > 1e5 else format(_one(x), ",.0f")} |' for k, x in sorted(use['parts'].items(), key=lambda kv: _one(kv[1]))), f'| All together | {_one(use["hours"]):,.0f} |', '',
              f'Thinnest oil film: {_one(use["film"]) * 1e6:.1f} thousandths of a mm, with oil at {_one(use["film_T"]) - 273:.0f} C. Fuel on such a day: {_one(use["fuel_kg_h"]) * brief.engines:.0f} kg an hour.', '']
    return '\n'.join(lines)


def words(q: Layout, turbo: bool, engines: int) -> str:
    text = name(q)
    return ('Two engines, each a ' if engines == 2 else '') + (text if engines == 2 else text[0].upper() + text[1:]) + (', turbocharged' if turbo else ', naturally aspirated')


def stirred(proof: dict) -> list:
    """What the intake makes of the charge, for the facts; nothing for opposed pistons, whose swirl is not worked out."""
    burn = proof['flame']
    if 'stir' not in burn:
        return []
    s, speed = burn['stir'], 2 * _one(proof['found']['chamber']['stroke']) * _one(proof['found']['rpm']) / 60
    there = float(np.interp(burn['spark'], s['angle'], s['turbulence']))
    return [['The charge rolls over', f'{s["tumble"][(s["angle"] > -180) & (s["angle"] < burn["spark"])].max():.1f} times in a turn of the shaft at the most, before the spark'], ['Eddies at the spark', f'{there:.0f} m/s, {there / speed:.2f} of the mean piston speed, likely within a third']]


def facts(proof: dict, v: dict, q: Layout, brief) -> list:
    f, sure = proof['found'], likely(proof, brief.engines)
    c, best = f['cycle'], proof['part_load']['efficiency'].max()
    peak = int(np.argmax(proof['curve']['torque']))
    hp = 1 / 0.7457
    rows = [['Power, likely', f'{sure["power"][1]:.0f} kW ({sure["power"][1] * hp:.0f} hp)'], ['likely range', f'{sure["power"][0]:.0f} to {sure["power"][2]:.0f} kW'], ['predicted', f'{sure["kw"]:.0f} kW at {_one(f["rpm"]):,.0f} rpm'],
            ['Weight, predicted', f'{sure["kg"]:.0f} kg'], ['Power for its weight, likely', f'{sure["per_kg"][1]:.1f} kW/kg'], ['likely range', f'{sure["per_kg"][0]:.1f} to {sure["per_kg"][2]:.1f} kW/kg'],
            ['Greatest torque, predicted', f'{proof["curve"]["torque"][peak] * brief.engines:,.0f} Nm at {proof["curve"]["rpm"][peak]:,.0f} rpm'],
            ['Size', f'{_one(f["litres"]):.2f} l, {_one(v["bore"]) * 1e3:.1f} x {_one(v["stroke"]) * 1e3:.1f} mm'], ['Compression', f'{_one(v["ratio"]):.1f}'],
            ['Length, width, height', ' x '.join(f'{_one(f["sized"][k]) * 1e3:.0f}' for k in ('length', 'width', 'tall')) + ' mm'], ['Greatest pressure in a cylinder', f'{_one(c["p_max"]) / 1e5:.0f} bar'],
            ['Air drawn in over its size, full power', f'{_one(c["filling"]):.2f} (volumetric efficiency, against the air outside)'], ['Mean power from 40 % of full speed up', f'{_one(f["use"]["pull"]):.0%} of full power'],
            ['Fuel into work, full power', f'{_one(f["efficiency"]):.1%} of all the fuel, {3.6e9 / (_one(f["efficiency"]) * LHV[int(_one(f["chamber"]["fuel"]))]):.0f} g/kWh'], ['of the fuel that finds air', f'{_one(f["efficiency_burned"]):.1%}'],
            ['Fuel into work, best at half load', f'{best:.1%}'], ['Fuel into work, a day of its duty', f'{_one(f["use"]["efficiency"]):.1%}'], ['Hours to a rebuild, likely', '{1:,.0f} ({0:,.0f} to {2:,.0f})'.format(*lasts(proof))], ['The flame takes', f'{proof["flame"]["length"]:.0f} degrees (10 to 90 %)'],
            *stirred(proof), ['Hottest metal: piston, head', f'{proof["section"]["hottest"] - 273:.0f}, {proof["metal"]["head_spot"] - 273:.0f} C']]
    if f['twist'][0]:
        r = f['twist'][0]
        rows.append(['Crankshaft: twists by itself at', f'{r["hz"][0]:.0f} Hz, 13 % less to 10 % more'])
        rows.append(['Crankshaft: damper at its front', f'{r["damper"]["kg"]:.2f} kg, tuned to {r["damper"]["hz"]:.0f} Hz' if r['damper'] else 'not needed'])
    if _one(v['pressure']) > 1:
        rows.insert(9, ['Pressure before the engine', f'{_one(v["pressure"]):.2f} bar, absolute'])
    return rows


def page(proof: dict, v: dict, q: Layout, turbo: bool, brief, fuel_kind: int, tuned: dict | None = None) -> str:
    f = proof['found']
    t, e = f['cycle']['trace'], f['chamber']
    step = 2.0
    period = 360.0 if q.two_stroke else 720.0
    angle = np.arange(int(period / step) + 1) * step - period / 2
    trace = {key: np.round(np.interp(angle, t['angle'][0], t[key][0]) * scale, digits).tolist() for key, scale, digits in (('p', 1e-5, 2), ('T', 1.0, 0), ('burned', 1.0, 3))}
    if q.kind != 'opposed':  # the cycle counts from the top between the strokes, the page from the firing
        turn = angle + 360
        for side, middle in (('in', _one(e['mid_in'])), ('ex', 720 - _one(e['mid_ex']))):
            away = (turn - middle + 360) % 720 - 360
            trace[f'lift_{side}'] = np.round(motion.lift_shape(away / (_one(e[f'open_{side}']) / 2)) * _one(e[f'lift_{side}']), 5).tolist()
    data = {'title': words(q, turbo, brief.engines), 'about': f'Evolved by Mirum from random engines on {proof["fuel"]}, for {aim(brief)}.' + (' One of the two is shown.' if brief.engines == 2 else ''), 'facts': facts(proof, v, q, brief),
            'weights': [[key[0].upper() + key[1:], f'{_one(x):.1f} kg'] for key, x in sorted(f['weight'].items(), key=lambda kv: -_one(kv[1])) if key != 'all' and _one(x) > 0.05] + [['All', f'{_one(f["weight"]["all"]):.1f} kg']],
            'checks': [{'name': c['name'], 'passed': bool(c['passed']), 'says': str(c['says'])} for c in proof['checks']], 'notes': NOTE, 'rpm': _one(f['rpm']), 'scene': scene.scene(q, f), 'trace': {**trace, 'step': step},
            'twist': _twist_curves(f['twist'][0]), 'tune': tuned or grid(proof, v, q, turbo, brief, fuel_kind)}
    text = json.dumps(data, allow_nan=False, default=float).replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    return Path(__file__).with_name('engine.html').read_text(encoding='utf-8').replace('/*DATA*/', text)


def _twist_curves(r: dict | None) -> dict | None:
    """For the page: the load of the crankshaft's corners over the speed, in % of what they stand."""
    if r is None:
        return None
    at = slice(None, None, -2)  # from the highest speed down, every other one
    load = lambda x: np.round(100 / x['reserve'][at][::-1], 1).tolist()  # noqa: E731
    worst = next(iter(r['criticals']), None)
    says = f'It twists by itself at {r["hz"][0]:.0f} Hz.' + (f' At {worst["rpm"]:,.0f} rpm its pistons push in step with that.' if worst else '') + (f' A ring of {r["damper"]["kg"]:.2f} kg on rubber at its front takes most of it away.' if r['damper'] else '')
    return {'rpm': np.round(r['bare']['rpm'][at][::-1]).tolist(), 'bare': load(r['bare']), 'held': load(r['fitted']) if r['damper'] else None, 'says': says + ' How much oil and steel damp it is an assumption.'}


def twisting(r: dict | None) -> list[str]:
    """The crankshaft's twist, for the scorecard."""
    if r is None:
        return ['## How the crankshaft twists', '', 'Not worked out for a wobble plate.', '']
    rows = [('As it is', r['bare'], r['bare']['careful'])] + ([(f'With a ring of {r["damper"]["kg"]:.2f} kg on rubber at the front', r['fitted'], r['fitted']['careful'])] if r['damper'] else [])
    lines = ['## How the crankshaft twists', '', f'Its own frequencies: {", ".join(f"{x:.0f}" for x in r["hz"])} Hz. Assumed: how much the steel and the oil damp it, and how heavy flywheel and clutch are; docs/engines/vibration.md says what that leaves open.', '',
             '| | Worst speed, rpm | Twist there, degrees either way | Torque, Nm either way | Reserve (1.15 asked) | Reserve with little damping and the frequency 13 % lower or 10 % higher (1 asked) |', '|---|---|---|---|---|---|',
             *(f'| {name} | {x["worst"]["rpm"]:,.0f} | {x["worst"]["degrees"]:.2f} | {x["worst"]["torque"]:,.0f} | {x["worst"]["reserve"]:.2f} | {careful:.2f} |' for name, x, careful in rows), '',
             'Speeds that ring it, without a damper:', '', '| Order | rpm | Twist from this order, degrees either way |', '|---|---|---|', *(f'| {c["order"]:g} | {c["rpm"]:,.0f} | {c["degrees"]:.2f} |' for c in r['criticals']), '']
    return lines


def ringing(rows: list[dict]) -> list[str]:
    """The parts that ring, for the scorecard."""
    return ['## How other parts ring', '', '| Part | Its own frequency, Hz | Times the turns at the highest speed | Load or force with ringing over that without, at the worst speed | |', '|---|---|---|---|---|',
            *(f'| {r["part"]} | {r["hz"]:,.0f} | {r["turns"]:.1f} | {r["rise"]:.2f} at {r["rpm"]:,.0f} rpm | {r["how"]} |' for r in rows), '']


def bending(r: dict) -> list[str]:
    """What the heat bends, for the scorecard."""
    a, i, s, g = r['plays']['aluminium'], r['plays']['iron'], r['shape'], r['gap']
    lines = ['## How the heat bends the parts', '', 'At full power, against the sizes at 20 C. piston-shape.csv has the piston at every height; docs/engines/bending.md says what this leaves out.', '', '| | |', '|---|---|',
             f'| The piston above its first ring has to be smaller than its bore by | {a["land"] * 1e3:.2f} mm in an aluminium bore, {i["land"] * 1e3:.2f} mm in one of iron |',
             f'| At the foot of its skirt by at most | {a["skirt"] * 1e3:.2f} or {i["skirt"] * 1e3:.2f} mm. Makers leave 0.03 to 0.10 mm, because a skirt gives |',
             f'| The crown rises by | {s["rise"][0] * 1e3:.2f} mm in the middle, {s["rise"][1] * 1e3:.2f} mm at its edge |', f'| The groove of the first ring hangs at its outer end by | {s["droop"]:.2f} degrees |', f'| Stress in the piston from the heat alone | at most {s["stress"] / 1e6:.0f} MPa |',
             f'| The gap between piston and head | {"closes" if r["closes"] > 0 else "opens"} by {abs(r["closes"]) * 1e3:.2f} mm: piston {g["piston"] * 1e3:+.2f}, rod {g["rod"] * 1e3:+.2f}, shaft {g["shaft"] * 1e3:+.2f}, block {g["block"] * 1e3:+.2f} |']
    if 'head' in r:
        h = r['head']
        lines += [f'| The head\'s face | would bow by {h["bow"] * 1e3:.2f} mm if nothing held it; held still, it carries {h["stress"] / 1e6:.0f} MPa |', f'| Between the exhaust valves | squeezed with {h["squeezed"] / 1e6:.0f} MPa; it takes {h["yields"] / 1e6:.0f} at {h["spot"] - 273:.0f} C |']
    return [*lines, '']


def oiling(found: dict | None) -> list[str]:
    """The oil film at every speed, as a part of the scorecard."""
    if not found:
        return []
    rows = oil.table(found)
    return ['## The oil film at every speed', '', 'Thinnest film over a turn, in thousandths of a mm: at full load, rolling along with hardly any, and at full load in a long corner with little of the oil pump\'s pressure left.', '',
            '| rpm | Big end: full, rolling, corner | Main bearing: full, rolling, corner | Oil, C |', '|---|---|---|---|',
            *(f'| {r["rpm"]:,} | {r["big_end_pulling_um"]:.2f}, {r["big_end_rolling_um"]:.2f}, {r["big_end_corner_um"]:.2f} | {r["main_pulling_um"]:.2f}, {r["main_rolling_um"]:.2f}, {r["main_corner_um"]:.2f} | {r["oil_c"]} |' for r in rows), '',
            'In bearings that do not give way under the load. Compare these numbers with those of other engines by this same sum (docs/engines/oil.md), not with a measured film.', '']


def scorecard(proof: dict, v: dict, q: Layout, turbo: bool, brief) -> str:
    good = sum(c['passed'] for c in proof['checks'])
    lines = [f'# {words(q, turbo, brief.engines)}', '', NOTE, '', '| | |', '|---|---|', *(f'| {a} | {b} |' for a, b in facts(proof, v, q, brief)), '', f'## Checks: {good} of {len(proof["checks"])} passed', '', '| Check | | |', '|---|---|---|',
             *(f'| {c["name"]} | {"ok" if c["passed"] else "**no**"} | {c["says"]} |' for c in proof['checks']), '', '## In the car', '']
    for what, rows in proof['car']['links'].items():
        lines += [f'### {what[0].upper() + what[1:]}', '', '| | | Limit | |', '|---|---|---|---|', *(f'| {r["what"]} | {r["value"]:.4g} {r["unit"]} | {"" if r["limit"] is None else r["limit"]} | {r["how"]} |' for r in rows), '']
    lines += oiling(proof['found'].get('oil')) + twisting(proof['found']['twist'][0]) + ringing(proof['found']['shake']) + bending(proof['found']['warp'])
    lines += [day(proof, brief), '## Weight', '', '| Part | kg |', '|---|---|', *(f'| {k} | {_one(x):.1f} |' for k, x in proof['found']['weight'].items()), '']
    return '\n'.join(lines)


def _table(path: Path, rows: list[dict]) -> None:
    with open(path, 'w', encoding='utf-8', newline='') as handle:
        out = csv.DictWriter(handle, list(rows[0]))
        out.writeheader()
        out.writerows(rows)


def write(proof: dict, v: dict, q: Layout, turbo: bool, brief, fuel_kind: int, out: Path) -> list[tuple[str, str]]:
    """Every file, as (name, what it is)."""
    out.mkdir(parents=True, exist_ok=True)
    bare = {k: x for k, x in v.items() if k != 'given'}
    saved = {**engine.record(bare, 0, q, turbo, brief, fuel_kind), 'engines': brief.engines, 'power_w': brief.power, 'most_w': brief.most, 'goal': brief.goal, 'weights': dict(brief.weights), 'duty': brief.duty}
    (out / 'engine.json').write_text(engine.dumps(saved), encoding='utf-8')
    (out / 'tune.json').write_text(proof['tune'].dumps(), encoding='utf-8')
    (out / 'scorecard.md').write_text(scorecard(proof, v, q, turbo, brief), encoding='utf-8')
    (out / 'engine.html').write_text(page(proof, v, q, turbo, brief, fuel_kind), encoding='utf-8')
    curve = proof['curve']
    _table(out / 'curve.csv', [{'rpm': round(r), 'power_kw': round(p / 1e3, 1), 'torque_nm': round(m, 1), 'efficiency': round(n, 4), 'fuel_g_kwh': round(3.6e9 / (n * LHV[fuel_kind])) if n > 0 else '', 'spark_deg': round(-s, 1), 'knock_took_deg': round(k, 1)}
                              for r, p, m, n, s, k in zip(curve['rpm'], curve['power'], curve['torque'], curve['efficiency'], curve['cycle']['spark'], curve['cycle']['pulled'])])
    _table(out / 'fuel-line.csv', fuel.table(proof['fuel_system']))
    _table(out / 'car.csv', [{'link': link, **{k: r[k] for k in ('what', 'value', 'unit', 'limit', 'kept', 'how')}} for link, rows in proof['car']['links'].items() for r in rows])
    more = []
    if (r := proof['found']['twist'][0]):
        kinds = [('as_it_is', r['bare'])] + ([('with_damper', r['fitted'])] if r['damper'] else [])
        _table(out / 'twist.csv', [{'rpm': round(float(rpm)), **{f'{what}_{name}': round(float(x[what][n]), digits) for name, x in kinds for what, digits in (('degrees', 4), ('torque', 1), ('reserve', 3))}} for n, rpm in enumerate(r['bare']['rpm'])])
        more = [('twist.csv', 'how far the crankshaft twists at every speed, and what it has in reserve')]
    if proof['found'].get('oil'):
        _table(out / 'oil.csv', oil.table(proof['found']['oil']))
        more.append(('oil.csv', 'the oil film in the bearings at every speed'))
    bent = proof['found']['warp']
    _table(out / 'piston-shape.csv', [{'mm_from_crown': round(z * 1e3, 1), 'grows_outwards_mm': round(float(o) * 1e3, 4), **{f'smaller_than_{name}_bore_mm': round(float(x['all'][n]) * 1e3, 4) for name, x in bent['plays'].items()}} for n, (z, o) in enumerate(zip(bent['shape']['depth'], bent['shape']['out'])) if n % 2 == 0])
    more.append(('piston-shape.csv', "the hot piston's shape, and how much smaller than its bore to make it, at every height"))
    (out / 'ignition.cir').write_text(control.coil_deck(13.5, float(np.interp(13.5, *control.COIL)), rpm=float(_one(proof['found']['rpm']))), encoding='utf-8')
    return [('engine.html', 'the engine running, with its curves, checks and maps to try'), ('scorecard.md', 'every number, check and link to the car'), ('engine.json', 'the engine as numbers, to change and judge again'),
            ('tune.json', 'the maps of the control unit, to change and run again'), ('curve.csv', 'power and torque over speed'), ('fuel-line.csv', 'every part from the tank to the injectors'), ('car.csv', 'every link to the car'), ('ignition.cir', 'the ignition circuit, for mirum circuit')] + more
