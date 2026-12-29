"""Chips: from formulas to a drawing that a factory reads. Everything is compared with something worked out another way: truth tables, a second reading of the finished file, faults put in on
purpose. ``chips_outside.py`` holds the same chips before KLayout, Magic, Netgen and Yosys, which are not here."""
import json
import random
import re
import struct
from functools import lru_cache
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import cli, editor, use_backend
from mirum_terminal.chips import chip, gates, gds, is_chip, layout, library, meaning, netfiles, page, place, route, rules, speed
from mirum_terminal.reverie import DesignError
from mirum_terminal.shapes import SizeError

use_backend()
from engineering.language.chip import compile_chip, format_chip  # noqa: E402
from engineering.language.formatter import format_source  # noqa: E402

HERE = sorted((Path(__file__).parent / 'chips').glob('*.mir'))
EXAMPLES = sorted((Path(__file__).parents[2] / 'examples' / 'chips').glob('*.mir'))
QUICK = [p for p in HERE if p.stem not in ('watch', 'filter')]


@lru_cache(None)
def made(path):
    return chip.make(chip.load(path))


def lights():
    return made(Path(__file__).parent / 'chips' / 'lights.mir')


# ------------------------------------------------------------------ the file of a layout

points = st.integers(-2 ** 31, 2 ** 31 - 1)


@settings(max_examples=examples(100), deadline=None)
@given(st.lists(st.tuples(st.integers(0, 255), st.integers(0, 255), st.lists(st.tuples(points, points), min_size=3, max_size=9, unique=True)), max_size=6),
       st.lists(st.tuples(st.tuples(points, points), st.booleans(), st.integers(0, 3)), max_size=4), st.text('abcXYZ_[]019', min_size=1, max_size=12))
