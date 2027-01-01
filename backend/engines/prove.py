"""What a finalist has to stand before it counts: every question asked again by a slower and stricter method.

Pressure waves in the pipes instead of a swinging mass; a flame in the real chamber instead of a fitted curve, and the cycle run again with that flame; then the fuel line, the control unit, the maps and
the car. The predicted power comes with the range in which real engines lay against this model (``checked.json``, from ``published.py``)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import car, control, dyno, engine, flame, fuel, heat, oil, parts, shake, stir, twist, warp
from .gas import FUELS, fuel_share
from .layout import Layout

WHOLE = 0.97  # share of the mixture that has to burn before the exhaust opens
TEARS = 26.0  # Karlovitz number past which eddies tear the thin flame, in the turbulence of ``stir.py``: two Formula 1 engines reach 21 and 24 and their flames hold. For opposed pistons, whose turbulence is the old even rule, half of it


def chamber_of(e: dict, k: int, q: Layout) -> flame.Chamber:
    """The combustion chamber's shape for engine ``k``: flat between two pistons, or under a roof that just takes the valves."""
    bore = float(e['bore'][k])
    area = np.pi / 4 * bore**2
    clear = area * float(e['stroke'][k]) * (2 if q.kind == 'opposed' else 1) / (float(e['ratio'][k]) - 1)
    if q.kind == 'opposed':
        side = 0.44 * bore
        return flame.pent_roof(bore, clear, 0.0, gap=clear / area, plugs=((-side, 0.0), (side, 0.0)))
    angle = float(np.clip(20 + 25 * (clear / area - 0.004) / 0.008, 18, 45))  # a flat chamber leaves no room for steep valves
    return flame.pent_roof(bore, clear, angle)


def ignite(found: dict, trace: dict, k: int, q: Layout, *, tumble: float, less: float = 1.0, chamber=None) -> dict:
    """The flame of engine ``k``, from the state in which the cycle left its charge when the valves closed, in the turbulence that its own intake made. ``tumble``: how well the port turns the charge; ``less``: with that share of the turbulence."""
    e, c = found['chamber'], found['cycle']
    both = 2 if q.kind == 'opposed' else 1
    area = np.pi / 4 * float(e['bore'][k]) ** 2
    shape = chamber or chamber_of(e, k, q)
    burning = trace['closed'][k]
    start = int(np.argmax(burning))
    end = int(len(burning) - np.argmax(burning[::-1]) - 1)
    angles, ways = trace['angle'][k], (trace['V'][k] - trace['V'][k].min()) / area
    state = {'p': trace['p'][k][start], 'T': trace['T'][k][start], 'spent': float(c['spent'][k]), 'phi': float(e['phi'][k]), 'fuel': int(e['fuel'][k]), 'angle': float(angles[start]), 'opens': float(angles[end]),
             'way': lambda a: np.interp(a, angles, ways), 'area': area, 'piston_speed': 2 * float(e['stroke'][k]) * both**0.5 * float(found['rpm'][k]) / 60, 'ca50': float(c['ca50'][k])}
    share = float(fuel_share(state['phi'], state['fuel']))
    state['m'] = float(c['air'][k]) / (1 - share) / max(1 - state['spent'], 0.05)
    rpm = float(found['rpm'][k])
    if q.kind == 'opposed':  # its ports make a swirl, which ``stir`` does not know
        return flame.burn(shape, state, rpm=rpm, tumble=tumble * less)
    moved = stir.stir({n: trace[n][k] for n in ('angle', 'V', 'p', 'T', 'p_in', 'in_kg_s', 'out_kg_s', 'closed')}, float(e['bore'][k]), rpm, tumble)
    return {**flame.burn(shape, {**state, 'stir': (moved['angle'], moved['turbulence'])}, rpm=rpm, tumble=less), 'stir': moved}


