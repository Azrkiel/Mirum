"""Devices: how an assembly is wired, against circuits worked out by hand and faults put in on purpose. With MIRUM_CIRCUIT_ENGINE set the simulations run, and with
the CAD kernel the example is built."""
import csv
import itertools
import json
import math
import os
import re
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import assembly, cli, use_backend
from mirum_terminal.electrical import device, finish, subcircuit, wires, wiring
from mirum_terminal.reverie import DesignError
from mirum_terminal.shapes import SizeError

use_backend()
EXAMPLE = Path(__file__).parents[2] / 'examples' / 'devices' / 'desk-fan' / 'desk-fan.mir'
real = pytest.mark.skipif(not os.environ.get('MIRUM_CIRCUIT_ENGINE'), reason='needs the circuit engine')


@pytest.fixture(scope='module')
def engine():
    from mirum_terminal.circuits.engine import Engine
    return Engine(Path(os.environ['MIRUM_CIRCUIT_ENGINE']).read_bytes())


# ------------------------------------------------------------------ copper

def test_the_wires_are_those_of_the_table():
    """ASTM B258: diameter in mm and ohms for 1000 ft at 20 °C, which is 304.8 m."""
    for gauge, mm, ohms in ((10, 2.588, 0.9989), (14, 1.628, 2.525), (18, 1.024, 6.385), (22, 0.6438, 16.14), (24, 0.5106, 25.67), (30, 0.2546, 103.2)):
        assert wires.copper(gauge) == pytest.approx(mm, rel=1e-3)
        assert wires.ohms(gauge, 304_800) == pytest.approx(ohms, rel=2e-3)


@settings(max_examples=examples(200))
@given(gauge=st.sampled_from(wires.GAUGES), beside=st.integers(1, 12), part=st.floats(0.01, 1.0))
def test_what_a_wire_stands_and_how_warm_it_gets_agree(gauge, beside, part):
    most = wires.stands(gauge, beside)
    assert wires.warmth(gauge, most, beside) == pytest.approx(wires.WARMEST, abs=1e-6)
    assert wires.AROUND <= wires.warmth(gauge, part * most, beside) <= wires.WARMEST + 1e-9
    # The heat that comes in is the heat that goes out.
    c = wires.warmth(gauge, part * most, beside)
    assert (part * most) ** 2 * wires.ohms(gauge, 1000, c) == pytest.approx(wires.AIR * math.pi * wires.across(gauge) / 1000 * wires.share(beside) * (c - wires.AROUND), rel=1e-6, abs=1e-12)
    chosen = wires.thinnest(part * most, beside)
    assert wires.stands(chosen, beside) >= part * most and (chosen == wires.THINNEST or wires.stands(chosen + 2, beside) < part * most)


@settings(max_examples=examples(100))
@given(st.lists(st.tuples(*[st.integers(-50, 50)] * 3), min_size=2, max_size=6, unique=True))
def test_a_chain_is_the_shortest_there_is(spots):
    order = device.shortest(spots)
    long = lambda o: sum(math.dist(spots[a], spots[b]) for a, b in zip(o, o[1:]))
    assert sorted(order) == list(range(len(spots)))
    assert long(order) == pytest.approx(min(map(long, itertools.permutations(range(len(spots))))), abs=1e-6)


@settings(max_examples=examples(20))
@given(st.lists(st.tuples(*[st.integers(-50, 50)] * 3), min_size=8, max_size=14, unique=True))
def test_a_long_chain_joins_everything_once(spots):
    assert sorted(device.shortest(spots)) == list(range(len(spots)))


# ------------------------------------------------------------------ devices of blocks, worked out by hand

BLOCK = '''language mirum "0.5";
part block export a = [0 mm, 0 mm, 10 mm]; export b = [10 mm, 0 mm, 10 mm]; {
  sketch s { plane = "XY"; offset = 0 mm; profile = [["start", -5 mm, -5 mm], ["line", "u", 15 mm, "horizontal"], ["line", "vertical", "v", 5 mm], ["line", "u", -5 mm, "horizontal"], ["close"]]; }
  extrude body { profile = s; distance = 10 mm; }
}
'''


