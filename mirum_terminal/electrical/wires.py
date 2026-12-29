"""Copper wires: their sizes, what they lose, and how warm they get.

Sizes are those of ASTM B258: 36 AWG is 0.127 mm, and each step down the numbers is thicker by the 39th root of 92. The insulation is as thick as
UL 1007 and UL 1015 have it. A wire gives its heat to still air at 10 W/m²K, the figure that the test of circuit boards uses as well.
"""
from __future__ import annotations

import math

GAUGES = tuple(range(10, 32, 2))
THINNEST = 28  # what Mirum picks by itself; thinner ones break when they are handled
RHO, ALPHA = 1.724e-8, 0.00393  # ohm m at 20 °C and per K: annealed copper, IEC 60028
STRANDS = 1.15  # a stranded wire is this much thicker than its copper in one piece
AIR = 10.0  # W/m²K
AROUND, WARMEST = 40.0, 60.0  # °C: the air inside a housing, and what a wire may get to. Its insulation stands 80
BASIS = (('Wire sizes: ASTM B258', 'https://www.astm.org/b0258-18.html'), ('Insulation: UL 1007 (0.41 mm) and UL 1015 (0.76 mm)', ''),
         ('Copper: 1.724e-8 ohm m at 20 °C, 0.393 % more for each K (IEC 60028)', ''), ('Heat given to still air: 10 W/m²K. The air in the housing is taken as 40 °C', ''))


def copper(gauge: int) -> float:
    """mm across, as one solid wire."""
    return 0.127 * 92 ** ((36 - gauge) / 39)


def bare(gauge: int) -> float:
    """mm across the strands."""
    return copper(gauge) * STRANDS


def across(gauge: int) -> float:
    """mm with the insulation."""
    return bare(gauge) + 2 * (0.41 if gauge >= 16 else 0.76)


def ohms(gauge: int, mm: float, celsius: float = 20.0) -> float:
    return RHO * (1 + ALPHA * (celsius - 20)) * (mm / 1000) / (math.pi * (copper(gauge) / 2000) ** 2)


def share(beside: int) -> float:
    """How much of its own surface a wire keeps in a bundle of so many: a bundle of n has the surface of about 1.15 sqrt(n) wires."""
    return min(1.0, 1.15 / math.sqrt(max(1, beside)))


def stands(gauge: int, beside: int = 1, warmest: float = WARMEST) -> float:
    """The amps that bring it to ``warmest``."""
    heat = AIR * math.pi * across(gauge) / 1000 * share(beside) * (warmest - AROUND)  # W for each m
    return math.sqrt(heat / ohms(gauge, 1000, warmest))


def warmth(gauge: int, amps: float, beside: int = 1) -> float:
    """°C at that current. Its resistance grows with the warmth, so this is where both agree; above 1000 where they never do."""
    gives, r = AIR * math.pi * across(gauge) / 1000 * share(beside), ohms(gauge, 1000)
    more = amps * amps * r * ALPHA
    if gives <= more:
        return 1e3
    return min(1e3, (gives * AROUND + amps * amps * r * (1 - 20 * ALPHA)) / (gives - more))


def thinnest(amps: float, beside: int = 1) -> int:
    """The thinnest gauge that stands ``amps``, or the thickest there is."""
    return next((g for g in sorted(GAUGES, reverse=True) if g <= THINNEST and stands(g, beside) >= amps), GAUGES[0])


def thicker(gauge: int) -> int | None:
    return next((g for g in sorted(GAUGES, reverse=True) if g < gauge), None)
