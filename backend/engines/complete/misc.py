"""What is left: spark plugs and coils, the hub behind the crankshaft, gaskets, sensors and the wiring."""
from __future__ import annotations

import math

import numpy as np

from . import stock
from .block import SKIRT
from .head import PLUG_SEAT, TOP
from .mir import Part, at, frame, hull, ring_points, turn


# ---------------------------------------------------------------- spark: frame with Z up the bore, 0 on the deck of the block
def plug_parts(S) -> list:
    low = S.gasket + S.tan * S.R
    shell = Part('spark_plug_shell', 'steel', 'stand-in', 'bought plug M10 x 1, 16 mm across flats; drawn with its thread and electrodes, inside simplified', title='shell of a spark plug')
    core = stock._core(10, 1.0)
    hexa = shell.prism(ring_points(8.0 / math.cos(math.pi / 6) * 0.98, 6), PLUG_SEAT + 3.0, PLUG_SEAT + 13.0)
    body = shell.join(shell.cyl(core, low + 0.4, PLUG_SEAT + 0.1), shell.cyl(8.0, PLUG_SEAT, PLUG_SEAT + 3.2), hexa, shell.cyl(7.0, PLUG_SEAT + 12.0, PLUG_SEAT + 16.0))
    tooth, _, ridge = stock._outer(shell, 10, 1.0, low + 1.0, PLUG_SEAT - low - 2.0)
    arm = shell.prism([(3.9, low + 0.5), (3.9, low - 1.6), (-1.3, low - 1.6), (-1.3, low - 0.5), (2.7, low - 0.5), (2.7, low + 0.5)], -0.9, 0.9, frame((0, 0, 0), (0, -1, 0), (1, 0, 0)))
    shell.cut(shell.join(body, tooth, arm), shell.cyl(2.75, low + 0.35, PLUG_SEAT + 17.0))
    shell.meta['ridge'] = ridge
    core_ = Part('spark_plug_insulator', 'ceramic', 'stand-in', 'ceramic with its middle electrode, as one piece', title='insulator of a spark plug')
    core_.revolve([(0, low + 0.3), (0.3, low + 0.3), (0.3, low + 1.2), (1.5, low + 1.4), (2.7, low + 6.0), (2.7, PLUG_SEAT + 16.5), (4.8, PLUG_SEAT + 17.5), (4.8, PLUG_SEAT + 40.0), (2.6, PLUG_SEAT + 42.0), (2.6, PLUG_SEAT + 48.0), (0, PLUG_SEAT + 48.0)])
    return [shell, core_]


def coil(S, H) -> Part:
    top = H.cam_y + 8.0
    p = Part('ignition_coil', 'electronics', 'stand-in', 'bought pencil coil, outside only; held by its rubber collar in the well', title='ignition coil')
    a, b = PLUG_SEAT + 20.0, PLUG_SEAT + 49.0
    body = p.revolve([(4.9, a), (9.0, a), (9.0, top - 4.0), (10.8, top - 3.0), (10.8, top + 0.2), (0, top + 0.2), (0, b), (4.9, b)])
    p.join(body, p.box((-13.0, 13.0), (-11.0, 11.0), (top + 0.15, top + 18.0)), p.box((12.0, 21.0), (-7.0, 7.0), (top + 4.0, top + 14.0)))
    p.meta['plug'] = np.array([21.0, 0, top + 9.0])
    return p


# ---------------------------------------------------------------- the hub that the drive of the car is screwed to
def hub(S, end) -> Part:
    """Z from the rear face of the shaft's flange (``end``) backward."""
    p = Part('drive_hub', 'steel', 'loads', f'{S.torque:.0f} N m through eight screws M10; its rim of 60 teeth less two tells the control unit how far the shaft has turned', title='drive hub with trigger wheel')
    r = S.wheel_bolts_r
    body = p.revolve([(16.0, 0), (57.0, 0), (57.0, 2.0), (61.0, 2.0), (61.0, 8.0), (52.0, 8.0), (46.0, 12.0), (16.0, 12.0)])
    tooth = p.box((56.0, 64.0), (-1.55, 1.55), (2.01, 7.99))
    body = p.join(body, p.round(tooth, 58, step=6.0))
    p.cut(body, p.round(p.cyl(5.5, -1, 13, turn('Z', 22.5) @ at(r, 0, 0)), 8), p.round(p.cyl(8.6, 9.0 - 6.0, 13, turn('Z', 22.5) @ at(r, 0, 0)), 8), *[p.cyl(4.0, -1, 6.0, at(s * r, 0, 0)) for s in (-1, 1)])
    return p


# ---------------------------------------------------------------- gaskets of paper thin steel
def sump_gasket(S, P) -> Part:
    p = Part('sump_gasket', 'gasket steel', 'loads', '0.28 mm of coated sheet', title='sump gasket')
    f = frame((0, -SKIRT - 0.29, 0), (0, 1, 0), (1, 0, 0))  # its Y looks to the front
    body = p.box((-80.5, 80.5), (-P.rear, -P.front), (0, 0.28), f)
    cuts = [p.box((-64.0, 64.0), (-P.rear + 6.0, -P.front - 6.0), (-1, 1), f)] + [p.cyl(3.4, -1, 2, q) for q in P.sump.places]
    p.cut(body, *cuts)
    return p


def carrier_gasket(S, P) -> Part:
    p = Part('seal_carrier_gasket', 'gasket steel', 'loads', '0.28 mm of coated sheet', title='gasket of the seal carrier')
    body = p.prism(hull([(0, 0, 64.0), (-54, -50, 6), (54, -50, 6)]), P.rear + 0.01, P.rear + 0.29)
    p.cut(body, p.cyl(S.flange_r + 12.0, P.rear - 1, P.rear + 1), *[p.cyl(3.4, -1, 2, q) for q in P.seal_carrier.places])
    return p


def cover_gasket(S, H) -> Part:
    p = Part(f'cam_cover_gasket_{H.m + 1}', 'viton', 'loads', '0.28 mm as pressed', title=f'gasket of a cam cover, bank {H.m + 1}')
    F0, F1 = H.ends
    f = frame((0, TOP + 0.01, 0), (0, 1, 0), (1, 0, 0))
    body = p.box((-70.0, 70.0), (-F1, -F0), (0, 0.28), f)
    cuts = [p.box((-65.8, 65.8), (-F1 + 8.0, -F0 - 8.0), (-1, 1), f)] + [p.cyl(3.4, -1, 2, q) for q in H.cover.places]
    p.cut(body, *cuts)
    return p


# ---------------------------------------------------------------- sensors and wires
def sensor(name, title, r, long, head_r=8.0, head=22.0) -> Part:
    """Pushed into a hole: Z out of the part, its flange on 0."""
    p = Part(name, 'electronics', 'stand-in', 'bought; outside only', title=title)
    p.join(p.cyl(r, -long, 0.1), p.cyl(head_r, 0, head * 0.5), p.box((-5, 5), (-5, 5), (head * 0.5 - 1, head)))
    p.meta['plug'] = at(0, 0, head)
    return p


def connector() -> Part:
    p = Part('connector', 'nylon', 'stand-in', 'bought plug; its pins are not drawn', title='plug of the wiring')
    p.join(p.box((-6.0, 6.0), (-8.0, 8.0), (0.05, 16.0)), p.cyl(4.0, 15.0, 24.0))
    return p


def trunk(name, points, radius, title, wires) -> Part:
    p = Part(name, 'wire', 'loads', f'bundle of {wires} wires in a sleeve', title=title)
    p.pipe(points, max(radius * 2.2, 6.0), radius)
    return p
