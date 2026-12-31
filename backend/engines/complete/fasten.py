"""Screwed joints: one list of places from which the holes, the screws, the washers and the inserts of a joint all come, so that they cannot miss each other."""
from __future__ import annotations

from dataclasses import dataclass, field

from . import stock
from .mir import Part, at, turn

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
