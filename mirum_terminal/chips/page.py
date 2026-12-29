"""The page of a finished chip: every layer to look into, the checks, the slowest way and a test as a diagram. One HTML file that needs no network."""
from __future__ import annotations

import json
from collections import Counter
from html import escape
from pathlib import Path

from ..circuits.simulate import show
from . import gds, layout, library, place
from .library import PREFIX
from .meaning import Machine

# (name, its shapes in the file, color, whether it is drawn at first), from the silicon up
LAYERS = (('well', (64, 20), '#1d3a4a', True), ('silicon', (65, 20), '#3f9f5b', True), ('tie', (65, 44), '#7fb069', True), ('gate', (66, 20), '#d1495b', True), ('contact', (66, 44), '#e8e8e8', False),
          ('local', (67, 20), '#8f7ad6', True), ('to metal 1', (67, 44), '#ffffff', False), ('metal 1', (68, 20), '#3d8bfd', True), ('to metal 2', (68, 44), '#cfe2ff', True),
          ('metal 2', (69, 20), '#e08bd0', True), ('to metal 3', (69, 44), '#ffd6f5', True), ('metal 3', (70, 20), '#39c5bb', True), ('to metal 4', (70, 44), '#c9fffa', True), ('metal 4', (71, 20), '#f2b56b', True))
MOST_TICKS, MOST_LINES = 64, 24


def page(it) -> str:
    template = Path(__file__).with_name('chip.html').read_text(encoding='utf-8')
    data = json.dumps(_data(it), separators=(',', ':')).replace('<', '\\u003c')
    title = it.name.replace('_', ' ').capitalize()
    return template.replace('@TITLE@', escape(title)).replace('@BODY@', _body(it)).replace('@DATA@', data)


