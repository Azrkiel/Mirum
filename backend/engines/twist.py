"""How a crankshaft twists while it runs: its own frequencies, the speeds at which the firing rings them, and what the shaft's corners carry then.

The shaft is a row of discs joined by springs, as Holzer set it up and as classification societies still ask for (IACS UR M53): the front end, one disc for each throw with what hangs on it, and the flywheel. The
pistons push each disc with the torque of their gas and of their own weight, taken apart into orders (turns per turn of the shaft). Every order is answered at every speed, and the answers are added up again over
the cycle. docs/engines/vibration.md says what this was checked with, and what is assumed: above all the damping, which no formula gives. SI units."""
from __future__ import annotations

import numpy as np

from . import motion, parts
from .layout import Layout, turning

G, STEEL = 80e9, parts.STEEL
WEB = 1.75  # width of a web over the pin's diameter, as parts.py weighs it
LOSS, LOSS_LOW = 0.035, 0.020  # loss factor of the whole shaft: published models of engines that were measured take 0.035 (six cylinders) and 0.055 (four). An assumption for any engine from here, and the low one is meant as the worst
STIFF = (0.75, 1.21)  # times the stiffness: the frequency 13 % lower or 10 % higher, for what the sizes leave open. The lower one has webs as narrow as the STEP file draws them
SURE = 1.15  # reserve that UR M53 asks of the fillet
ORDERS = 24  # up to which order the torque is taken apart
RUBBER = 0.20  # loss factor of a damper's rubber, 0.15 to 0.25 in use
RINGS = (0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.7, 1.0)  # inertia of a damper's ring over that of the shaft as the ring feels it, to try
TUNES = (0.9, 1.0, 1.12, 1.25)  # its own frequency over Den Hartog's best for a steady push, to try: pistons push harder the faster they go, which asks for a stiffer ring
WHEEL = {'race': 0.5, 'supercar': 3.0, 'steel': 6.0, 'road': 8.0}  # flywheel and clutch over all throws together; an assumption, see docs


def spring(pin, main, web, pin_width, pitch, stroke, *, web_width=WEB):
    """Nm/rad of a throw, from the middle of one main journal to the next: Ker Wilson's formula."""
    journal = pitch - pin_width - 2 * web
    length = journal + 0.4 * main + (pin_width + 0.4 * pin) * (main / pin) ** 4 + np.maximum(stroke / 2 - 0.2 * (main + pin), 0.0) * main**4 / (web * (web_width * pin) ** 3)
    return G * np.pi / 32 * main**4 / length


def throw_inertia(pin, main, web, pin_width, pitch, stroke, counter, swing):
    """kg m2 of the steel of one throw round the shaft's axis: journal, pin, two webs and its counterweights (half discs)."""
    r, wide, high = stroke / 2, WEB * pin, stroke / 2 + (pin + main) / 4
    middle = high / 2 - main / 4
    webs = 2 * web * wide * high * ((wide**2 + high**2) / 12 + middle**2)
    journal, crank_pin = np.pi / 32 * main**4 * (pitch - pin_width - 2 * web), np.pi / 4 * pin**2 * pin_width * (r**2 + pin**2 / 8)
    return STEEL * (webs + journal + crank_pin) + 0.5 * counter * swing**2


