"""The oil: a pump of gears with one stage for pressure and three that draw oil and air from the sump, the filter and the pipes."""
from __future__ import annotations

import math

import numpy as np

from . import stock
from .drive import PLATE, tooth
from .fasten import Port
from .mir import Part, at, frame, hull, turn

M, Z = 3.0, 10
APART = M * Z  # mm between the two shafts
TIP = M * Z / 2 + M
FRONT, DIV, REAR = 9.0, 6.0, 10.0
SHAFT = 6.0
WAY = 49.5, 14.0  # of the hole by which the oil leaves the stages, from the first shaft


class Pump:
    """Frame: Z from the timing plate to the rear, X towards the second shaft (away from the engine), Y up. It turns as the shaft does, so oil comes in from below."""

    def __init__(self, S, T, oil_kW=None):
        self.S, self.T = S, T
        self.c = T.pumps['oil'][0]
        self.frame = at(self.c[0], self.c[1], T.P.front) 
        speed = abs(T.speed['pump'])
        heat = oil_kW or 0.118 * S.power / 1e3
        flow = heat / (2.05 * 45.0) / 0.84  # l/s that take the heat with 45 K
        self.rpm = S.rpm * speed
        area = 2 * math.pi * M * M * Z / 1e3  # cm3 a turn and mm of width
        self.wide = round(flow * 1e3 / (self.rpm / 60) / area / 0.88)
        self.scav = round(self.wide * 2.0 / 3)
        self.facts = {'heat_kW': heat, 'flow_l_s': flow, 'pump_rpm': self.rpm, 'pressure_stage_mm': self.wide, 'scavenge_stage_mm': self.scav, 'cc_rev': area * self.wide}
        widths = [self.wide, self.scav, self.scav, self.scav]
        self.stages, z = [], FRONT
        for w in widths:
            self.stages.append((z, w))
            z += w + DIV
        self.long = z - DIV + REAR
        self.name = 'oil pump'
        self.rods = [(-18.0, -18.5), (-18.0, 18.5), (APART + 18.0, -18.5), (APART + 4.0, 25.5)]


    def inlet(self, k) -> Port:
        z, w = self.stages[k]
        r = 12.0 if k == 0 else 9.0
        return Port(self.frame @ frame((APART / 2, -34.0, z + w / 2), (0, -1, 0), (1, 0, 0)), r, 'oil inlet pipe' if k == 0 else 'suction pipe')

    def outlet(self) -> Port:
        z, w = self.stages[0]
        return Port(self.frame @ frame((70.0, WAY[1], z + w / 2), (1, 0, 0), (0, 0, 1)), 8.0, 'pressure pipe')

    def back(self) -> Port:
        """Where all that was drawn from the sump goes to the tank of the car."""
        return Port(self.frame @ at(*WAY, self.long + 4.0), 7.0, 'return pipe', 90.0)


def _outline(U, grow=0.0):
    return hull([(0, 0, 23.0 + grow), (APART, 0, 23.0 + grow), (*WAY, 11.0 + grow), *[(x, y, 6.0 + grow) for x, y in U.rods]])


def _rod_holes(p, U, a, b, r=3.3):
    return [p.cyl(r, a, b, at(x, y, 0)) for x, y in U.rods]


def gear(U, wide, key) -> Part:
    p = Part(f'oil_pump_gear_{key}', 'gear steel', 'loads', f'{Z} teeth, module {M:g}, {wide:g} mm wide', title='gear of the oil pump')
    flank, root = tooth(Z, M, 0.05)
    foot = flank[0][1] + 0.12
    out = []
    for k in range(Z):
        c = 2 * math.pi * k / Z
        up, down = [(q * math.cos(c - a), q * math.sin(c - a)) for q, a in flank], [(q * math.cos(c + a), q * math.sin(c + a)) for q, a in reversed(flank)]
        out += [(root * math.cos(c - foot), root * math.sin(c - foot)), up[0], ('curve', up[1:]), down[0], ('curve', down[1:]), (root * math.cos(c + foot), root * math.sin(c + foot))]
    body = p.extrude(p.outline(out, 'XY', 0.03), wide - 0.06)
    p.cut(body, p.cyl(SHAFT + 0.005, -1, wide + 1), p.box((0, SHAFT + 1.4), (-1.51, 1.51), (-1, wide + 1)))
    return p


def shaft(U, drive: bool) -> Part:
    p = Part('oil_pump_shaft' if drive else 'oil_pump_second_shaft', 'gear steel', 'loads', 'one key for every gear', title='shaft of the oil pump' if drive else 'second shaft of the oil pump')
    front = -PLATE - 18.0
    if drive:
        body = p.join(p.cyl(SHAFT, -PLATE - 4.8, U.long - 3.0), p.cut(p.cyl(6.98, front, -PLATE - 4.0), p.box((5.48, 9), (-9, 9), (front - 1, -PLATE - 3.0))))
    else:
        body = p.cyl(SHAFT, 2.0, U.long - 3.0)
    cuts = [p.box((SHAFT - 1.6, SHAFT + 2), (-1.5, 1.5), (z + w / 2 - 8.0, z + w / 2 + 8.0)) for z, w in U.stages]
    if drive:
        tool, ridge = stock._inner(p, 6, 1.0, front, 14.0)
        cuts.append(tool)
        p.meta.update(ridge=ridge - front, front=front)
    p.cut(body, *cuts)
    return p


def key() -> Part:
    p = Part('key_3x3x16', 'steel', 'standard', 'ISO 2491 key 3 x 3 x 16', title='key 3 x 3 x 16')
    p.box((SHAFT - 1.58, SHAFT + 1.38), (-1.49, 1.49), (-7.95, 7.95))
    return p


