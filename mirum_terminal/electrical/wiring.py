"""The page about the wiring of a device: a diagram, the wires, and the checks. One HTML file that needs no network and runs no script."""
from __future__ import annotations

from html import escape

from ..circuits.simulate import show
from . import wires
from .device import COLORS

STYLE = '''
:root { color-scheme: dark; --bg: #0b0f14; --panel: #111820; --line: #243040; --text: #dbe5ee; --dim: #94a4b4; --ok: #7ddc9a; --bad: #ff8a7a; --accent: #f2b56b; }
* { box-sizing: border-box; }
body { margin: 0; padding: 32px clamp(16px, 4vw, 56px) 64px; background: var(--bg); color: var(--text); font: 14px/1.55 ui-monospace, "Cascadia Mono", Consolas, Menlo, monospace; }
main { max-width: 1240px; margin: auto; }
h1 { margin: 0 0 4px; font-size: 22px; font-weight: 600; }
h2 { margin: 36px 0 10px; font-size: 14px; font-weight: 600; color: var(--accent); }
p { margin: 0; color: var(--dim); max-width: 90ch; }
a { color: inherit; }
.scroll { overflow-x: auto; }
svg { display: block; background: var(--panel); border: 1px solid var(--line); border-radius: 6px; }
svg text { font: 12px ui-monospace, "Cascadia Mono", Consolas, Menlo, monospace; fill: var(--text); }
svg .dim { fill: var(--dim); }
svg .name { font-weight: 600; font-size: 13px; }
table { border-collapse: collapse; min-width: 100%; }
th, td { padding: 6px 14px 6px 0; text-align: left; white-space: nowrap; border-bottom: 1px solid var(--line); font-variant-numeric: tabular-nums; }
th { font-weight: 400; color: var(--dim); }
td.n, th.n { text-align: right; }
.chip { display: inline-block; width: 26px; height: 10px; margin-right: 8px; border-radius: 5px; border: 1px solid #66788c; vertical-align: 0; }
ul { margin: 0; padding: 0; list-style: none; }
li { padding: 2px 0; }
li.ok::before { content: "ok  "; white-space: pre; color: var(--ok); }
li.bad::before { content: "no  "; white-space: pre; color: var(--bad); }
'''
PIN, PAD, BOX, LANE = 118, 26, 74, 32  # px between terminals, beside a part, high, between wires
WIDEST, TEXT = 1200, 105  # px of a page, and half of the words on a wire


def order(it) -> list:
    """The parts along the way of the current: a supply first, then what it reaches, one after the other."""
    left, out = list(it.parts.values()), []
    supplies = [p for p in left if p.kind in ('battery', 'supply')]
    queue = supplies[:1] or left[:1]
    while left:
        p = queue.pop(0) if queue else left[0]
        if p not in left:
            continue
        left.remove(p)
        out.append(p)
        near = [q for net, there in it.nets.items() if net != 'GND' and any(a == p.name for a, _ in there) for q, _ in there]
        queue += [it.parts[q] for q in near if it.parts[q] in left and it.parts[q] not in queue]
    return out