def chain(q: Layout, s: dict, e: dict, grade: str) -> tuple[np.ndarray, np.ndarray]:
    """(kg m2 of every disc, Nm/rad of every spring between them) of one shaft, front to back; the first axis counts engines."""
    shape = [s[k] for k in ('pin', 'main', 'web', 'pin_width', 'pitch')]
    between, lam = spring(*shape, e['stroke']), e['stroke'] / 2 / e['rod']
    small, big = 0.32 * s['one_rod'], 0.68 * s['one_rod']
    hangs = q.spokes * (big + (0.5 + lam**2 / 8) * (s['one_piston'] + small)) * (e['stroke'] / 2) ** 2
    one = throw_inertia(*shape, e['stroke'], s['counter'], s['swing']) + hangs
    front = STEEL * np.pi / 32 * (1.6 * s['main']) ** 4 * 0.020  # the wheel that drives the cams, 20 mm thick; an assumption
    wheel = WHEEL[grade] * q.rows * one
    bar = lambda d, x: G * np.pi / 32 * d**4 / x  # noqa: E731
    ahead = 1 / (1 / (2 * between) + 1 / bar(0.8 * s['main'], 0.35 * s['main'] + 0.5 * s['main_width']))
    behind = 1 / (1 / (2 * between) + 1 / bar(s['main'], 0.5 * s['main_width']))
    return np.stack([front] + [one] * q.rows + [wheel], axis=-1), np.stack([ahead] + [between] * (q.rows - 1) + [behind], axis=-1)


def _stiffness(k):
    k = np.asarray(k)
    n = k.shape[-1] + 1
    K = np.zeros((*k.shape[:-1], n, n), k.dtype)
    i = np.arange(n - 1)
    K[..., i, i] += k
    K[..., i + 1, i + 1] += k
    K[..., i, i + 1] -= k
    K[..., i + 1, i] -= k
    return K


def modes(J, k) -> tuple[np.ndarray, np.ndarray]:
    """(Hz of every way in which the discs swing against each other, slowest first; the way itself, one column each, largest disc 1). Turning all together, at 0 Hz, is left out."""
    J = np.asarray(J, float)
    root = 1 / np.sqrt(J)
    w2, x = np.linalg.eigh(_stiffness(np.asarray(k, float)) * root[..., None] * root[..., None, :])
    x = x * root[..., None]
    top = np.take_along_axis(x, abs(x).argmax(axis=-2)[..., None, :], axis=-2)
    return np.sqrt(np.maximum(w2[..., 1:], 0)) / 2 / np.pi, (x / top)[..., 1:]


def inertia_torque(a, stroke, rod):
    """Torque of a piston's own weight, over its mass and the square of the shaft's speed (m2): ``a``, angles of the shaft from the top."""
    r, c, s = stroke / 2, np.cos(a), np.sin(a)
    leg = np.sqrt(rod**2 - (r * s) ** 2)
    speed = r * s + r * r * s * c / leg
    grows = r * c + r * r * (c * c - s * s) / leg + r**4 * (s * c) ** 2 / leg**3
    return -speed * grows


def torque(trace_angle, p, e: dict, *, two_stroke=False, lead=0.0, points=1024) -> dict:
    """Torque on the shaft of one cylinder over a cycle that begins at its firing top: ``gas``, and ``gas_dead`` when it does not fire (Nm), and ``mass`` per kg and (rad/s)2. ``trace_angle``: degrees from the firing top."""
    period = 360.0 if two_stroke else 720.0
    x = np.arange(points) * period / points
    order = np.argsort(trace_angle % period, kind='stable')
    pressure = np.interp(x, (trace_angle % period)[order], p[order], period=period)
    area, a = np.pi / 4 * e['bore'] ** 2, np.radians(x + lead)
    r, rod = e['stroke'] / 2, e['rod']
    lever = r * np.sin(a) + r * r * np.sin(a) * np.cos(a) / np.sqrt(rod**2 - (r * np.sin(a)) ** 2)
    half = period / 2
    # without a flame the gas is pressed together and lets go again the same way
    dead = np.where(x < min(half, 180.0), np.minimum(pressure, np.interp((-x) % period, x, pressure, period=period)), pressure)
    return {'x': x, 'gas': (pressure - 1.013e5) * area * lever, 'gas_dead': (dead - 1.013e5) * area * lever, 'mass': inertia_torque(a, e['stroke'], e['rod'])}


def _orders(y):
    """Complex amplitude of every order but the mean, so that y is the sum of their real parts."""
    return 2 * np.fft.rfft(y)[1:] / len(y)