def of_blocks(text: str, count: int = 4, more=()) -> device.Device:
    """A device that wires a row of equal blocks, 60 mm apart: body.t1, body.t2 and so on. ``more``: (placement, component, x)."""
    items = [f'  use assembly {n}_design = {what};' for n, what, _ in more] + [f'  place t{k} = block_design {{ move = [{60 * k} mm, 0 mm, 0 mm]; }}' for k in range(1, count + 1)] + [
        f'  place {n} = {n}_design {{ move = [{x} mm, 80 mm, 0 mm]; }}' for n, _, x in more]
    row = 'language mirum "0.5";\nassembly row {\n  use part block_design = block;\n' + '\n'.join(items) + '\n}\n'
    source = f'language mirum "0.8";\ndevice thing {{\n  use assembly body = row;\n{text}\n}}\n'.encode()
    return device.Device(device.compile_source(source), assembly.make_model([row.encode(), BLOCK.encode()]), source)


@real
@settings(max_examples=examples(25), deadline=None)
@given(volts=st.integers(1, 48), inner=st.integers(1, 50), loads=st.lists(st.integers(1, 5000), min_size=1, max_size=4), gauge=st.sampled_from([10, 14, 20, 24, 30]))
def test_the_simulation_is_the_ladder_that_a_hand_works_out(engine, volts, inner, loads, gauge):
    """A supply behind a resistance, and loads one after the other on two wires: every voltage and current from the last load back to the first."""
    n = len(loads)
    it = of_blocks(f'  part V1 = body.t1 {{ voltage = {volts} V; resistance = {inner} mohm; }}\n' + ''.join(f'  part R{k} = body.t{k + 1} {{ resistance = {r} ohm; }}\n' for k, r in enumerate(loads, 1))
                   + f'  net PLUS = [V1.a, {", ".join(f"R{k}.a" for k in range(1, n + 1))}];\n  net GND = [V1.b, {", ".join(f"R{k}.b" for k in range(1, n + 1))}];\n'
                   + f'  wire PLUS {{ size = "{gauge} AWG"; }}\n  wire GND {{ size = "{gauge} AWG"; }}\n  simulate op;', n + 1)
    there, result = it.plan(engine)
    ohms = {w.name: w.ohms for w in there}
    behind = float(loads[-1])
    for k in range(n - 1, -1, -1):  # the two wires in front of load k + 1, and what lies beyond them
        behind += ohms[f'PLUS_{k + 1}'] + ohms[f'GND_{k + 1}']
        if k:
            behind = 1 / (1 / behind + 1 / loads[k - 1])
    amps = volts / (behind + inner / 1000)
    assert result.mean('V1', 'a') == pytest.approx(-amps, rel=1e-6)
    assert result.amps('PLUS_1') == pytest.approx(amps, rel=1e-6)
    assert result.lost_in('PLUS_1') == pytest.approx(amps * ohms['PLUS_1'], rel=1e-6)
    assert result.across(it.parts['V1']) == pytest.approx(volts - amps * inner / 1000, rel=1e-6)
    given = -result.watts(it.parts['V1'])  # what the supply gives is what the loads and the wires take
    assert given == pytest.approx(sum(result.watts(it.parts[f'R{k}']) for k in range(1, n + 1)) + sum(result.amps(w.name) ** 2 * w.ohms for w in there), rel=1e-6)


@real
def test_a_wire_grows_until_it_loses_little_enough(engine):
    text = '  part V1 = body.t1 { voltage = 5 V; gives = 3 A; }\n  part R1 = body.t4 { resistance = 4 ohm; }\n  net PLUS = [V1.a, R1.a];\n  net GND = [V1.b, R1.b];\n  simulate op;\n  check lost <= %s mV;'
    loose, tight = (of_blocks(text % mv).plan(engine) for mv in (400, 12))
    assert all(a.gauge > b.gauge for a, b in zip(loose[0], tight[0]))
    assert tight[1].lost() <= 0.012 < loose[1].lost() <= 0.4


@real
def test_wires_stand_what_the_fuse_lets_through(engine):
    """The current in use is small. What counts is the short circuit until the fuse goes."""
    it = of_blocks('  part BT1 = body.pack;\n  part F1 = body.fuse;\n  part R1 = body.t1 { resistance = 1000 ohm; }\n  net HOT = [BT1.plus, F1.a];\n  net PLUS = [F1.b, R1.a];\n  net GND = [BT1.minus, R1.b];\n  simulate op;',
                   1, (('pack', 'battery_pack', 0), ('fuse', 'fuse_10', 150)))
    there, result = it.plan(engine)
    assert it.shorts() == {'BT1': 10.0} and all(wires.stands(w.gauge, min(4, len(there))) >= 10 for w in there)
    assert all(r['passed'] for r in it.judge(result)), it.judge(result)


