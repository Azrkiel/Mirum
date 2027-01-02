"""The list of every part that is drawn: how many, of what, how heavy as drawn, how many blades, and whether Mirum designed it, sized it by a rule or only keeps its room. And what a real car has beside that."""
from __future__ import annotations

import re

from .deliver import group

# material by the first word that fits the name, then by the colour that the part is drawn in: (words, material, kg/m3)
NAMED = (
    (('traction battery',), 'lithium cells in liquid, drawn as a block', None), (('front motor', 'motor at the gearbox', 'inverter', 'generator on', 'switch box'), 'motor, generator or electronics, drawn as a block', None), (('high-voltage cable',), 'copper cables', None), (('radiator of the electric',), 'aluminium core, drawn as a block', None),
    (('relay', 'fuse ', 'board of'), 'bought unit, simplified', None), (('brake duct', 'brake line', 'fuel line', 'oil pipe', 'water pipe', 'filler', 'pipe from', 'pipe to', 'tail pipe'), 'tube, drawn full', None), (('open exhaust pipe',), 'titanium tube, drawn full', None), (('windscreen', 'side window'), 'glass', 2500),
    (('wing strut',), 'carbon fibre', 1550), (('bearing housing',), 'steel, cast', 7800), (('wing',), 'carbon fibre over a core, drawn full', None), (('grille',), 'plastic', 1100),
    (('tyre',), 'rubber with steel and aramid cords', None), (('rim',), 'carbon fibre', 1550), (('brake disc',), 'carbon ceramic', 2400), (('brake pad',), 'friction lining', 2800), (('caliper',), 'aluminium', 2800),
    (('piston ring', 'valve spring'), 'spring steel', 7850), (('piston-pin', 'link-pin', 'crankshaft', 'camshaft', 'wobble'), 'steel', 7850), (('piston-',), 'aluminium, forged', 2750), (('rod-',), 'titanium', 4430), (('valve ',), 'titanium', 4430),
    (('bore-',), 'aluminium liner, coated', 2750), (('injector', 'spark plug'), 'steel and ceramics', None), (('turbine housing',), 'cast steel', 7800), (('turbo shaft',), 'nickel alloy and aluminium', None),
    (('spring',), 'spring steel', 7850), (('damper',), 'aluminium and steel', None), (('bearing',), 'bearing steel', 7800), (('fuel tank',), 'rubber cell with foam, drawn as a block', None),
    (('battery', 'control unit', 'pump', 'starter', 'generator', 'drive of', 'actuators', 'climate', 'camera', 'screen'), 'bought unit, drawn as a block', None),
    (('radiator for', 'charge cooler,'), 'aluminium core, drawn as a block', None), (('seat', 'dash'), 'carbon fibre with lining, simplified', None), (('oil tank', 'silencer', 'catalyst', 'air filter'), 'sheet metal, drawn as a block', None),
    (('knot',), 'tape round the loom', None), (('loom', 'wire'), 'copper wires', None), (('skirt', 'wall under the nose'), 'rubber', 1200), (('half shaft', 'shaft along'), 'steel or carbon tube', None))
COLOURS = {'paint': ('carbon fibre, painted', 1550), 'carbon': ('carbon fibre', 1550), 'tub': ('carbon sandwich', None), 'steel': ('steel', 7850), 'metal': ('aluminium', 2750), 'cast': ('aluminium, cast', 2700), 'cover': ('magnesium, cast', 1800), 'titanium': ('titanium', 4430), 'hot': ('nickel alloy', 8200),
           'gold': ('titanium', 4430), 'glass': ('glass', 2500), 'lens': ('clear plastic', 1190), 'red': ('clear plastic', 1190), 'black': ('plastic or carbon', None), 'rubber': ('rubber', 1200), 'board': ('circuit board', 1850)}
DESIGNED = ('body', 'door', 'floor', 'wing', 'fin', 'strake', 'carbon tub', 'engine', 'wishbone', 'pushrod', 'track rod', 'spring', 'roll bar', 'nose flap', 'fan wheel', 'skirt', 'wall under the nose')
STAND_IN = ('seat', 'dash', 'screen', 'pedal', 'headlamp', 'tail lamp', 'camera', 'unit', 'pump', 'starter', 'generator', 'drive of', 'actuators', 'damper', 'silencer', 'catalyst', 'air filter', 'steering wheel', 'steering column')
MISSING = ('Bolts, nuts, screws, clips and rivets', 'Seals, gaskets and O-rings', 'Shell bearings of crankshaft and rods, and the ball joints of the suspension as parts of their own', 'Chain, sprockets and tensioner of the camshafts (their case is drawn and keeps their room)',
           'Rocker fingers, valve guides and seats, fuel rails and the high-pressure fuel pump', 'Oil and water channels inside block and heads', 'Shift forks, dog rings and the clutch springs', 'Hoses for brake cooling of the calipers, bleed screws and sensors',
           'Belts, airbags, linings, carpets, handles, locks and hinges', 'Wires inside each loom one by one, plugs, and the parts on the circuit boards of the control units', 'Glue, sealant, paint thickness and every fluid')