class Shaft:
    """One crankshaft of a judged engine, ready to be asked at any speed."""

    def __init__(self, q: Layout, found: dict, k: int, grade: str):
        def one(x):
            x = np.ravel(x)
            return float(x[k if len(x) > 1 else 0])
        s, e = {n: one(x) for n, x in found['sized'].items()}, {n: one(found['chamber'][n]) for n in ('bore', 'stroke', 'rod')}
        lead = one(found['chamber']['lead']) / 2 if q.kind == 'opposed' else 0.0
        self.q, self.s, self.e = q, s, e
        self.J, self.k = chain(q, s, e, grade)
        t, trace = turning(q), found['cycle']['trace']
        per = 1.0 if q.two_stroke else 0.5
        self.orders = per * np.arange(1, int(ORDERS / per) + 1)
        T = torque(trace['angle'][k], trace['p'][k], e, two_stroke=q.two_stroke, lead=lead)
        cut = lambda y: _orders(y)[:len(self.orders)]  # noqa: E731
        fires = np.array(t.fires).reshape(q.rows, -1)
        self.late = np.exp(-1j * np.radians(self.orders)[:, None, None] * fires)  # (order, throw, cylinder on it)
        self.gas, self.dead, self.mass = cut(T['gas']), cut(T['gas_dead']), cut(T['mass']) * (s['one_piston'] + 0.32 * s['one_rod'])
        self.top = one(found['rpm']) * 1.05

    def push(self, silent: tuple | None = None) -> tuple[np.ndarray, np.ndarray]:
        """(order, disc): what the gas does, and what the pistons' weight does for 1 (rad/s)2. ``silent``: (throw, cylinder on it) that does not fire."""
        gas = self.gas[:, None, None] * self.late
        if silent:
            gas[:, silent[0], silent[1]] = self.dead * self.late[:, silent[0], silent[1]]
        pad = ((0, 0), (1, len(self.J) - 1 - self.q.rows))
        return np.pad(gas.sum(2), pad), np.pad(self.mass[:, None] * self.late.sum(2), pad)


def fillet_reserve(s: dict, stroke: float, strength: float, torque):
    """Fatigue strength of the corner at a crank pin over its stress, when the torque swings by ``torque`` Nm either way: UR M53 with the bending that ``parts.size`` found."""
    own, _ = parts._fillet(s['pin'], s['main'], s['web'], s['pin_width'], s['fillet'], stroke / 2)
    bend, twist = parts._fillet(s['pin'], s['main'], s['web'], WEB * s['pin'], s['fillet'], stroke / 2)
    stress = np.sqrt((s['crank_bend'] * bend / own + 10e6) ** 2 + 3 * (twist * torque / (np.pi / 16 * s['pin'] ** 3)) ** 2)
    return parts.fatigue_strength(strength, s['pin'], s['fillet']) / stress


def answer(J, k, orders, rpm) -> np.ndarray:
    """(speed, order, disc, disc): rad of every disc for 1 Nm on every disc. ``k``: complex, its imaginary part is what the spring loses."""
    w = np.asarray(orders) * (np.asarray(rpm, float) * np.pi / 30)[:, None]
    return np.linalg.inv(_stiffness(k) - (w**2)[..., None, None] * np.diag(J))


