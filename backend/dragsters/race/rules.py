"""The contest's limits, season by season, and which of them a car meets.

Source: Technology Student Association (TSA), High School Competitive Events Guide for the 2025 and 2026 National TSA
Conferences, Dragster Design, pages 164 and 165. Restated here as numbers. The 2027 season adds TSA's posted theme
"Inside / Out" (tsaweb.org, Themes and Problems, read 2026-12-28); its length and mass are in a guide for members only, so
that season reuses the 2026 numbers and says so.
"""
from __future__ import annotations

from dataclasses import dataclass

GUIDE = 'TSA High School Competitive Events Guide 2025 and 2026, Dragster Design, pp. 164-165'


@dataclass(frozen=True)
class Limit:
    key: str
    says: str
    low: float | None
    high: float | None
    unit: str = 'mm'


COMMON = (
    Limit('height', 'Height with wheels', None, 75),
    Limit('front_body_width', 'Body width at the front axle', 35, 42),
    Limit('rear_body_width', 'Body width at the rear axle', 35, 42),
    Limit('total_width', 'Total width with wheels', None, 90),
    Limit('front_hole_height', 'Front axle hole or bearing above the bottom of the body', 5, 10),
    Limit('rear_hole_height', 'Rear axle hole or bearing above the bottom of the body', 5, 10),
    Limit('front_axle_from_nose', 'Front axle hole from the front of the car', 15, 100),
    Limit('rear_axle_from_tail', 'Rear axle hole from the rear of the car', 15, 100),
    Limit('wheelbase', 'Wheelbase, axles at their farthest points', 105, None),
    Limit('washers', 'Spacer washers', None, 10, ''),
    Limit('clips', 'Axle clips', None, 8, ''),
    Limit('pocket_depth', 'Cartridge hole depth', 45, 55),
    Limit('pocket_wall', 'Material around the cartridge hole', 5, None),
    Limit('pocket_diameter', 'Cartridge hole diameter', 19, 20),
    Limit('pocket_height', 'Lowest point of the cartridge hole above the track', 26, 40),
    Limit('eye_inside', 'Screw eye inside diameter', 3, 5),
    Limit('eyes_apart', 'Screw eyes apart, at their farthest points', 150, None),
    Limit('eye_above_track', 'Screw eyes above the track', 0.01, None),
    Limit('front_wheel_diameter', 'Front wheel diameter', 30, 40),
    Limit('front_wheel_width', 'Front wheel width at the track', 1.5, 5),
    Limit('rear_wheel_diameter', 'Rear wheel diameter', 35, 40),
    Limit('rear_wheel_width', 'Rear wheel width at the track', 12, 18),
)


@dataclass(frozen=True)
class Season:
    id: str
    says: str
    limits: tuple
    opposite_wheels: bool = False  # one axle's wheels inside the body, the other's outside
    unsure: str = ''


def _season(name, length, mass, **more) -> Season:
    return Season(name, f'TSA high school, {name}', (Limit('length', 'Body length', *length), Limit('mass', 'Finished car without its cartridge', mass, None, 'g'), *COMMON), **more)


SEASONS = {
    '2025': _season('2025', (280, 290), 35),
    '2026': _season('2026', (250, 260), 50),
    '2027': _season('2027', (250, 260), 50, opposite_wheels=True,
                    unsure="Length and mass are the 2026 numbers: the 2027 guide is for TSA members only and was not read. Check them against it."),
}


def judge(season: Season, sizes: dict, *, front_inside: bool, rear_inside: bool) -> list[dict]:
    """One row per rule: what was measured, the limits, how much room is left, and whether it holds."""
    rows = []
    for rule in season.limits:
        value = sizes[rule.key]
        room = min([value - rule.low if rule.low is not None else float('inf'), rule.high - value if rule.high is not None else float('inf')])
        rows.append({'rule': rule.key, 'says': rule.says, 'value': value if isinstance(value, int) else round(float(value), 2), 'low': rule.low, 'high': rule.high, 'unit': rule.unit,
                     'room': round(float(room), 2), 'passed': bool(room >= -1e-6)})
    if season.opposite_wheels:
        rows.append({'rule': 'inside_out', 'says': 'One axle has its wheels inside the body, the other outside', 'value': f'front {"inside" if front_inside else "outside"}, rear {"inside" if rear_inside else "outside"}',
                     'low': None, 'high': None, 'unit': '', 'room': 0.0, 'passed': front_inside != rear_inside})
    return rows
