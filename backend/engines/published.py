"""Real engines, to see how far the model is off. They are only ever compared with, never searched from.

Each row holds what its maker or another open source says (``SOURCES``) and, marked in ``guessed``, what had to be filled in. The pipes and the cams
of these engines are mostly not published, so the comparison gives the model the best ones it can find for the speed at which the real engine has its full power: what a
team of engineers did to the real one. For a family car's engine, tuned for quiet, clean exhaust and long life, that is an upper bound."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import engine
from .evolve import Evolution
from .layout import Layout


@dataclass(frozen=True)
class Real:
    name: str
    layout: Layout
    grade: str
    bore: float  # mm
    stroke: float
    ratio: float
    kw: float
    rpm: float
    kg: float | None
    top_rpm: float
    rod: float | None = None
    nm: float | None = None  # greatest torque
    nm_rpm: float | None = None
    valves: tuple | None = None  # diameters, mm
    lift: float | None = None
    bar: float | None = None  # before the engine, absolute
    fuel: str = 'petrol'
    back: float = 1.20  # bar after the exhaust pipes: silencers and catalysts, or a racing car's open pipes
    direct: float = 0.0
    phi: float = 1.12
    tuned: bool = True  # built for power above all, so that the comparison is fair
    parts: dict = field(default_factory=dict)  # published masses in kg and sizes in mm
    hours: float | None = None  # to a rebuild on its duty
    duty: str = 'race'
    source: str = ''


ENGINES = (
    Real('Honda RA005E (Formula 1, 2005)', Layout(2, 5, gap=90), 'race', 97, 40.52, 13.0, 699.5, 18700, 89, 19000, 102, valves=(41.6, 32.6), lift=13.5, back=1.03, phi=1.12,
         parts={'pin': 34, 'main': 46, 'wrist': 17, 'crank': 10.3, 'length': 581.5}, source='honda-structure, honda-crank, gpe-121'),
    Real('Formula 1 V8, 2006', Layout(2, 4, gap=90), 'race', 98, 39.75, 13.0, 563, 19250, 95, 20000, 102, 290, 17000, back=1.03, phi=1.12,
         parts={'piston': 0.295, 'rod': 0.285, 'pin': 34, 'wrist': 18}, source='epi'),
    Real('Ducati Panigale V4 R', Layout(2, 2, gap=90), 'supercar', 81, 48.4, 14.0, 162, 15250, None, 16500, 104.3, 112, 11500, valves=(34, 27.5), back=1.10, source='ducati'),
    Real('Cosworth GMA V12', Layout(2, 6, gap=65), 'supercar', 81.5, 63.8, 14.0, 488, 11500, 178, 12100, None, 467, 9000, back=1.12, parts={'crank': 13}, source='gma'),
    Real('Ferrari 458 V8', Layout(2, 4, gap=90), 'supercar', 94, 81, 12.5, 419, 9000, None, 9000, None, 540, 6000, back=1.15, direct=1, source='ferrari'),
    Real('Honda S2000 F20C', Layout(1, 4), 'road', 87, 84, 11.0, 177, 8300, 148, 9000, 153, 208, 7500, valves=(36, 31), source='honda-s2000'),
    Real('BMW S54', Layout(1, 6), 'road', 87, 91, 11.5, 252, 7900, None, 8000, 139, 365, 4900, valves=(35, 30.5), lift=12, parts={'pin': 49, 'main': 60, 'wrist': 21}, source='bmw-s54'),
    Real('BMW S65 V8', Layout(2, 4, gap=90), 'road', 92, 75.2, 12.0, 309, 8300, 202, 8400, None, 400, 3900, source='bmw-s65'),
    Real('Bugatti Tourbillon V16', Layout(2, 8, gap=90), 'supercar', 92, 78.55, 12.5, 735, 9000, 252, 9000, None, 900, 7000, back=1.15, parts={'length': 1000}, source='bugatti'),
    Real('Koenigsegg Jesko V8, petrol', Layout(2, 4, gap=90), 'steel', 92, 95.25, 9.0, 955, 7800, 189, 8500, None, bar=2.70, back=1.25, phi=1.15, parts={'piston': 0.296, 'rod': 0.54, 'crank': 14.9}, source='koenigsegg'),
    Real('Koenigsegg Jesko V8, E85', Layout(2, 4, gap=90), 'steel', 92, 95.25, 9.0, 1177, 7800, 189, 8500, None, 1500, 5100, bar=3.20, fuel='e85', back=1.25, phi=1.15, source='koenigsegg'),
    Real('Mercedes-AMG M139', Layout(1, 4), 'road', 83, 92, 9.0, 310, 6750, 160.5, 7200, None, 500, 5250, bar=3.1, back=1.30, direct=1, tuned=False, source='amg'),
    Real('Toyota G16E-GTS', Layout(1, 3), 'road', 87.5, 89.7, 10.5, 200, 6500, 109, 7200, None, 370, 4600, bar=2.6, back=1.30, direct=1, tuned=False, source='toyota-g16e'),
    Real('Toyota A25A-FKS', Layout(1, 4), 'road', 87.5, 103.4, 13.0, 151, 6600, None, 6800, None, 249, 4800, direct=1, phi=1.0, tuned=False, source='epa-a25a'),
)

RACE_KMH, ROAD_HOURS = 200.0, 150000 * 1.609 / 50  # to turn km into hours: about the mean of a Formula 1 race; and what the EPA calls the useful life of a car, at 50 km/h
# Engines whose makers or series say when to rebuild them, only for ``life.py``. The road engines are not rebuilt on a plan: their hours are the least that the law wants of what cleans their exhaust, so they should come out above.
LASTING = (
    Real('Formula 1 V10, 2005: two race weekends', Layout(2, 5, gap=90), 'race', 97, 40.52, 13.0, 699.5, 18700, 89, 19000, 102, valves=(41.6, 32.6), lift=13.5, back=1.03, hours=1400 / RACE_KMH, source='honda-structure, f1-1400'),
    Real('Renault RS27, 2013: eight for a season', Layout(2, 4, gap=90), 'race', 98, 39.75, 13.0, 559, 18000, 95, 18000, 102, back=1.03, hours=2500 / RACE_KMH, source='renault-rs27'),
    Real('Porsche 911 GT3 Cup (992)', Layout(2, 3), 'supercar', 102, 81.5, 13.3, 375, 8400, None, 8750, back=1.10, direct=1, hours=100, source='porsche-100, porsche-cup'),
    Real('Audi R8 LMS GT3', Layout(2, 5, gap=90), 'steel', 84.5, 92.8, 12.7, 430, 8000, None, 8250, 154, back=1.10, direct=1, hours=20000 / 170, source='audi-lms'),
    Real('Rotax 912 ULS', Layout(2, 2), 'road', 84, 61, 10.8, 73.5, 5800, 56.6, 5800, hours=2000, duty='aircraft', back=1.10, source='rotax-912'),
    Real('Rotax 915 iS', Layout(2, 2), 'road', 84, 61, 8.2, 104, 5800, 84.6, 5800, bar=1.7, hours=1200, duty='aircraft', source='rotax-915'),
    Real('Lycoming IO-360, 200 hp', Layout(2, 2), 'road', 130.2, 111.1, 8.7, 149, 2700, 134, 2700, 171.5, hours=2000, duty='aircraft', back=1.10, source='lycoming-tbo, lycoming-360'),
    Real('Honda S2000 F20C', Layout(1, 4), 'road', 87, 84, 11.0, 177, 8300, 148, 9000, 153, valves=(36, 31), hours=ROAD_HOURS, duty='road', source='honda-s2000, epa-life'),
    Real('BMW S65 V8', Layout(2, 4, gap=90), 'road', 92, 75.2, 12.0, 309, 8300, 202, 8400, hours=ROAD_HOURS, duty='road', source='bmw-s65, epa-life'),
    Real('Toyota A25A-FKS', Layout(1, 4), 'road', 87.5, 103.4, 13.0, 151, 6600, None, 6800, direct=1, phi=1.0, tuned=False, hours=ROAD_HOURS, duty='road', source='epa-a25a, epa-life'),
)


def _numbers(real: Real, u: np.ndarray) -> dict:
    """The open numbers of the real engine, with its pipes and cams from the points ``u`` of the unit cube."""
    q, n, ones = real.layout, len(u), np.ones(len(u))
    big, small = real.valves or (0.42 * real.bore, 0.335 * real.bore)
    rod = real.rod or real.stroke * float(np.interp(real.stroke / real.bore, (0.4, 0.8, 1.2), (2.5, 1.85, 1.5)))
    short = 9000 / real.rpm
    v = {'bore': ones * real.bore / 1e3, 'stroke': ones * real.stroke / 1e3, 'rod_ratio': ones * rod / real.stroke, 'ratio': ones * real.ratio, 'speed': ones * 2 * real.stroke / 1e3 * real.rpm / 60,
         'valve_share': ones * (big + small) / real.bore, 'valve_split': ones * big / (big + small), 'lift_in': ones * (real.lift / big if real.lift else 0.32), 'lift_ex': ones * (0.97 * real.lift / small if real.lift else 0.36),
         'open_in': 220 + 110 * u[:, 0], 'open_ex': 220 + 110 * u[:, 1], 'mid_in': 88 + 35 * u[:, 2], 'mid_ex': 88 + 35 * u[:, 3], 'length_in': 0.03 + 0.32 * short * u[:, 4], 'pipe_in': 0.80 + 0.35 * u[:, 5],
         'length_ex': 0.10 + 0.65 * short * u[:, 6], 'pipe_ex': 0.90 + 0.40 * u[:, 7], 'flare': 1 + 0.4 * u[:, 8], 'phi': ones * real.phi, 'pressure': ones * (real.bar or 1.0)}
    v['given'] = {'p_back': real.back * 1e5, 'direct': real.direct}
    del q, n
    return v


def compare(real: Real, *, rounds: int = 11, many: int = 16, seed: int = 1, pipes='waves') -> dict:
    """The model's best for this engine beside what is published."""
    brief = engine.Brief(grade=real.grade, fuel=real.fuel, power=1.0, room=(9, 9, 9), duty=real.duty)
    turbo, q = real.bar is not None, real.layout
    search = Evolution(np.full(9, 0.5), sigma=0.28, many=many, seed=seed)
    for _ in range(rounds):
        found = engine.judge(_numbers(real, search.ask()), q, turbo, brief, pipes=pipes, cycles=5, second=False)
        search.tell(-np.nan_to_num(found['power'], nan=0.0) / 1e5)
    best = _numbers(real, search.best[None])
    found = engine.judge(best, q, turbo, brief, pipes=pipes, cycles=8, second=False, detail=True, use=real.hours is not None)
    s = found['sized']
    out = {'name': real.name, 'power_kw': float(found['power'][0] / 1e3), 'published_kw': real.kw, 'mass_kg': float(found['mass'][0]), 'published_kg': real.kg, 'filling': float(found['cycle']['filling'][0]),
           'fmep_bar': float(found['fmep'][0] / 1e5), 'bmep_bar': float(found['bmep'][0] / 1e5), 'p_max_bar': float(found['cycle']['p_max'][0] / 1e5), 'flux_mw_m2': float(found['flux'][0] / 1e6), 'piston_c': float(found['metal']['crown_middle'][0] - 273.15), 'head_c': float(found['metal']['head_spot'][0] - 273.15),
           'T_exhaust': float(found['cycle']['T_exhaust'][0]), 'ca50': float(found['cycle']['ca50'][0]), 'efficiency': float(found['efficiency'][0]), 'efficiency_burned': float(found['efficiency_burned'][0]), 'tuned': real.tuned,
           'spring': float(found['misses']['valve springs'][0] + 1) * engine.LIMITS['air_spring'],
           'parts': {k: [float({'pin': s['pin'] * 1e3, 'main': s['main'] * 1e3, 'wrist': s['wrist'] * 1e3, 'crank': s['one_crank'], 'length': s['length'] * 1e3, 'piston': s['one_piston'], 'rod': s['one_rod']}[k][0]), v]
                     for k, v in real.parts.items()}}
    if real.hours:
        use = found['use']
        out.update(hours=float(use['hours'][0]), published_hours=real.hours, duty=real.duty, film_um=float(use['film'][0] * 1e6), lives={k: float(x[0]) for k, x in use['parts'].items()})
    if real.nm:
        u = np.tile(search.best, (many, 1))
        u[:, 2:4] = np.random.default_rng(seed).random((many, 2))
        slow = _numbers(real, u)
        slow['speed'] = np.full(many, 2 * real.stroke / 1e3 * real.nm_rpm / 60)
        r = engine.judge(slow, q, turbo, brief, pipes=pipes, cycles=5, second=False)
        out.update(torque_nm=float(np.nanmax(r['torque'])), published_nm=real.nm)
    return out