FAULTS = [
    ('no fuse', 'net PLUS = [BT1.plus, F1.a];\n  net SAFE = [F1.b, R1.a];', 'net PLUS = [BT1.plus, R1.a];', 'nothing stops a short circuit'),
    ('too much for the fuse', 'resistance = 24 ohm', 'resistance = 2 ohm', 'of the 2 A that it stands'),
    ('a thin wire behind a strong fuse', 'body.fuse;', 'body.strong;\n  wireless', 'is more than'),
    ('limit on the current', 'resistance = 24 ohm', 'resistance = 8 ohm', 'current(R1) <= 1 A'),
    ('empty too soon', 'charge = 0.8', 'charge = 0.05', 'runtime >= 1 h'),
    ('too little voltage', 'voltage(SAFE) >= 10 V', 'voltage(SAFE) >= 12 V', 'voltage(SAFE) >= 12 V'),
]
RIGHT = '''  part BT1 = body.pack { charge = 0.8; }
  part F1 = body.fuse;
  part R1 = body.t1 { resistance = 24 ohm; }
  net PLUS = [BT1.plus, F1.a];
  net SAFE = [F1.b, R1.a];
  net GND = [BT1.minus, R1.b];
  simulate op;
  check current(R1) <= 1 A;
  check voltage(SAFE) >= 10 V;
  check runtime >= 1 h;
  check wiring;'''
MORE = (('pack', 'battery_pack', 0), ('fuse', 'fuse', 150), ('strong', 'fuse_15', 220))


@real
def test_a_right_device_has_nothing_against_it(engine):
    it = of_blocks(RIGHT, 1, MORE)
    rows = it.judge(it.plan(engine)[1])
    assert all(r['passed'] for r in rows), rows


@real
@pytest.mark.parametrize('what, old, new, says', FAULTS, ids=[f[0].replace(' ', '-') for f in FAULTS])
def test_a_fault_put_in_on_purpose_is_found(engine, what, old, new, says):
    text = RIGHT
    if 'wireless' in new:
        new = new.partition('\n')[0]
        text = text.replace('  simulate op;', '  wire SAFE { size = "30 AWG"; }\n  simulate op;')
    if what == 'no fuse':
        text = text.replace('  part F1 = body.fuse;\n', '').replace('voltage(SAFE)', 'voltage(PLUS)')
    assert old in text
    it = of_blocks(text.replace(old, new), 1, MORE)
    bad = [r['name'] for r in it.judge(it.plan(engine)[1]) if not r['passed']]
    assert bad and any(says in b for b in bad), bad


@real
def test_a_led_the_wrong_way_round_gets_no_current_and_is_told_what_it_stands(engine):
    text = '''  part V1 = body.t1 { voltage = 9 V; gives = 1 A; }
  part R1 = body.t2 { resistance = 390 ohm; }
  part D1 = body.lamp;
  net PLUS = [V1.a, R1.a];
  net LED = [R1.b, D1.%s];
  net GND = [V1.b, D1.%s];
  simulate op;'''
    right, wrong = (of_blocks(text % legs, 2, (('lamp', 'led', 0),)) for legs in (('anode', 'cathode'), ('cathode', 'anode')))
    amps = right.plan(engine)[1].peak('D1', 'anode')
    rows = right.judge(right.plan(engine)[1])
    assert 0.015 < amps < 0.022 and all(r['passed'] for r in rows), rows
    bad = [r['name'] for r in wrong.judge(wrong.plan(engine)[1]) if not r['passed']]
    assert wrong.plan(engine)[1].peak('D1', 'anode') < 1e-6 and any('against its direction' in b for b in bad)


@pytest.mark.parametrize('text, says', [
    ('  part R1 = body.t9 { resistance = 1 ohm; }', 'there is no t9 in row'),
    ('  part R1 = body.t2;', 'Say its resistance'),
    ('  part R1 = body.t2 { charge = 1; }', 'charge means nothing for it'),
    ('  part R1 = body.pack.holders.1 { resistance = 1 ohm; }', 'has no terminal called a'),
    ('  part R1 = body.pack { closed = 1; }', 'has no closed. It has charge')])