def strict(v: dict, q: Layout, turbo: bool, brief, fuel_kind: int, *, rounds: int = 2, given: float | None = None, use: bool | None = None) -> tuple[dict, list]:
    """``engine.judge`` with waves and with each engine's own flame. Returns what it found and the flames. ``use``: as in ``engine.judge``."""
    v = {**v, 'given': dict(v.get('given', {}))}
    n = len(v['bore'])
    flames, scale = [], np.full(n, given or 1.0)
    for r in range(rounds):
        v['given']['burn'] = scale
        found = engine.judge(v, q, turbo, brief, fuel=fuel_kind, pipes='waves', cycles=7, detail=True, second=r == rounds - 1, trace=True, use=use if r == rounds - 1 else False)
        flames = [ignite(found, found['cycle']['trace'], k, q, tumble=brief.tumble) for k in range(n)]
        lengths = np.array([f['length'] if np.isfinite(f['length']) else 140.0 for f in flames])
        if r < rounds - 1:
            scale = np.clip(scale * lengths / np.maximum(found['cycle']['length'], 1), 0.4, 4)
    lazy = [ignite(found, found['cycle']['trace'], k, q, tumble=brief.tumble, less=0.7) for k in range(n)]
    found['misses'] = {**found['misses'], 'flame crosses in time': np.array([WHOLE - f['burned'] for f in flames]) * 5, 'flame crosses with less turbulence': np.array([WHOLE - f['burned'] for f in lazy]) * 5, 'flame holds': np.array([f['tears'] for f in flames]) / (TEARS if q.kind != 'opposed' else TEARS / 2) - 1}
    found['twist'] = [twist.study(q, found, k, parts.GRADES[brief.grade]) for k in range(n)]
    found['misses']['shaft rings'] = np.array([1 - t['margin'] if t else -1.0 for t in found['twist']])
    ring = q.shafts * np.array([t['damper']['kg'] if t and t['damper'] else 0.0 for t in found['twist']])
    whole = found['power'] * brief.engines / found['per_kg']
    found['per_kg'] = found['per_kg'] * whole / (whole + ring * brief.engines)
    found['weight'] = {**found['weight'], 'crankshaft damper': ring, 'all': found['weight']['all'] + ring}
    found['mass'] = found['weight']['all']
    if 'score' in found:
        found['score'] = engine.score(found, brief.mix or engine.GOALS['all'])  # the damper weighs something too
    found['bad'] = sum(np.maximum(np.nan_to_num(m, nan=9.0), 0) for m in found['misses'].values())
    found['lazy'] = lazy
    return found, flames


def band() -> dict:
    """How real engines lay against the model: published over predicted power and weight, least, middle and most."""
    file = Path(__file__).with_name('checked.json')
    rows = json.loads(file.read_text(encoding='utf-8'))
    tuned = [r for r in rows if r['tuned']]
    power = np.array([r['published_kw'] / r['power_kw'] for r in tuned])
    mass = np.array([r['published_kg'] / r['mass_kg'] for r in rows if r['published_kg']])
    both = np.array([r['published_kw'] / r['published_kg'] / (r['power_kw'] / r['mass_kg']) for r in tuned if r['published_kg']])
    pick = lambda x: {'low': float(np.quantile(x, 0.1)), 'middle': float(np.median(x)), 'high': float(np.quantile(x, 0.9)), 'engines': len(x)}  # noqa: E731
    lasting = json.loads(Path(__file__).with_name('checked_life.json').read_text(encoding='utf-8'))
    hours = np.array([r['published_hours'] / r['hours'] for r in lasting if r['duty'] != 'road'])  # nobody plans to rebuild a road car's engine, so those say only that it lasts longer
    return {'power': pick(power), 'mass': pick(mass), 'per_kg': pick(both), 'hours': pick(hours)}