def blades(name: str) -> str:
    from .solids_inside import COOLER_BLADES, FAN_BLADES, VANES
    from .solids_power import TURBO_BLADES
    if name.startswith('fan wheel'):
        return str(FAN_BLADES)
    if name.startswith('fan ring'):
        return f'{VANES} fixed vanes'
    if name.startswith('radiator fan'):
        return str(COOLER_BLADES)
    return f'{TURBO_BLADES} on each of 2 wheels' if name.startswith('turbo shaft') else ''


def material(name: str, colour: str) -> tuple:
    """(what it is made of, kg/m3 or None where the drawing is too plain to weigh it)."""
    for words, what, heavy in NAMED:
        if any(w in name for w in words):
            return what, heavy
    if name.startswith(('roll hoop', 'rear frame')):
        return f'{COLOURS[colour][0]} tube, drawn full', None
    return COLOURS.get(colour, ('', None))


def how(name: str) -> str:
    if name.startswith(('traction battery', 'front motor', 'motor at the gearbox', 'inverter', 'generator on', 'switch box', 'radiator of the electric')):
        return 'sized'
    if 'fuse ' in name or 'relay' in name or name == 'windscreen':
        return 'sized'
    if name.startswith(('engine,', 'pipe ')) or not any(w in name for w in STAND_IN):
        return 'designed' if any(w in name for w in DESIGNED) else 'sized'
    return 'stand-in'


def kind(name: str) -> str:
    """The name without its number and side, so that equal parts are one line."""
    if name.startswith('fuse ') and ',' in name and name[5:6].isdigit():
        return 'fuse, ' + name.split(', ', 1)[1]
    name = re.sub(r'\b(front|rear) (left|right)\b', r'\1', name)
    name = re.sub(r',? (left|right)\b', '', name)
    name = re.sub(r'^grille, (\w+).*', r'bar of the grille, \1', name)
    name = re.sub(r', bank \d+|( |-)\d+[ab]?$', '', name)
    name = re.sub(r'^(engine, )?piston ring (\d) of piston.*', r'\1piston ring \2', name)
    name = re.sub(r'^(engine, (?:valve spring|valve|spark plug with coil|injector|rod|piston-pin|piston|bore|exhaust manifold|link-pin|inlet box with its pipes)) ?-?\d+[ab]?', r'\1', name)
    name = re.sub(r'^wiring loom \d+.*', 'branch of the wiring loom', name)
    name = re.sub(r'^knot of the loom.*', 'knot of the loom', name)
    return re.sub(r'^bearing of the shaft along the car,.*', 'bearing of the shaft along the car', name)


def rows(parts) -> list[dict]:
    """One line for each kind of part, in the order of the groups."""
    from .deliver import GROUPS
    lines = {}
    for name, shape, colour in parts:
        what, heavy = material(name, colour)
        key = (GROUPS.index(group(name, colour)), kind(name), what)
        line = lines.setdefault(key, {'count': 0, 'kg': 0.0 if heavy else None, 'name': name})
        line['count'] += 1
        if heavy:
            line['kg'] += abs(shape.Volume()) * 1e-9 * heavy
    return [{'group': GROUPS[g], 'part': part, 'count': q['count'], 'material': what, 'kg_together_as_drawn': '' if q['kg'] is None else round(q['kg'], 3 if q['kg'] < 1 else 1), 'blades': blades(q['name']), 'how': how(q['name'])} for (g, part, what), q in sorted(lines.items(), key=lambda r: r[0][:2])]


def text(listed: list[dict]) -> str:
    """The same as a page to read."""
    total = sum(r['count'] for r in listed)
    out = ['# Every part of the car', '', f'{total} parts of {len(listed)} kinds are drawn, each as a solid of its own in `car.step`. Weights are the drawn volume times the material; where a part is drawn as a plain block or a full bar there is none, and `weights.csv` has the weight that the car was reckoned with.', '',
           '**Designed**: its shape was searched or worked out part by part. **Sized**: a rule that fits real parts gives its size. **Stand-in**: a shape that keeps its room free.', '']
    for g in dict.fromkeys(r['group'] for r in listed):
        out += [f'## {g}', '', '| Part | Count | Material | kg, all together | Blades | How |', '|---|---|---|---|---|---|']
        out += [f'| {r["part"][0].upper() + r["part"][1:]} | {r["count"]} | {r["material"]} | {r["kg_together_as_drawn"]} | {r["blades"]} | {r["how"]} |' for r in listed if r['group'] == g] + ['']
    return '\n'.join([*out, '## What a real car has beside that', '', 'These are not drawn. Their weight is part of the weights that the car was reckoned with.', '', *(f'- {m}' for m in MISSING), ''])