def table(rows: list[dict]) -> str:
    """``checked.json`` as the table in docs/engines/checked.md."""
    def two(a, b, form='.0f'):
        return '' if a is None or b is None else f'{a:{form}} / {b:{form}} ({a / b - 1:+.0%})'
    lines = ['| Engine | Power, kW | Greatest torque, Nm | Weight, kg | Filling | Peak pressure, bar | Heat through the walls, MW/m2 | Hottest place of piston and head, C |', '|---|---|---|---|---|---|---|---|']
    for r in rows:
        lines.append(f'| {r["name"]}{"" if r["tuned"] else " *"} | {two(r["power_kw"], r["published_kw"])} | {two(r.get("torque_nm"), r.get("published_nm"))} | {two(r["mass_kg"], r["published_kg"])} '
                     f'| {r["filling"]:.2f} | {r["p_max_bar"]:.0f} | {r["flux_mw_m2"]:.2f} | {r["piston_c"]:.0f}, {r["head_c"]:.0f} |')
    return '\n'.join(lines)


def life_table(rows: list[dict]) -> str:
    """``checked_life.json`` as the table in docs/engines/life.md."""
    lines = ['| Engine | Use | Hours to a rebuild, published | Simulated | Goes first | Thinnest oil film, thousandths of a mm |', '|---|---|---|---|---|---|']
    for r in rows:
        first = min(r['lives'], key=r['lives'].get)
        lines.append(f'| {r["name"]} | {r["duty"]} | {"more than " if r["duty"] == "road" else ""}{r["published_hours"]:,.0f} | {r["hours"]:,.0f} | {first} | {r["film_um"]:.1f} |')
    return '\n'.join(lines)


def main() -> None:
    """Compares again with every engine and writes ``checked.json``."""
    import json
    from concurrent.futures import ProcessPoolExecutor
    from pathlib import Path
    with ProcessPoolExecutor() as pool:
        rows, lasting = list(pool.map(compare, ENGINES)), list(pool.map(compare, LASTING))

    def short(x):
        return round(x, 3) if isinstance(x, float) else [short(v) for v in x] if isinstance(x, list) else {k: short(v) for k, v in x.items()} if isinstance(x, dict) else x
    rows = [short({**row, 'boosted': real.bar is not None}) for row, real in zip(rows, ENGINES)]
    keep = ('name', 'duty', 'hours', 'published_hours', 'lives', 'film_um', 'power_kw', 'published_kw', 'p_max_bar', 'piston_c')
    lasting = [short({k: row[k] for k in keep}) for row in lasting]
    for name, found in (('checked.json', rows), ('checked_life.json', lasting)):
        Path(__file__).with_name(name).write_text('[\n' + ',\n'.join(' ' + json.dumps(r) for r in found) + '\n]\n', encoding='utf-8')
    print(table(rows) + '\n\n' + life_table(lasting))


if __name__ == '__main__':
    main()