def prove(v: dict, q: Layout, turbo: bool, brief, fuel_kind: int = 0, *, tune: control.Tune | None = None, say=lambda text: None) -> dict:
    """Everything about one engine (arrays of length 1)."""
    say('Running the pipes with pressure waves and the flame in its chamber')
    found, flames = strict(v, q, turbo, brief, fuel_kind, use=True)
    lazy = found['lazy'][0]
    kind, rpm = FUELS[fuel_kind], float(found['rpm'][0])
    say('Finding how hot the metal gets')
    metal = {k: float(np.ravel(x)[0]) for k, x in found['metal'].items()}
    section = heat.Piston(float(v['bore'][0]), metal['crown_thick']).solve(heat.Film(float(found['cycle']['film'][0]), float(found['cycle']['film_T'][0])))
    say('Running the fuel line')
    system = fuel.design(q, fuel=kind, per_cycle=float(found['cycle']['fuel'][0]), rpm=rpm, bank_length=float(found['sized']['pitch'][0]) * q.rows)
    line = fuel.simulate(system, q)
    say('Running the control unit')
    pulse = float(found['cycle']['imep'][0] * found['cycle']['swept'][0])
    inertia = 0.5 * float(np.ravel(found['sized']['one_crank'])[0]) * (0.42 * float(np.ravel(found['sized']['swing'])[0])) ** 2 * 2 * q.shafts + 0.012
    advance = -float(flames[0]['spark'])
    timing = [control.run(q, r, advance if r > 0.4 * rpm else 12.0, pulse=pulse * w, inertia=inertia, rise=rise) for r, w, rise in ((900.0, 0.10, 0), (0.35 * rpm, 0.8, 0), (rpm, 1.0, 0), (0.7 * rpm, 1.0, 9000.0), (1.05 * rpm, 1.0, 0))]
    say('Finding the maps and running the engine over its speeds')
    given = {**v, 'given': {**v.get('given', {}), 'burn': float(np.ravel(found['chamber']['burn'])[0])}}
    first = tune or dyno.first_tune(given, 0, q, turbo, fuel_kind, brief, found['sized'], rpm)
    curve = dyno.pull(first, given, 0, q, turbo, fuel_kind, brief, found['sized'])
    part = dyno.pull(first, given, 0, q, turbo, fuel_kind, brief, found['sized'], load=0.5)
    say('Putting it in the car')
    fits = car.fit(found, 0, brief.car, engines=brief.engines, fuel=kind, turbo=turbo)
    misses = {k: float(np.ravel(x)[0]) for k, x in found['misses'].items()}
    checks = [{'name': _WORDS.get(k, k), 'passed': m <= (0.0 if 'less turbulence' in k else 0.02), 'says': f'{lazy["burned"]:.0%} burned' if 'less turbulence' in k else '' if m <= 0.02 else f'{m:+.0%} over the limit'} for k, m in misses.items()]
    rings = found['twist'][0]
    if rings:
        say('Running the crankshaft with a dead cylinder')
        rings['dead'] = dead = twist.dead_cylinder(rings)
        next(c for c in checks if c['name'] == _WORDS['shaft rings'])['says'] = f'rings at {rings["hz"][0]:.0f} Hz, the worst speed is {rings["fitted"]["worst"]["rpm"]:,.0f} rpm, reserve {rings["fitted"]["worst"]["reserve"]:.2f}' + (f' with a damper of {rings["damper"]["kg"]:.2f} kg' if rings['damper'] else ', no damper needed')
        checks.append({'name': 'The crankshaft stands its twisting with a cylinder that does not fire', 'passed': dead['reserve'] >= 1, 'says': f'reserve {dead["reserve"]:.2f} at {dead["rpm"]:,.0f} rpm'})
    say('Looking for parts that ring')
    found['shake'] = ringing = shake.study(q, found, 0, parts.GRADES[brief.grade])
    springs, others = ([r for r in ringing if r['holds'] is not None and ('spring' in r['part']) == kind] for kind in (True, False))
    if springs:
        low = min(springs, key=lambda r: r['hz'])
        checks.append({'name': 'Steel valve springs ring higher than their cams can drive them', 'passed': all(r['holds'] for r in springs), 'says': f'{low["hz"]:.0f} Hz, {low["how"]}'})
    worst = max(others, key=lambda r: r['rise'])
    checks.append({'name': 'Rods and pistons do not ring with their load', 'passed': all(r['holds'] for r in others), 'says': f'at most {worst["rise"] - 1:.1%} more load, {worst["part"]}'})
    limit = brief.limit('piston_T')
    checks.append({'name': "The piston's whole section stays cool enough, by finite volumes", 'passed': section['hottest'] <= limit + 2, 'says': f'{section["hottest"] - 273:.0f} C at the crown, {section["groove"] - 273:.0f} C at the first ring, limit {limit - 273:.0f}'})
    say('Bending the parts by their heat')
    found['warp'] = bent = warp.study(q, found, 0, parts.GRADES[brief.grade], section['T'], 0.0005)
    if 'head' in bent:
        h = bent['head']
        checks.append({'name': 'The head between its exhaust valves does not stay bent after the heat', 'passed': h['squeezed'] <= h['yields'], 'says': f'squeezed with {h["squeezed"] / 1e6:.0f} MPa at {h["spot"] - 273:.0f} C, it takes {h["yields"] / 1e6:.0f}'})
    if 'oil film' not in misses:
        thin = float(found['use']['film'][0])
        checks.append({'name': _WORDS['oil film'], 'passed': thin >= brief.limit('film') * 0.98, 'says': f'{thin * 1e6:.1f} thousandths of a mm at the thinnest, limit {brief.limit("film") * 1e6:.1f}'})
    say('Following the oil film from idling to the highest speed')
    found['oil'] = oiled = oil.study(first, given, 0, q, turbo, fuel_kind, brief, found['sized'], rpm)
    if oiled:
        checks.append(oil.check(oiled))
    checks += line['checks']
    for label, r in zip(('idling', 'at a third of full speed', 'at full power', 'speeding up fast', 'at the highest speed'), timing):
        bad = [c for c in r['checks'] if not c['passed']]
        checks.append({'name': f'Sparks and coils, {label}', 'passed': not bad, 'says': '; '.join(f'{c["name"].lower()}: {c["says"]}' for c in bad) or f'within {r["worst"]:.2f} degrees'})
    checks += [{'name': f'In the car: {what}', 'passed': all(r['kept'] is not False for r in rows), 'says': '; '.join(f'{r["what"]} {r["value"]:.3g} {r["unit"]}, limit {r["limit"]:g}' for r in rows if r['kept'] is False)}
               for what, rows in fits['links'].items() if any(r['kept'] is not None for r in rows)]
    return {'found': found, 'metal': metal, 'section': section, 'flame': flames[0], 'lazy_flame': lazy, 'fuel_system': system, 'fuel_line': line, 'timing': timing, 'tune': first, 'curve': curve, 'part_load': part, 'car': fits, 'checks': checks,
            'passed': all(c['passed'] for c in checks), 'band': band(), 'fuel': kind}