def test_what_the_assembly_does_not_hold_is_said_with_its_line(text, says):
    with pytest.raises(DesignError, match=re.escape(says)) as caught:
        of_blocks('  part V1 = body.t1 { voltage = 5 V; }\n' + text + '\n  net PLUS = [V1.a, R1.a];\n  net GND = [V1.b, R1.b];\n  simulate op;', 2, MORE[:1])
    assert re.search(r'\(line [4-6]\)', str(caught.value))


def test_a_device_without_a_supply_is_refused():
    with pytest.raises(SizeError, match='Nothing feeds'):
        of_blocks('  part R1 = body.t1 { resistance = 1 ohm; }\n  part R2 = body.t2 { resistance = 1 ohm; }\n  net A = [R1.a, R2.a];\n  net GND = [R1.b, R2.b];')


def test_one_of_many_equal_things_is_named_by_its_number():
    row = '''language mirum "0.5";
assembly row {
  use part block_design = block;
  array grid = block_design { grid = [[40 mm, 0 mm, 0 mm, 3], [0 mm, 50 mm, 0 mm, 2]]; }
  array round = block_design { move = [100 mm, 200 mm, 0 mm]; ring = ["Z", 90 deg, 4]; }
}
'''
    source = b'''language mirum "0.8"; device d { use assembly body = row; part V1 = body.grid.5 { voltage = 5 V; } part R1 = body.round.2 { resistance = 5 ohm; }
      net PLUS = [V1.a, R1.a]; net GND = [V1.b, R1.b]; }'''
    it = device.Device(device.compile_source(source), assembly.make_model([row.encode(), BLOCK.encode()]))
    assert it.parts['V1'].terminals['a'].at == pytest.approx((80, 0, 10))
    assert it.parts['R1'].terminals['b'].at == pytest.approx((-200, 110, 10))
    with pytest.raises(DesignError, match='stands 4 times'):
        device.Device(device.compile_source(source.replace(b'round.2', b'round.7')), assembly.make_model([row.encode(), BLOCK.encode()]))


# ------------------------------------------------------------------ a circuit board inside

BOARD = '''language mirum "0.6";
board drive {
  outline { size = [40 mm, 30 mm]; }
  part J1 = connector { package = "screw-2"; }
  part J2 = connector { package = "header-2"; }
  part R1 = resistor { package = "0805"; value = 220 ohm; }
  part R2 = resistor { package = "0805"; value = 10 kohm; }
  part C1 = polarized_capacitor { package = "radial-8"; value = 100 uF; }
  part D1 = diode { package = "SOD-123"; model = ".model fast D (IS=4e-9 N=1.9 RS=0.6)"; }
  part Q1 = nmos { package = "TO-220"; model = ".model power NMOS (VTO=1.5 KP=20 RD=0.02 RS=0.02)"; }
  net VCC = [J1.1, R1.1, C1.plus, D1.cathode, J2.1];
  net GATE = [R1.2, R2.1, Q1.gate];
  net OUT = [J2.2, Q1.drain, D1.anode];
  net GND = [J1.2, R2.2, C1.minus, Q1.source];
  source V1 = dc { plus = VCC; minus = GND; voltage = 12 V; }
  load J2 { resistance = 47 ohm; }
  automatic;
  simulate op;
  check works;
}
'''