def plate(U, which) -> Part:
    """front, div or rear."""
    thick = {'front': FRONT, 'div': DIV, 'rear': REAR}[which]
    p = Part(f'oil_pump_{which}_plate', 'steel' if which != 'rear' else 'wrought aluminium', 'loads', 'carries both shafts on a film of oil', title={'front': 'front plate', 'div': 'dividing plate', 'rear': 'rear plate'}[which] + ' of the oil pump')
    body = p.prism(_outline(U), 0, thick)
    if which == 'front':
        inv = np.linalg.inv(U.frame)
        ears = [tuple((inv @ f)[:2, 3]) for f in U.T.pump_screws['oil'].places]
        body = p.join(body, p.prism(hull([(x, y, 6.4) for x, y in ears] + [(0, 0, 20)]), 0, thick))
        cuts = [p.cyl(SHAFT + 0.02, -1, thick + 1), p.cyl(SHAFT + 0.02, 1.5, thick + 1, at(APART, 0, 0)), *U.T.pump_screws['oil'].thread(p, inv)]
        for x, y in U.rods:
            tool, ridge = stock._inner(p, 6, 1.0, -1.0, 11.0)
            cuts.append(p.move(tool, at(x, y, 0)))
            p.meta['ridge'] = ridge
    elif which == 'div':
        cuts = [p.cyl(SHAFT + 0.02, -1, thick + 1, at(x, 0, 0)) for x in (0, APART)] + _rod_holes(p, U, -1, thick + 1)
        cuts.append(p.cyl(7.0, -1, thick + 1, at(*WAY, 0)))
    else:
        cuts = [p.cyl(SHAFT + 0.02, -1, thick - 2.5, at(x, 0, 0)) for x in (0, APART)] + _rod_holes(p, U, -1, thick + 1)
        q = U.back()
        m = at(0, 0, REAR - U.long) @ np.linalg.inv(U.frame)
        body = p.join(body, q.shape(p, -9.0, 0.0, m))
        cuts += [p.cyl(7.0, -20.0, 1.0, m @ q.at), *q.joint.thread(p, m)]
    p.cut(body, *cuts)
    return p


def body(U, k) -> Part:
    """The housing of stage ``k``: 0 gives the pressure, the others draw from the sump and give into one hole that leads to the rear."""
    wide = U.stages[k][1]
    which = 'pressure' if k == 0 else 'suction'
    p = Part(f'oil_pump_{which}_body', 'wrought aluminium', 'loads', f'{wide:g} mm wide', title=f'housing of a {which} stage of the oil pump')
    inv = at(0, 0, -U.stages[k][0]) @ np.linalg.inv(U.frame)
    into = U.inlet(k)
    solid = p.join(p.prism(_outline(U), 0, wide), into.shape(p, -14.0, 0.0, inv))
    cuts = [p.cyl(TIP + 0.05, -1, wide + 1, at(x, 0, 0)) for x in (0, APART)]
    cuts += [p.cyl(into.r, -26.0, 1.0, inv @ into.at), *into.joint.thread(p, inv)]
    cuts += _rod_holes(p, U, -1, wide + 1)
    slot = p.box((APART / 2 - 4.0, WAY[0]), (9.0, 19.5), (6.0, wide - 6.0))
    if k:
        cuts += [slot, p.cyl(7.0, -1, wide + 1, at(*WAY, 0))]
    else:
        out = U.outlet()
        solid = p.join(solid, out.shape(p, -14.0, 0.0, inv))
        cuts += [slot, p.cyl(7.0, 6.0, wide - 6.0, at(*WAY, 0)), p.cyl(out.r, -16.0, 1.0, inv @ out.at), *out.joint.thread(p, inv)]
    p.cut(solid, *cuts)
    return p


def pieces(U) -> list:
    """(part, frame in the engine) of the pump, both shafts as they stand with the engine's at 0."""
    F = U.frame
    a = U.T.pumps['oil'][1]
    drive, second = F @ turn('Z', a), F @ at(APART, 0, 0) @ turn('Z', 180 - a + 180 + 360 / Z / 2)
    out = [(plate(U, 'front'), F), (plate(U, 'rear'), F @ at(0, 0, U.long - REAR)), (shaft(U, True), drive), (shaft(U, False), second)]
    for k, (z, w) in enumerate(U.stages):
        g = gear(U, w, 'pressure' if k == 0 else 'suction')
        out.append((body(U, k), F @ at(0, 0, z)))
        out += [(g, drive @ at(0, 0, z)), (g, second @ at(0, 0, z)), (key(), drive @ at(0, 0, z + w / 2)), (key(), second @ at(0, 0, z + w / 2))]
        if k < len(U.stages) - 1:
            out.append((plate(U, 'div'), F @ at(0, 0, z + w)))
    rod = stock.stud(6, 8.0, U.long - 9.0, 8.0, material='screw 12.9', name='oil_pump_stud', why='holds the pump together')
    nut = stock.nut(6)
    front = plate(U, 'front')
    for x, y in U.rods:
        f = F @ at(x, y, 9.0 - 1.0 + 0.0)
        spin = -stock.meshed(rod.meta['ridge'], 8.0, front.meta['ridge'], 1.0)
        out.append((rod, f @ turn('Z', spin)))
        out.append((nut, f @ at(0, 0, U.long - 8.0) @ turn('Z', spin + stock.meshed(rod.meta['ridge_nut'] - (U.long - 8.0), 0.0, nut.meta['ridge'], rod.meta['pitch_nut']))))
    return out
