"""What an engine keeps for itself: rubbing, oil and pumps.

Patton, Nitschke and Heywood's model (SAE 890836) with Sandoval and Heywood's coefficients (SAE 2003-01-0725; MIT thesis 1721.1/80657). It counts journals,
pins, rings and valves, so it holds for any arrangement of them. It was fitted to car engines up to about 6,000 rpm; ``published.py`` holds it
against engines up to 19,250 rpm. The formulas are in mm, rpm and kPa as published; what goes in and out here is SI."""
from __future__ import annotations

import numpy as np

FOLLOWER = {'finger': (0.0, 0.0227, 0.2, 25.8), 'bucket': (133.0, 0.0, 0.5, 10.7),  # flat, roller, oil film, mixed: the thesis' table 4.2
            'dlc': (0.0, 0.0080, 0.07, 9.0)}  # hard carbon on finger followers: the first row scaled to the 12.8 kW that Honda measured on the RA005E's valve gear
SCALE = 1.0  # see published.py


def fmep(e: dict, rpm, *, oil=1.0) -> dict:
    """Pa of mean effective pressure on the four-stroke basis (power = fmep x displacement x rpm / 120), part by part.

    ``e``: bore, stroke, cylinders (pistons for opposed ones), main, main_width, mains, pin, pin_width, pins, seals, ratio, inlet (pressure before the valves
    over the outside's), lift, valves (all of them; 0 without), cam_bearings, follower."""
    mm = 1e3
    B, S, n, N = e['bore'] * mm, e['stroke'] * mm, e['cylinders'], np.asarray(rpm, float)
    speed, size, thick = 2 * e['stroke'] * N / 60, B * B * S * n, np.sqrt(oil)
    main, pin = e['main'] * mm, e['pin'] * mm
    flat, roll, film, mixed = FOLLOWER[e.get('follower', 'finger')]
    valves, lift = e['valves'], e['lift'] * mm
    parts = {
        'shaft': 1.22e5 * main * e['seals'] / size + 3.03e-4 * thick * N * main**3 * e['main_width'] * mm * e['mains'] / size + 1.35e-10 * main**2 * N**2 * e['mains'] / n,
        'rods': 3.03e-4 * thick * N * pin**3 * e['pin_width'] * mm * e['pins'] / size,
        'pistons': 2.94e2 * thick * speed / B + 4.06e4 * (1 + 500 / N) / B**2,
        'rings under gas': 6.89 * e['inlet'] * (0.088 * thick * e['ratio'] + 0.182 * e['ratio'] ** (1.33 - 4.76e-2 * speed)),
        'valves': np.where(valves > 0, 4.12 + 244 * thick * N * e['cam_bearings'] / size + (flat * (1 + 500 / N) + roll * N) * valves / (S * n)
                           + film * lift**1.5 * np.sqrt(N) * valves / (B * S * n) + mixed * (1 + 500 / N) * lift * valves / (S * n), 0),
        'pumps': 6.23 + 5.22e-3 * N - 1.79e-7 * N**2,
    }
    parts = {k: v * 1e3 * SCALE for k, v in parts.items()}
    return {**parts, 'all': sum(parts.values())}