@real
def test_a_board_in_a_device_does_what_it_does_alone(engine):
    from mirum_terminal.circuits import board, mount
    it = board.from_reverie(BOARD.encode(), engine)
    model, _ = mount._made(it, engine)
    alone = board.ask(it, engine, {'schematic': 'drive.kicad_sch', 'analyses': ['.op'], 'watch': ['V(OUT)', 'V(VCC)', 'I(V1)']})
    alone = {s['name']: s['values'][0] for s in alone['results'][0]['signals']}
    text = '''  part V1 = body.t1 { voltage = 12 V; resistance = 1 uohm; gives = 5 A; }
  part PCB1 = body.pcb;
  part R1 = body.t2 { resistance = 47 ohm; }
  net PLUS = [V1.a, PCB1.J1.1];
  net GND = [V1.b, PCB1.J1.2];
  net COIL = [PCB1.J2.1, R1.a];
  net OUT = [PCB1.J2.2, R1.b];
  simulate op;'''.replace('1 uohm', '0.001 mohm')
    row = '''language mirum "0.5";
assembly row {
  use part block_design = block;
  use assembly pcb_design = drive;
  place t1 = block_design;
  place t2 = block_design { move = [60 mm, 0 mm, 0 mm]; }
  place pcb = pcb_design { turn = [["Z", 90 deg]]; move = [0 mm, 100 mm, 0 mm]; }
}
'''
    source = f'language mirum "0.8"; device thing {{ use assembly body = row;\n{text} }}'.encode()
    whole = assembly.make_model([row.encode(), BLOCK.encode(), *(s for _, s in model.units)])
    it = device.Device(device.compile_source(source), assembly.Model(whole.units, model.boards), source)
    # Wires of no length lose nothing, so nothing but the board is left between the two.
    bare = [w.__class__(**{**w.__dict__, 'length': 1e-9}) for w in it.wires()]
    result = it.simulate(bare, engine)
    assert result.at('PCB1', 'J2.2')[0][1][0] == pytest.approx(alone['V(OUT)'], abs=1e-6)
    assert result.mean('V1', 'a') == pytest.approx(alone['I(V1)'], abs=1e-6)
    # Each place for a wire is over the pad of its pin.
    legs = {tuple(round(v, 3) for v in (100 * 0 - y, 100 + x)) for x, y, _, part in model.boards[0][1].record()['fit']['legs'] if part == 'J2'}
    assert {tuple(round(v, 3) for v in it.parts['PCB1'].terminals[f'J2.{n}'].at[:2]) for n in (1, 2)} == legs


def test_values_of_a_board_mean_the_same_in_spice():
    """The engine writes 10 megohm as 10M, which SPICE takes for 10 milliohm."""
    for text, value in (('10M', 1e7), ('4.7k', 4700), ('100n', 1e-7), ('2.2u', 2.2e-6), ('33', 33), ('5m', 5e-3)):
        assert subcircuit.number(text) == pytest.approx(value)


ROW = '''language mirum "0.5";
assembly row {
  use part block_design = block;
  use assembly pcb_design = drive;
  place t1 = block_design;
  place t2 = block_design { move = [60 mm, 0 mm, 0 mm]; }
  place pcb = pcb_design { move = [0 mm, 40 mm, 0 mm]; }
}
'''


@real
def test_the_wires_of_a_plug_are_not_in_its_way(engine, tmp_path, monkeypatch):
    """Wires come out of the plug on J2, where any other part would be reported."""
    pytest.importorskip('cadquery')
    from mirum_terminal import build
    monkeypatch.setattr(build, '_draw', lambda *a, **k: (_ for _ in ()).throw(build.BuildError('not here')))
    for name, text in (('row', ROW), ('block', BLOCK), ('drive', BOARD), ('thing', '''language mirum "0.8"; device thing { use assembly body = row;
      part V1 = body.t1 { voltage = 12 V; gives = 3 A; } part PCB1 = body.pcb; part R1 = body.t2 { resistance = 47 ohm; }
      net PLUS = [V1.a, PCB1.J1.1]; net GND = [V1.b, PCB1.J1.2]; net COIL = [PCB1.J2.1, R1.a]; net OUT = [PCB1.J2.2, R1.b]; simulate op; check current(R1) >= 200 mA; }''')):
        (tmp_path / f'{name}.mir').write_text(text)
    folder, result = finish.make(tmp_path / 'thing.mir', root=tmp_path / 'out', engine=engine)
    assert not [c['name'] for c in result['checks'] if not c['passed']]
    assert any('there is room for a plug' in c['name'] or 'plug on J2' in c['name'] for c in result['checks']), [c['name'] for c in result['checks']]
    assert not any('Wire' in n for n in result['notes'] if 'Not touching' in n)


# ------------------------------------------------------------------ the examples
LANTERN = EXAMPLE.parents[1] / 'lantern' / 'lantern.mir'


