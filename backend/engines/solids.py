"""The moving parts and the bores as solids, each with its name, in one STEP file: crankshafts, rods, pistons with their pins, and liners, in the pose of a chosen angle.

They are the shapes that ``parts.py`` sizes, plain and without the details that a drawing adds (oil bores, ring grooves, fillets at the small end). Millimetres."""
from __future__ import annotations

from pathlib import Path

import cadquery as cq
import numpy as np

from .scene import pose

MM = 1e3


def _rod(a, b, radius):
    """A round bar from a to b."""
    way = np.subtract(b, a)
    return cq.Solid.makeCylinder(radius, float(np.linalg.norm(way)), cq.Vector(*map(float, a)), cq.Vector(*map(float, way)))


def _at(shape, origin, x, z):
    """A shape drawn round the origin, brought to its place; ``x`` and ``z`` say where its axes go."""
    return shape.moved(cq.Plane(origin=tuple(map(float, origin)), xDir=tuple(map(float, x)), normal=tuple(map(float, z))).location)


def piston(s):
    """Drawn with its pin in the origin, the crown towards +z, the pin along x."""
    r, wall = s['bore'] / 2 * 0.998, max(0.055 * s['bore'], 0.004) * MM
    r *= MM
    top, foot = s['height'] * MM, -(s['skirt'] - s['height']) * MM
    body = cq.Workplane('XY').workplane(offset=foot).circle(r).extrude(top - foot)
    body = body.cut(cq.Workplane('XY').workplane(offset=foot).circle(r - wall).extrude(top - foot - 1.4 * wall))
    hold = s['wrist'] * MM * 0.85
    boss = cq.Workplane('YZ').workplane(offset=-r * 0.72).circle(hold).extrude(r * 1.44).union(cq.Workplane('YZ').workplane(offset=-r * 0.72).center(0, (top - wall) / 2).rect(1.5 * hold, top - wall).extrude(r * 1.44))  # hangs from the crown
    gap = cq.Workplane('YZ').workplane(offset=-s['rod_width'] * MM * 0.55).rect(6 * hold, 2 * (top - 1.4 * wall)).extrude(s['rod_width'] * MM * 1.10)
    whole = body.union(boss.cut(gap)).cut(cq.Workplane('YZ').workplane(offset=-r * 1.1).circle(s['wrist'] * MM / 2).extrude(2.2 * r))
    sides = cq.Workplane('XY').workplane(offset=foot - 1).rect(4 * r, 1.24 * r).extrude(0.52 * (top - foot))
    lower = cq.Workplane('XY').workplane(offset=foot - 1).rect(4 * r, 4 * r).extrude(0.52 * (top - foot)).cut(sides.rotate((0, 0, 0), (0, 0, 1), 90))
    return whole.cut(lower).val()


def pin(s):
    length = s['bore'] * MM * 0.72
    return cq.Workplane('YZ').workplane(offset=-length / 2).circle(s['wrist'] * MM / 2).circle(s['wrist'] * MM * 0.30).extrude(length).val()


def rod(s):
    """Big end in the origin, small end up at +z, both bores along x."""
    w, L = s['rod_width'] * MM, s['rod'] * MM
    big, small, area = s['pin'] * MM, s['wrist'] * MM, s['shank'] * 1e6
    flange = max((area / 1.6) ** 0.5, 3.0)  # an I beam: flanges as wide as high in all, a web between
    high = min(1.9 * flange, 0.9 * big)
    beam = cq.Workplane('XY').workplane(offset=big * 0.55).rect(min(w, 1.05 * flange), high).extrude(L - 0.55 * big - 0.55 * small)
    body = cq.Workplane('YZ').workplane(offset=-w / 2).circle(big * 0.70).extrude(w).union(cq.Workplane('YZ').workplane(offset=-w / 2).center(0, L).circle(small * 0.82).extrude(w)).union(beam)
    return body.cut(cq.Workplane('YZ').workplane(offset=-w).circle(big / 2).extrude(2 * w)).cut(cq.Workplane('YZ').workplane(offset=-w).center(0, L).circle(small / 2).extrude(2 * w)).val()


def crankshaft(there: dict, shaft: dict, turned: float):
    """One shaft with its webs and counterweights, or the slanted plate of a ring."""
    s = there['size']
    if there['kind'] == 'ring':
        lean, a = np.arctan2(s['stroke'] / 2, s['ring']), np.radians(turned)
        n = np.array([-np.sin(a) * np.sin(lean), -np.cos(a) * np.sin(lean), np.cos(lean)])
        plate = _rod(-n * s['web'] / 2 * MM, n * s['web'] / 2 * MM, s['ring'] * 1.04 * MM)
        return plate.fuse(_rod((0, 0, -s['stroke'] * 1.4 * MM), (0, 0, s['stroke'] * 1.4 * MM), s['main'] / 2 * MM)).clean()
    zs, half = [t['z'] for t in shaft['throws']], s['pin_width'] / 2 + s['web']
    ends = [zs[0] - half - s['main_width'], *((a + b) / 2 for a, b in zip(zs, zs[1:])), zs[-1] + half + s['main_width']]
    O, bits = np.array([shaft['x'], shaft['y']]), []
    for k, t in enumerate(shaft['throws']):
        a = np.radians(turned + t['at'])
        out = np.array([np.sin(a) * shaft['turns'], np.cos(a) * shaft['up']])
        at = O + out * s['stroke'] / 2
        bits.append(_rod((*at * MM, (t['z'] - half) * MM), (*at * MM, (t['z'] + half) * MM), s['pin'] / 2 * MM))
        for z0, z1 in ((ends[k], t['z'] - half), (t['z'] + half, ends[k + 1])):
            if z1 - z0 > 1e-5:
                bits.append(_rod((*O * MM, z0 * MM), (*O * MM, z1 * MM), s['main'] / 2 * MM))
        for low in (t['z'] - half, t['z'] + s['pin_width'] / 2):
            web, reach = s['web'] * MM, (s['stroke'] / 2 + 0.6 * s['pin']) * MM
            cheek = cq.Workplane('XY').moveTo(0, reach / 2).rect(1.24 * s['pin'] * MM, reach).extrude(web)
            heavy = cq.Workplane('XY').circle(s['swing'] * MM).extrude(web).cut(cq.Workplane('XY').moveTo(0, 2 * s['swing'] * MM).rect(4 * s['swing'] * MM, 4 * s['swing'] * MM).extrude(web))
            side = np.array([out[1], -out[0]])
            bits.append(_at(cheek.union(heavy).val(), (*O * MM, low * MM), (*side, 0), (0, 0, 1)))
    return bits[0].fuse(*bits[1:]).clean()