def diagram(it, listed: list) -> str:
    """Every part as a box with its terminals, and the wires on lines between them, each net in its own color. Many parts stand in two rows with the lines between."""
    joined = {t for there in it.nets.values() for t in there}
    parts = []
    for p in order(it):
        pins = [t for t in p.terminals if (p.name, t) in joined]
        parts.append((p, pins, max(len(pins) * PIN, 9 * max(len(p.name), min(len(p.title), 24)) + 24, 130)))
    rows, whole = [parts], sum(w + PAD for *_, w in parts)
    if whole > WIDEST:
        half, cut = 0.0, 0
        while cut < len(parts) - 1 and half + parts[cut][2] / 2 < whole / 2:
            half, cut = half + parts[cut][2] + PAD, cut + 1
        rows = [parts[:cut], parts[cut:]]
    spots, boxes, wide = {}, [], 0.0
    for n, row in enumerate(rows):
        x = 20.0
        while n and any(abs(sx - x - w * (k + 0.5) / len(pins) - sum(v + PAD for *_, v in row[:m])) < 9 for m, (_, pins, w) in enumerate(row) for k in range(len(pins)) for sx, _ in spots.values()):
            x += 5  # a line down and a line up never lie on each other
        for p, pins, w in row:
            for k, t in enumerate(pins):
                spots[f'{p.name}.{t}'] = x + w * (k + 0.5) / len(pins), n
            boxes.append((x, n, w, p, pins))
            x += w + PAD
        wide = max(wide, x)
    top = 30 + BOX
    taken: list = []  # what lies on each line already
    lanes = {}
    for r in listed:
        a, b = sorted((spots[r['from']][0], spots[r['to']][0]))
        middle = (a + b) / 2
        low, high = min(a, middle - TEXT) - 8, max(b, middle + TEXT) + 8
        wide = max(wide, high + 12)
        n = next((n for n, there in enumerate(taken) if all(high < c or d < low for c, d in there)), len(taken))
        taken[n:n + 1] = [[*(taken[n] if n < len(taken) else ()), (low, high)]]
        lanes[r['wire']] = top + 46 + n * LANE
    below = top + 46 + len(taken) * LANE + 14  # where the terminals of the second row are
    high = below + BOX + 24 if len(rows) > 1 else below
    out = [f'<svg width="{wide:.0f}" height="{high}" viewBox="0 0 {wide:.0f} {high}" role="img" aria-label="Wiring diagram of {escape(it.name)}">']
    line = lambda way, color: (f'<path d="{way}" stroke="#66788c" stroke-width="7" fill="none"/>' if color == 'black' else '') + f'<path d="{way}" stroke="{COLORS[color]}" stroke-width="5" fill="none"/>'
    for r in listed:  # the drops first, so that the lines lie over them
        out += [line(f'M{spots[end][0]:.1f} {below - 4 if spots[end][1] else top + 4} V{lanes[r["wire"]]}', r['color']) for end in (r['from'], r['to'])]
    out += [line(f'M{spots[r["from"]][0]:.1f} {lanes[r["wire"]]} H{spots[r["to"]][0]:.1f}', r['color']) for r in listed]
    for r in listed:
        y = lanes[r['wire']]
        ends = [spots[r[k]][0] for k in ('from', 'to')]
        out += [f'<circle cx="{v:.1f}" cy="{y}" r="5" fill="{COLORS[r["color"]]}" stroke="#dbe5ee"/>' for v in ends]
        out.append(f'<text x="{sum(ends) / 2:.1f}" y="{y - 7}" text-anchor="middle" stroke="#111820" stroke-width="4" paint-order="stroke">{escape(r["wire"])}  {r["size"]}  {r["cut_mm"]} mm</text>')
    for bx, n, w, p, pins in boxes:
        title = p.title if len(p.title) <= 24 else p.title[:23] + '…'
        y = below if n else 20
        out.append(f'<rect x="{bx:.0f}" y="{y}" width="{w:.0f}" height="{BOX}" rx="5" fill="#0b0f14" stroke="#66788c"/><text class="name" x="{bx + 12:.0f}" y="{y + (44 if n else 24)}">{escape(p.name)}</text>'
                   f'<text class="dim" x="{bx + 12:.0f}" y="{y + (62 if n else 42)}">{escape(title)}<title>{escape(p.title)}</title></text>')
        for t in pins:
            sx = spots[f'{p.name}.{t}'][0]
            out.append(f'<text x="{sx:.1f}" y="{y + (18 if n else BOX - 8)}" text-anchor="middle">{escape(t)}</text><rect x="{sx - 5:.1f}" y="{y - 14 if n else y + BOX}" width="10" height="14" fill="#c8a04a"/>')
    return ''.join([*out, '</svg>'])


def page(title: str, it, listed: list, checks: list) -> str:
    cell = lambda text, n=False: f'<td{" class=n" if n else ""}>{text}</td>'
    head = ''.join(f'<th{" class=n" if n else ""}>{t}</th>' for t, n in (('Wire', 0), ('From', 0), ('To', 0), ('Size', 0), ('Color', 0), ('Cut to', 1), ('Current', 1), ('Stands', 1), ('Loses', 1), ('Gets', 1)))
    body = ''.join('<tr>' + cell(escape(r['wire'])) + cell(escape(r['from'])) + cell(escape(r['to'])) + cell(r['size']) + cell(f'<span class="chip" style="background:{COLORS[r["color"]]}"></span>{r["color"]}')
                   + cell(f'{r["cut_mm"]} mm', 1) + cell(show(r['amps'], 'A'), 1) + cell(show(r['stands'], 'A'), 1) + cell(show(r['lost'], 'V'), 1) + cell(f'{r["warm"]:.0f} °C', 1) + '</tr>' for r in listed)
    where = ''.join(f'<tr>{cell(escape(p.name))}{cell(escape(p.title))}{cell(escape(p.where))}{cell(escape(", ".join(f"{a} {b}" for a, b in p.facts[:3])))}</tr>' for p in it.parts.values())
    said = ''.join(f'<li class="{"ok" if c["passed"] else "bad"}">{escape(c["name"])}</li>' for c in checks)
    link = lambda b: f' (<a href="{escape(b)}">source</a>)' if b else ''
    rests = ''.join(f'<li>{escape(a)}{link(b)}</li>' for a, b in wires.BASIS)
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{escape(title)} wiring | Mirum</title>'
            f'<style>{STYLE}</style></head><body><main><h1>{escape(title)}: wiring</h1><p>Each part with its terminals, and the wires between them. <a href="view.html">See them in 3D</a></p>'
            f'<h2>Diagram</h2><div class="scroll">{diagram(it, listed)}</div><h2>Wires to cut</h2><div class="scroll"><table><tr>{head}</tr>{body}</table></div>'
            f'<h2>Checks</h2><ul>{said}</ul><h2>Parts</h2><div class="scroll"><table><tr><th>Name</th><th>Is</th><th>In the assembly</th><th></th></tr>{where}</table></div>'
            f'<h2>What this rests on</h2><ul>{rests}</ul></main></body></html>\n')
