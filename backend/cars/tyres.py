"""What a tyre holds, what it costs to roll, and what it stands.

Three things that every tyre does, with one number each: grip falls as the pressure on its patch rises, rolling costs more the faster it turns, and both load and speed have an end.
The numbers for grip are fitted to cornering, braking and lap times of real cars (``published.py``), so they already hold what a good driver and a warm track give."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

G = 9.81
RATED = 530 / 3.6  # m/s: the highest speed that any car tyre is reported to be rated for (Giti's for the Yangwang U9 Xtreme, 2026)
SHOWN = 503.17 / 3.6  # m/s: the highest speed that a car has been measured at on such tyres
SURE = SHOWN / 0.94  # m/s that a car needs by its likely numbers so that some nineteen of twenty of them, with everything as unsure as it is, are faster than that
FADES = 0.12  # power with which grip falls as load per width and diameter rises
TIRES = 0.0025  # share of its grip that a tyre loses for every m/s: from the braking of the Chiron and the Jesko from 400 km/h
USUAL = 45e3  # Pa: load over width and diameter at which ``Compound.grip`` holds


@dataclass(frozen=True)
class Compound:
    name: str
    grip: float  # friction at the usual pressure, sideways and lengthwise alike


ROAD = Compound('sports tyre for the road', 1.30)
TRACK = Compound('track tyre that may drive on roads', 1.47)
# One car on one day: 98.02 s on road tyres, 94.81 on track tyres, 92.33 and 91.79 on two racing slicks (Tyre Reviews, 2021). The first step gives 0.88 to 0.89 here, as ROAD and TRACK already have it; the second 1.10 to 1.15
SLICK = Compound('racing slick', 1.12 * TRACK.grip)
RACED = 256.948 * 1.609344 / 3.6  # m/s: the highest speed that could be found for a car on racing tyres that also take bends (Tracy, Michigan, 1996). The slicks that are sold are rated for 320 to 330 km/h


@dataclass(frozen=True)
class Make:
    """A kind of tyre that a car can stand on. ``sold``: whether anybody has made one."""
    words: str
    rated: float  # m/s
    compound: Compound = TRACK
    size: tuple | None = None  # (width, diameter) in m where it comes in one size only
    heavy: float = 1.0  # weight against ``Tyre.mass``
    holds: float = 1.0  # load against ``Tyre.carries``
    tread: float = 0.0050  # m
    belts: float = 4.0  # kg/m2
    sold: bool = True
    laps: Compound | None = None  # other tyres on the same wheels for the track and for the sprint, and not for the top speed
    laps_to: float = float('inf')  # m/s: no faster on the track


MAKES = {
    'car': Make('the car tyre with the highest rating', RATED),
    # Mickey Thompson's Bonneville 26.5 x 9.0-18: more than 475 mph at 6.2 bar on salt, bias plies under a skin of rubber. No longer made. Its grip was never published; the compound is taken as that of a sports tyre, the narrow patch costs grip by the usual rule, and twice the air carries 1.8 times the load
    'record': Make('a tyre of the record cars on salt', 475 * 1.609344 / 3.6, ROAD, (0.229, 0.673), 0.9, 1.8, 0.0020, 3.0),
    # nobody sells it: a car tyre with 3 mm of tread in place of 5 and belts of carbon that weigh 2.5 kg/m2 in place of 4. At 678 km/h its belts pull as hard as those of a car tyre at 530 (``stretch``)
    'wish': Make('a car tyre for 600 km/h that nobody makes', 600 / 3.6, tread=0.0030, belts=2.5, sold=False),
    'slick': Make('racing slicks', RACED, SLICK, tread=0.0040, laps_to=RACED),
    'both': Make('two sets of wheels: racing slicks for the track, and for more than 413 km/h the car tyre with the highest rating', RATED, laps=SLICK, laps_to=RACED),
}


@dataclass(frozen=True)
class Tyre:
    width: float  # m
    outer: float  # m, diameter
    rim: float  # m, diameter

    @property
    def side(self) -> float:
        """Height of the side wall."""
        return (self.outer - self.rim) / 2

    @property
    def called(self) -> str:
        return f'{self.width * 1e3:.0f}/{self.side / self.width * 100:.0f} R{self.rim / 0.0254:.0f}'

    @property
    def rolling(self) -> float:
        """m of radius that it rolls on, a little less than half of its diameter."""
        return 0.487 * self.outer

    @property
    def mass(self) -> float:
        """kg. Michelin's 265/35 R20 weighs about 11 and its 325/30 R21 about 14.5."""
        return 5.6 * self.width / 0.265 * self.outer / 0.694 + 58.0 * self.side * self.outer / 0.694

    @property
    def carries(self) -> float:
        """N for hours at 270 km/h, at 2.9 bar: the load index of the size. 325/30 R21 has 108 (1000 kg), 265/35 R20 has 99 (775 kg)."""
        air = self.width * 0.86 * self.outer * np.sqrt(np.maximum(self.side, 0.02) / self.outer)
        return 1000 * G * air / (0.325 * 0.86 * 0.728 * np.sqrt(0.0975 / 0.728))


def grip(compound: Compound, load, tyre: Tyre, v=0.0):
    """Friction of one tyre under ``load`` N at ``v`` m/s."""
    pressure = np.maximum(load, 50.0) / (tyre.width * tyre.outer)
    return compound.grip * np.clip(pressure / USUAL, 0.15, 12) ** -FADES * (1 - TIRES * np.asarray(v))


def rolling(v):
    """Share of the load that rolling takes at ``v`` m/s: Wong's rule for car tyres at their right pressure."""
    return 0.0110 + 0.4e-7 * (np.asarray(v) * 3.6) ** 2


def stretch(tyre: Tyre, v, tread: float = 0.0050, belts: float = 4.0):
    """How hard the belt is pulled by its own spin, as a share of what air at 3.2 bar does. ``tread``: m of rubber, 1150 kg/m3, on ``belts`` kg/m2.

    The pull per width is mass per area times speed squared, whatever the diameter: a larger wheel does not help the belt."""
    spin = (1150 * tread + belts) * np.asarray(v) ** 2
    return spin / (3.2e5 * tyre.outer / 2)
