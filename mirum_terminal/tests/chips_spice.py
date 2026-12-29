"""The slowest way of a chip as transistors in ngspice, beside what Mirum works out from the factory's tables. Not part of the test run, because the simulator and the models are not there.

    python mirum_terminal/tests/chips_spice.py <pdk>/sky130A <chip.mir> [<another> ...]

Every cell on the way is its transistors, with the capacitances of its own metal as Magic reads them out of the drawing, at 1.8 V and 25 °C. The other inputs hold what lets the edge through. A wire is its resistance and capacitance, and the inputs beside the way
are capacitors. The way starts at the clock pin of a register, or at an input of the chip."""
import itertools
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2]))
from mirum_terminal.chips import chip, gates, library, speed  # noqa: E402
from mirum_terminal.chips.place import nets_of  # noqa: E402

VOLTS = 1.8


def sides(kind: str, pin: str, out: str, rises: bool, gives: bool) -> dict:
    """What the other inputs hold, so that this edge at ``pin`` gives that edge at ``out``."""
    pins = library.inputs(kind)
    f = library.formula(kind, out)
    for case in itertools.product((0, 1), repeat=len(pins)):
        if case[pins.index(pin)] != rises:
            continue
        before = [v ^ (p == pin) for p, v in zip(pins, case)]
        if f(list(case), 1) == gives and f(before, 1) != gives:
            return {p: v for p, v in zip(pins, case) if p != pin}
    raise AssertionError((kind, pin, out, rises, gives))


MAGIC = '''drc off
gds read %s
foreach c {%s} {
load sky130_fd_sc_hd__$c
flatten p_$c
load p_$c
extract all
ext2spice lvs
ext2spice cthresh 0
ext2spice rthresh infinite
ext2spice
}
quit -noprompt
'''


def drawn(it, kinds: list, pdk: Path) -> dict:
    """{kind: its .subckt with capacitances} out of the drawing of the chip."""
    with tempfile.TemporaryDirectory() as temp:
        (Path(temp) / 'chip.gds').write_bytes(it.data)
        (Path(temp) / 'go.tcl').write_text(MAGIC % ('chip.gds', ' '.join(kinds)))
        subprocess.run([shutil.which('magic'), '-dnull', '-noconsole', '-rcfile', str(pdk / 'libs.tech/magic/sky130A.magicrc'), 'go.tcl'], cwd=temp, capture_output=True, timeout=300, stdin=subprocess.DEVNULL,
                       env={**os.environ, 'PDK_ROOT': str(pdk.parent)})
        return {k: re.search(r'^\.subckt.*?^\.ends', (Path(temp) / f'p_{k}.spice').read_text(), re.S | re.M).group(0) for k in kinds}


