"""What else could be of carbon, once body, tub, wheels, wishbones and crash tubes are: each part with its own check of strength and heat, and the ones that stay metal with the reason.

``SWAPS`` tells for a part of ``Built.parts`` how many of its kilograms are metal that carbon can take over, and what of them is left."""
from __future__ import annotations

import numpy as np

STEEL = {'E': 206e9, 'stands': 700e6, 'kg_m3': 7850.0}  # 25CrMo4, as racing cars' hoops and frames
ALLOY = {'E': 71e9, 'stands': 240e6, 'kg_m3': 2700.0}  # cast aluminium
LAID = {'E': 95e9, 'stands': 520e6, 'kg_m3': 1550.0, 'even': 55e9}  # tubes with most fibres along them, what a bend and a hidden knock leave of them; 'even': the same stiffness in every direction
RESIN = 150.0  # C: where the usual resin goes soft. Lamborghini's carbon engine frame lives beside an engine with parts of 116 C on resin that holds to 149 to 177 C


def tube(across: float, wall: float, of: dict) -> tuple[float, float, float]:
    """(kg/m, Nm that it bends under, Nm2 of stiffness) of a round tube, m."""
    r = (across - wall) / 2
    ring = np.pi * r**3 * wall
    return 2 * np.pi * r * wall * of['kg_m3'], ring / (across / 2) * of['stands'], ring * of['E']


def frame() -> dict:
    """The tubes that carry engine and rear wheels: 30 mm of steel, 1.5 mm thick; and of carbon, thicker and wider for the same strength and stiffness."""
    old, new = tube(0.030, 0.0015, STEEL), tube(0.040, 0.0020, LAID)
    return {'ratio': new[0] / old[0], 'strength': new[1] / old[1], 'stiffness': new[2] / old[2]}


def hoop() -> dict:
    """44 mm of steel, 2.5 mm thick, against carbon as wide with 5 mm."""
    old, new = tube(0.044, 0.0025, STEEL), tube(0.044, 0.0050, LAID)
    return {'ratio': new[0] / old[0], 'strength': new[1] / old[1], 'stiffness': new[2] / old[2]}


def case() -> dict:
    """A gearbox housing as stiff in carbon as in cast aluminium."""
    thick = ALLOY['E'] / LAID['even']
    return {'ratio': thick * LAID['kg_m3'] / ALLOY['kg_m3'], 'strength': thick * 300e6 / ALLOY['stands'], 'stiffness': 1.0}


def swaps(car, parts) -> list[dict]:
    """Every part that changes: its name in ``Built.parts``, kg of metal that go, kg that come, what decides it."""
    f, h, g = frame(), hoop(), case()
    housing = 6.0 + 0.0056 * car.card['torque'] * car.plan.engines  # kg of the gearbox that are its housing: 13.8 of the drawn flat 16's
    covers = 13.0 * car.card['length'] * (car.card['width'] + 0.12)  # kg: ``engines.parts`` says so
    out = [('rear frame and crash structure', 13.0, 13.0 * f['ratio'] + 1.6, 'joints of titanium, and a shield towards the exhaust so that the resin stays below 150 C', f),
           ('roll hoop and roof frame', 9.0, 9.0 * h['ratio'] + 1.2, 'feet of titanium; it breaks where steel bends, so it needs a test of its own', h),
           ('gearbox with clutch and rear differential', housing, housing * g['ratio'] + 1.8, 'seats of titanium for the bearings; Formula 1 has raced such cases since 2004', g)]
    out.append(('engine' if car.plan.engines == 1 else 'engines', covers * car.plan.engines, covers * car.plan.engines * 0.70, 'cam covers and sump only: magnesium of 45 GPa against carbon of 55, in oil of 130 C', {'ratio': 0.70, 'strength': 1.5, 'stiffness': 1.0}))
    if car.plan.place in ('front', 'both') or car.plan.drive == 'all':
        whole = next(q.kg for q in parts if q.name == 'shaft along the car')
        out.append(('shaft along the car', whole, whole * 0.55, 'a wound tube between steel ends', {'ratio': 0.55, 'strength': 1.0, 'stiffness': 1.0}))
    names = {q.name for q in parts}
    return [{'part': n, 'goes': a, 'comes': b, 'why': w, **q} for n, a, b, w, q in out if b < a and n in names]


STAYS = {
    'engine: crankshaft, valves, turbochargers': 'steel and nickel: they see up to 1,000 C or carry loads at the surface that a resin cannot',
    'engine: heads and block': 'walls at 200 to 280 C beside the flame. Plastic blocks have raced (Polimotor, 1984) with metal round every flame, at a fifth of this power for each litre',
    'half shafts, gears, differential': 'they twist and press at their surface; carbon has no surface that a gear tooth can run on',
    'uprights, calipers, hubs': 'they stand beside discs of 600 to 900 C',
    'motors, inverters, cells, cables': 'copper, iron and cells are the weight; their cases are counted as carbon already',
    'radiators, pipes, tank, tyres, glass, seats, wiring': 'not metal that carries a load, or carbon already',
    'springs, dampers, steering rack': 'steel and titanium that have to bend or slide',
}

__all__ = ['STAYS', 'case', 'frame', 'hoop', 'swaps', 'tube']
