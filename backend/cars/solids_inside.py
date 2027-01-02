"""Everything between the wheels and under the skin, put into its place: heat, charge air, exhaust, oil, fuel, electricity. And the whole car as one list of solids, with a check of what runs into what."""
from __future__ import annotations

import cadquery as cq
import numpy as np

from . import electric
from .forms import ball, bent, box, fuse, loft, one, plate, rod
from .route import MM, Room

FAN_BLADES, VANES, COOLER_BLADES = 11, 5, 7  # on each fan under the tail, behind each of them, and on each fan of a radiator
from .solids_tub import cabin, cooler, frames, heart, pack, tub, turbo


def _line(room, out, name, start, end, radius, colour, *, bend=None, lost=None, open_=80.0, gap=4.0, through=0.0):
    """A pipe from start to end, along the way that the room finds; marked as taken."""
    way = room.route(start, end, radius, open_=open_, gap=gap, through=through)
    if way is None and radius > 14:
        way, radius = room.route(start, end, radius * 0.72, open_=open_ * 1.4, gap=1.0, through=through), radius * 0.72
    if way is None:
        if lost is not None:
            lost.append(name)
        return None
    shape = bent(way, radius, bend or 2.2 * radius)
    if radius >= 40:  # the bend of a thick pipe leaves the line that the room found: when it grazes something there, a way with more air round it is taken if that is any better
        met = _grazes(room, shape, start, end, open_)
        for more in (6.0, 12.0, 20.0):
            other = room.route(start, end, radius, open_=open_, gap=gap + more, through=through) if met else None
            if other is None:
                break
            turned = bent(other, radius, bend or 2.2 * radius)
            less = _grazes(room, turned, start, end, open_)
            if less < met:
                way, shape, met = other, turned, less
    out.append((name, shape, colour))
    room.mark(shape)
    room.ends[name] = (way[0], way[-1])
    return way


def _grazes(room, shape, start, end, open_) -> int:
    """How many points all over a pipe lie in something else, its two ends left out."""
    from .fits import _dots
    p = _dots(shape, 10.0)
    far = np.minimum(np.linalg.norm(p - np.asarray(start, float), axis=1), np.linalg.norm(p - np.asarray(end, float), axis=1)) > open_ + 15
    return int(room.blocked(p[far]).sum())


def _drum(middle, way, radius, long):
    middle, way = np.asarray(middle, float), np.asarray(way, float)
    return rod(middle - way * long / 2, middle + way * long / 2, radius)


