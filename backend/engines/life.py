"""How long an engine lasts: hours to an overhaul on a stated use, part by part, from what each part carries.

The use is a ``Duty``: shares of time at shares of the full speed and load, and starts per hour. At each of its points the cycle gives pressure and heat, and from them come

- bearing shells: the load of every degree (gas, pistons, rods), its peak against the fatigue strength of the best shells on sale, and the oil film by Booker's mobility method for short bearings;
- pistons: bending of crown and bosses against the fatigue strength of alloy 2618 at the temperature that ``heat.py`` finds;
- rods: push and pull in the shank against the fatigue strength of titanium or steel;
- bores and rings: a measured wear rate, by Archard's law for other pressures, speeds and strokes;
- valve seats: a dynamometer benchmark, by the same law;
- the head: the strain of every warming up against the low-cycle fatigue of its casting alloy.

Damage adds up over the use (Palmgren and Miner), with a margin for the scatter of fatigue, so the hours are those after which a maker would rebuild, not those after which half have failed. The crankshaft is not here: ``parts.size`` gives its fillets endless life. ``published.py`` holds the hours against engines whose makers say when to rebuild them;
``docs/engines/life.md`` has the sources and says which numbers are assumptions. Not simulated: valve springs, turbochargers, seals, corrosion, dirt, a missed gear."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .layout import Layout, turning


@dataclass(frozen=True)
class Duty:
    """What an engine does all day. ``points``: (share of time, share of full speed, share of full load)."""
    name: str
    points: tuple
    starts: float  # each hour, from cold
    kmh: float  # mean, to turn hours into km


DUTIES = {
    'sports': Duty('a sports car, on the road and on tracks', ((0.05, 1.0, 1.0), (0.10, 0.8, 1.0), (0.25, 0.6, 0.5), (0.60, 0.35, 0.25)), 1.0, 70.0),
    'race': Duty('a racing car', ((0.60, 0.95, 1.0), (0.15, 0.8, 0.5), (0.25, 0.6, 0.2)), 1.0, 190.0),
    'road': Duty('a family car', ((0.005, 1.0, 1.0), (0.02, 0.7, 1.0), (0.125, 0.5, 0.5), (0.85, 0.3, 0.25)), 2.0, 50.0),
    'aircraft': Duty('a light aircraft', ((0.05, 1.0, 1.0), (0.70, 0.93, 0.85), (0.25, 0.85, 0.6)), 0.7, 200.0),
}

# oil: xW-40 as sold keeps at least 3.5 to 3.7 mPa s at 150 C under shear (SAE J300)
OIL_150, OIL_FALLS, OIL_IN = 3.7e-3, 0.0200, 383.0  # Pa s, 1/K, K at the bearing's groove
CLEARANCE = 0.00065  # radial, over the diameter of the journal
SHELL, SHELL_CYCLES, SHELL_SLOPE = 120e6, 1e7, 9.0  # Pa that the best shells stand (17,400 psi: King), and how life falls with load; the slope is an assumption
ROLLED = {'titanium': (500e6, 0.060), 'steel': (600e6, 0.070)}  # Pa amplitude at 1e7 cycles with a rolled or peened skin, and Basquin's exponent
NOTCH = 1.4  # where the shank runs into the eyes; an assumption
# alloy 2618, fully aged: C, Pa, exponent (University of Modena, table 7); amplitude = s (2 N)^b
ALLOY = np.array([[20, 598e6, -0.083], [150, 638e6, -0.097], [200, 697e6, -0.112], [260, 729e6, -0.1265], [315, 682e6, -0.1378]])
PISTON = 100e6  # Pa in the worst place of a racing piston at the pressure it was sized for: chosen so that two Formula 1 engines last as long as they did, see docs/engines/life.md
SCATTER = 10.0  # the lives of equal parts under equal loads vary: what one in a thousand stands, against the middle one (three times a spread of a factor of 2.2)
BORE_WEAR, BORE_AT, BORE_MOST = 1.0e-9, (35e5, 0.0573 * 3000.0), 10e-6  # m an hour after running in, at Pa and m x rpm (Henein's engine); and how much may go
SEAT_WEAR, SEAT_AT, SEAT_MOST = 0.1 * 2.4e-6, (130e5, 4000.0, 0.036), 0.6e-3  # m an hour: 0.6 mm in 250 h was the benchmark, hardened seats lose a tenth of that (Lewis)
EXPANDS, HELD = 25e-6, 0.6  # 1/K, and the share of a hot spot's growth that cold metal round it holds back; the share is an assumption
HEAD_LIFE = (0.004, 600.0, 4.0)  # strain amplitude, warmings that it stands, slope; an assumption for cast A356, whose curves are published as pictures
FILM = 0.9e-6  # m: thinnest oil film that is allowed; of the ten engines in ``published.LASTING`` none runs on less by the same sum
SHARP = 2.0  # how the parts' lives make the engine's: the weakest counts most

PARTS = ('bearings', 'pistons', 'rods', 'bores and rings', 'valve seats', 'head')


def viscosity(T):
    return OIL_150 * np.exp(-OIL_FALLS * (T - 423.0))


def pin_load(q: Layout, s: dict, e: dict, p, rpm, *, main: bool = False):
    """(n, m, 2): N on one big end over the cycle, ``p`` Pa over the outside in steps from the top between the strokes. A star's master rod carries its whole throw. ``main``: on a main bearing instead, half of
    what the throw carries once the counterweights have taken off all that turns and half of what goes up and down."""
    n, m = p.shape
    period = 360.0 if q.two_stroke else 720.0
    turn = turning(q)
    here = np.arange(m) * period / m
    r, L, area = (e['stroke'] / 2)[:, None], e['rod'][:, None], (np.pi / 4 * e['bore'] ** 2)[:, None]
    w2 = ((rpm * np.pi / 30) ** 2)[:, None]
    small = (s['one_piston'] + 0.32 * s['one_rod'])[:, None]
    big = (0.68 * s['one_rod'])[:, None]
    star = q.kind == 'crank' and q.spokes > 3
    spokes = range(q.spokes) if star or main else (0,)
    total = np.zeros((n, m, 2))
    first = float(turn.fires[0])
    dirs = np.radians(q.directions())
    fire = period / 2  # where the table of pressures has its firing
    x = np.radians(here)
    for k in spokes:
        late = (float(turn.fires[k]) - first) if q.kind == 'crank' else 0.0
        at = np.round(((here + fire - late) % period) / (period / m)).astype(int) % m  # the crank stands at ``here`` after the first cylinder fired
        a = np.radians((here - late) % 360.0)  # of this crank from this cylinder's top
        lam = r / L
        push = (p[:, at] - 1.0e5) * area - small * r * w2 * (np.cos(a)[None] + lam * np.cos(2 * a)[None])  # towards the shaft
        lean = lam * np.sin(a)[None] / np.sqrt(np.maximum(1 - (lam * np.sin(a)[None]) ** 2, 0.05))
        u = np.array([np.sin(dirs[k] - dirs[0]), np.cos(dirs[k] - dirs[0])])
        side = np.array([u[1], -u[0]])
        total[..., 0] += push * (-u[0]) + push * lean * side[0]
        total[..., 1] += push * (-u[1]) + push * lean * side[1]
    count = len(spokes)
    out = 1.0 * count * big if not main else -0.5 * count * small  # the big ends pull outwards; at a main bearing the weights hold them and half of the pistons
    total[..., 0] += out * r * w2 * np.sin(x)[None]
    total[..., 1] += out * r * w2 * np.cos(x)[None]
    return 0.5 * total if main else total


def film(load, rpm, diameter, width, *, sleeve: float = 0.0, period: float = 720.0, turns: int = 2, eases=None, cut=1.0, feed=1.0):
    """(thinnest oil film in m, K of the oil in it) of a journal bearing under a load that goes round. Booker's mobility method (1965, 1971) with his map for short bearings (Ocvirk). ``sleeve``: its own speed over the shaft's.
    ``oil.py`` adds what a short bearing leaves out: ``eases(eccentricity)``, how many times easier oil leaves a bearing of its true width; ``cut`` (n, m), the same for a groove under the load; ``feed``, the share of the pump's pressure that is there."""
    n, m, _ = load.shape
    size = np.hypot(load[..., 0], load[..., 1])
    omega, c = rpm * np.pi / 30, CLEARANCE * diameter
    aspect = width / diameter
    T = np.full(n, OIL_IN + 25.0)
    speed = omega * diameter / 2
    for _ in range(4):  # what shearing makes, the oil that runs out at the sides carries away
        mu = viscosity(T)
        lost = mu * speed**2 * np.pi * diameter * width / (c * 0.55)
        flow = 0.85 * speed * c * width + 0.15 * feed * speed * c * diameter * 0.5  # and what the pump pushes through
        T = 0.5 * T + 0.5 * (OIL_IN + 0.5 * lost / (820.0 * 2200.0 * flow))
    mu = viscosity(T)
    pushes = size / (width * diameter)[:, None] * (4 * CLEARANCE**2) / (mu * omega)[:, None]  # of eccentricity for each radian at a mobility of 1
    ex, ey = np.full(n, 0.0), np.full(n, 0.0)
    step = np.radians(period / m)
    cut = np.broadcast_to(cut, (n, m))
    with np.errstate(divide='ignore', invalid='ignore'):
        ux, uy = np.where(size > 0, load[..., 0] / size, 1.0), np.where(size > 0, load[..., 1] / size, 0.0)
    most = np.zeros(n)
    spin = 0.5 * (1 + sleeve) * step
    cos, sin = np.cos(-spin), np.sin(-spin)
    for turn in range(turns):
        for k in range(m):
            ex, ey = ex * cos - ey * sin, ex * sin + ey * cos  # the wedge carries the journal round
            for _ in range(2):
                xi = np.clip(ex * ux[:, k] + ey * uy[:, k], -0.9999, 0.9999)
                eta = -ex * uy[:, k] + ey * ux[:, k]
                open_ = np.maximum(1 - xi, 1e-5)
                along = open_**2.5 / (np.pi * aspect**2)
                across = -4 * eta * open_**1.5 / (np.pi**2 * aspect**2)
                go = pushes[:, k] * cut[:, k] * step / 2 * (1.0 if eases is None else eases(np.hypot(ex, ey)))
                # implicit in the direction in which the gap closes, so that a long step cannot pass the wall
                near = np.maximum(open_ ** -1.5 + 1.5 * go / (np.pi * aspect**2), 1e-9) ** (-1 / 1.5)
                move, turn_ = np.where(along * go > 0, open_ - near, 0.0), across * go
                ex, ey = ex + move * ux[:, k] - turn_ * uy[:, k], ey + move * uy[:, k] + turn_ * ux[:, k]
                far = np.hypot(ex, ey)
                over = np.where(far > 0.9999, 0.9999 / np.maximum(far, 1e-12), 1.0)
                ex, ey = ex * over, ey * over
            if turn == turns - 1:
                most = np.maximum(most, np.hypot(ex, ey))
    return c * (1 - most), T


