"""How the volume of a chamber changes, whatever moves its walls.

The cycle knows no layout: it is given the volume, the wet cylinder wall and the open areas over the turn of the shaft, as tables. This module makes
the tables. A crank with a rod (with or without an offset), two pistons in one bore, a wobbling plate or a drum cam all end as ``way(theta)``: how far the
gap between a chamber's moving walls has opened. A new mechanism needs only its own ``way``."""
from __future__ import annotations

import numpy as np

CAM = ((2, -1.75), (10, 5.25), (12, -7.0), (14, 2.5))  # valve lift over (angle from the peak / half the opening), smooth to its third derivative at the end
CAM_NOSE, CAM_FLANK = 3.5, 8.19  # greatest slowing and speeding up, in lift / (half opening)^2


def crank(theta, stroke, rod, offset=0.0):
    """Way from top dead centre of a piston on a crank; ``offset`` of the bore from the shaft, SI. ``theta`` counts from the crank's own top."""
    r = stroke / 2
    top = np.sqrt((rod + r) ** 2 - offset**2)
    x = r * np.sin(theta) - offset
    return top - r * np.cos(theta) - np.sqrt(np.maximum(rod**2 - x**2, 1e-12))


def wave(theta, stroke, lobes=1):
    """A wobble plate or a drum cam: a pure wave, ``lobes`` of them per turn of the shaft."""
    return stroke / 2 * (1 - np.cos(lobes * theta))


def lift_shape(x):
    """Share of full lift at ``x``, from -1 (opens) over 0 (full lift) to 1 (closed)."""
    x2 = np.minimum(x * x, 1.0)
    return np.maximum(1 - 1.75 * x2 + x2**5 * (5.25 + x2 * (-7.0 + 2.5 * x2)), 0.0)


def flow_share(ratio):
    """Effective flow area over the area of the valve's head, by lift over diameter: steady flow benches of four-valve heads."""
    return 0.72 * (1 - np.exp(-(np.maximum(ratio, 0) / 0.155) ** 1.25))


def grid(period: float, step: float) -> np.ndarray:
    return np.arange(int(round(period / step)) + 1) * np.radians(step)


def _col(x):
    return np.atleast_1d(np.asarray(x, float))[:, None]


def valve_area(theta, middle, opening, lift, diameter, count, period):
    """Effective area over the cycle of ``count`` poppet valves; ``middle`` and ``opening`` in degrees of shaft."""
    away = (theta[None] - np.radians(_col(middle)) + np.radians(period) / 2) % np.radians(period) - np.radians(period) / 2
    shape = lift_shape(away / (np.radians(_col(opening)) / 2))
    return np.pi / 4 * _col(diameter) ** 2 * _col(count) * flow_share(_col(lift) * shape / _col(diameter)) * (shape > 0)


def port_area(way, height, share, bore, stroke):
    """Effective area of ports in the cylinder wall that a piston uncovers near its bottom: ``height`` from bottom dead centre, ``share`` of the wall's round."""
    seen = np.clip(way - (_col(stroke) - _col(height)), 0, None)
    return 0.70 * np.pi * _col(bore) * _col(share) * seen


def four_stroke(e: dict, step: float = 1.0) -> dict:
    """Tables of a poppet-valve chamber with one piston. ``e``: SI numbers or arrays; ``drive`` 0 for a crank, 1 for a wave. The first angle is the top between the strokes."""
    theta = grid(720, step)
    way = np.where(_col(e.get('drive', 0.0)) > 0, wave(theta[None], _col(e['stroke'])), crank(theta[None], _col(e['stroke']), _col(e['rod']), _col(e.get('offset', 0.0))))
    area, swept = np.pi / 4 * _col(e['bore']) ** 2, None
    swept = area * _col(e['stroke'])
    return {'period': 720, 'step': step, 'V': swept / (_col(e['ratio']) - 1) + area * way, 'liner': np.pi * _col(e['bore']) * (way + 0.002),
            'area_in': valve_area(theta, e['mid_in'], e['open_in'], e['lift_in'], e['valve_in'], e.get('intake_valves', 2), 720),
            'area_ex': valve_area(theta, 720 - np.asarray(e['mid_ex'], float), e['open_ex'], e['lift_ex'], e['valve_ex'], e.get('exhaust_valves', 2), 720), 'way': way}


def two_stroke(e: dict, step: float = 1.0) -> dict:
    """Tables of an opposed-piston uniflow chamber: ports at both ends, two pistons with ``lead`` degrees between them. The first angle is the bottom."""
    theta = grid(360, step)
    half, lead = _col(e['stroke']), np.radians(_col(e['lead']))
    ex, inn = (crank(theta[None] + np.pi + side * lead / 2, half, _col(e['rod'])) for side in (1, -1))
    area = np.pi / 4 * _col(e['bore']) ** 2
    way = ex + inn
    way = way - way.min(axis=1, keepdims=True)
    swept = area * way.max(axis=1, keepdims=True)
    return {'period': 360, 'step': step, 'V': swept / (_col(e['ratio']) - 1) + area * way, 'liner': np.pi * _col(e['bore']) * (way + 0.004),
            'area_in': port_area(inn, e['port_height_in'], e.get('port_share_in', 0.70), e['bore'], e['stroke']),
            'area_ex': port_area(ex, e['port_height_ex'], e.get('port_share_ex', 0.65), e['bore'], e['stroke']), 'way': way}