def services(car, room: Room, gear: dict, wiring: dict) -> tuple[list, list]:
    """(parts, names of what found no room)."""
    a, v, p, c = car.at, car.v, car.plan, car.card
    out, lost, spots = [], [], {}
    x_eng = next(a[k] for k in ('rear_engine', 'front_engine') if k in a)
    e0, e1 = x_eng[0] * MM, x_eng[1] * MM
    floor, shaft = a['floor'] * MM, a['shaft'] * MM
    X = np.array([1.0, 0, 0])

    def add(name, shape, colour, soft=False):
        out.append((name, shape, colour))
        room.mark(shape, soft)

    cases = []  # corners of every box that a wire ends at

    def unit(name, size_, near, colour='black', **more):
        size_ = np.asarray(size_, float)
        at = room.settle(size_, near, **more)
        if at is None:
            lost.append(name)
            return np.asarray(near, float)
        add(name, box(*zip(at - size_ / 2, at + size_ / 2), 4), colour)
        cases.append((at - size_ / 2, at + size_ / 2))
        way = (hub if hub is not None else at + (0, 0, 1)) - at
        return at + way * 0.97 * float((size_ / 2 / np.maximum(np.abs(way), 1e-6)).min())  # its plug: where the way to the fuse box leaves it

    y_free, where, hub = -240.0, {}, None
    spine = not p.narrow and not (p.place in ('front', 'both') and shaft < floor + 170)  # with room in the tunnel, under a shaft or without one

    def electric():
        """Battery, fuse and relay box and engine control unit: (middle of the battery, its size, middle of the box)."""
        kilos = wiring['battery_kg']
        under = p.place in ('front', 'both') or p.drive == 'all'  # a shaft runs above it
        size = np.array([kilos / 2.1 * 1e6 / 130 / 112, 130, 112]) if spine and under else np.array([kilos / 2.1 * 1e6 / 116 / 165, 116, 165]) if spine else np.array([1.35, 1.0, 1.05]) * (kilos / 2.1 / (1.35 * 1.05)) ** (1 / 3) * 100
        if spine:  # all of it lies in the tunnel, low and in the middle
            bat = np.array([wiring['box'] * MM, 0.0, floor + size[2] / 2 + 10])
        else:
            bat = room.settle(size, (wiring['box'] * MM if p.narrow else (a['tank'][1] + 0.12) * MM, 0.0 if p.narrow else 260.0, floor + size[2] / 2 + 10))
        if bat is not None:
            add('battery, 12 V', fuse([box(*zip(bat - size / 2, bat + size / 2), 6), rod(bat + (size[0] * 0.3, -size[1] * 0.25, size[2] / 2 - 3), bat + (size[0] * 0.3, -size[1] * 0.25, size[2] / 2 + 12), 8), rod(bat + (size[0] * 0.3, size[1] * 0.25, size[2] / 2 - 3), bat + (size[0] * 0.3, size[1] * 0.25, size[2] / 2 + 12), 8)]), 'battery')
        else:
            lost.append('battery, 12 V')
        relays = sorted(wiring['relays'])
        fuses = [r['fuse'] for r in wiring['rows']]
        wide = np.array([max(34 * int(np.ceil(len(relays) / 2)) + 16, 13 * int(np.ceil(len(fuses) / 2)) + 16), 128.0, 74.0])
        hub = bat + ((size[0] + wide[0]) / 2 + 45, 0, (wide[2] - size[2]) / 2) if spine else room.settle(wide, (bat if bat is not None else np.array([wiring['box'] * MM, y_free, floor + 80])) + (0, 0, 0), weigh=(1, 1, 1))
        if hub is not None:
            lo, hi = hub - wide / 2, hub + wide / 2
            case = box(*zip(lo, hi)).cut(box((lo[0] + 3, hi[0] - 3), (lo[1] + 3, hi[1] - 3), (lo[2] + 3, hi[2] + 9)))
            add('fuse and relay box', one(case), 'black')
            room.mark(box(*zip(lo, hi)))
            out.append(('board of the fuse box', box((lo[0] + 5, hi[0] - 5), (lo[1] + 5, hi[1] - 5), (lo[2] + 12, lo[2] + 14)), 'board'))
            for k, name in enumerate(relays):
                x, y = lo[0] + 22 + 34 * (k // 2), lo[1] + 22 + 32 * (k % 2)
                out.append((name, fuse([box((x - 13, x + 13), (y - 13, y + 13), (lo[2] + 19, lo[2] + 46), 1.5), *[box((x + i * 8 - 3, x + i * 8 + 3), (y + j * 7 - 0.5, y + j * 7 + 0.5), (lo[2] + 14.2, lo[2] + 20)) for i in (-1, 1) for j in (-1, 1)]]), 'relay'))
            for k, amps in enumerate(fuses):
                x, y = lo[0] + 14 + 13 * (k // 2), lo[1] + 83 + 23 * (k % 2)
                out.append((f'fuse {k + 1}, {amps:g} A, {wiring["rows"][k]["name"]}', box((x - 3, x + 3), (y - 9, y + 9), (lo[2] + 14.2, lo[2] + 31), 1), 'fuse'))
        else:
            lost.append('fuse and relay box')
            hub = np.array([wiring['box'] * MM, y_free, floor + 80])
        mind = hub + ((wide[0] + 220) / 2 + 40, 0, 0)
        if spine and mind[0] + 105 < a['wall'] * MM - 20:
            add('engine control unit', box((mind[0] - 100, mind[0] + 100), *(((-65, 65), (floor + 16, floor + 50)) if under else ((24, 58), (floor + 16, floor + 146))), 4), 'black')
            where['engine control unit'] = np.array([mind[0] - 60, 40, floor + (52 if under else 60)])
        else:
            where['engine control unit'] = unit('engine control unit', (190, 150, 36), (a['wall'] * MM - 60, 0, floor + 60))
        return bat, size, hub

    # ---- tank first: it has the one place between the people and what is behind them
    tank = a['tank']
    whole = box((tank[0] * MM + 4, tank[1] * MM - 4), (-500, 500), (floor + 2, floor + 434), 22).cut(box((tank[0] * MM - 9, tank[1] * MM + 9), (-68, 68), (floor - 9, max(floor + 170, max(shaft, gear['crank']) + 50 if p.place == 'front' else 0)), 0))  # loom and pipes go through under its middle
    real = gear.get('drawn')
    if real:  # a pocket for what stands in front of the engine
        for y, z in real.ahead(tank[0] * MM, tank[1] * MM):
            whole = whole.cut(box((tank[1] * MM - a['pocket'] * MM, tank[1] * MM + 9), y, z))
    add('fuel tank', one(whole), 'tank')
    ends = motors(car, room, gear, out, lost) if p.hybrid else {}
    if spine:  # battery and boxes have the tunnel, and pipes and wires pass over them
        bat, size, hub = electric()
    # ---- radiators and coolers at both sides, turbos and what hangs on them
    span = ((a['hip'] - 0.10) * MM, a['rear'] * MM - car.tyres[1].outer / 2 * MM - 60)
    for side, name in ((1, 'left'), (-1, 'right')):
        spot = pack(room, v['radiator'] / 2, 52, 11, span, side)
        if spot is None:  # smaller and thicker
            spot = pack(room, v['radiator'] / 2 * 0.62, 84, 12, span, side) or pack(room, v['radiator'] / 2 * 0.62, 84, 13, span, side, tries=40000)
        if spot is None:
            lost.append(f'radiator, {name}')
            spot = {'at': (a['wall'] * MM, side * 700, floor + 200), 'long': 300, 'high': 300, 'turn': 0, 'lean': 0, 'thick': 50}
        else:
            add(f'radiator for water and oil, {name}', cooler(spot), 'fins')
            n = np.array([-np.sin(np.radians(spot['turn'])), np.cos(np.radians(spot['turn'])), 0]) * np.cos(np.radians(spot['lean'])) + np.array([0, 0, np.sin(np.radians(spot['lean']))])
            inner = -side * n
            r = min(0.42 * spot['high'], 0.24 * spot['long'], 165)
            for k in (-1, 1):
                at = np.array(spot['at']) + inner * (spot['thick'] / 2 + 14) + np.array([np.cos(np.radians(spot['turn'])), np.sin(np.radians(spot['turn'])), 0]) * k * spot['long'] * 0.23
                if room.fits((at + inner * 10)[None] + np.random.default_rng(0).uniform(-r * 0.5, r * 0.5, (30, 3)) * [1, 0.05, 1]):
                    ring = rod(at - inner * 8, at + inner * 8, r, r - 5)
                    blades = [cq.Workplane('XY').box(r - 8, 14, 3).translate((r / 2, 0, 0)).val().rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), 28).rotate(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), 360 / COOLER_BLADES * j) for j in range(COOLER_BLADES)]
                    wheel = fuse([cq.Solid.makeCylinder(r * 0.25, 14, cq.Vector(0, 0, -7), cq.Vector(0, 0, 1)), *blades])
                    plane = cq.Plane(origin=tuple(map(float, at)), normal=tuple(map(float, inner)))
                    out.append((f'radiator fan, {name} {"front" if k < 0 else "rear"}', one(ring.fuse(wheel.moved(plane.location)).clean()), 'black'))
        spots[f'radiator {name}'] = spot
        if c['turbo']:
            spot = next((q for q in (pack(room, v['cooler'] / 2 * part, thick, seed, span, side, tries=tries) for part, thick, seed, tries in ((1.0, 64, 21, 9000), (0.60, 106, 22, 9000), (0.60, 106, 23, 40000), (0.42, 152, 24, 40000))) if q), None)  # smaller and thicker where there is no room for a wide one
            if spot is None:
                lost.append(f'charge cooler, {name}')
            else:
                add(f'charge cooler, {name}', cooler(spot), 'fins')
            spots[f'cooler {name}'] = spot
    brake_ducts(car, room, out, lost)
    if p.fan:
        fans(car, room, gear, out, lost)
    ports = gear['ports']
    behind = e1 if gear['way'] > 0 or p.place == 'front' else e0
    y_out = a['engine_wide'] / 2 * MM
    gas = {}
    if real:
        gas = {side: real.end(f'generator {name}', 34) for side, name in ((1, 'left'), (-1, 'right'))}
    exs = sorted((q for q in ports if q[1] == 'ex'), key=lambda q: -q[2][1])
    if c['turbo'] and not real:
        for side, name in ((1, 'left'), (-1, 'right')):
            at = room.settle((236, 172, 172), (behind + 60, side * y_out, shaft + 40), weigh=(1, 1.4, 1), reach=(900, 1e9, 1e9)) if side > 0 else room.settle((236, 172, 172), (behind + 60, side * y_out, shaft + 40), weigh=(1, 1.4, 1), reach=(900, 1e9, 1e9))
            if at is None:
                lost.append(f'turbo, {name}')
                continue
            for n, s, colour in turbo(at + (15, 0, 0), side):
                add(f'{n}, {name}', s, colour)
            gas[side] = at + (15, 0, 0)
    if p.hybrid:
        high_voltage(car, room, ends, gas, real, out, lost)
    # the hot side first: its pipes are thick and short
    ends = []
    if real:
        ends = [(side, real.end(f'gas {name}', 4)) for side, name in ((1, 'left'), (-1, 'right'))]
    elif gas:
        for n, (tag, _, q, w) in enumerate(exs, 1):
            side = 1 if q[1] > 5 or (abs(q[1]) <= 5 and n % 2) else -1
            side = side if side in gas else next(iter(gas))
            t = gas[side]
            _line(room, out, f'{tag}pipe from exhaust manifold {n} to its turbo', q + w * 4, t + (56, -side * 78 if abs(q[1]) > 5 else 0, 0 if abs(q[1]) > 5 else -78), 23, 'hot', lost=lost, open_=50)
        ends = [(s, t + (112, 0, 0)) for s, t in gas.items()]
    else:
        ends = [(1 if q[1] >= 0 else -1, q + w * 4) for _, _, q, w in exs]
    tail = a['end'] * MM
    tail_z = float(np.clip(car.shell().hull(np.array([a['end'] - 0.03]))['wide'][0] * MM + 25, a['end'] * 0 + 250, 900))
    straight = p.straight
    quiet = None if straight else room.settle((230, 430, 130), (a['rear'] * MM + 330, 0, gear['high'] + 110), weigh=(0.6, 2, 1.6)) if p.place != 'front' else room.settle((230, 430, 130), (a['rear'] * MM + 250, 0, 420), weigh=(0.6, 2, 1))
    if quiet is not None:
        add('silencer', box((quiet[0] - 112, quiet[0] + 112), (quiet[1] - 212, quiet[1] + 212), (quiet[2] - 62, quiet[2] + 62), 24), 'hot')
    elif not straight:
        lost.append('silencer')
    for s, q in ends:
        name = 'left' if s > 0 else 'right'
        if straight:
            _line(room, out, f'open exhaust pipe, {name}', q, (tail - 4, s * 120, tail_z), 50, 'hot', lost=lost, open_=70)
            continue
        cat = room.settle((160, 132, 132), q + (170, 0, 30), weigh=(0.8, 1, 1), reach=(900, 1e9, 1e9))
        if cat is not None:
            add(f'catalyst, {name}', fuse([_drum(cat, X, 62, 100), *[cq.Solid.makeCone(62, 34, 28, cq.Vector(*(cat + X * k * 49)), cq.Vector(k, 0, 0)) for k in (-1, 1)]]), 'hot')
            _line(room, out, f'pipe from turbo to catalyst, {name}', q, cat - (76, 0, 0), 34, 'hot', lost=lost, open_=70)
            q = cat + (76, 0, 0)
        if quiet is not None:
            _line(room, out, f'pipe to the silencer, {name}', q, quiet + (-60, s * 214, 0), 32, 'hot', lost=lost, open_=80)
            _line(room, out, f'tail pipe, {name}', quiet + (112, s * 120, 0), (tail - 4, s * 120, tail_z), 38, 'hot', lost=lost, open_=60)
    # ---- the cold side
    ins = [q for q in ports if q[1] == 'in']
    if real:
        cold(car, room, real, spots, out, lost)
    for n, (side, t) in enumerate(gas.items() if not real else ()):
        name = 'left' if side > 0 else 'right'
        spot = spots.get(f'cooler {name}')
        clean = room.settle((190, 150, 150), t + (-230, side * 60, 90), reach=(900, 1e9, 1e9))
        if clean is not None:
            add(f'air filter, {name}', box(*zip(clean - (88, 68, 68), clean + (88, 68, 68)), 20), 'black')
            _line(room, out, f'pipe from air filter to turbo, {name}', clean + (0, 0, -68), t + (-108, 0, 0), 30, 'carbon', lost=lost, open_=70)
        else:
            lost.append(f'air filter, {name}')
        if spot:
            u = np.array([np.cos(np.radians(spot['turn'])), np.sin(np.radians(spot['turn'])), 0]) * (spot['long'] / 2 - 20)
            first, last = np.array(spot['at']) + u, np.array(spot['at']) - u
            if np.linalg.norm(first - t) > np.linalg.norm(last - t):
                first, last = last, first
            up = np.array([0, 0, spot['high'] / 2 * 0.9])
            _line(room, out, f'pipe from turbo to charge cooler, {name}', t + (-56, 0, 78), first + up, 27, 'metal', lost=lost, open_=85)
            if ins:
                tag, _, q, w = ins[n % len(ins)]
                _line(room, out, f'pipe from charge cooler to the engine, {name}', last + up, q + w * 6, 28, 'metal', lost=lost, open_=95)
    front_end = e0 if behind == e1 else e1
    s_front = -1 if front_end == e0 else 1
    middles = [('', 0.0)] if p.place != 'pair' else [(f', {n} engine', s * (a['engine_wide'] / 4 * MM + 12)) for n, s in (('left', 1), ('right', -1))]
    face = front_end - s_front * 8  # pipes for water, oil and fuel end at the face that looks away from the clutch
    # ---- water and oil
    pump = None if real else room.settle((110, 110, 110), (front_end + s_front * 40, 0, shaft + 120), reach=(500, 400, 400)) if p.place != 'pair' else room.settle((110, 110, 110), (front_end + s_front * 40, 0, shaft + 200))
    if pump is None and not real:
        pump = room.settle((110, 110, 110), ((e0 + e1) / 2, 0, shaft))
    if real:
        for name in ('left', 'right'):
            spot = spots[f'radiator {name}']
            u = np.array([np.cos(np.radians(spot['turn'])), np.sin(np.radians(spot['turn'])), 0]) * (spot['long'] / 2 - 20)
            q = np.array(spot['at'])
            _line(room, out, f'water pipe from the radiator, {name}', q - u + (0, 0, -0.35 * spot['high']), real.end('water in', 6), 17, 'blue', lost=lost)
            _line(room, out, f'water pipe to the radiator, {name}', real.end(f'water out {name}', 6), q + u + (0, 0, 0.35 * spot['high']), 17, 'blue', lost=lost, open_=95)
    elif pump is not None:
        add('water pump, electric', fuse([_drum(pump, X, 46, 60), _drum(pump + (0, 0, 0), np.array([0, 1.0, 0]), 26, 100)]), 'metal')
        cases.append((pump - (30, 50, 46), pump + (30, 50, 46)))
        for side, name in ((1, 'left'), (-1, 'right')):
            spot = spots[f'radiator {name}']
            u = np.array([np.cos(np.radians(spot['turn'])), np.sin(np.radians(spot['turn'])), 0]) * (spot['long'] / 2 - 20)
            q = np.array(spot['at'])
            _line(room, out, f'water pipe from the radiator, {name}', q - u + (0, 0, -0.35 * spot['high']), pump + (0, side * 50, 0), 17, 'blue', lost=lost)
            _line(room, out, f'water pipe to the radiator, {name}', (face, middles[0 if side > 0 else -1][1] + side * 62, shaft + 55), q + u + (0, 0, 0.35 * spot['high']), 17, 'blue', lost=lost, open_=95)
    else:
        lost.append('water pump, electric')
    dry = room.settle((160, 160, 300), (e0 - 60, 0.42e3, floor + 260), weigh=(1, 1, 0.6))
    if dry is not None:
        add('oil tank', rod(dry - (0, 0, 145), dry + (0, 0, 145), 74), 'metal')
        if real:
            _line(room, out, 'oil pipe to the engine', dry - (0, 0, 100), real.end('oil in', 6), 11, 'gold', lost=lost, open_=80)
            _line(room, out, 'oil pipe from the engine', real.end('oil out', 6), dry + (0, 0, 60), 11, 'gold', lost=lost, open_=80)
        for n, y in middles if not real else ():
            _line(room, out, f'oil pipe to the engine{n}', dry - (0, 0, 100), (face, y + 45, shaft - 55), 11, 'gold', lost=lost, open_=80)
        _line(room, out, 'oil pipe from the radiator', np.array(spots['radiator left']['at']) + (0, 0, 0), dry + (0, 0, 100), 11, 'gold', lost=lost)
    else:
        lost.append('oil tank')
    for n, y in middles:
        _line(room, out, f'fuel line to the injectors{n}', (tank[1] * MM - 6 if p.place != 'front' else tank[0] * MM + 10, 120, floor + 380), (face, y - 30, shaft + 95) if not real else real.end('fuel', 6), 6, 'red', lost=lost, open_=80)
    neck = room.wide(sum(tank) / 2 * MM, a['wall'] * 0 + car.shell().hull(np.array([sum(tank) / 2]))['wide'][0] * MM + 60)
    _line(room, out, 'filler neck', (sum(tank) / 2 * MM, 380, floor + 410), (sum(tank) / 2 * MM, -0 + max(neck - 10, 300), car.shell().hull(np.array([sum(tank) / 2]))['wide'][0] * MM + 60), 24, 'black', lost=lost, open_=110)
    # ---- electricity
    if not spine:
        bat, size, hub = electric()
    where['gear and clutch actuators'] = unit('gear and clutch actuators', (150, 80, 70), (a['rear'] * MM + 160 * gear['way'], 0, gear['high'] + 50), 'metal')
    where['brakes with ABS'] = unit('ABS unit with pump', (120, 110, 100), (a['front'] * MM - 60, 0, floor + 300), 'metal')
    where['climate'] = unit('climate unit', (240, 260, 170), (a['feet'] * MM + 190, -120, floor + 420), 'black')
    where['flaps and diffuser drives'] = unit('drive of the flaps and the diffuser', (90, 70, 60), (a['rear'] * MM + 200, 260, gear['low'] + 20), 'metal')
    where['nose lift'] = unit('pump of the nose lift', (110, 90, 90), (a['front'] * MM, 0, floor + 320), 'metal')
    for name, r, long, near in (('starter', 40, 150, (behind + 40 * gear['way'], 150, shaft - 90)), ('generator', 66, 130, (front_end, 200, shaft + 100))):
        if real and car.electric.get('rear'):  # the motor at the gearbox starts the engine and makes the electricity
            where[name] = np.array([gear['start'] + 40 * gear['way'], 0.0, gear['crank'] + 0.9 * a['mate'][0] * MM])
            continue
        at = room.settle((long + 8, 2 * r + 4, 2 * r + 4), near)
        if at is None:
            lost.append(name)
            at = np.asarray(near, float)
        else:
            add(name, _drum(at, X, r, long), 'metal')
        where[name] = at
    where['fuel pumps'] = unit('fuel pumps', (110, 70, 60), (tank[1] * MM + 60 if p.place != 'front' else tank[0] * MM - 60, 200, floor + 120), 'metal')
    where['oil pump of the gearbox'] = unit('oil pump of the gearbox', (90, 70, 70), (a['rear'] * MM, 150, gear['low'] - 40), 'metal')
    sump = None if real else room.settle((110, 90, 80), (front_end + s_front * 60, 0, shaft - (100 if p.place == 'pair' else 60)))
    if sump is None and not real:
        lost.append('oil pump of the engine')
    elif not real:
        add('oil pump of the engine', box(*zip(sump - (55, 45, 40), sump + (55, 45, 40)), 4), 'metal')
        room.mark(box(*zip(sump - (55, 59, 40), sump + (55, 59, 40))))  # no wire ends here, and the loom that passes beside it is as thick as 30 mm
    if car.wing:
        where['wing drive'] = unit('drive of the wing', (90, 70, 70), (tail - 200, 0, car.shell().hull(np.array([a['end'] - 0.2]))['top'][0] * MM - 90), 'metal')
    h = lambda x, k: float(car.shell().hull(np.array([x / MM]))[k][0]) * MM  # noqa: E731
    where.update({'coils and injectors': real.end('wires', 6) if real else np.array([(e0 + e1) / 2, 0, shaft + (c['tall'] - c['below']) * MM]), 'water pumps': real.end('water in', 6) + (0, 0, 40) if real else pump if pump is not None else np.array([e0, 0, shaft]),
                  'radiator fans': np.array(spots['radiator left']['at']), 'steering assistance': np.array([(a['front'] + a['rack']) * MM, 160, floor + 215]), 'headlamps': np.array([0.30 * a['front'] * MM + 60, (car.tracks[0] / 2 - 0.16) * MM * 0.9, h(0.30 * a['front'] * MM + 60, 'wide') - 10]),
                  'tail and brake lamps': np.array([tail - 45, 0, h(tail - 20, 'wide') + 0.4 * (h(tail - 20, 'top') - h(tail - 20, 'wide'))]), 'wiper and washer': np.array([car.shell().canopy.start * MM + 60, 0, h(car.shell().canopy.start * MM + 60, 'top') - 60]),
                  'screen, radio, cameras': np.array([a['hip'] * MM - 510, 0, floor + 500]), 'doors, windows, horn': np.array([a['hip'] * MM, car.tub['half'] * MM - 30, floor + 330]), 'fan control': np.array([a['rear'] * MM + 250, 150, gear['low'] + 60])})
    rows = wiring['rows']
    names = [r['name'] for r in rows]
    goals = [where.get(n_, where['engine control unit']) for n_ in names] + ([bat + (0, 0, size[2] / 2)] if bat is not None else [])
    areas = [2 * r['size'] * 1.7 + 4 for r in rows] + ([2 * 70 * 1.6] if bat is not None else [])
    for name in ('generator',):
        goals.append(where[name])
        areas.append(2 * 50 * 1.6)
        names.append(name)
    runs, missed = room.tree(hub + (0, 0, 20), goals, areas)
    lost += [f'wire to {names[k]}' for k in missed if k < len(names)]
    for k, (points, area, count) in enumerate(runs, 1):
        r = float(np.sqrt(area / np.pi / 0.72)) + 0.8
        points = _outside(points, cases, r)
        if np.linalg.norm(np.diff(points, axis=0), axis=1).sum() < 4:
            continue
        shape = bent(points, r, max(3 * r, 18))
        name = f'wiring loom {k}, {count} circuit{"s" if count > 1 else ""}'
        out.append((name, shape, 'wire'))
        room.ends[name] = (points[0], points[-1])
        if r > 4:
            room.mark(shape)
    for k, (points, area, _) in enumerate(runs, 1):
        r = float(np.sqrt(area / np.pi / 0.72)) + 0.8
        if k > 1 and r > 6:
            out.append((f'knot of the loom {k}', ball(points[0], r * 1.12), 'wire'))
    # ---- brakes: a line to every wheel
    main = where['brakes with ABS']
    for end, k in (('front', 0), ('rear', 1)):
        for side, name in ((1, 'left'), (-1, 'right')):
            y = side * (car.tracks[k] / 2 - car.tyres[k].width / 2 - 0.13) * MM
            _line(room, out, f'brake line, {end} {name}', main, (a[end] * MM, y, car.tyres[k].outer / 2 * MM + 40), 3.2, 'red', lost=lost, open_=130, gap=2.0)
    return out, lost