@real
def test_the_lantern_lights_alike_all_around(engine):
    it = finish.load(LANTERN)
    there, result = it.plan(engine)
    amps = [result.peak(f'D{k}', 'anode') for k in range(1, 9)]
    assert len(there) == 16 and max(amps) - min(amps) < 1e-4 and 0.015 < min(amps) < 0.02
    assert all(r['passed'] for r in it.judge(result))
    colors = {w.net: w.color for w in there}
    assert colors['GND'] == 'black' and colors['PLUS'] == 'red' and len(set(colors.values())) == 10
    page = wiring.page('Lantern', it, finish.rows(it, there, result), [])
    spots = [float(x) for x in re.findall(r'<rect x="[0-9.]+" y="[0-9.]+" width="10"', page) and re.findall(r'<rect x="([0-9.]+)" y="[0-9.]+" width="10"', page)]
    assert len(spots) == len(set(spots)) == 7 + 6 + 16  # no line down lies on a line up

@real
def test_the_desk_fan_is_built_with_its_wires(engine, tmp_path, monkeypatch):
    cq = pytest.importorskip('cadquery')
    from mirum_terminal import build
    monkeypatch.setattr(build, '_draw', lambda *a, **k: (_ for _ in ()).throw(build.BuildError('not here')))
    folder, result = finish.make(EXAMPLE, root=tmp_path, engine=engine)
    assert not [c['name'] for c in result['checks'] if not c['passed']]
    solids = cq.importers.importStep(str(folder / 'desk-fan.step')).solids().vals()
    record = json.loads((folder / 'device.json').read_text())
    for w in record['wires']:
        gauge, bare = int(w['size'].split()[0]), 3.0  # mm without insulation, both ends together
        much = math.pi / 4 * (wires.across(gauge) ** 2 * (w['way_mm'] - bare) + wires.bare(gauge) ** 2 * bare)
        assert any(s.Volume() == pytest.approx(much, rel=0.004) for s in solids), w['wire']
        ends = [record['parts'][p]['terminals'][t] for p, _, t in (w[k].partition('.') for k in ('from', 'to'))]
        assert all(math.dist(a, b) < 1e-3 for a, b in zip(ends, (w['way'][0], w['way'][-1])))
        assert w['cut_mm'] >= w['way_mm'] + device.SPARE and w['cut_mm'] % 5 == 0
    with open(folder / 'wires.csv', newline='') as f:
        assert [r['wire'] for r in csv.DictReader(f)] == [w['wire'] for w in record['wires']] == ['PLUS_1', 'SAFE_1', 'ON_1', 'GND_1']
    page = (folder / 'wiring.html').read_text()
    assert '<script' not in page and all(w['wire'] in page for w in record['wires']) and page.count('<circle') == 8
    # What it saved of its source gives the same device again.
    again = finish.load(folder / 'device' / 'desk-fan.mir')
    assert again.nets == finish.load(EXAMPLE).nets and again.parts.keys() == {'BT1', 'F1', 'S1', 'M1'}


def test_a_hostile_name_stays_text_on_the_page():
    it = of_blocks('  part V1 = body.t1 { voltage = 5 V; }\n  part R1 = body.t2 { resistance = 5 ohm; }\n  net PLUS = [V1.a, R1.a];\n  net GND = [V1.b, R1.b];', 2)
    listed = [{'wire': '<img src=x>', 'net': 'PLUS', 'from': 'V1.a', 'to': 'R1.a', 'size': '24 AWG', 'color': 'red', 'cut_mm': 10, 'way_mm': 5, 'amps': 1, 'lost': 0, 'warm': 40, 'stands': 3, 'beside': 1}]
    page = wiring.page('<b>x</b>', it, listed, [{'name': '<script>1</script>', 'passed': False}])
    assert '<img' not in page and '<script' not in page and '<b>' not in page


def test_the_command_builds_a_device_by_its_file(monkeypatch, tmp_path, capsys):
    seen = {}
    monkeypatch.setattr(finish, 'make', lambda path, **k: seen.update(path=path, **k) or (tmp_path, {'checks': [{'name': 'x', 'passed': False}], 'facts': [], 'notes': [], 'files': []}))
    assert cli.main(['build', str(EXAMPLE), '--no-view', '--out', str(tmp_path)]) == 1
    assert seen['path'] == EXAMPLE and seen['root'] == tmp_path and '1 of 1 checks did not pass' in capsys.readouterr().out


def test_the_editor_says_what_to_open_instead():
    from mirum_terminal import editor
    with pytest.raises(SizeError, match='Open the assembly that it names'):
        editor._read(EXAMPLE)