def deck(it, pdk: Path) -> tuple:
    """(the deck, what Mirum says from the first pin to the last in ns)"""
    made, record = it.made, it.record
    users, clock = nets_of(made), record['clock'] and record['clock']['name']
    loads = speed.judge(record, made, it.grid, it.trees)['loads']
    whole = {net: {**m, 'whole': m['pf'] + sum(library.cell(made['cells'][c]['cell'])['speed']['typical']['pins'][p].get('pf', 0.0) for c, p in users[net] if c is not None and p in library.inputs(made['cells'][c]['cell']))}
             for net, m in loads.items()}
    at = speed.arrive(made, whole, 'typical', True, clock, 0.0)
    ends = [(max((v[0], e) for e, v in at[n].items()), n) for n in at if n not in made['ports'] or made['ports'][n] == 'output']
    ends = [(t, e, n) for (t, e), n in ends if not any(p == 'CLK' for _, p in users[n]) and not n.startswith('clock')]
    _, edge, net = max(ends)
    way = speed._way(at, net, made, edge)
    first = way[0]
    _, _, source, begins, _, more = at[first['net']][first['edge']][2]
    pin = at[first['net']][first['edge']][2][1]
    start, slope, _ = at[source][begins]
    slope = (slope ** 2 + (2.2 * more) ** 2) ** 0.5
    lines = [f'* {it.name}: the slowest way', f'.lib "{pdk}/libs.tech/ngspice/sky130.lib.spice" tt', '.temp 25', f'Vdd VPWR 0 {VOLTS}']
    up = begins == 'rise'
    full = slope / 0.6  # tables give 20 % to 80 % of a straight edge
    flop = made['cells'][first['cell']]['cell'].startswith('dfxtp')
    if flop:  # a tick that sets the register to the opposite, and then the one that counts
        new = first['edge'] == 'rise'
        lines += [f'Vin n0 0 PWL(0 0 2n 0 {2 + full}n {VOLTS} 5n {VOLTS} {5 + full}n 0 {10 - full / 2}n 0 {10 + full / 2}n {VOLTS})', f'Vd side_d 0 PWL(0 {0 if new else VOLTS} 6n {0 if new else VOLTS} 6.1n {VOLTS if new else 0})']
    else:
        lines += [f'Vin n0 0 PWL(0 {0 if up else VOLTS} {10 - full / 2}n {0 if up else VOLTS} {10 + full / 2}n {VOLTS if up else 0})']
    here, rising = 'n0', up
    cells = drawn(it, sorted({made['cells'][w['cell']]['cell'] for w in way}), pdk)
    for k, w in enumerate(way, 1):
        cell = made['cells'][w['cell']]
        kind = cell['cell']
        out = next(p for p in library.outputs(kind) if cell['pins'].get(p) == w['net'])
        gives = w['edge'] == 'rise'
        if k > 1:
            pin = next(p for p in library.inputs(kind) if cell['pins'][p] == way[k - 2]['net'])
            pin = at[w['net']][w['edge']][2][1]
        held = {'D': 'side_d'} if flop and k == 1 else {p: 'VPWR' if v else '0' for p, v in sides(kind, pin, out, rising, gives).items()}
        text = cells[kind].replace('\n+', ' ').split('\n')
        names = text[0].split()[2:]
        ties = {'VPWR': 'VPWR', 'VGND': '0', 'VPB': 'VPWR', 'VNB': '0', **held, pin: here, out: f'o{k}'}
        lines.append(f'X{k} ' + ' '.join(ties.get(n, f'nc{k}_{n}') for n in names) + f' {text[0].split()[1]}')
        # The wire behind it: half of its load on each side of a resistance that gives the delay of the wire.
        after = way[k]['cell'] if k < len(way) else None
        total = whole[w['net']]['whole'] - (library.cell(made['cells'][after]['cell'])['pins'][at[way[k]['net']][way[k]['edge']][2][1]].get('pf', 0.0) if after else 0.0)
        ns = way[k]['wire'] if after else 0.0
        far = max(total / 2, 1e-5)
        lines += [f'Ca{k} o{k} 0 {total / 2:.6f}p', f'R{k} o{k} n{k} {max(ns / far * 1e3, 0.01):.4f}', f'Cb{k} n{k} 0 {far:.6f}p']
        here, rising = f'n{k}', gives
    lines += list(cells.values())
    says = way[-1]['at'] - start
    last = f'o{len(way)}'
    lines += ['.options method=gear reltol=1e-4', f'.tran 2p {12 + 3 * says}n', f'.measure tran took trig v(n0) val={VOLTS / 2} td=8n {"rise" if up else "fall"}=1 targ v({last}) val={VOLTS / 2} td=9.5n {"rise" if rising else "fall"}=1', '.end']
    return '\n'.join(lines) + '\n', says, len(way)


def compare(pdk: Path, path: Path) -> tuple:
    it = chip.make(chip.load(path))
    text, says, cells = deck(it, pdk)
    with tempfile.TemporaryDirectory() as temp:
        (Path(temp) / 'way.cir').write_text(text)
        (Path(temp) / '.spiceinit').write_text('set ngbehavior=hsa\nset ng_nomodcheck\n')
        out = subprocess.run([shutil.which('ngspice'), '-b', 'way.cir'], cwd=temp, capture_output=True, text=True, timeout=600, env={**os.environ, 'HOME': temp})
    found = re.search(r'^took\s*=\s*([0-9.e+-]+)', out.stdout, re.M)
    return path.stem, cells, says, float(found.group(1)) * 1e9 if found else out.stdout[-800:] + out.stderr[-800:]


def main() -> int:
    pdk, bad = Path(sys.argv[1]).resolve(), 0
    with ThreadPoolExecutor(4) as pool:
        for name, cells, says, got in pool.map(lambda p: compare(pdk, Path(p)), sys.argv[2:]):
            off = abs(says / got - 1) if isinstance(got, float) else 9
            bad += off > 0.15
            print(f'{name}: {cells} cells, Mirum {says:.3f} ns, ngspice {got if isinstance(got, str) else f"{got:.3f} ns"}, {100 * (says / got - 1) if isinstance(got, float) else 0:+.1f} %', flush=True)
    print('all within 15 %' if not bad else f'{bad} are off by more than 15 %')
    return bool(bad)


if __name__ == '__main__':
    sys.exit(main())
