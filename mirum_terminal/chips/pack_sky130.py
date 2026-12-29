"""Makes ``sky130_hd.json.xz`` from an installed SKY130 process kit: the cells that Mirum uses, with their shapes, pins, logic, speed and transistors.

    python -m mirum_terminal.chips.pack_sky130 <pdk>/sky130A mirum_terminal/chips/sky130_hd.json.xz

Nobody needs this to make a chip. It is here so that the packed file can be made again and compared. The cells are (c) The SkyWater PDK Authors, Apache License 2.0;
nothing in them is changed. Of several speed tables between the same two pins, which hold in different states of the other pins, the slowest value of each is kept.
"""
from __future__ import annotations

import hashlib
import json
import lzma
import re
import sys
from pathlib import Path

from . import gds

PREFIX = 'sky130_fd_sc_hd__'
CELLS = '''inv_1 inv_2 inv_4 inv_8 buf_1 buf_2 buf_4 buf_8 clkbuf_1 clkbuf_2 clkbuf_4 clkbuf_8 clkbuf_16 dlygate4sd3_1
nand2_1 nand2_2 nand3_1 nand4_1 nor2_1 nor2_2 nor3_1 nor4_1 and2_1 and3_1 and4_1 or2_1 or3_1 or4_1 nand2b_1 nor2b_1 and2b_1 or2b_1 nand3b_1 nor3b_1 and3b_1 or3b_1
xor2_1 xnor2_1 mux2_1 maj3_1 a21o_1 a21oi_1 a22o_1 a22oi_1 a31o_1 a31oi_1 a211o_1 a211oi_1 a21bo_1 a21boi_0 o21a_1 o21ai_1 o22a_1 o22ai_1 o31a_1 o31ai_1 o211a_1 o211ai_1
o21ba_1 o21bai_1 a2bb2o_1 o2bb2a_1 fa_1 ha_1 dfxtp_1 dfxtp_2 conb_1 tapvpwrvgnd_1 fill_1 fill_2 fill_4 fill_8 decap_3 decap_4 decap_6 decap_8 decap_12'''.split()
CORNERS = {'typical': 'tt_025C_1v80', 'slow': 'ss_100C_1v60', 'fast': 'ff_n40C_1v95'}
TABLES = ('cell_rise', 'cell_fall', 'rise_transition', 'fall_transition')
WORDS = re.compile(r'"[^"]*"|/\*.*?\*/|[A-Za-z0-9_.+\-\[\]!&|^*\'$]+|[{}():;,]|\\\n', re.S)


def liberty(text: str) -> list:
    """A library file as nested (kind, names, fields, groups)."""
    tokens = [t for t in WORDS.findall(text) if not t.startswith('/*') and t != '\\\n']
    at = 0

    def group():
        nonlocal at
        fields, inner = {}, []
        while tokens[at] != '}':
            name = tokens[at]
            if tokens[at + 1] == ':':
                end = at + 2
                while tokens[end] != ';':
                    end += 1
                fields[name] = ' '.join(tokens[at + 2:end]).strip('"')
                at = end + 1
            elif tokens[at + 1] == '(':
                end = tokens.index(')', at)
                names = [t.strip('"') for t in tokens[at + 2:end] if t != ',']
                at = end + 1
                if at < len(tokens) and tokens[at] == '{':
                    at += 1
                    inner.append((name, names, *group()))
                    at += 1
                else:
                    fields.setdefault(name, []).append(names) if name == 'values' else fields.__setitem__(name, names)
                    if tokens[at] == ';':
                        at += 1
            else:
                raise ValueError(tokens[at:at + 5])
        return fields, inner
    end = tokens.index('{')
    at = end + 1
    return group()


def _numbers(text: str) -> list:
    return [float(v) for v in re.split(r'[,\s]+', text.strip()) if v]


def _arcs(pin) -> list:
    """[{from, sense, tables}] into an output, with the slowest of the states."""
    out = {}
    for kind, _, fields, inner in pin[3]:
        if kind != 'timing' or fields.get('timing_type', 'combinational') not in ('combinational', 'rising_edge'):
            continue
        key = fields['related_pin'], fields.get('timing_sense', 'non_unate')
        tables = {k: f for k, _, f, _ in inner if k in TABLES}
        if len(tables) < 4:
            continue
        got = {k: {'in': _numbers(' '.join(f['index_1'])), 'load': _numbers(' '.join(f['index_2'])), 'ns': [_numbers(row) for row in f['values'][0]]} for k, f in tables.items()}
        if key in out:
            for k, t in out[key].items():
                assert t['in'] == got[k]['in'] and t['load'] == got[k]['load']
                t['ns'] = [[max(a, b) for a, b in zip(r, s)] for r, s in zip(t['ns'], got[k]['ns'])]
        else:
            out[key] = got
    return [{'from': a, 'sense': s, **t} for (a, s), t in out.items()]


