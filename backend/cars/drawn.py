"""An engine that somebody has drawn part by part, as the car's drawing sees it: the room it takes, in small cubes, and where its pipes end. Millimetres, in the engine's own frame: x across, y up, z along the shaft with the clutch at the larger end.

It comes with the engine's numbers, under ``drawn``; no such engine lies here."""
from __future__ import annotations

import base64
import zlib

import numpy as np

CELL = 12.0
# where a car's pipes meet it. 'gas' leaves the turbines, 'air' goes into the compressors, 'pressed' comes out of them, 'charge' goes to the cylinders, and a 'generator' may stand before each compressor
ENDS = ('gas left', 'gas right', 'air left', 'air right', 'pressed left', 'pressed right', 'charge 1', 'charge 2', 'generator left', 'generator right', 'water in', 'water out left', 'water out right', 'oil in', 'oil out', 'fuel', 'wires')


def touched(triangles, cell=CELL) -> np.ndarray:
    """The cubes that a surface runs through: n x 3 whole numbers."""
    t, found = np.asarray(triangles, float).reshape(-1, 3, 3), []
    while len(t):
        sides = np.linalg.norm(t - np.roll(t, -1, axis=1), axis=2)
        large = sides.max(1) > 0.8 * cell
        small = t[~large]
        found.append(np.unique(np.floor(np.concatenate([small.reshape(-1, 3), small.mean(1)]) / cell).astype(int), axis=0))
        w, i = t[large], sides[large].argmax(1)
        r = np.arange(len(w))
        a, b, c = w[r, i], w[r, (i + 1) % 3], w[r, (i + 2) % 3]
        m = (a + b) / 2
        t = np.concatenate([np.stack([a, m, c], 1), np.stack([m, b, c], 1)])
    return np.unique(np.concatenate(found), axis=0) if found else np.zeros((0, 3), int)


def packed(cubes, ends: dict, cell=CELL) -> dict:
    """What an engine's numbers keep of it. ``ends``: of each of ``ENDS`` the point and the way out of the engine."""
    missing = [k for k in ENDS if k not in ends]
    if missing:
        raise ValueError(f'The drawn engine does not say where these end: {", ".join(missing)}')
    low = cubes.min(0)
    whole = np.zeros(cubes.max(0) - low + 1, bool)
    whole[tuple((cubes - low).T)] = True
    return {'cell': cell, 'low': low.tolist(), 'count': list(whole.shape), 'cubes': base64.b64encode(zlib.compress(np.packbits(whole).tobytes(), 9)).decode(), 'ends': {k: [[round(float(q), 2) for q in p] for p in ends[k]] for k in ENDS}}


def middles(drawn: dict) -> np.ndarray:
    """The middle of every cube that it takes."""
    n = drawn['count']
    bits = np.unpackbits(np.frombuffer(zlib.decompress(base64.b64decode(drawn['cubes'])), np.uint8), count=int(np.prod(n)))
    return (np.argwhere(bits.reshape(n)) + np.array(drawn['low']) + 0.5) * drawn['cell']


class Placed:
    """The drawn engine where a car has it. ``turn`` and ``at``: from the engine's frame into the car's."""

    def __init__(self, drawn: dict, turn, at):
        turn, at = np.asarray(turn, float), np.asarray(at, float)
        self.cubes = middles(drawn) @ turn.T + at
        ends = {k: (turn @ np.array(p) + at, turn @ np.array(w)) for k, (p, w) in drawn['ends'].items()}
        if ends['gas left'][0][1] < ends['gas right'][0][1]:  # left in the engine's frame can be right in the car
            ends = {k.replace('left', '_').replace('right', 'left').replace('_', 'right'): q for k, q in ends.items()}
        self.ends = ends

    def end(self, name, off=0.0) -> np.ndarray:
        """Where a pipe starts, ``off`` mm outside of the engine."""
        p, w = self.ends[name]
        return p + w / np.linalg.norm(w) * off

    def take(self, room, grow=4.0):
        """Marks its room as taken, with a little air round it."""
        for step in np.array([(0, 0, 0), (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)], float) * (grow + CELL / 2):
            i = room.index(self.cubes + step)
            i = i[((i >= 0) & (i < room.count)).all(1)]
            room.full[tuple(i.T)] = True

    def ahead(self, x0, x1, slice_=60.0, air=14.0) -> list:
        """Boxes round what of it lies between two places along the car: (y, z) ranges, one above the other."""
        q = self.cubes[(self.cubes[:, 0] > x0) & (self.cubes[:, 0] < x1)]
        out = []
        for z in np.arange(q[:, 2].min() - 6, q[:, 2].max() + 6, slice_) if len(q) else ():
            s = q[(q[:, 2] >= z) & (q[:, 2] < z + slice_)]
            if len(s):
                out.append(((float(s[:, 1].min()) - air, float(s[:, 1].max()) + air), (float(z) - air, float(z) + slice_ + air)))
        return out


__all__ = ['ENDS', 'Placed', 'middles', 'packed', 'touched']
