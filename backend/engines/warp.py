"""How the heat bends an engine's parts: the piston's hot shape and how much smaller than its bore it has to be made, the stress that the heat puts into it, what the heat does to the gap under the head, and the head's own face.

The temperatures come from ``heat.py``. The piston's section is solved in finite elements (``section.py``), on the same cells as its temperatures; bore, rod, block and head are closed formulas.
docs/engines/bending.md says what this was checked with and what is assumed. SI units."""
from __future__ import annotations

import numpy as np

from . import heat, parts
from .layout import Layout
from .section import Section, mises

COLD = 293.15  # K at which parts are measured
IRON, STEEL, TITANIUM = 11e-6, 12e-6, 9e-6  # longer for each K, as a share
FILM = 20e-6  # m of oil left between the hot piston and its bore, both sides together; an assumption
POISSON = 0.33
ROD_T = 393.0  # K of rod and shaft in their oil; an assumption


def growth(T):
    """How much longer aluminium gets from ``COLD`` to ``T``, as a share of its length: 2618, for which the ASM's handbook gives 22.3, 23.2 and 24.1e-6 for each K on average up to 100, 200 and 300 C."""
    C = np.asarray(T) - 273.15
    return (21.4e-6 + 0.009e-6 * C) * (C - 20)


def stiffness(T):
    """Pa: hot aluminium gives more. Of a piston's alloy (docs/engines/bending.md)."""
    return np.interp(np.asarray(T) - 273.15, (20, 100, 200, 280, 350), np.array((74.4, 74.3, 68.2, 59.0, 49.0)) * 1e9)


def yields(T):
    """Pa that a head's alloy takes without staying bent (A356 with copper, T7)."""
    return np.interp(np.asarray(T) - 273.15, (20, 100, 150, 200, 250, 300), np.array((211, 199, 184, 158, 122, 73)) * 1e6)


def bore_growth(T, iron=False):
    return IRON * (np.asarray(T) - COLD) if iron else growth(T)


def piston(T: np.ndarray, cell: float, pin: float, bore: float) -> dict:
    """The hot shape of a piston with the temperatures ``T`` of ``heat.Piston`` (not a number where there is no metal), seen from the height of its pin, ``pin`` m under the crown.

    ``out``: how far its side goes outwards at every ``depth``; ``rise``: how far the crown's middle and edge go up; ``droop``: degrees by which the first ring's groove hangs at its outer end;
    ``stress``: the greatest in any cell, Pa, one number after von Mises."""
    solid = np.isfinite(T)
    T, nr = np.where(solid, T, COLD), len(T)
    m, strain = Section(solid, cell, young=stiffness(T), density=2770.0, poisson=POISSON), growth(T)
    at = m.near(r=nr * cell, z=round(pin / cell) * cell)[0]  # one place is enough: nothing else holds a piston that only grows
    moved = m.rest(m.grow(strain), [2 * at + 1])
    side, top = m.near(r=nr * cell), m.near(z=0.0)
    belt = m.near(z=round(0.07 * bore / cell) * cell)
    belt = belt[m.r[belt] > 0.87 * nr * cell]
    return {'depth': m.z[side], 'out': moved[side, 0] * 0.5 * bore / (nr * cell), 'rise': (-float(moved[top[0], 1]), -float(moved[top[-1], 1])), 'droop': float(np.degrees(np.polyfit(m.r[belt], moved[belt, 1], 1)[0])), 'stress': float(mises(m.stress(moved, strain)).max())}


def play(shape: dict, bore: float, stroke: float, liner: float, *, iron: bool = False) -> np.ndarray:
    """How much smaller than the cold bore the cold piston has to be at every depth, m across, so that ``FILM`` is left when both are hot. The bore is as hot as ``liner`` (K) at its top and down to the coolant's temperature half a stroke lower."""
    wall = liner + (heat.COOLANT_T - liner) * np.minimum(shape['depth'] / (0.5 * stroke), 1)
    return np.maximum(2 * shape['out'] - bore * bore_growth(wall, iron) + FILM, FILM)


