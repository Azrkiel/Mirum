"""Screwed joints: one list of places from which the holes, the screws, the washers and the inserts of a joint all come, so that they cannot miss each other."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import stock
from .mir import Part, at, hull, turn

LENGTHS = (8, 10, 12, 14, 16, 18, 20, 22, 25, 28, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 90, 100, 110, 120)
_made: dict = {}


def once(make, *args, **more):
    """Standard parts are drawn once each."""
    key = make.__name__, args, tuple(sorted(more.items()))
    if key not in _made:
        _made[key] = make(*args, **more)
    return _made[key]


@dataclass
class Joint:
    """``places``: frames on the parting face, Z out of the part with the thread towards the screw's head. ``grip``: from there to under the head."""
    name: str
    d: float
    grip: float
    places: list
    engage: float = 0.0  # length of the thread in the lower part; 2 d with an insert in light metal, 1.2 d in steel
    head: str = 'flange'  # flange or cap
    insert: bool = True  # False: a thread cut in the part itself
    material: str | None = None
    washer: bool = False
    fine: float | None = None
    lower: str = ''  # what holds the thread
    upper: str = ''
    room: float = 60.0  # mm of straight room over the head for the tool
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        self.engage = self.engage or round((1.6 if self.insert else 1.2) * self.d, 1)
        want = self.grip + self.engage - (0.5 if self.insert else 0) + (stock.WASHER[self.d][2] if self.washer else 0)
        self.long = max((x for x in LENGTHS if x <= want + 1.0), default=LENGTHS[0])
        if self.long < self.grip + 0.8 * self.d:
            self.long = min(x for x in LENGTHS if x >= self.grip + 0.8 * self.d)

    # ---------------------------------------------------------------- holes
    def thread(self, p: Part, m=None) -> list:
        """What the lower part loses."""
        out = []
        for f in self.places:
            f = f if m is None else m @ f
            if self.insert:
                out.append(p.cyl(stock.insert_hole(self.d), -self.engage - 0.5, 1.0, f))
                deep = self.long - self.grip + 1.5
                if deep > self.engage + 0.5:
                    out.append(p.cyl(self.d / 2 + 0.1, -deep, -self.engage + 0.5, f))
            else:
                tool, ridge = stock._inner(p, self.d, stock.pitch(self.d, self.fine), -self.long + self.grip - 1.0, self.long - self.grip + 1.0)
                self.extra['ridge'] = ridge
                out.append(p.move(tool, f))
        return out

    def through(self, p: Part, m=None, low=-1.0, high=None, seat=0.0) -> list:
        """Clearance holes; ``seat`` > 0 also cuts a flat of that height over the head's place."""
        out = []
        for f in self.places:
            f = f if m is None else m @ f
            out.append(p.cyl(stock.HOLE[self.d] / 2, low, self.grip + 1.0 if high is None else high, f))
            if seat:
                out.append(p.cyl(self.reach() + 0.6, self.grip, self.grip + seat, f))
        return out

    def reach(self) -> float:
        """Radius of the head, or of its washer."""
        return max(self.screw().meta['head'][0], stock.WASHER[self.d][1] / 2 if self.washer else 0)

    # ---------------------------------------------------------------- parts
    def screw(self) -> Part:
        make = stock.flange_screw if self.head == 'flange' else stock.cap_screw
        more = {'material': self.material} if self.material else {}
        if self.fine:
            more['fine'] = self.fine
        return once(make, self.d, self.long, **more)

    def pieces(self) -> list:
        """(part, frame) of every screw, washer and insert."""
        screw, out = self.screw(), []
        thick = stock.WASHER[self.d][2] if self.washer else 0.0
        pt = screw.meta['pitch']
        for f in self.places:
            if self.insert:
                nut = once(stock.insert, self.d, self.engage, **({'fine': self.fine} if self.fine else {}))
                out.append((nut, f @ at(0, 0, -0.25) @ turn('Z', stock.meshed(screw.meta['ridge'], self.grip + thick + 0.25, nut.meta['ridge'], pt))))
                out.append((screw, f @ at(0, 0, self.grip + thick)))
            else:  # the thread stands in the part, so the screw turns to meet it
                out.append((screw, f @ at(0, 0, self.grip + thick) @ turn('Z', -stock.meshed(screw.meta['ridge'], self.grip + thick, self.extra['ridge'], pt))))
            if thick:
                out.append((once(stock.washer, self.d), f @ at(0, 0, self.grip)))
        return out


class Port:
    """The end of a pipe that is held to a part by a flange with two M5 screws and an O-ring. ``at``: frame on the part's face, Z out of it; the screws stand along its X."""

    THICK = 6.0

    def __init__(self, frame, r, name, turned=0.0):
        self.at, self.r, self.name = frame @ turn('Z', turned), r, name
        self.off = r + 7.5
        self.joint = Joint(name + ' screw', 5, self.THICK, [self.at @ at(s * self.off, 0, 0) for s in (-1, 1)], head='cap', engage=8.0, upper=name)

    def shape(self, p, low, high, m=None, grow=0.0):
        """The outline of the flange from ``low`` to ``high``."""
        f = self.at if m is None else m @ self.at
        return p.prism(hull([(0, 0, self.r + 4.2 + grow), (self.off, 0, 5.0 + grow), (-self.off, 0, 5.0 + grow)]), low, high, f)

    def ring(self) -> tuple:
        o = once(stock.o_ring, 2 * (self.r + 1.2), 1.78)
        return o, self.at @ at(0, 0, 0.03)

    def flange(self, p, m=None) -> tuple:
        """What a pipe gets and loses at this end: (solids, tools)."""
        f = self.at if m is None else m @ self.at
        out = [self.shape(p, 0.0, self.THICK, m)]
        cuts = [p.tube(self.r + 3.6, self.r + 1.15, -1.0, 1.45, f)] + self.joint.through(p, m)
        return out, cuts


def tube(name, material, ends, way, radius, hole, bend, title, why='', made='loads') -> Part:
    """A pipe through ``way`` with a flange at each of ``ends`` (a Port for the first point, one for the last, or None)."""
    p = Part(name, material, made, why or f'tube {2 * radius:g} x {radius - hole:g} mm', title=title)
    pts = [np.asarray(q, float) for q in way]
    solids, cuts = [p.pipe(pts, bend, radius)], []
    first, last = pts[0] - pts[1], pts[-1] - pts[-2]
    inner = [pts[0] + first / np.linalg.norm(first) * 0.5, *pts[1:-1], pts[-1] + last / np.linalg.norm(last) * 0.5]
    for e in ends:
        if e is not None:
            a, b = e.flange(p)
            solids += a
            cuts += b
    body = p.join(solids[0], *solids[1:])
    p.cut(body, p.pipe(inner, bend, hole), *cuts)
    return p