def _energy(pin) -> float | None:
    """pJ that the cell itself uses when this pin goes up and down once, in the middle of its tables."""
    found = []
    for kind, _, fields, inner in pin[3]:
        if kind == 'internal_power' and fields.get('related_pin') not in ('VPWR', 'VGND', 'VPB', 'VNB'):
            both = []
            for k, _, f, _ in inner:
                if k in ('rise_power', 'fall_power') and 'values' in f:
                    rows = [_numbers(r) for r in f['values'][0]]
                    row = rows[len(rows) // 2] if len(rows) > 1 else rows[0]
                    both.append(row[len(row) // 2])
            if len(both) == 2:
                found.append(sum(both))
    return round(sum(found) / len(found), 7) if found else None


def _limits(pin) -> dict:
    """What an input of a register needs before and after the clock: {setup: {rise, fall}, hold: ...} as tables over the slope of the clock and that of the data."""
    out = {}
    for kind, _, fields, inner in pin[3]:
        name = {'setup_rising': 'setup', 'hold_rising': 'hold'}.get(fields.get('timing_type')) if kind == 'timing' else None
        if name:
            out[name] = {k.partition('_')[0]: {'clock': _numbers(' '.join(f['index_1'])), 'data': _numbers(' '.join(f['index_2'])), 'ns': [_numbers(r) for r in f['values'][0]]}
                         for k, _, f, _ in inner if k in ('rise_constraint', 'fall_constraint')}
    return out


def speeds(text: str, wanted: set) -> dict:
    fields, groups = liberty(text)
    out = {}
    for kind, names, own, inner in groups:
        if kind != 'cell' or names[0] not in wanted:
            continue
        pins = {}
        for g in inner:
            if g[0] != 'pin':
                continue
            f = g[2]
            pins[g[1][0]] = {'dir': f.get('direction'), **({'pf': float(f['capacitance'])} if 'capacitance' in f else {}), **({'most_pf': float(f['max_capacitance'])} if 'max_capacitance' in f else {}),
                             **({'is': f['function']} if 'function' in f else {}), **({'arcs': a} if (a := _arcs(g)) else {}), **({'needs': n} if (n := _limits(g)) else {}), **({'pj': e} if (e := _energy(g)) is not None else {})}
        ff = next(((g[1], g[2]) for g in inner if g[0] == 'ff'), None)
        out[names[0]] = {'pins': pins, 'leak_nw': float(own.get('cell_leakage_power', 0)), **({'ff': {'state': ff[0][0], 'next': ff[1]['next_state'], 'clock': ff[1]['clocked_on']}} if ff else {})}
    return out


def lef(text: str, wanted: set) -> dict:
    out = {}
    for block in re.findall(r'^MACRO (\S+)\n(.*?)^END \1$', text, re.S | re.M):
        name, body = block
        if name not in wanted:
            continue
        size = [round(float(v) * 1000) for v in re.search(r'SIZE\s+([\d.]+)\s+BY\s+([\d.]+)', body).groups()]
        rects = lambda part: [[layer, *(round(float(v) * 1000) for v in r)] for layer, there in re.findall(r'LAYER (\w+) ;(.*?)(?=LAYER|END|\Z)', part, re.S)
                              for r in re.findall(r'RECT\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)', there)]
        pins = {p: rects(there) for p, there in re.findall(r'^  PIN (\S+)\n(.*?)^  END \1$', body, re.S | re.M)}
        obs = re.search(r'^  OBS\n(.*?)^  END$', body, re.S | re.M)
        out[name] = {'size': size, 'pins': pins, 'obs': rects(obs[1]) if obs else []}
    return out


def pack(pdk: Path) -> dict:
    base, names = pdk / 'libs.ref' / 'sky130_fd_sc_hd', {PREFIX + c for c in CELLS}
    files = {'gds': base / 'gds/sky130_fd_sc_hd.gds', 'lef': base / 'lef/sky130_fd_sc_hd.lef', 'spice': base / 'spice/sky130_fd_sc_hd.spice', **{
        c: base / f'lib/sky130_fd_sc_hd__{n}.lib' for c, n in CORNERS.items()}}
    data = {k: p.read_bytes() for k, p in files.items()}
    drawn, frames = gds.read(data['gds'], names), lef(data['lef'].decode(), names)
    speed = {c: speeds(data[c].decode(), names) for c in CORNERS}
    circuits = {m[1]: m[0].strip() for m in re.finditer(r'^\.subckt (\S+).*?^\.ends.*?$', data['spice'].decode(), re.S | re.M | re.I)}
    cells = {}
    for c in CELLS:
        n = PREFIX + c
        frame, typical = frames[n], speed['typical'].get(n, {'pins': {}, 'leak_nw': 0.0})
        assert not drawn[n].places
        cells[c] = {
            'size': frame['size'], 'pins': {p: {'at': r, **{k: v for k, v in typical['pins'].get(p, {}).items() if k not in ('arcs', 'needs', 'pj')}} for p, r in frame['pins'].items()}, 'obs': frame['obs'],
            **({'ff': typical['ff']} if 'ff' in typical else {}),
            'shapes': [[layer, kind, [v for p in ps for v in p]] for layer, kind, ps in drawn[n].shapes], 'texts': [[a, b, *at, t] for a, b, at, t in drawn[n].texts],
            'spice': circuits.get(n, ''),
            'speed': {k: {'leak_nw': s[n]['leak_nw'], 'pins': {p: {i: v for i, v in q.items() if i in ('arcs', 'needs', 'pf', 'pj')} for p, q in s[n]['pins'].items()}} for k, s in speed.items() if n in s}}
    return {'process': 'sky130', 'library': 'sky130_fd_sc_hd', 'license': 'Apache-2.0', 'by': 'The SkyWater PDK Authors', 'from': {k: {'file': str(p.relative_to(pdk)), 'sha256': hashlib.sha256(data[k]).hexdigest()} for k, p in files.items()},
            'cells': cells}


def main() -> None:
    made = json.dumps(pack(Path(sys.argv[1])), separators=(',', ':'), sort_keys=True).encode()
    out = lzma.compress(made, preset=9 | lzma.PRESET_EXTREME)
    Path(sys.argv[2]).write_bytes(out)
    print(len(made), len(out), hashlib.sha256(out).hexdigest())


if __name__ == '__main__':
    main()