def swing(J, k, orders, rpm, pushes, *, points=256) -> dict:
    """Steady running at every ``rpm``, for each of the ``pushes`` (from ``Shaft.push``; they push the last discs). Half the swing round the even turning of every disc (``disc``, rad), of the twist between each disc and the
    last (``twist``, rad) and of the torque in every spring (``torque``, Nm), and the twist by orders (``by_order``, rad); axes: push, speed, then order and disc or spring."""
    k = np.asarray(k, complex)
    H = answer(J, k, orders, rpm)
    w2 = (np.asarray(rpm, float) * np.pi / 30) ** 2
    bins = np.round(orders / orders[0]).astype(int)
    out = {n: [] for n in ('disc', 'twist', 'torque', 'by_order')}
    for gas, mass in pushes:
        n = gas.shape[1]
        ways = np.einsum('soij,soj->soi', H[..., -n:], gas[None] + mass[None] * w2[:, None, None])
        twist = ways[..., :-1] - ways[..., -1:]
        for name, x in (('disc', ways), ('twist', twist), ('torque', np.diff(ways, axis=2) * k)):
            full = np.zeros((len(w2), points // 2 + 1, x.shape[2]), complex)
            full[:, bins] = x * points / 2
            y = np.fft.irfft(full, points, axis=1)
            out[name].append((y.max(1) - y.min(1)) / 2)
        out['by_order'].append(abs(twist))
    return {n: np.array(x) for n, x in out.items()}


def damper(J, k, share: float, *, tune=1.0, rubber=RUBBER, reach: float = 0.08) -> dict:
    """A ring on rubber at the front end, tuned to the shaft's first frequency as Den Hartog says: ``share`` is its inertia over that of the shaft as the front end feels it,
    ``tune`` its frequency over that best one, ``reach`` its outer radius, m."""
    hz, x = modes(J, k)
    feels = float((np.asarray(J) * x[:, 0] ** 2).sum() / x[0, 0] ** 2)
    ring, tuned = share * feels, tune * hz[0] / (1 + share)
    return {'share': share, 'inertia': ring, 'hz': float(tuned), 'stiffness': ring * (2 * np.pi * tuned) ** 2, 'loss': rubber, 'reach': reach, 'kg': ring / (0.8 * reach**2)}


def speeds(top: float, step: float = 0.004) -> np.ndarray:
    """rpm from a seventh of the highest speed up to it, close enough for the narrowest peak."""
    return top * np.exp(np.arange(np.log(1 / 7), step / 2, step))


def run(shaft: Shaft, strength: float, *, ring: dict | None = None, loss=LOSS, stiff=1.0, misfire=False, step=0.004) -> dict:
    """The shaft over all its speeds: the worst of them, and the curves. ``misfire``: with each cylinder in turn that does not fire, the worst of them."""
    J, k = shaft.J, shaft.k * stiff * (1 + 1j * loss)
    if ring:
        J, k = np.append(ring['inertia'], J), np.append(ring['stiffness'] * (1 + 1j * ring['loss']), k)
    rpm = speeds(shaft.top, step)
    pushes = [shaft.push(at) for at in (np.ndindex(shaft.q.rows, shaft.late.shape[2]) if misfire else (None,))]
    r = swing(J, k, shaft.orders, rpm, pushes)
    own = slice(1 if ring else 0, None)
    torque, twist = r['torque'][..., own].max(axis=(0, 2)), r['twist'][..., own].max(axis=(0, 2))
    reserve = fillet_reserve(shaft.s, shaft.e['stroke'], strength, torque)
    worst = int(np.argmin(reserve))
    by = r['by_order'][:, :, :, own].max(axis=(0, 3))
    return {'rpm': rpm, 'torque': torque, 'degrees': np.degrees(twist), 'reserve': reserve, 'by_order': np.degrees(by), 'worst': {'rpm': float(rpm[worst]), 'order': float(shaft.orders[by[worst].argmax()]), 'torque': float(torque[worst]), 'degrees': float(np.degrees(twist[worst])),
            'reserve': float(reserve[worst])}}


def criticals(shaft: Shaft, r: dict, most: int = 8) -> list[dict]:
    """Speeds at which an order rings the shaft's own frequencies, the strongest first: an order peaks there, in the sum ``r`` of ``run``."""
    rows = []
    for n, hz in enumerate(modes(shaft.J, shaft.k)[0][:3]):
        for m, order in enumerate(shaft.orders):
            rpm = 60 * hz / order
            if r['rpm'][0] < rpm < r['rpm'][-1]:
                rows.append({'order': float(order), 'mode': n + 1, 'rpm': float(rpm), 'degrees': float(np.interp(rpm, r['rpm'], r['by_order'][:, m]))})
    return sorted(rows, key=lambda x: -x['degrees'])[:most]


def first(q: Layout, s: dict, e: dict, grade: str):
    """Hz of the slowest way in which each of many shafts twists."""
    return modes(*chain(q, s, e, grade))[0][..., 0]


def study(q: Layout, found: dict, k: int, grade: parts.Grade) -> dict | None:
    """Engine ``k`` of a judged lot (with its trace) over all its speeds: its shaft as it is (``bare``), and where that does not hold, with the lightest ring on rubber that makes it hold (``damper``, ``fitted``).
    None for a wobble plate, which has no throws.

    It has to hold twice: with the likely loss and a reserve of 1.15, and, as ``careful`` says, with little loss, the frequency 13 % lower or 10 % higher, and a reserve of 1. ``margin`` is above 1 when both are kept."""
    if q.kind == 'ring':
        return None
    shaft, strength = Shaft(q, found, k, grade.name), grade.crank_strength

    def tried(ring, likely=None):
        r = likely or run(shaft, strength, ring=ring)
        r['careful'] = min(run(shaft, strength, ring=ring, loss=LOSS_LOW, stiff=x)['worst']['reserve'] for x in STIFF)
        r['margin'] = min(r['worst']['reserve'] / SURE, r['careful'])
        return r
    bare = tried(None)
    ring, fitted = None, bare
    if bare['margin'] < 1:
        for share in RINGS:
            several = [damper(shaft.J, shaft.k, share, tune=t, reach=max(shaft.s['swing'], 0.05)) for t in TUNES]
            new, likely = max(((x, run(shaft, strength, ring=x)) for x in several), key=lambda x: x[1]['worst']['reserve'])
            got = tried(new, likely)
            if got['margin'] > fitted['margin']:
                ring, fitted = new, got
            if got['margin'] >= 1:
                break
    return {'hz': modes(shaft.J, shaft.k)[0][:3].tolist(), 'shaft': shaft, 'strength': strength, 'bare': bare, 'damper': ring, 'fitted': fitted, 'criticals': criticals(shaft, bare), 'margin': fitted['margin']}


def dead_cylinder(found: dict) -> dict:
    """The worst speed of a studied shaft when one cylinder does not fire, whichever it is."""
    return run(found['shaft'], found['strength'], ring=found['damper'], misfire=True, step=0.006)['worst']


def main() -> None:
    """The table of real engines in docs/engines/vibration.md."""
    from . import engine, published
    print('| Engine | Its own frequency, Hz | Without a damper: worst speed, order, twist either way, reserve | Lightest ring that holds | With it: twist, reserve |\n|---|---|---|---|---|')
    for real in published.ENGINES:
        found = engine.judge(published._numbers(real, np.full((1, 9), 0.5)), real.layout, real.bar is not None, engine.Brief(grade=real.grade, fuel=real.fuel, power=1.0, room=(9, 9, 9)), second=False, detail=True, cycles=5, trace=True)
        r = study(real.layout, found, 0, parts.GRADES[real.grade])
        bare, held, ring = r['bare']['worst'], r['fitted']['worst'], r['damper']
        print(f'| {real.name} | {r["hz"][0]:.0f} | {bare["rpm"]:,.0f} rpm, {bare["order"]:g}, {bare["degrees"]:.2f} degrees, {bare["reserve"]:.2f} | ' + (f'{ring["kg"]:.2f} kg at {ring["hz"]:.0f} Hz | {held["degrees"]:.2f} degrees, {held["reserve"]:.2f} |' if ring else 'none needed | |'))


if __name__ == '__main__':
    main()