def _wide(kg_s: float, kelvin: float, bar: float, speed: float) -> float:
    """Half the width in mm of a pipe for this much air at some speed."""
    return float(np.sqrt(kg_s * 287.0 * kelvin / (bar * 1e5) / speed / np.pi)) * MM


def cold(car, room, real, spots, out, lost):
    """The air of a drawn engine: a filter before each compressor, a cooler behind it, and from both coolers, joined by a pipe since the inlets do not take the same, to the cylinders. As wide as the air asks."""
    c, ends = car.card, {}
    each = c['air'] / 2
    bar = float(c['engine']['numbers'].get('pressure', 2.5))
    for side, name in ((1, 'left'), (-1, 'right')):
        mouth, way, wide = _mouth(car, real, name)
        clean = room.settle((230, 190, 190), mouth + way * 190 + (0, side * 40, 60), reach=(900, 1e9, 1e9))
        if clean is None:
            lost.append(f'air filter, {name}')
        else:
            solid = box(*zip(clean - (106, 86, 86), clean + (106, 86, 86)), 20)
            out.append((f'air filter, {name}', solid, 'black'))
            room.mark(solid)
            _line(room, out, f'pipe from air filter to turbo, {name}', clean, mouth + way * 4, wide, 'carbon', lost=lost, open_=130, bend=75)
        spot = spots.get(f'cooler {name}')
        if not spot:
            continue
        u = np.array([np.cos(np.radians(spot['turn'])), np.sin(np.radians(spot['turn'])), 0]) * (spot['long'] / 2 - 20)
        start = real.end(f'pressed {name}', 4)
        first, last = sorted((np.array(spot['at']) + u, np.array(spot['at']) - u), key=lambda q: np.linalg.norm(q - start))
        up = np.array([0, 0, spot['high'] / 2 * 0.8])
        _line(room, out, f'pipe from turbo to charge cooler, {name}', start, first + up, _wide(each, c['charge_before'], bar, 90), 'metal', lost=lost, open_=95)
        ends[name] = last + up
    goals = [real.end('charge 1', 6), real.end('charge 2', 6)]
    if len(ends) == 2:
        if abs(ends['left'][1] - goals[0][1]) + abs(ends['right'][1] - goals[1][1]) > abs(ends['left'][1] - goals[1][1]) + abs(ends['right'][1] - goals[0][1]):
            goals = goals[::-1]
        r = _wide(each, 320, bar, 60)
        for (name, q), goal in zip(ends.items(), goals):
            _line(room, out, f'pipe from charge cooler to the engine, {name}', q, goal, r, 'metal', lost=lost, open_=110)
        _line(room, out, 'pipe between the charge coolers', ends['left'], ends['right'], 0.75 * r, 'metal', lost=lost, open_=110)