def deck(bore, hot, wet) -> dict:
    """The head's face as a round plate, ``hot`` at the gas and ``wet`` at the coolant (K): its ``bow`` in m if nothing held its edge, and the ``stress`` at its faces (Pa) if its edge could not turn at all."""
    thick = max(0.085 * bore, 0.006)
    more = float(growth(hot) - growth(wet))
    return {'thick': thick, 'bow': more * bore**2 / 8 / thick, 'stress': float(stiffness(0.5 * (hot + wet))) * more / 2 / (1 - POISSON)}


def study(q: Layout, found: dict, k: int, grade: parts.Grade, T: np.ndarray, cell: float) -> dict:
    """All of it for engine ``k`` of a judged lot; ``T``, ``cell``: the temperatures of its piston's section."""
    def one(x):
        x = np.ravel(x)
        return float(x[k if len(x) > 1 else 0])
    s, e, w = ({n: one(x) for n, x in found[name].items()} for name in ('sized', 'chamber', 'metal'))
    bore = e['bore']
    shape = piston(T, cell, s['height'], bore)
    land, skirt = shape['depth'] < 0.07 * bore, shape['depth'] > 0.67 * shape['depth'].max()
    out = {'bore': bore, 'shape': shape, 'plays': {}}
    for name, iron in (('aluminium', False), ('iron', True)):
        p = play(shape, bore, e['stroke'], w['liner'], iron=iron)
        out['plays'][name] = {'all': p, 'land': float(p[land].max()), 'skirt': float(p[skirt].mean())}
    warmer = ROD_T - COLD
    out['gap'] = {'piston': max(shape['rise']), 'rod': (STEEL if grade.rod_density == parts.STEEL else TITANIUM) * e['rod'] * warmer, 'shaft': STEEL * e['stroke'] / 2 * warmer,
                  'block': -float(growth(heat.COOLANT_T)) * (e['stroke'] / 2 + e['rod'] + s['height'])}
    out['closes'] = sum(out['gap'].values())
    if q.kind != 'opposed':
        flux = one(found['cycle']['film']) * max(one(found['cycle']['film_T']) - w['head'], 0)
        wet = float(heat.behind(flux))
        squeezed = float(growth(w['head_spot']) - growth(0.5 * (w['head'] + wet)))  # the metal all round does not let it grow
        out['head'] = {**deck(bore, w['head'], wet), 'spot': w['head_spot'], 'squeezed': squeezed * float(stiffness(w['head_spot'])), 'yields': float(yields(w['head_spot']))}
    return out


def table_row(name: str, r: dict) -> str:
    a, i, h = r['plays']['aluminium'], r['plays']['iron'], r['head']
    return (f'| {name} | {a["land"] * 1e3:.2f} ({a["land"] / r["bore"]:.2%}) | {i["land"] * 1e3:.2f} ({i["land"] / r["bore"]:.2%}) | {a["skirt"] * 1e6:.0f} and {i["skirt"] * 1e6:.0f} | {r["shape"]["rise"][0] * 1e3:.2f} and {r["shape"]["rise"][1] * 1e3:.2f} | '
            f'{r["shape"]["droop"]:.2f} | {r["closes"] * 1e3:+.2f} | {h["squeezed"] / 1e6:.0f} of {h["yields"] / 1e6:.0f} |')


def main() -> None:
    """The table of real engines in docs/engines/bending.md."""
    from . import engine, published
    print('| Engine | Top land smaller than an aluminium bore, mm | than an iron bore, mm | Foot of the skirt, aluminium and iron, thousandths of a mm | Crown rises, middle and edge, mm | First groove hangs, degrees | Gap under the head closes, mm | Between the exhaust valves: squeezed, of what it takes, MPa |\n|---|---|---|---|---|---|---|---|')
    for real in published.ENGINES:
        found = engine.judge(published._numbers(real, np.full((1, 9), 0.5)), real.layout, real.bar is not None, engine.Brief(grade=real.grade, fuel=real.fuel, power=1.0, room=(9, 9, 9)), second=False, detail=True, cycles=5, trace=True)
        body = heat.Piston(float(np.ravel(found['chamber']['bore'])[0]), float(np.ravel(found['metal']['crown_thick'])[0]))
        T = body.solve(heat.Film(float(found['cycle']['film'][0]), float(found['cycle']['film_T'][0])))['T']
        print(table_row(real.name, study(real.layout, found, 0, parts.GRADES[real.grade], T, body.cell)), flush=True)


if __name__ == '__main__':
    main()
