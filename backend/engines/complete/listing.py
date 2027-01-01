"""The parts list of a drawn engine: how many of each kind, of what, how heavy, and what gave it its size."""
from __future__ import annotations

import csv
import re
from pathlib import Path

from . import stock

MADE = {'loads': 'sized by this engine\'s loads or flows', 'standard': 'standard size', 'stand-in': 'stand-in for a bought part', 'room': 'shaped by the parts round it, with usual walls'}
# their place and the parts that they join give these their form, and nothing here worked out what they carry
ROOM = re.compile(r'block|head_\d|oil_jet|counterweight_plug|thrust_washer|sump|rear_seal_carrier|.*gasket.*|valve_(seat|guide).*|collet|finger_shaft.*|cam_cap.*|gear_(stub|spacer).*|timing_.*|crank_gear|(fuel|oil)_pump_(gear|housing|cap|spring_plate|roller.*|'
                  r'tappet|front_plate|rear_plate|div_plate|second_shaft|shaft|stud)|pump_gear_washer|cam_cover_\d|fuel_rail_post|air_box_floor.*|throttle_(spindle|plate).*|slip_joint_ring|bellows.*|waste_gate_(body|valve|cap)|turbo_(bearing.*|heat_shield|oil_slinger|inner.*)'
                  r'|compressor_housing|turbine_housing|water_pump_(housing|cover)|water_(outlet|rail).*|oil_filter_.*|turbo_drain.*|coil_l.*|spring_sleeve')


def made(part) -> str:
    return 'room' if part.made == 'loads' and ROOM.fullmatch(part.name) else part.made


HEAD = ['group', 'part', 'name in the files', 'pieces', 'material', 'one weighs, kg', 'together, kg', 'how it was made', 'what gave its size, or what is left out']


def rows(tree, volume) -> list:
    """``volume``: mm3 of a part."""
    out: dict = {}
    titles = {label: group.title for label, group, _ in tree.items}
    for path, part, _ in tree.leaves():
        r = out.setdefault((path[0], part.name), [titles[path[0]], part.title, part.name, 0, stock.MATERIALS[part.material][2], volume(part) * stock.MATERIALS[part.material][0] * 1e-9, 0.0, MADE[made(part)], part.why])
        r[3] += 1
        r[6] = r[3] * r[5]
    return list(out.values())


def totals(table) -> dict:
    kinds = {r[2]: r[7] for r in table}
    made = {k: sum(v == k for v in kinds.values()) for k in MADE.values()}
    return {'kinds': len(kinds), 'pieces': sum(r[3] for r in table), 'kg': sum(r[6] for r in table), 'made': made, 'pieces_made': {k: sum(r[3] for r in table if r[7] == k) for k in MADE.values()}}


def write(table, folder: Path) -> dict:
    t = totals(table)
    with open(folder / 'parts-list.csv', 'w', encoding='utf-8', newline='') as handle:
        out = csv.writer(handle)
        out.writerow(HEAD)
        out.writerows([*r[:5], f'{r[5]:.5f}', f'{r[6]:.4f}', *r[7:]] for r in table)
    groups = list(dict.fromkeys(r[0] for r in table))
    lines = ['# Parts list', '', f'{t["pieces"]:,} pieces of {t["kinds"]} kinds, {t["kg"]:.1f} kg.', '', '| How the size came about | Kinds | Pieces |', '|---|---|---|', *[f'| {k} | {n} | {t["pieces_made"][k]:,} |' for k, n in t['made'].items()], '']
    for g in groups:
        mine = sorted((r for r in table if r[0] == g), key=lambda r: -r[6])
        lines += [f'## {g}', '', f'{sum(r[3] for r in mine):,} pieces, {sum(r[6] for r in mine):.2f} kg', '', '| Part | Pieces | Material | One, g | Together, kg | How | Why |', '|---|---|---|---|---|---|---|',
                  *[f'| {r[1]} | {r[3]} | {r[4]} | {r[5] * 1e3:.1f} | {r[6]:.3f} | {r[7]} | {r[8]} |' for r in mine], '']
    (folder / 'parts-list.md').write_text('\n'.join(lines), encoding='utf-8')
    return t