def _outside(points, cases, r) -> list:
    """A wire that comes to a box from behind ends at its wall, not at the plug on the other side."""
    points = [np.asarray(p, float) for p in points]
    for lo, hi in cases:
        for _ in range(2):  # from the one end, then from the other
            points = points[::-1]
            if np.any(points[-1] < lo - 12) or np.any(points[-1] > hi + 12):
                continue
            for k in range(len(points) - 1):
                a, way = points[k], points[k + 1] - points[k]
                with np.errstate(divide='ignore', invalid='ignore'):
                    near, far = np.sort(np.stack([(lo - a) / way, (hi - a) / way]), axis=0)
                into, out_ = np.nanmax(near), np.nanmin(far)
                if 0 < into < min(out_, 1) and np.linalg.norm(way) * (min(out_, 1) - into) > 3 * r + 6:
                    points = points[:k + 1] + [a + way * into]
                    break
    return points


def brake_ducts(car, room, out, lost):
    """From two holes in the nose and from behind the side openings to the inner side of every brake disc."""
    from .solids_body import brake_inlets
    a, places = car.at, ((0, 0), (-70, 0), (-70, 45), (30, 45), (-140, 0), (-140, 70), (30, 90), (-210, 30), (-210, 90))
    for side, (x, y, z, r) in brake_inlets(car).items():
        s, up = 1 if y > 0 else -1, (r + 5) * (1 if 'upper' in side else -1 if 'lower' in side else 0)
        for end, k, start in (('front', 0, (x + 15, y, z)), ('rear', 1, ((a['rear'] - car.tyres[1].outer / 2 - 0.20) * MM, s * (car.half - 0.16) * MM, (a['floor'] + 0.16) * MM + up + abs(up)))):
            t = car.tyres[k]
            goal = (a[end] * MM, s * ((car.tracks[k] - t.width) / 2 - 0.10) * MM, t.outer / 2 * MM + 30 + 1.15 * up)
            for k, (dx, dz) in enumerate(places if end == 'rear' else ((0, 0),)):  # behind the side opening it may begin a little further on
                last = end == 'front' or k == len(places) - 1
                if _line(room, out, f'brake duct, {end} {side}', (start[0] + dx, start[1], start[2] + dz), goal, r, 'carbon', lost=lost if last else None, open_=120 if end == 'front' else 60, gap=1.0, through=12.0) is not None:  # round the pushrod
                    break