def _data(it) -> dict:
    cells = gds.read(it.data)
    top, wanted = cells[it.name], {key: k for k, (_, key, *_) in enumerate(LAYERS)}
    kinds = sorted({p[0] for p in top.places})
    shapes = {}
    for kind in kinds:
        by: dict = {}
        for layer, t, ps in cells[kind].shapes:
            if (layer, t) in wanted:
                by.setdefault(wanted[layer, t], []).append([v for p in ps for v in p])
        shapes[kind] = by
    nets, wires = [], []
    for net in sorted(it.trees):
        nets.append(net)
        for layer, t, *box in layout.net_shapes(it.grid, it.trees[net], it.ports):
            if (layer, t) in wanted:
                wires.append([wanted[layer, t], len(nets) - 1, *box])
    supply = [[wanted[s[:2]], *s[2:]] for s in layout.supply_shapes(it.grid) if s[:2] in wanted]
    names = {(row, (site + place.MARGIN) * library.SITE): n for n, (row, site) in it.floor.cells.items()}
    placed = [[kinds.index(k), x, y, int(m), names.get(((y - library.ROW if m else y) // library.ROW, x), '')] for k, (x, y), m, _ in top.places]
    drives = {c['pins'][p]: n for n, c in it.made['cells'].items() for p in library.outputs(c['cell']) if p in c['pins']}
    return {'layers': [[n, c, on] for n, _, c, on in LAYERS], 'kinds': [[k.removeprefix(PREFIX), library.cell(k.removeprefix(PREFIX))['size'][0], shapes[k]] for k in kinds], 'places': placed, 'nets': nets,
            'from': [drives.get(n, '') for n in nets], 'wires': wires, 'supply': supply, 'ports': [[p, *layout.port_box(it.grid, at), at[0]] for p, at in it.ports.items()],
            'size': [it.grid.nx * library.SITE, it.floor.rows * library.ROW], 'row': library.ROW, 'way': [w['net'] for w in it.speed['way']]}


def _table(head: list, rows: list) -> str:
    cell = lambda t, tag='td', n=False: f'<{tag}{" class=n" if n else ""}>{t}</{tag}>'
    right = [h.startswith('>') for h in head]
    return ('<div class="scroll"><table><tr>' + ''.join(cell(h.lstrip('>'), 'th', r) for h, r in zip(head, right)) + '</tr>' + ''.join(
        '<tr>' + ''.join(cell(escape(str(v)), 'td', r) for v, r in zip(row, right)) + '</tr>' for row in rows) + '</table></div>')


def _body(it) -> str:
    said = ''.join(f'<li class="{"ok" if c["passed"] else "bad"}">{escape(c["name"])}</li>' for c in it.checks)
    facts = ''.join(f'<div><dt>{escape(a)}</dt><dd>{escape(b)}</dd></div>' for a, b in it.facts)
    kinds = Counter(c['cell'] for c in it.made['cells'].values())
    way = [(w['cell'], w['is'], w['net'], 'up' if w['edge'] == 'rise' else 'down', show(w['wire'] * 1e-9, 's'), show(w['ns'] * 1e-9, 's'), show(w['at'] * 1e-9, 's')) for w in it.speed['way']]
    out = [f'<h2>Checks</h2><ul>{said}</ul>', f'<h2>Facts</h2><dl>{facts}</dl>']
    out += [f'<h2>Test {escape(t["name"].replace("_", " "))}</h2>{_waves(it.record, t)}' for t in it.record['tests'][:3]]
    if way:
        out.append('<h2>The slowest way</h2><p>Each cell on it, with what the wire and the cell take. <button id="way">Show it in the layout</button></p>' + _table(['Cell', 'Is', 'Its output', 'Goes', '>Wire', '>Cell', '>There after'], way))
    out.append('<h2>Cells</h2>' + _table(['Cell', '>How many', '>Wide'], [(k, n, f'{library.cell(k)["size"][0] / 1000:.2f} um') for k, n in kinds.most_common()]))
    out.append('<h2>Good to know</h2>' + ''.join(f'<p>{escape(n)}</p>' for n in it.notes))
    return ''.join(out)


def _waves(record: dict, test: dict) -> str:
    """What the inputs, registers and outputs do during a test."""
    m = Machine(record)
    names = [n for n in [*record['inputs'], *record['registers'], *record['outputs']] if n != 'reset']
    names = list(dict.fromkeys(names))[:MOST_LINES]
    seen: list = []

    def note():
        if len(seen) < MOST_TICKS:
            seen.append([m.value(n) for n in names])
    for kind, *said in test['steps']:
        if kind == 'put':
            m.put(**{said[0]: said[1]})
        elif kind == 'step':
            for _ in range(said[0]):
                note()
                m.step()
        elif kind == 'reset':
            m.registers = {n: r['start'] for n, r in record['registers'].items()}
            m.known.clear()
    note()
    bits = {**record['inputs'], **{n: r['bits'] for n, r in record['registers'].items()}, **{n: o['bits'] for n, o in record['outputs'].items()}}
    each, high, left = max(14, min(72, 960 // len(seen))), 26, 130
    wide = left + each * len(seen) + 10
    out = [f'<div class="scroll"><svg width="{wide}" height="{high * len(names) + 24}" role="img" aria-label="The values during the test">']
    for k in range(0, len(seen), max(1, len(seen) // 16)):
        x = left + each * k
        out.append(f'<path d="M{x} 16 V{high * len(names) + 20}" stroke="#243040"/><text x="{x + 2}" y="12" class="dim">{k}</text>')
    for r, n in enumerate(names):
        y = 20 + high * r
        out.append(f'<text x="8" y="{y + 16}">{escape(n)}</text>')
        if bits[n] == 1:
            way = ' '.join(f'{"M" if k == 0 else "L"}{left + each * k} {y + (4 if v[r] else 19)} L{left + each * (k + 1)} {y + (4 if v[r] else 19)}' for k, v in enumerate(seen))
            out.append(f'<path d="{way}" stroke="#7ddc9a" stroke-width="1.6" fill="none"/>')
            continue
        k = 0
        while k < len(seen):
            e = k
            while e < len(seen) and seen[e][r] == seen[k][r]:
                e += 1
            a, b = left + each * k, left + each * e
            text = f'{seen[k][r]:x}'
            out.append(f'<path d="M{a} {y + 11.5} l3 -7.5 H{b - 3} l3 7.5 l-3 7.5 H{a + 3} z" stroke="#6aa9ff" fill="#142235"/>')
            if b - a > 8 * len(text) + 6:
                out.append(f'<text x="{(a + b) / 2}" y="{y + 16}" text-anchor="middle">{text}</text>')
            k = e
    more = sum(s[1] for s in test['steps'] if s[0] == 'step') + 1 - len(seen)
    return ''.join([*out, '</svg></div>']) + (f'<p>The first {len(seen)} ticks. Values with several bits are in hexadecimal.</p>' if more > 0 else '<p>One column for each tick of the clock. Values with several bits are in hexadecimal.</p>')