def _peaks(load, area, two_stroke):
    """Pa of the largest load in each turn of the shaft."""
    size = np.hypot(load[..., 0], load[..., 1]) / area[:, None]
    if two_stroke:
        return [size.max(axis=1)]
    half = size.shape[1] // 2
    return [size[:, :half].max(axis=1), size[:, half:].max(axis=1)]


def alloy(T):
    """(Pa, exponent) of alloy 2618 at ``T`` K, carried on in a straight line above 315 C."""
    c = np.asarray(T, float) - 273.0
    out = []
    for col in (1, 2):
        x, y = ALLOY[:, 0], ALLOY[:, col]
        out.append(np.where(c > x[-1], y[-1] + (c - x[-1]) * (y[-1] - y[-2]) / (x[-1] - x[-2]), np.interp(c, x, y)))
    return np.maximum(out[0], 100e6), out[1]


def rates(q: Layout, s: dict, e: dict, r: dict, metal: dict, rpm, grade, *, stout=1.0, oil: bool = True) -> dict:
    """Shares of its life that each part loses in an hour at one steady point; all arrays of one length. ``r``: what the cycle found, ``s``: sizes, for the point's own engine."""
    p, period = r['pressure'], 360.0 if q.two_stroke else 720.0
    each = rpm * 60 / (1 if q.two_stroke else 2)  # cycles an hour
    p_max = r['p_max']
    out, n = {}, len(rpm)
    if q.kind == 'ring':  # its plate has no journal that this could look at
        out['bearings'], thin, hot = np.zeros(n), np.full(n, 9e-6), np.full(n, OIL_IN)
    else:
        star = q.kind == 'crank' and q.spokes > 3
        big, mains = pin_load(q, s, e, p, rpm), pin_load(q, s, e, p, rpm, main=True)
        wide = s['pin_width'] if star else s['rod_width']
        carries = SHELL if grade.bearing >= 90e6 else SHELL * grade.bearing / 100e6
        lost, thin, hot = 0.0, np.full(n, 9e-6), np.full(n, OIL_IN)
        for load, d, w in ((big, s['pin'], wide), (mains, s['main'], s['main_width'])):
            lost = lost + sum((x / carries) ** SHELL_SLOPE for x in _peaks(load, d * w, q.two_stroke)) * each / SHELL_CYCLES
            if oil:
                gap, warm = film(load, rpm, d, w, period=period)
                thin, hot = np.minimum(thin, gap), np.maximum(hot, warm)
        out['bearings'] = lost
    area = np.pi / 4 * e['bore'] ** 2
    lam = e['stroke'] / 2 / e['rod']
    pull = s['one_piston'] * e['stroke'] / 2 * (rpm * np.pi / 30) ** 2 * (1 + lam)
    thick = np.maximum(s['p_design'] / 95e5, 0.75) * (grade.piston / 330.0) * stout
    amplitude = 0.5 * PISTON * (p_max / 95e5 + pull / (95e5 * area)) / thick
    top, slope = alloy(metal['crown'])
    out['pistons'] = each / (0.5 * np.maximum(amplitude / top, 1e-3) ** (1 / slope))
    strength, slope = ROLLED['titanium' if grade.rod_density < 6000 else 'steel']
    pushed, pulled = p_max * area / s['shank'], pull * 1.25 / s['shank']
    swing = 0.5 * NOTCH * (pushed + pulled)
    out['rods'] = each / (1e7 * np.maximum(swing / strength, 1e-3) ** (-1 / slope))
    out['bores and rings'] = BORE_WEAR * p_max / BORE_AT[0] * e['stroke'] * rpm / BORE_AT[1] / BORE_MOST * (2 if q.two_stroke else 1)
    for k in ('bearings', 'pistons', 'rods'):
        out[k] = out[k] * SCATTER
    out['valve seats'] = SEAT_WEAR * p_max / SEAT_AT[0] * rpm / SEAT_AT[1] * e['valve_in'] / SEAT_AT[2] / SEAT_MOST
    return {'lost': out, 'film': thin, 'film_T': hot}


def warming(spot) -> np.ndarray:
    """Share of its life that the head loses each time it gets hot from cold."""
    strain, stands, slope = HEAD_LIFE
    return (0.5 * EXPANDS * HELD * np.maximum(spot - 303.0, 1.0) / strain) ** slope / stands


def together(lost: dict) -> np.ndarray:
    """Hours of the engine from the shares that its parts lose in an hour."""
    return np.maximum(sum(np.asarray(x) ** SHARP for x in lost.values()), 1e-30) ** (-1 / SHARP)