def fans(car, room, gear, out, lost):
    """Two fans in the tail that suck the air from under the floor, each with its motor and its duct; and the skirts that keep new air out."""
    q, a = car.fan, car.at
    # an axial fan moves its air at some 55 m/s through its ring; as large as that asks, and as there is room
    d = float(np.clip(np.sqrt(q['flow'] / 2 / 55.0 * 4 / np.pi / 0.80) * MM, 160, 380))
    for side, name in ((1, 'left'), (-1, 'right')):
        at = None
        for size in (d, 0.85 * d, 0.72 * d, 0.60 * d):
            at = room.settle((150, size + 10, size + 10), (a['end'] * MM - 190, side * (size / 2 + 60), (car.floor_at(a['end'] - 0.19)) * MM + size / 2 + 30), weigh=(0.5, 1, 1.5), reach=(900, 600, 500))
            if at is not None:
                break
        if at is None:
            lost.append(f'fan, {name}')
            continue
        r = size / 2
        ring = rod(at - (62, 0, 0), at + (62, 0, 0), r, r - 5)
        hub = rod(at - (40, 0, 0), at + (30, 0, 0), 0.30 * r)
        blades = [cq.Workplane('XY').box(46, 3.0, 0.72 * r).translate((0, 0, 0.60 * r)).val().rotate(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), 38).rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), 360 / FAN_BLADES * k).moved(cq.Location(cq.Vector(*map(float, at)))) for k in range(FAN_BLADES)]
        vanes = [cq.Workplane('XY').box(14, 4, 0.82 * r).translate((52, 0, 0.62 * r)).val().rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), 360 / VANES * k + 12).moved(cq.Location(cq.Vector(*map(float, at)))) for k in range(VANES)]
        motor = rod(at + (33, 0, 0), at + (62, 0, 0), 0.28 * r)
        for part, shape, colour in ((f'fan wheel, {name}', one(hub.fuse(*blades)), 'carbon'), (f'fan ring with its motor, {name}', one(ring.fuse(motor, *vanes)), 'black')):
            out.append((part, shape, colour))
            room.mark(shape)
        foot = (at[0] - 260, at[1], car.floor_at((at[0] - 260) / MM) * MM + 34)
        _line(room, out, f'duct from the floor to the fan, {name}', foot, at - (64, 0, 0), min(0.55 * r, 95), 'carbon', lost=lost, open_=140, bend=130, gap=1.0)
    y, x0, x1 = q['wide'] / 2 * MM, (q['middle'] - q['long'] / 2) * MM, (q['middle'] + q['long'] / 2) * MM
    from .forms import plate
    along, across = np.linspace(x1, x0, 25), np.linspace(-y + 5, y - 5, 25)
    for side, name in ((1, 'left'), (-1, 'right')):  # up to the skin all along, or the air goes over them
        out.append((f'skirt, {name}', plate([(x0, 3.5), (x1, 3.5), *zip(along, car.under(along / MM, y / MM - 0.0035) * MM - 1)], 7, at=side * y - 3.5), 'black'))
    for x, name in ((x0, 'front'), (x1, 'rear')):
        top = car.under(np.full(25, x / MM), across / MM) * MM - 1
        out.append((f'skirt, {name}', loft([[(x + d, across[0], 3.5), (x + d, across[-1], 3.5), *((x + d, a, h) for a, h in zip(across[::-1], top[::-1]))] for d in (-3.5, 3.5)]), 'black'))
    if car.plan.dam:
        out.extend(nose_wall(car))