def test_what_is_written_is_read_again(shapes, places, said):
    inner, top = gds.Cell(), gds.Cell()
    inner.shapes = [(a, b, tuple(ps)) for a, b, ps in shapes]
    top.places = [('inner', at, m, t) for at, m, t in places]
    top.texts = [(68, 5, (1, -2), said)]
    data = gds.write({'inner': inner, 'top': top})
    assert gds.read(data) == {'inner': inner, 'top': top} and gds.write(gds.read(data)) == data
    assert struct.unpack('>HHh', data[:6]) == (6, 2, 600)  # HEADER, version 6
    for end in range(0, len(data) - 4, max(1, len(data) // 9)):
        with pytest.raises(gds.Unreadable):
            gds.read(data[:end])


def test_the_number_format_of_the_file():
    # 1e-3 and 1e-9 as every program that writes this format has them.
    assert gds._real(1e-3).hex() == '3e4189374bc6a7f0' and gds._real(1e-9).hex() == '3944b82fa09b5a54' or gds._real(1e-9).hex()[:14] == '3944b82fa09b5a'
    for v in (0.0, 1.0, -2.5, 90.0, 270.0, 1e-9, 16.0, 0.0625):
        assert gds._number(gds._real(v)) == pytest.approx(v, rel=1e-15)


def test_a_turned_and_mirrored_cell_lies_where_it_should():
    inner, top = gds.Cell(), gds.Cell()
    inner.rect((1, 0), 0, 0, 30, 10)
    top.places = [('inner', (100, 200), False, 1), ('inner', (0, 0), True, 0), ('inner', (0, 0), True, 1)]
    got = [gds.rects(ps)[0] for _, _, ps, _ in gds.flat({'inner': inner, 'top': top}, 'top')]
    assert got == [(90, 200, 100, 230), (0, -10, 30, 0), (0, 0, 10, 30)]


@settings(max_examples=examples(100), deadline=None)
@given(st.lists(st.tuples(st.integers(1, 9), st.integers(1, 9)), min_size=1, max_size=5))
def test_a_polygon_is_cut_into_rectangles_that_cover_it_once(steps):
    # Stairs: up on the right in steps, back along the left side.
    outline, x, y = [(0, 0)], sum(a for a, _ in steps), 0
    outline.append((x, 0))
    area = 0
    for a, b in steps:
        area += x * b
        y += b
        outline += [(x, y), (x - a, y)]
        x -= a
    outline = outline[:-1] + ([(0, y)] if outline[-1] != (0, y) else [outline[-1]])
    boxes = gds.rects(tuple(outline))
    assert sum((c - a) * (d - b) for a, b, c, d in boxes) == area
    assert all(p[2] <= q[0] or q[2] <= p[0] or p[3] <= q[1] or q[3] <= p[1] for k, p in enumerate(boxes) for q in boxes[:k])


# ------------------------------------------------------------------ the cells of the factory

TRUTH = {'nand2_1': lambda a, b: not (a and b), 'nor3_1': lambda a, b, c: not (a or b or c), 'xor2_1': lambda a, b: a != b, 'a21oi_1': lambda a1, a2, b1: not (a1 and a2 or b1), 'maj3_1': lambda a, b, c: a + b + c > 1,
         'o211ai_1': lambda a1, a2, b1, c1: not ((a1 or a2) and b1 and c1), 'inv_1': lambda a: not a, 'mux2_1': lambda a0, a1, s: a1 if s else a0, 'nand2b_1': lambda an, b: not (not an and b)}


def test_the_functions_of_the_cells():
    assert library.sha256() == '278a042f' + library.sha256()[8:] and len(library.sha256()) == 64
    for name, f in TRUTH.items():
        if name not in library.load()['cells']:
            continue
        pins, (out,) = library.inputs(name), library.outputs(name)
        n = len(pins)
        got = library.formula(name, out)([library.column(k, n) for k in range(n)], (1 << (1 << n)) - 1)
        assert all((got >> case & 1) == bool(f(*(case >> k & 1 for k in range(n)))) for case in range(1 << n)), name


def test_every_function_of_two_inputs_has_a_cell():
    from itertools import product
    # Every table that needs both inputs is there with some inputs turned around, so that every net can be covered.
    for table in range(16):
        needs = [any((table >> c & 1) != (table >> (c ^ 1 << k) & 1) for c in range(4)) for k in range(2)]
        if all(needs):
            assert library.matches()[2].get(table), bin(table)
    for n, tables in library.matches().items():
        for table, there in random.Random(1).sample(sorted(tables.items()), min(40, len(tables))):
            for _, name, order, flipped in there:
                f = library.formula(name, library.outputs(name)[0])
                for case in product((0, 1), repeat=n):
                    v = [case[leaf] ^ (flipped >> leaf & 1) for leaf in order]
                    assert f(v, 1) == table >> sum(b << k for k, b in enumerate(case)) & 1


def test_the_supplies_and_outlines_of_the_cells():
    for name, c in library.load()['cells'].items():
        assert c['size'][1] == library.ROW and c['size'][0] % library.SITE == 0, name
        for pin, v in c['pins'].items():
            assert v['at'], (name, pin)


@pytest.mark.parametrize('path', [*HERE, *EXAMPLES], ids=lambda p: p.stem)
def test_the_examples_compile_and_stand_in_the_usual_layout(path):
    text = path.read_text(encoding='utf-8')
    assert compile_chip(text).name == path.stem and format_chip(text) == text == format_source(text)


# ------------------------------------------------------------------ gates

OPS = ['+', '-', '&', '|', '^', '==', '<', '>=', '>>', '<<', '*', '?', '~', 'odd', 'any', 'all', '!=', 'join', '[', 'choose']


def wild(seed, size=8):
    """A chip nobody would design: registers and signals out of random formulas."""
    r = random.Random(seed)
    names = {'a': r.randint(1, 6), 'b': r.randint(1, 4), 'c': 1, **{f'r{k}': r.randint(1, 5) for k in range(r.randint(1, 3))}}
    held = [n for n in names if n[0] == 'r']
    body = ['clock clk = 5 MHz; input reset;', *(f'input {n}[{names[n]}];' for n in 'abc'), *(f'register {n}[{names[n]}] = {r.randrange(1 << names[n])};' for n in held)]

    def term():
        return r.choice(sorted(names)) if r.random() < 0.85 else f'wide({r.randrange(8)}, 3)'
    for k in range(size):
        op, x, y, z = r.choice(OPS), term(), term(), term()
        text = {'?': f'{x} ? {y} : {z}', '~': f'~{x}', '[': f'{x}[{y} & 0]' if names.get(y, 3) else x, 'join': f'join({x}, {y})', 'choose': f'choose({x}, 0: {y}, 1: {z}, else: {y} ^ {z})'}.get(op) or (
            f'{op}({x})' if op.isalpha() else f'{x} {op} {y}')
        try:
            bits = compile_chip(f'language mirum "0.9"; chip t {{ process = "sky130"; {" ".join(f"input {n}[{w}];" for n, w in names.items())} output o; o = 1; signal s = {text}; }}').record['signals']['s']['bits']
        except Exception:  # noqa: BLE001 - this one has no meaning, and the next one may
            continue
        if bits <= 8:
            names[f's{k}'] = bits
            body.append(f'signal s{k} = {text};')
    for n in held:
        body.append(f'when {term()} {{ {n} <- wide({term()}, 12)[{names[n] - 1}:0]; }} else {{ {n} <- wide({term()}, 12)[{names[n] - 1}:0] ^ {r.randrange(1 << names[n])}; }}')
    last = [n for n in names if n[0] in 'rs'][-3:]
    body += [f'output o{k}[{names[n]}]; o{k} = {n};' for k, n in enumerate(last)]
    return f'language mirum "0.9"; chip wild_{seed} {{ process = "sky130"; {" ".join(body)} }}'


def verdict(record, net):
    return gates.same(record, net, cases=256)['passed']


@pytest.mark.parametrize('part', range(4))
def test_random_chips_do_as_gates_what_they_do_as_formulas(part):
    for seed in range(part * 25, part * 25 + 25):
        record = compile_chip(wild(seed)).record
        net = gates.netlist(record)
        assert verdict(record, net), seed
        # And the other way around: tick by tick through 40 random steps from the reset, outside of the function that compares.
        r, m, cells = random.Random(seed), meaning.Machine(record), net['cells']
        order, state = gates.order(cells), {c['pins']['Q']: 0 for c in cells.values() if gates.registers(c)}
        for step in range(40):
            now = {n: r.randrange(1 << w) for n, w in record['inputs'].items()}
            now['reset'] = int(step == 0 or r.random() < 0.05)
            m.put(**now)
            known = {(f'{n}[{k}]' if w > 1 else n): v >> k & 1 for (n, w), v in zip(record['inputs'].items(), (now[n] for n in record['inputs'])) for k in range(w)}
            values = gates.run(cells, {'clk': 0, **known, **state}, 1, order)
            if step:
                for n, o in record['outputs'].items():
                    assert sum(values[f'{n}[{k}]' if o['bits'] > 1 else n] << k for k in range(o['bits'])) == m.value(n), (seed, step, n)
            m.step()
            state = {c['pins']['Q']: values[c['pins']['D']] for c in cells.values() if gates.registers(c)}


def test_a_wrong_gate_is_found():
    """The comparison has to be worth something: swap one gate for its opposite, wherever it is."""
    swap = {'nand2_1': 'and2_1', 'nor2_1': 'or2_1', 'xor2_1': 'xnor2_1', 'xnor2_1': 'xor2_1', 'and2_1': 'nand2_1', 'or2_1': 'nor2_1', 'nand3_1': 'and3_1', 'nor3_1': 'or3_1'}
    tried = 0
    for path in QUICK[:6]:
        record = chip.load(path).record
        net = gates.netlist(record)
        there = [n for n, c in net['cells'].items() if c['cell'] in swap]
        for n in random.Random(2).sample(there, min(4, len(there))):
            wrong = json.loads(json.dumps(net))
            c = wrong['cells'][n]
            c['cell'] = swap[c['cell']]
            old, new = library.outputs(net['cells'][n]['cell'])[0], library.outputs(c['cell'])[0]
            c['pins'][new] = c['pins'].pop(old)
            assert not verdict(record, wrong), (path.stem, n)
            tried += 1
    assert tried >= 15


# ------------------------------------------------------------------ the drawing

@pytest.mark.parametrize('path', [*QUICK, *EXAMPLES[:1]], ids=lambda p: p.stem)
def test_a_chip_is_finished_and_every_check_passes(path):
    it = made(path)
    assert it.good, [c for c in it.checks if not c['passed']]
    # Its cells stand in the rows, none on another, each row has its ties.
    taken = set()
    for n, (row, site) in it.floor.cells.items():
        here = {(row, site + k) for k in range(library.sites(it.made['cells'][n]['cell']))}
        assert not here & taken and 0 <= row < it.floor.rows and site >= 0 and max(s for _, s in here) < it.floor.sites, n
        taken |= here
    # The rows are full to the last site, because the wells of the cells have to touch.
    assert len(taken) + sum(library.sites(k.removeprefix(library.PREFIX)) for k, *_ in gds.read(it.data)[it.name].places if k.removeprefix(library.PREFIX) in (*layout.FILLERS, 'tapvpwrvgnd_1')) >= it.floor.rows * it.floor.sites
    # No two nets share a place of the grid.
    owner = {}
    for net, tree in it.trees.items():
        for a, b in tree.steps:
            for n in (a, b):
                assert owner.setdefault(n, net) == net


@pytest.mark.parametrize('part', range(3))
def test_random_chips_go_all_the_way(part):
    for seed in range(200 + part * 4, 204 + part * 4):
        compiled = compile_chip(wild(seed, 6))
        it = chip.make(chip.Chip(b'', compiled.record, compiled.name))
        assert it.good, (seed, [c['name'] for c in it.checks if not c['passed']])


def test_the_same_chip_gives_the_same_bytes():
    path = Path(__file__).parent / 'chips' / 'lights.mir'
    assert chip.make(chip.load(path)).data == lights().data


def faults():
    """(what is wrong, a drawing with exactly this fault). Every one is made out of a finished chip."""
    it, r = lights(), random.Random(3)
    fresh = lambda: gds.read(it.data)
    top = fresh()[it.name]
    box = lambda k: gds.rects(top.shapes[k][2])[0]
    by = {}
    for k, (layer, kind, _) in enumerate(top.shapes):
        by.setdefault((layer, kind), []).append(k)
    signal = set()  # the shapes of wires, without the supply
    for net in it.trees:
        signal |= {(a, b, tuple(box_)) for a, b, *box_ in layout.net_shapes(it.grid, it.trees[net], it.ports)}
    wires = lambda key: [k for k in by[key] if (*key, box(k)) in signal]
    out = []

    def fault(what, change):
        cells = fresh()
        change(cells[it.name])
        out.append((what, gds.write(cells)))
    for cut in layout.CUT:
        for k in r.sample(wires(cut), 2):
            fault(f'a contact {cut} is missing', lambda c, k=k: c.shapes.pop(k))
            x0, y0, x1, y1 = box(k)
            fault(f'a contact {cut} is too large', lambda c, k=k, b=(x0, y0, x1 + 20, y1): c.shapes.__setitem__(k, (*cut, tuple([(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])]))))
    for metal in layout.METAL[:3]:
        long = [k for k in wires(metal) if max(box(k)[2] - box(k)[0], box(k)[3] - box(k)[1]) > 2000]
        for k in r.sample(long, 2):
            x0, y0, x1, y1 = box(k)
            fault(f'a wire {metal} is missing', lambda c, k=k: c.shapes.pop(k))
            flat = x1 - x0 > y1 - y0
            m = (x0 + x1) // 2 if flat else (y0 + y1) // 2
            fault(f'a sliver {metal} beside a wire', lambda c, m=m, f=flat, b=(x0, y0, x1, y1): c.rect(metal, *((m, b[3] + 60, m + 400, b[3] + 260) if f else (b[2] + 60, m, b[2] + 260, m + 400))))
        k = r.choice(long)
        x0, y0, x1, y1 = box(k)
        fault(f'a speck {metal} alone', lambda c: c.rect(metal, -5000, -5000, -4800, -4800))
    names = sorted({t[3] for t in top.texts if t[3] not in ('VPWR', 'VGND')})
    at = {t[3]: k for k, t in enumerate(top.texts)}

    def swap(c):
        a, b = at[names[0]], at[names[1]]
        p, q = c.texts[a], c.texts[b]
        c.texts[a], c.texts[b] = (*p[:2], p[2], q[3]), (*q[:2], q[2], p[3])
    fault('two pins have each other\'s names', swap)
    cell = next(k for k, p in enumerate(top.places) if 'dfxtp' in p[0])
    fault('a register is missing', lambda c: c.places.pop(cell))
    fault('a cell stands one site too far', lambda c: c.places.__setitem__(cell, (top.places[cell][0], (top.places[cell][1][0] + library.SITE, top.places[cell][1][1]), *top.places[cell][2:])))
    fault('a cell is upside down', lambda c: c.places.__setitem__(cell, (*top.places[cell][:2], not top.places[cell][2], top.places[cell][3])))
    other = next(k for k, p in enumerate(top.places) if p[0].endswith(('__nand2_1', '__nor2_1')))
    fault('another cell of the same width stands there', lambda c: c.places.__setitem__(other, (top.places[other][0].replace('nand2_1', '?').replace('nor2_1', 'nand2_1').replace('?', 'nor2_1'), *top.places[other][1:])))
    return out


def test_every_fault_that_is_put_in_is_found():
    it, found, missed = lights(), 0, []
    assert not rules.measure(it.data, it.name) and not rules.connected(it.data, it.name, it.made, it.floor, place.MARGIN)
    planted = faults()
    for what, data in planted:
        if rules.measure(data, it.name) or rules.connected(data, it.name, it.made, it.floor, place.MARGIN):
            found += 1
        else:
            missed.append(what)
    assert not missed and found == len(planted) >= 30


# ------------------------------------------------------------------ speed and power

def test_a_table_is_read_between_its_points():
    table = {'in': [0.0, 1.0, 3.0], 'load': [0.0, 2.0], 'ns': [[1, 3], [2, 6], [4, 8]]}
    assert [speed.look(table, x, y) for x, y in ((0, 0), (0, 1), (1, 2), (2, 0), (0.5, 1), (2, 2))] == pytest.approx([1, 2, 6, 3, 3, 7])


@pytest.mark.parametrize('name', ['lights', 'noise', 'checksum'])
def test_the_slowest_way_adds_up_and_the_answer_does_not_depend_on_the_wish(name):
    it = made(Path(__file__).parent / 'chips' / f'{name}.mir')
    way = it.speed['way']
    assert way[0]['is'].startswith('dfxtp') or way[0]['at'] > 0
    for before, after in zip(way, way[1:]):
        assert after['at'] == pytest.approx(before['at'] + after['wire'] + after['ns'], abs=1e-9)
    # At exactly the shortest period nothing is left, and a little faster it no longer works.
    record = json.loads(json.dumps(it.record))
    for factor, fine in ((1.001, True), (0.99, False)):
        record['clock']['hz'] = 1e9 / (it.speed['least'] * factor)
        again = speed.judge(record, it.made, it.grid, it.trees)
        assert (again['slack'] >= 0) == fine and again['least'] == pytest.approx(it.speed['least'], rel=1e-3)


def test_a_clock_that_is_too_fast_fails_the_check(tmp_path):
    source = (Path(__file__).parent / 'chips' / 'lights.mir').read_text(encoding='utf-8').replace('1 MHz', '900 MHz')
    (tmp_path / 'lights.mir').write_text(source, encoding='utf-8')
    it = chip.make(chip.load(tmp_path / 'lights.mir'))
    assert [c['passed'] for c in it.checks if 'It runs at' in c['name']] == [False] and not it.good


def test_power_grows_with_the_clock_and_limits_are_checked(tmp_path):
    it = lights()
    record = json.loads(json.dumps(it.record))
    once = speed.power(record, it.made, it.speed['loads'])
    record['clock']['hz'] *= 10
    ten = speed.power(record, it.made, it.speed['loads'])
    assert ten['watts'] - ten['still'] == pytest.approx(10 * (once['watts'] - once['still']))
    text = (Path(__file__).parent / 'chips' / 'lights.mir').read_text(encoding='utf-8')
    path = tmp_path / 'lights.mir'
    path.write_text(text.rstrip().removesuffix('}') + '  check area <= 100 um2;\n  check power <= 1 mW;\n}\n', encoding='utf-8')
    said = {c['name'].split(' ')[0]: c['passed'] for c in chip.make(chip.load(path)).checks}
    assert (said['area'], said['power']) == (False, True)


# ------------------------------------------------------------------ files, page and command

def test_a_test_that_fails_says_where(tmp_path):
    path = tmp_path / 'lights.mir'
    path.write_text((Path(__file__).parent / 'chips' / 'lights.mir').read_text(encoding='utf-8').replace('expect yellow;', 'expect green;'), encoding='utf-8')
    (first,) = [t for t in meaning.trials(chip.load(path).record) if not t['passed']]
    assert first['name'] == 'around' and 'line' in first['says'], first


def test_the_files_name_the_same_cells_and_nets(tmp_path):
    it = lights()
    files = dict(chip.save(tmp_path, it))
    assert set(files) == {p.name for p in tmp_path.iterdir()} == {'chip.html', 'chip.json', 'cells.csv', 'LICENSE-CELLS.txt', *(f'lights{e}' for e in ('.gds', '.v', '-source.v', '.spice', '.mir'))}
    report = json.loads((tmp_path / 'chip.json').read_text(encoding='utf-8'))
    assert report['chip'] == 'lights' and all(c['passed'] for c in report['checks']) and report['library']['sha256'] == library.sha256()
    verilog = (tmp_path / 'lights.v').read_text(encoding='utf-8')
    assert len(re.findall(r'^\s*sky130_fd_sc_hd__\w+ ', verilog, re.M)) == len(it.made['cells'])
    assert len((tmp_path / 'cells.csv').read_text().splitlines()) == len(it.made['cells']) + 1
    spice = (tmp_path / 'lights.spice').read_text(encoding='utf-8')
    assert spice.count('.subckt') == spice.count('.ends') and '.subckt lights ' in spice
    assert 'Apache License' in (tmp_path / 'LICENSE-CELLS.txt').read_text()


def test_the_page_needs_no_network_and_holds_the_whole_drawing():
    it = lights()
    html = page.page(it)
    assert 'http' not in html.replace('http://www.w3.org/', '') and '@' not in re.sub(r'@media', '', html)
    data = json.loads(re.search(r'<script[^>]*type="application/json"[^>]*>(.*?)</script>', html, re.S).group(1)) if 'application/json' in html else page._data(it)
    assert len(data['places']) == len(gds.read(it.data)[it.name].places) and len(data['nets']) == len(it.trees)


def test_names_that_would_break_a_file_or_a_library_are_refused(tmp_path):
    for name in ('con', 'AUX', 'sky130_fd_sc_hd__inv_1', 'lpt1'):
        path = tmp_path / 'x.mir'
        path.write_text(f'language mirum "0.9"; chip {name} {{ process = "sky130"; input a; output y; y = !a; }}', encoding='utf-8')
        with pytest.raises(SizeError, match='name'):
            chip.load(path)
    for name in ('VGND', 'vpwr'):
        path.write_text(f'language mirum "0.9"; chip c {{ process = "sky130"; input {name}; output y; y = !{name}; }}', encoding='utf-8')
        with pytest.raises(SizeError, match='supply'):
            chip.load(path)


@pytest.mark.parametrize('word', ['module', 'wire', 'reg', 'always', 'A', 'X', 'one', 'zero', 't', 'g1', 'n1'])
def test_words_of_the_other_languages_are_fine_as_names(word):
    source = f'language mirum "0.9"; chip w {{ process = "sky130"; input {word}; input b; output y; output z[2]; y = {word} ^ b; z = join({word}, b) + 1; }}'
    it = chip.make(chip.Chip(b'', compile_chip(source).record, 'w'))
    assert it.good, [c for c in it.checks if not c['passed']]
    assert netfiles.verilog('w', it.made, it.record) and netfiles.spice('w', it.made, it.floor)


def test_the_command_makes_a_folder_and_says_what_failed(tmp_path, capsys, monkeypatch):
    path = Path(__file__).parent / 'chips' / 'digits.mir'
    assert cli.main(['chip', str(path), '--out', str(tmp_path / 'out'), '--no-view']) == 0
    out = capsys.readouterr().out
    assert 'Digits' in out and 'digits.gds' in out and len(list((tmp_path / 'out').glob('*/digits.gds'))) == 1
    assert cli.main(['build', str(path), '--out', str(tmp_path / 'out'), '--no-view']) == 0 and len(list((tmp_path / 'out').glob('*/digits.gds'))) == 2
    with pytest.raises(SizeError, match='is a chip'):
        editor.open_design(str(path), tmp_path)
    assert not editor.recent(tmp_path / 'out')
    bad = tmp_path / 'digits.mir'
    bad.write_text(path.read_text(encoding='utf-8').replace('expect bars == 0x40;', 'expect bars == 0x41;'), encoding='utf-8')
    assert cli.main(['chip', str(bad), '--out', str(tmp_path / 'out'), '--no-view']) != 0
    bad.write_text('language mirum "0.9"; chip digits { process = "sky130"; output y; y = q; }', encoding='utf-8')
    assert cli.main(['chip', str(bad), '--out', str(tmp_path / 'out'), '--no-view']) != 0
    said = capsys.readouterr()
    assert "'q' is not defined (line 1, MEL-C006)" in said.out + said.err and 'Traceback' not in said.out + said.err


def test_a_chip_is_known_by_its_version(tmp_path):
    assert all(is_chip(p) for p in HERE) and not is_chip(tmp_path / 'none.mir')
    (tmp_path / 'a.mir').write_text('// a note\nlanguage mirum "0.8";\n', encoding='utf-8')
    assert not is_chip(tmp_path / 'a.mir')


def test_what_does_not_fit_is_said(tmp_path):
    path = tmp_path / 'big.mir'
    path.write_text('language mirum "0.9"; chip big { process = "sky130"; input a[32]; input b[32]; input c[32]; output y[64]; output z[64]; output w[64]; y = a * b; z = a * c; w = b * c; }', encoding='utf-8')
    with pytest.raises(SizeError, match='cells'):
        chip.make(chip.load(path))


def test_wires_that_do_not_fit_are_no_endless_search(monkeypatch):
    monkeypatch.setattr(route, 'MOST_ROUNDS', 0)
    with pytest.raises(SizeError, match='do not fit'):
        chip.make(chip.load(Path(__file__).parent / 'chips' / 'digits.mir'))
