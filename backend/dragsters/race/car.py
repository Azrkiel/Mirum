"""One whole car as data: body sections, wheels, axles, cartridge hole and guide eyes, with everything that follows from them.

Numpy only, no CAD: the search weighs and measures thousands of cars here, and the finished CAD file is checked against it.
Frame as in ``smooth.law``: X from the nose back, Y across, Z up from the track.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace

import numpy as np
from smooth.law import Body, Station

from .rules import SEASONS, judge

WOOD_SLICES = 161


@dataclass(frozen=True)
class Wheel:
    """A plastic wheel: a thin rim, a thin disc and a hub pressed on the axle."""
    diameter: float
    width: float
    rim: float = 0.8
    disc: float = 0.8
    hub_diameter: float = 5.0
    hub_width: float = 4.0
    density: float = 1.01  # g/cm3, sintered nylon (PA12)

    def parts(self, axle: float) -> list[tuple]:
        """(outer radius, inner radius, width) of its rings."""
        r, hub = self.diameter / 2, self.hub_diameter / 2
        return [(r, r - self.rim, self.width), (r - self.rim, hub, min(self.disc, self.width)), (hub, axle / 2, min(self.hub_width, self.width))]

    def mass(self, axle: float) -> float:
        return sum(np.pi * (a * a - b * b) * w for a, b, w in self.parts(axle)) * self.density / 1e3

    def turning(self, axle: float) -> float:
        """What its spin adds to the mass to speed up: inertia / radius^2, in g."""
        inertia = sum(np.pi * (a**4 - b**4) / 2 * w for a, b, w in self.parts(axle)) * self.density / 1e3
        return inertia / (self.diameter / 2) ** 2


@dataclass(frozen=True)
class Hardware:
    """Bought parts. Masses from size and material; weigh yours and put the numbers in."""
    axle_diameter: float = 2.0
    axle_density: float = 1.55  # carbon rod
    bearing_outer: float = 5.0  # MR52: 2 x 5 x 2.3 mm
    bearing_width: float = 2.3
    bearing_mass: float = 0.18
    washers: int = 4
    washer_mass: float = 0.02
    clips: int = 4
    clip_mass: float = 0.04
    eye_inside: float = 3.4
    eye_wire: float = 0.9
    eye_mass: float = 0.25
    finish_mass: float = 1.5  # sealer and paint


@dataclass(frozen=True)
class CarSpec:
    season: str
    stations: tuple  # of Station; the first is the rounded nose, the last the flat tail
    front_axle_x: float
    rear_axle_x: float
    front: Wheel
    rear: Wheel
    front_inside: bool = True
    rear_inside: bool = True
    front_track: float = 27.0  # between the middles of the front wheels
    shell: float = 2.8  # wood outside a wheel that is inside the body, at the axle
    gap: float = 0.8  # air beside a wheel
    arch_gap: float = 1.2  # air around a wheel's tread
    pocket_diameter: float = 19.2
    pocket_depth: float = 46.0
    pocket_low: float = 26.2
    eyes: tuple = (30.0, 200.0)
    line_z: float = 4.0  # height of the guide line, through the middle of both eyes
    groove: float = 6.4  # width of the channel for line and eyes, cut where the belly comes lower than their top
    density: float = 0.13  # g/cm3 of the body: balsa
    material: str = 'balsa'
    hardware: Hardware = field(default_factory=Hardware)

    @property
    def body(self) -> Body:
        found = self.__dict__.get('_body')
        if found is None:
            found = Body(self.stations)
            object.__setattr__(self, '_body', found)
        return found

    @property
    def length(self) -> float:
        return self.stations[-1].x

    @property
    def pocket_z(self) -> float:
        return self.pocket_low + self.pocket_diameter / 2

    @property
    def ring(self) -> float:
        """Outer diameter of a screw eye."""
        return self.hardware.eye_inside + 2 * self.hardware.eye_wire

    @property
    def roof(self) -> float:
        """Height of the channel over the guide line. Where the belly is higher there is no channel."""
        return self.line_z + self.ring / 2 + 0.6

    def width_at(self, x: float, z: float) -> float:
        """Body width at one height of one section."""
        y, h = self.body.section(self.body.s_of(x), 201)
        inside = (h[0] <= z + 1e-9)
        return 2 * float(np.interp(z, h[0], y[0])) if inside.any() and h[0][0] < z < h[0][-1] else 0.0

    def wheels(self) -> list[dict]:
        """The wheel pairs, front and rear: ``y`` is the middle of the wheel on the left and, mirrored, on the right."""
        if (found := self.__dict__.get('_wheels')) is not None:
            return found
        out = []
        for name, wheel, x, inside in (('front', self.front, self.front_axle_x, self.front_inside), ('rear', self.rear, self.rear_axle_x, self.rear_inside)):
            half = self.width_at(x, wheel.diameter / 2) / 2
            if not inside:
                y = half + self.gap + wheel.width / 2
            elif name == 'front':
                y = min(self.front_track / 2, half - self.shell - self.gap - wheel.width / 2)
            else:
                y = half - self.shell - self.gap - wheel.width / 2
            out.append({'axle': name, 'x': x, 'z': wheel.diameter / 2, 'y': y, 'wheel': wheel, 'inside': inside, 'body_half': half})
        object.__setattr__(self, '_wheels', out)
        return out

    def wells(self) -> list[dict]:
        """The wheel wells cut from below: x, inner and outer y, arch radius and axle height."""
        return [{'axle': w['axle'], 'x': w['x'], 'z': w['z'], 'inner': w['y'] - w['wheel'].width / 2 - self.gap, 'outer': w['y'] + w['wheel'].width / 2 + self.gap,
                 'radius': w['wheel'].diameter / 2 + self.arch_gap} for w in self.wheels() if w['inside']]

    # ---------------------------------------------------------------- what it measures

    def sizes(self, weigh: bool = True) -> dict:
        b, h = self.body, self.hardware
        front, rear = self.wheels()
        hole = h.bearing_outer / 2
        outer = max(2 * (w['y'] + w['wheel'].width / 2) for w in (front, rear))
        all_along = b.at(np.linspace(0, self.length, 400))
        widest, tops = float(all_along['width'].max()), (float(all_along['top'].max()), self.front.diameter, self.rear.diameter)
        return {'length': self.length, 'height': max(tops), 'front_body_width': 2 * front['body_half'], 'rear_body_width': 2 * rear['body_half'],
                'total_width': max(outer, widest),
                'front_hole_height': front['z'] - hole - float(b.at(front['x'])['bottom']), 'rear_hole_height': rear['z'] - hole - float(b.at(rear['x'])['bottom']),
                'front_axle_from_nose': front['x'] - hole, 'rear_axle_from_tail': self.length - rear['x'] - hole,
                'wheelbase': rear['x'] - front['x'], 'washers': h.washers, 'clips': h.clips, 'pocket_depth': self.pocket_depth, 'pocket_diameter': self.pocket_diameter,
                'pocket_height': self.pocket_low, 'pocket_wall': self.pocket_wall(), 'eye_inside': h.eye_inside, 'eyes_apart': self.eyes[1] - self.eyes[0] + h.eye_wire,
                'eye_above_track': self.line_z - self.ring / 2, 'front_wheel_diameter': self.front.diameter, 'front_wheel_width': self.front.width,
                'rear_wheel_diameter': self.rear.diameter, 'rear_wheel_width': self.rear.width, **({'mass': self.weigh()['mass_g']} if weigh else {})}

    def pocket_wall(self) -> float:
        """Least distance from the cartridge hole to the outside of the body."""
        s = self.body.s_of(np.linspace(self.length - self.pocket_depth, self.length, 24))
        y, z = self.body.section(s, 121)
        return float(np.hypot(y, z - self.pocket_z).min() - self.pocket_diameter / 2)

    def skins(self) -> dict:
        """The thinnest wood over each wheel well and between well and cartridge hole. Below ``least`` it would break in the making."""
        out = {}
        for well in self.wells():
            across = np.linspace(well['x'] - well['radius'] * .98, well['x'] + well['radius'] * .98, 25)
            y, z = self.body.section(self.body.s_of(across), 161)
            roof = well['z'] + np.sqrt(well['radius'] ** 2 - (across - well['x']) ** 2)
            least = np.inf
            for k, top in enumerate(roof):
                upper = z[k] > self.body.at(across[k])['bottom'] + 3  # the well is open below
                py, pz = y[k][upper], z[k][upper]
                # distance from the outline to the corner region of the well: box inner..outer, up to its roof
                dy = np.maximum(np.maximum(well['inner'] - py, py - well['outer']), 0)
                dz = np.maximum(pz - top, 0)
                hit = (dy == 0) & (dz == 0)
                deep = np.minimum(np.minimum(py - well['inner'], well['outer'] - py), top - pz)  # how far the outline lies inside the well
                least = min(least, -float(deep[hit].max()) if hit.any() else float(np.hypot(dy, dz).min()))
            out[f'{well["axle"]}_well'] = least
            out[f'{well["axle"]}_to_pocket'] = float(self.length - self.pocket_depth - (well['x'] + well['radius'])) if well['axle'] == 'rear' else np.inf
            out[f'{well["axle"]}_web'] = 2 * well['inner']
        return out

    # ---------------------------------------------------------------- what it weighs

    def wood(self) -> tuple[float, float, float]:
        """Volume of the finished body in mm3, and its middle: x from the nose, z above the track."""
        if (found := self.__dict__.get('_wood')) is not None:
            return found
        count = WOOD_SLICES
        b = self.body
        s = (np.arange(count) + .5) / count
        x = b.x_of(s)
        dx = np.diff(b.x_of(np.linspace(0, 1, count + 1)))
        y, z = b.section(s, 121)
        dz = np.diff(z, axis=1)
        ym, zm = (y[:, 1:] + y[:, :-1]) / 2, (z[:, 1:] + z[:, :-1]) / 2
        area = 2 * (ym * dz).sum(axis=1)
        moment = 2 * (ym * dz * zm).sum(axis=1)
        for well in self.wells():
            inside = np.abs(x - well['x']) < well['radius']
            roof = well['z'] + np.sqrt(np.maximum(well['radius'] ** 2 - (x - well['x']) ** 2, 0))
            for yy in np.linspace(well['inner'], well['outer'], 9)[:-1] + (well['outer'] - well['inner']) / 16:
                w = (well['outer'] - well['inner']) / 8
                floor = np.array([np.interp(yy, row_y[:k + 1], row_z[:k + 1]) if row_y[k := int(np.argmax(row_y))] > yy else np.nan for row_y, row_z in zip(y, z)])
                high = np.where(inside & np.isfinite(floor), np.maximum(roof - floor, 0), 0)
                area -= 2 * w * high
                moment -= 2 * w * high * np.where(np.isfinite(floor), (roof + floor) / 2, 0)
        belly = z[:, 0]
        cut = np.maximum(self.roof - belly, 0) * self.groove
        area, moment = area - cut, moment - cut * (self.roof + np.minimum(belly, self.roof)) / 2
        hole = x > self.length - self.pocket_depth
        ring = np.pi * self.pocket_diameter**2 / 4
        area, moment = area - np.where(hole, ring, 0), moment - np.where(hole, ring * self.pocket_z, 0)
        volume = float((area * dx).sum())
        found = volume, float((area * dx * x).sum()) / volume, float((moment * dx).sum()) / volume
        object.__setattr__(self, '_wood', found)
        return found

    def weigh(self) -> dict:
        """Mass, balance point and what turns, from the sections of the body less its wells, hole and bores."""
        if (found := self.__dict__.get('_weighed')) is not None:
            return found
        h = self.hardware
        volume, wood_x, wood_z = self.wood()
        parts = [('body', volume / 1e3 * self.density, wood_x, wood_z)]
        turning = 0.0
        for w in self.wheels()[:2]:
            reach = 2 * max(w['body_half'], w['y'] + w['wheel'].width / 2)
            axle = np.pi * h.axle_diameter**2 / 4 * reach * h.axle_density / 1e3
            small = 2 * h.bearing_mass + (h.washers * h.washer_mass + h.clips * h.clip_mass) / 2
            bored = np.pi * h.bearing_outer**2 / 4 * 2 * h.bearing_width * self.density / 1e3
            parts.append((f'{w["axle"]} wheels', 2 * w['wheel'].mass(h.axle_diameter), w['x'], w['z']))
            parts.append((f'{w["axle"]} axle, bearings, clips', axle + small - bored, w['x'], w['z']))
            turning += 2 * w['wheel'].turning(h.axle_diameter) + axle / 2 * (h.axle_diameter / w['wheel'].diameter) ** 2
        for k, ex in enumerate(self.eyes):
            parts.append((f'screw eye {k + 1}', h.eye_mass, ex, self.line_z))
        parts.append(('sealer and paint', h.finish_mass, parts[0][2], parts[0][3]))
        mass = sum(p[1] for p in parts)
        found = {'mass_g': mass, 'body_volume_mm3': volume, 'x': sum(p[1] * p[2] for p in parts) / mass, 'z': sum(p[1] * p[3] for p in parts) / mass,
                 'rolling_mass_g': turning, 'parts': [{'part': n, 'mass_g': m, 'x': px, 'z': pz} for n, m, px, pz in parts]}
        object.__setattr__(self, '_weighed', found)
        return found

    def density_for(self, mass_g: float) -> float:
        """The body density at which the finished car weighs ``mass_g``."""
        w = self.weigh()
        body = w['parts'][0]['mass_g']
        bored = np.pi * self.hardware.bearing_outer**2 / 4 * 4 * self.hardware.bearing_width / 1e3
        return self.density + (mass_g - w['mass_g']) / (body / self.density - bored)

    def with_mass(self, mass_g: float) -> 'CarSpec':
        return self.of(float(self.density_for(mass_g)))

    def of(self, density: float) -> 'CarSpec':
        """The same car in heavier or lighter wood, without measuring its shape again."""
        made = replace(self, density=density)
        for known in ('_body', '_wheels', '_wood'):
            if known in self.__dict__:
                object.__setattr__(made, known, self.__dict__[known])
        return made

    # ---------------------------------------------------------------- rules and files

    def judge(self) -> list[dict]:
        return judge(SEASONS[self.season], self.sizes(), front_inside=self.front_inside, rear_inside=self.rear_inside)

    def record(self) -> dict:
        return asdict(self)

    @classmethod
    def read(cls, record: dict) -> 'CarSpec':
        r = dict(record)
        r['stations'] = tuple(Station(**q) for q in r['stations'])
        r['front'], r['rear'], r['hardware'] = Wheel(**r['front']), Wheel(**r['rear']), Hardware(**r['hardware'])
        r['eyes'] = tuple(r['eyes'])
        return cls(**r)