def nose_wall(car) -> list:
    """The wall under the nose: across in front, back along both sides, and inside of the wheels; it slides on the road as the skirts do."""
    from .flow import dam
    q, t, a = car.fan, car.tyres[0], car.at
    x0, x1 = 0.05, q['middle'] - q['long'] / 2 - 0.02
    wheel = [x for x in (a['front'] - t.outer / 2 - 0.06, a['front'] + t.outer / 2 + 0.06) if x0 + 0.02 < x < x1 - 0.02]
    x = np.array(sorted([*(q for q in np.linspace(x0, x1, 31) if all(abs(q - w) > 0.010 for w in wheel)), *(w + d for w in wheel for d in (-0.002, 0.002))]))
    y = dam(car, x)
    b = np.linspace(-y[0], y[0], 25)
    top = car.under(np.full(25, x0), b) * MM - 1
    out = [('wall under the nose, front', loft([[(x0 * MM + d, b[0] * MM, 3.5), (x0 * MM + d, b[-1] * MM, 3.5), *((x0 * MM + d, q * MM, h) for q, h in zip(b[::-1], top[::-1]))] for d in (-3.5, 3.5)]), 'black')]
    way = np.diff(np.stack([x, y], 1), axis=0)
    way /= np.linalg.norm(way, axis=1)[:, None]
    aside = np.stack([-way[:, 1], way[:, 0]], 1)  # of every stretch; where two meet, the corner lies on both their lines
    corner = np.concatenate([aside[:1], aside[:-1] + aside[1:], aside[-1:]])
    corner *= np.concatenate([[1.0], 2 / (corner[1:-1] ** 2).sum(1), [1.0]])[:, None]
    line = np.stack([x, y], 1)
    faces = [line + d * corner / MM for d in (-3.5, 3.5)]
    high = [car.under(q[:, 0], q[:, 1]) * MM - 1 for q in faces]  # each face as far as the skin, which rises to the sides of a nose
    for side, name in ((1, 'left'), (-1, 'right')):
        rows = [[(*p * MM * (1, side), 3.5), (*q * MM * (1, side), 3.5), (*q * MM * (1, side), h), (*p * MM * (1, side), g)] for p, q, g, h in zip(*faces, *high)]
        out.append((f'wall under the nose, {name}', one(loft(rows)), 'black'))
    return out


def _knees(car) -> list:
    """The two halves of a battery that lies under the knees: of each its pieces, as an outline seen from the side and from where to where that goes across, in mm."""
    hip, z, litres = car.at['hip'] * MM, car.at['floor'] * MM, car.pack['litres'] * 1e6
    if not car.plan.narrow:  # a flat box under the knees of each person
        wide, high = 300.0, 92.0
        long = min(litres / 2 / wide / high, 440.0)
        return [[([(hip - 60 - long, z + 14), (hip - 60, z + 14), (hip - 60, z + 14 + high), (hip - 60 - long, z + 14 + high)], (s * 92, s * (92 + wide)))] for s in (1, -1)]
    # one person in a narrow tub: both halves side by side, filling what the seat, the thighs and the calves leave over the floor; narrower where the tub only goes round the legs
    from .strength import THICK
    wall, split = THICK * MM / 2 + car.v['ply'] + 4, -500.0
    wides = min(car.tub['half'] * MM - wall, 240.0) - 3, max(car.tub['legs'] * MM - wall - 3, 60.0)
    x, top = np.array([-60, -150, -330, split, -800.0]), np.array([41, 52, 113, 165, 55.0])
    far = np.linspace(-60, -800, 149)
    over = np.interp(far, x[::-1], top[::-1])
    middle = (far[1:] + far[:-1]) / 2
    filled = np.concatenate([[0], np.cumsum(-np.diff(far) * ((over[1:] + over[:-1]) / 2 - 14) * 2 * np.where(middle > split, *wides))])
    end = float(np.interp(litres, filled, far))
    pieces = []
    for (a, b), wide in zip(((-60.0, max(end, split)), (split, end)), wides):
        if b < a - 1:
            roof = [(a, float(np.interp(a, x[::-1], top[::-1])))] + [(q, t) for q, t in zip(x, top) if b + 1 < q < a - 1] + [(b, float(np.interp(b, x[::-1], top[::-1])))]
            pieces.append(([(hip + b, z + 14), (hip + a, z + 14)] + [(hip + q, z + t) for q, t in roof], wide))
    return [[(outline, (s * 3, s * (3 + wide))) for outline, wide in pieces] for s in (1, -1)]