_WORDS = {'oil film': 'Oil keeps the shaft off its bearings', 'power': 'Gives the least power asked for', 'too much power': 'Gives no more power than a car can use', 'piston speed': 'Pistons no faster than in engines that last', 'knock': 'The last gas does not light itself', 'piston too hot': 'The piston stays cool enough to keep its strength', 'head too hot': 'The head stays cool enough between the exhaust valves',
          'valve springs': 'The valves follow their cams', 'valve meets piston': 'Valves stay clear of the piston', 'two intake valves side by side': 'The valves have room in the bore', 'room between cylinders': 'Cylinders stay clear of each other',
          'shaft and rods pass bores and pistons': 'Shaft and rods have room to turn between bores and pistons', 'electrics': 'The car gives the electricity it needs', 'balance of the car': 'The front wheels keep enough weight', 'room for the seats': 'Leaves room for the seats', 'tank': 'The tank lasts at full power', 'length': 'Not longer than the bay', 'width': 'Not wider than the bay', 'height': 'Not taller than the bay', 'shaft strength': "The crankshaft's fillets hold for ever",
          'shaft twist': 'The crankshaft is stiff enough in twist', 'shaft rings': 'The crankshaft stands its own twisting at every speed', 'shaking': 'Shakes no more than allowed', 'exhaust heat': 'Exhaust no hotter than turbines stand', 'compressor': 'One stage of compressor gives the pressure',
          'pull at half speed': 'Pulls at half of its speed too', 'radiators': 'The radiators fit in the car', 'charge coolers': 'The charge coolers fit in the car', 'burned before the exhaust opens': 'Time to burn is left also when the flame is slow', 'flame crosses in time': 'The flame reaches the mixture before the exhaust opens', 'flame crosses with less turbulence': 'The flame also crosses with 30 % less turbulence', 'flame holds': 'Eddies do not tear the flame'}