def build(there: dict, turned: float = 0.0) -> list[tuple[str, cq.Shape]]:
    """(name, solid) of every part when the first shaft has turned ``turned`` degrees."""
    s, out = there['size'], []
    for n, shaft in enumerate(there['shafts']):
        ahead = 0.0 if there['kind'] != 'opposed' else (s['lead'] / 2 if n == 0 else -s['lead'] / 2)
        out.append((f'crankshaft-{n + 1}' if len(there['shafts']) > 1 else 'crankshaft' if there['kind'] != 'ring' else 'wobble-plate', crankshaft(there, shaft, turned + ahead)))
    a_piston, a_pin, a_rod = piston(s), pin(s), rod(s)
    each = 2 if there['kind'] == 'opposed' else 1
    for n, p in enumerate(pose(there, turned)):
        across = (0, 0, 1) if there['kind'] != 'ring' else (1, 0, 0)
        big, small = np.array(p['big']) * MM, np.array(p['small']) * MM
        number = f'{n // each + 1}' + ('' if each == 1 else 'ab'[n % 2])
        out.append((f'rod-{number}', _at(a_rod, big, across, small - big)))
        out.append((f'piston-{number}', _at(a_piston, small, across, p['along'])))
        out.append((f'piston-pin-{number}', _at(a_pin, small, across, p['along'])))
        if n % each == 0:
            deck = small + np.array(p['along']) * (s['height'] + p['way'] + s['clear']) * MM
            long = (s['clear'] + s['stroke'] + s['skirt'] * 0.8) * MM if each == 1 else (s['clear'] + 2 * s['stroke'] + s['skirt']) * MM
            if each == 2:
                deck = deck + np.array(p['along']) * (s['stroke'] + s['skirt'] / 2) * MM
            tube = cq.Workplane('XY').circle(s['barrel'] / 2 * MM).circle(s['bore'] / 2 * MM).extrude(-long).val()
            out.append((f'bore-{n // each + 1}', _at(tube, deck, across, p['along'])))
    return out


def checks(there: dict, made: list) -> list[dict]:
    """Every part is one whole solid; and round the turn, no piston, rod or shaft of the first row runs into another."""
    bad = [name for name, x in made if not x.isValid() or len(x.Solids()) != 1]
    out = [{'name': f'Each of {len(made)} parts is one whole solid', 'passed': not bad, 'says': ', '.join(bad[:4])}]
    worst, where = 0.0, ''
    row = [c for c in there['cylinders'] if there['kind'] == 'ring' or abs(c['z'] - there['cylinders'][0]['z']) < 1e-9 and c['shaft'] == 0]
    first = [{**shaft, 'throws': shaft['throws'][:1]} for shaft in (there['shafts'] if there['kind'] == 'opposed' else there['shafts'][:1])]
    part = {**there, 'cylinders': row[:4], 'shafts': first}
    for turned in (0, 55, 125, 180, 235, 305):
        moving = [(n, x) for n, x in build(part, float(turned)) if not n.startswith(('bore', 'piston-pin'))]
        for i, (a, x) in enumerate(moving):
            for b, y in moving[i + 1:]:
                if there['kind'] == 'ring' and ('rod' in a + b and 'plate' in a + b):
                    continue  # the ball joints between rods and plate are not drawn
                one, two = x.BoundingBox(), y.BoundingBox()
                if any(getattr(one, f'{k}min') > getattr(two, f'{k}max') or getattr(two, f'{k}min') > getattr(one, f'{k}max') for k in 'xyz'):
                    continue
                shared = x.intersect(y).Volume()
                if shared > worst:
                    worst, where = shared, f'{a} and {b} at {turned} degrees share {shared:.0f} mm3'
    out.append({'name': 'Pistons, rods and shaft pass each other all round a turn', 'passed': worst < 1.0, 'says': where if worst >= 1.0 else ''})
    return out


def write(there: dict, path: Path, turned: float = 20.0) -> tuple[list, list[dict]]:
    """Saves the assembly; returns its parts and the checks."""
    made = build(there, turned)
    whole = cq.Assembly(name='engine')
    for name, shape in made:
        whole.add(shape, name=name)
    whole.export(str(path))
    return made, checks(there, made)