def motors(car, room, gear, out, lost) -> dict:
    """Of a hybrid: the battery, a motor for each front wheel with its gears, and the inverters. The motor at the gearbox is drawn with it. Returns where cables end."""
    a, v, e, p = car.at, car.v, car.electric, car.plan
    floor, ends = a['floor'] * MM, {}

    def add(name, shape, colour):
        out.append((name, shape, colour))
        room.mark(shape)
    if p.pack == 'back':
        x0, x1 = a['pack'][0] * MM + 4, a['pack'][1] * MM - 4
        arch = floor + 170 if p.place != 'front' else max(floor + 170, max(a['shaft'] * MM, gear['crank']) + 50)
        under = 136.0 * (arch - floor)
        high = min((car.pack['litres'] * 1e6 / (x1 - x0) + under) / 1000.0, 400.0)
        block = box((x0, x1), (-500, 500), (floor + 2, floor + 2 + high), 8).cut(box((x0 - 9, x1 + 9), (-68, 68), (floor - 9, arch)))
        add('traction battery', one(block), 'battery')
        ends['pack'] = np.array([(x0 + x1) / 2, 200.0, floor + high + 6])
        ends['pack side'] = np.array([(x0 + x1) / 2, 504.0, floor + 0.6 * high])
    else:
        halves = _knees(car)
        for pieces, name in zip(halves, ('left', 'right')):
            add(f'traction battery, {name} half', one(fuse([plate(outline, abs(across[1] - across[0]), at=min(across)) for outline, across in pieces])), 'battery')
        ahead = min(q for outline, _ in halves[0] for q, _ in outline)
        ends['pack'] = np.array([ahead - 6, 0.0, floor + 40]) if p.narrow else np.array([(ahead + a['hip'] * MM - 60) / 2, 84.0, floor + 60])
    if e['front']:
        x, z, r = a['front'] * MM, car.tyres[0].outer / 2 * MM, electric.radius(v['motors']) * MM
        for side, name in ((1, 'left'), (-1, 'right')):
            add(f'front motor with its gears, {name}', fuse([rod((x, side * 15, z), (x, side * 96, z), r), rod((x, side * 94, z), (x, side * 119, z), 0.62 * r)]), 'metal')
        ends['front'] = np.array([x, 0.0, z])
    for key, kw, near in (('front', e['front'], ends.get('front', np.zeros(3)) + (0, 0, 190)), ('rear', e['rear'], np.array([(a['gearbox'][0] + 0.10) * MM, 0, gear['high'] + 90]))):
        if not kw:
            continue
        litres = 10.0 * kw / 750e3 + 1.0  # Koenigsegg's: 10 litres for 750 kW
        size = np.array([1.35, 1.0, 0.36]) * (litres * 1e6 / (1.35 * 0.36)) ** (1 / 3)
        at = room.settle(size, near)
        if at is None:
            lost.append(f'inverter, {key}')
            continue
        add(f'inverter of the {"front motors" if key == "front" else "motor at the gearbox"}', box(*zip(at - size / 2, at + size / 2), 5), 'metal')
        ends[f'inverter {key}'] = at - (0, 0, 0)
        ends[f'half {key}'] = size / 2
    return ends


def _side(at, half, to):
    """Where a cable leaves a box on its way to ``to``: the middle of the wall that looks there."""
    way = np.asarray(to, float) - at
    k = int(np.argmax(np.abs(way) / half))
    out = np.array(at, float)
    out[k] += np.sign(way[k] or 1.0) * (half[k] + 6)
    return out


def _mouth(car, real, name) -> tuple:
    """Where the air of a drawn engine goes in, its way outwards, and mm of radius of its pipe. A motor on the turbocharger's shaft stands before the compressor, and the air goes round it."""
    at, way = real.ends[f'air {name}']
    return at + way * (electric.spun(car.electric['shafts'])[1] * MM + 8 if car.electric.get('shafts') else 0.0), way, _wide(car.card['air'] / 2, 300, 1.0, 95)


def spinner(car, real, name, add) -> np.ndarray:
    """The motor on the shaft of a drawn turbocharger, in a pipe that leads the air round it, on three ribs. Returns its middle."""
    end, way, r = _mouth(car, real, name)
    motor, start = electric.spun(car.electric['shafts'])[0] * MM, real.end(f'air {name}', 4)
    wide = float(np.sqrt(r**2 + motor**2))  # as much area round the motor as the pipe has
    middle, half = (start + end) / 2, np.linalg.norm(end - start) / 2
    add(f'motor on the turbo shaft, {name}', rod(middle - way * (half - 4), middle + way * (half - 4), motor, 8), 'metal')
    plane = cq.Plane(origin=tuple(map(float, middle)), normal=tuple(map(float, way)))
    ribs = [cq.Workplane(plane).transformed(rotate=(0, 0, 120 * k + 30)).center((wide + motor) / 2 + 0.3, 0).box(wide - motor + 0.4, 4, half).val() for k in range(3)]
    add(f'pipe round the motor on the turbo shaft, {name}', fuse([rod(start, end - way * 2, wide + 2, wide), *ribs]), 'carbon')
    return middle


def high_voltage(car, room, ends, gas, real, out, lost):
    """Generators on the turbos' shafts with their inverters, the box where everything at some 650 V meets, its cables, and the loop that cools it all."""
    e, a = car.electric, car.at
    thick = lambda watts: float(np.sqrt(2 * electric.cable(watts, 1.0)['mm2'] * 1.9 / np.pi)) + 2.5  # noqa: E731

    def add(name, shape, colour):
        out.append((name, shape, colour))
        room.mark(shape)
    size = np.array([190.0, 150.0, 90.0])
    hub = room.settle(size, ends['pack'] + (0, 0, 60))
    if hub is None:
        lost.append('switch box, high voltage')
        return
    add('switch box, high voltage', box(*zip(hub - size / 2, hub + size / 2), 5), 'cable')
    for key, watts, name in (('front', e['front'], 'front motors'), ('rear', e['rear'], 'motor at the gearbox')):
        if watts and f'inverter {key}' in ends:
            at, half = ends[f'inverter {key}'], ends[f'half {key}']
            _line(room, out, f'high-voltage cable to the inverter of the {name}', _side(hub, size / 2, at), _side(at, half, hub), thick(watts / electric.GOOD), 'cable', lost=lost, open_=110)
    what, watts = ('motor', 2 * e['shafts']) if e['shafts'] else ('generator', e['made'])
    if watts:
        for side, t in gas.items():
            name = 'left' if side > 0 else 'right'
            if e['shafts'] and real:
                t = spinner(car, real, name, add)
            else:
                half = (electric.spun(watts / 2)[1] * MM if e['shafts'] else 58) / 2
                add(f'{what} on the turbo shaft, {name}', rod(t - (half, 0, 0), t + (half, 0, 0), 50, 27.8), 'metal')
            box_ = np.array([150.0, 110.0, 50.0])
            at = room.settle(box_, t + (-60, side * 40, 150))
            if at is None:
                lost.append(f'inverter of the {what}, {name}')
                continue
            add(f'inverter of the {what}, {name}', box(*zip(at - box_ / 2, at + box_ / 2), 5), 'metal')
            _line(room, out, f'high-voltage cable {"to" if e["shafts"] else "from"} the {what}, {name}', _side(at, box_ / 2, hub), _side(hub, size / 2, at), thick(watts / 2), 'cable', lost=lost, open_=110)
    # the cooling loop: a flat radiator on each side where there is room, and a pump
    span = ((a['hip'] - 0.10) * MM, a['rear'] * MM - car.tyres[1].outer / 2 * MM - 60)
    pump = room.settle((100, 80, 80), hub + (0, 160, 0))
    if pump is not None:
        add('pump of the electric loop', _drum(pump, np.array([1.0, 0, 0]), 38, 90), 'metal')
    else:
        lost.append('pump of the electric loop')
    for side, name in ((1, 'left'), (-1, 'right')):
        spot = next((q for q in (pack(room, car.v['chill'] / 2 * part, deep, seed, span, side, tries=tries) for part, deep, seed, tries in ((1.0, 40, 31, 9000), (0.6, 66, 32, 20000), (0.42, 95, 33, 40000))) if q), None)
        if spot is None:
            lost.append(f'radiator of the electric loop, {name}')
            continue
        add(f'radiator of the electric loop, {name}', cooler(spot), 'fins')
        if pump is not None:
            u = np.array([np.cos(np.radians(spot['turn'])), np.sin(np.radians(spot['turn'])), 0]) * (spot['long'] / 2 - 20)
            _line(room, out, f'water pipe of the electric loop, {name}', np.array(spot['at']) - u, pump + (0, side * 44, 0), 10, 'blue', lost=lost, open_=95)


def whole(car, detail: dict, *, say=lambda text: None) -> tuple[list, dict]:
    """Every part of the car as (name, solid, colour), and what is to be known about them. ``detail``: from ``judge(car, detail=True)``."""
    from . import suspension
    from .judge import gears
    from .solids_body import body, extras, grilles, shutters, skins
    from .solids_run import brackets, running_gear
    room = Room(car)
    say('Skin, doors, glass, floor')
    outside = body(car) + extras(car)
    skin = skins(car)[0]
    outside += grilles(car, skin) + shutters(car, skin)
    say('Wheels, brakes, suspension')
    design = suspension.design(car, detail)
    run = running_gear(car, design)
    say('Engine and gearbox')
    power, gear = heart(car, room, gears(car))
    run += brackets(car, design, gear)
    shell = tub(car)
    room.mark(shell[0][1], soft=True)
    for _, s, _ in run + power:
        room.mark(s)
    carry = frames(car, room, gear)
    for _, s, _ in carry:
        room.mark(s)
    seats = cabin(car, room)
    for _, s, _ in seats:
        room.mark(s)
    _people(car, room)
    say('Heat, air, fuel, electricity')
    more, lost = services(car, room, gear, car.wiring)
    # holes in the tub for what goes through it
    arms, cross = [s for n, s, _ in run if 'rear' in n and 'wishbone' in n], [s for n, s, _ in run if n == 'steering rack' or n.startswith('front') and n.endswith('half shaft')]
    outside = [(n, one(_through(s, arms)) if 'strake' in n or n == 'floor and diffuser' else s, c) for n, s, c in outside]  # the wishbones pass through strakes and floor, the rack and the front half shafts through the crash tubes
    carry = [(n, one(_through(s, cross, 14.0)) if n.startswith('front crash tube') else s, c) for n, s, c in carry]
    motors_ = [s for n, s, _ in more if n.startswith('front motor with its gears')]  # they stand behind what folds, and the tubes go round them
    carry = [(n, one(_through(s, motors_)) if n.startswith('front crash tube') else s, c) for n, s, c in carry]
    holes = [s for n, s, _ in more if n.startswith(('wiring', 'high-voltage cable', 'brake line', 'water pipe', 'oil pipe', 'pipe', 'fuel line', 'filler', 'knot'))] + [s for n, s, _ in seats if 'column' in n] + [s for n, s, _ in power if n.startswith('tube of')]
    wall = shell[0][1]
    for s in holes:
        if _touch(wall, s):
            less = wall.cut(s)
            wall = less if less.Solids() and less.Volume() > 0.9 * wall.Volume() else _through(wall, [s], 2.0)  # a cut can fail where a pipe's skin runs along a wall: then a square hole
    tubes = [q for n, q, _ in carry if n.startswith(('rear frame', 'roll hoop'))]
    more = [(n, one(_through(q, tubes)) if n in ('fuel tank', 'traction battery') else q, c) for n, q, c in more]  # behind a narrow tub the frame and the foot of the hoop pass through the corners of both
    looms = [q for n, q, _ in more if n.startswith('wiring loom')]
    more = [(n, one(_through(q, looms, 2.0)) if n == 'fuel tank' else q, c) for n, q, c in more]  # a loom that runs along the tank lies in a groove of it
    parts = [('carbon tub', one(wall), 'tub')] + carry + power + run + seats + more + outside
    return parts, {'lost': lost, 'gear': gear, 'design': design, 'ends': room.ends}


def _people(car, room):
    """The room that people need stays free: legs, bodies, heads. Pipes and wires go round the cabin, or through the tunnel."""
    a, t, z = car.at, car.tub, car.at['floor'] * MM
    room.price(((a['feet'] - 0.05) * MM, a['wall'] * MM - 15), (-t['half'] * MM, t['half'] * MM), (z, 1300), 9.0)
    for s in (-1, 1):  # and through the sills, which are hollow
        room.price((t['wide_from'] * MM, a['wall'] * MM + 30), sorted((s * (t['half'] * MM + 14), s * (t['wide'] / 2 * MM - 14))), (z, z + car.v['sill'] * MM - 10), 0.35)
    if not car.plan.narrow:
        room.price((0.3 * a['feet'] * MM, a['wall'] * MM + 30), (-t['tunnel'][0] / 2 * MM, t['tunnel'][0] / 2 * MM), (z, z + min(t['tunnel'][1], car.v['sill']) * MM), 0.5)
    for b in car.room:
        if b.name.startswith(('driver', 'passenger')):
            lo, hi = (room.index([q[k] * MM for q in (b.x, b.y, b.z)]) for k in (0, 1))
            lo, hi = np.maximum(lo, 0), np.minimum(hi + 1, room.count)
            if 'legs' in b.name:
                lo[2] += 5  # the battery may lie under the knees
            room.full[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]] = True


def _through(wall, bars, room=6.0):
    """A wall with holes, a little larger than the bars that pass through it."""
    for s in bars:
        if _touch(wall, s):
            b = s.intersect(wall)
            for q in b.Solids():
                k = q.BoundingBox()
                wall = wall.cut(box((k.xmin - room, k.xmax + room), (k.ymin - room, k.ymax + room), (k.zmin - room, k.zmax + room)))
    return wall


def _touch(a, b) -> bool:
    p, q = a.BoundingBox(), b.BoundingBox()
    return not any(getattr(p, f'{k}min') > getattr(q, f'{k}max') or getattr(q, f'{k}min') > getattr(p, f'{k}max') for k in 'xyz')


__all__ = ['services', 'whole']
