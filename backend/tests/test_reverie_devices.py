"""Reverie 0.8: devices. What compiles, what does not and where the message points, and that nothing older changes."""
import json

import pytest
from hypothesis import given, settings, strategies as st
from tests.hypothesis_profiles import examples

from engineering.language.device import CHECKS, COLORS, SIZES, compile_device
from engineering.language.diagnostics import ReverieError
from engineering.language.formatter import format_source

FAN = '''language mirum "0.8";
// A fan on a battery.
device desk_fan {
  use assembly body = desk_fan_body;
  let most = 250 mA;
  part BT1 = body.pack { charge = 0.8; }
  part F1 = body.fuse;
  part S1 = body.panel.rocker { closed = 1; }
  part M1 = body.fans.2;
  net PLUS = [BT1.plus, F1.a];
  net SAFE = [F1.b, S1.a];
  net ON = [S1.b, M1.plus];
  net GND = [BT1.minus, M1.minus];
  wire GND { size = "22 AWG"; color = "black"; spare = 30 mm; }
  simulate op;
  simulate transient { step = 1 us; stop = 1 ms; }
  check voltage(ON) >= 11 V;
  check voltage(PLUS, ON) <= 1 V;
  check current(M1) <= most;
  check power(M1) <= 3 W;
  check lost <= 200 mV;
  check lost(GND) <= 100 mV;
  check runtime >= 6 h;
  check wiring;
}
'''


def test_the_record_says_what_the_source_says():
    r = compile_device(FAN).record
    assert (r['device'], r['body']) == ('desk_fan', {'name': 'body', 'unit': 'assembly', 'target': 'desk_fan_body', 'by': 'name'})
    assert [(p['name'], p['at'], p['says']) for p in r['parts']] == [
        ('BT1', ['pack'], {'charge': 0.8}), ('F1', ['fuse'], {}), ('S1', ['panel', 'rocker'], {'closed': 1}), ('M1', ['fans', '2'], {})]
    assert r['nets']['ON'] == ['S1.b', 'M1.plus'] and r['wires'] == {'GND': {'size': '22 AWG', 'color': 'black', 'spare': 30}}
    assert r['simulate'] == {'op': {}, 'transient': {'step': 1e-6, 'stop': 1e-3}}
    assert [(c['kind'], c.get('subjects'), c.get('limit')) for c in r['checks']] == [
        ('voltage', ['ON'], 11), ('voltage', ['PLUS', 'ON'], 1), ('current', ['M1'], 0.25), ('power', ['M1'], 3), ('lost', [], 0.2), ('lost', ['GND'], 0.1), ('runtime', [], 21600), ('wiring', None, None)]
    assert {c['kind'] for c in r['checks']} == set(CHECKS)


def test_the_same_source_gives_the_same_bytes():
    assert compile_device(FAN).ir_bytes == compile_device(FAN.encode()).ir_bytes
    assert compile_device(FAN).ir_sha256 != compile_device(FAN.replace('0.8;', '0.7;', 2).replace('"0.7"', '"0.8"')).ir_sha256


def test_formatting_changes_nothing_and_stays():
    once = format_source(FAN)
    strip = lambda text: {k: v for k, v in compile_device(text).record.items() if k != 'provenance'}
    assert format_source(once) == once and strip(once) == strip(FAN) and '// A fan on a battery.' in once


@pytest.mark.parametrize('old, new, code, line, says', [
    ('device desk_fan', 'part desk_fan', 'MEL-C043', 3, 'A 0.8 file is a device'),
    ('  use assembly body = desk_fan_body;\n', '', 'MEL-C043', 5, 'starts with the assembly'),
    ('  let most', '  use part more = more;\n  let most', 'MEL-C043', 5, 'wires one assembly'),
    ('body.pack', 'boddy.pack', 'MEL-C006', 6, 'like body.motor'),
    ('body.pack', 'body', 'MEL-C006', 6, 'like body.motor'),
    ('charge = 0.8', 'charge = 80', 'MEL-C012', 6, 'from 0 to 1'),
    ('charge = 0.8', 'charge = 3 V', 'MEL-C010', 6, 'plain number'),
    ('charge = 0.8', 'smell = 1', 'MEL-C003', 6, 'part takes'),
    ('part F1', 'part fuse', 'MEL-C037', 7, 'like M1'),
    ('part F1', 'part BT1', 'MEL-C005', 7, 'already defined'),
    ('[BT1.plus, F1.a]', '[BT1.plus]', 'MEL-C038', 10, 'joins one terminal to nothing'),
    ('[F1.b, S1.a]', '[F1.b, F1.a]', 'MEL-C038', 11, 'already in the net PLUS'),
    ('[F1.b, S1.a]', '[F1.b, Q9.a]', 'MEL-C006', 11, 'not a part of this device'),
    ('[F1.b, S1.a]', '[F1, S1.a]', 'MEL-C009', 11, 'a terminal is a part and its terminal'),
    ('[F1.b, S1.a]', '[3 mm, S1.a]', 'MEL-C009', 11, 'list of terminals'),
    ('net GND', 'net MINUS', 'MEL-C006', 14, 'is not a net'),
    ('"22 AWG"', '"21 AWG"', 'MEL-C013', 14, 'one of'),
    ('"black"', '"pink"', 'MEL-C013', 14, 'one of'),
    ('step = 1 us', 'step = 1 s', 'MEL-C012', 16, 'shorter than stop'),
    ('simulate op', 'simulate ac', 'MEL-C002', 15, 'op or transient'),
    ('voltage(ON) >= 11 V', 'voltage(ON) >= 11 A', 'MEL-C010', 17, 'voltage'),
    ('current(M1)', 'current(ON)', 'MEL-C006', 19, 'not a part'),
    ('power(M1) <=', 'power(M1) >=', 'MEL-C039', 20, '<= a limit'),
    ('check runtime >= 6 h;', 'check runtime;', 'MEL-C039', 23, 'check runtime >= 6 h'),
    ('check wiring;', 'check wires;', 'MEL-C002', 24, 'Known are'),
    ('check wiring;', 'net LATE = [M1.plus, S1.b];', 'MEL-C043', 24, 'checks last'),
    ('check wiring;', 'track PLUS { width = 1 mm; }', 'MEL-C043', 24, 'It holds let, use, part'),
])
def test_a_slip_is_found_where_it_is(old, new, code, line, says):
    assert old in FAN
    with pytest.raises(ReverieError, match='.') as caught:
        compile_device(FAN.replace(old, new, 1))
    d = caught.value.diagnostic
    assert (d.code, d.span.start.line) == (code, line) and says in d.message, d


def test_a_device_needs_ground_and_a_simulation_for_its_checks():
    with pytest.raises(ReverieError, match='.') as caught:
        compile_device(FAN.replace('net GND', 'net MINUS').replace('wire GND', 'wire MINUS').replace('lost(GND)', 'lost(MINUS)'))
    assert 'net called GND' in caught.value.diagnostic.message
    with pytest.raises(ReverieError) as caught:
        compile_device('\n'.join(line for line in FAN.split('\n') if 'simulate' not in line))
    assert 'needs simulate' in caught.value.diagnostic.message


NAMES = st.sampled_from(['PLUS', 'OUT', 'A', 'SENSE', 'wire', 'spare', 'run'])


@settings(max_examples=examples(150))
@given(st.data())
def test_a_device_keeps_every_number_and_name(data):
    """Written out and read again: every length and time comes back in the units of the record."""
    n = data.draw(st.integers(2, 9))
    spare, size, color = data.draw(st.integers(0, 1000)), data.draw(st.sampled_from(SIZES)), data.draw(st.sampled_from(COLORS))
    hours, name = data.draw(st.integers(1, 5000)), data.draw(NAMES)
    text = f'''language mirum "0.8"; device d {{ use assembly body = b; {" ".join(f"part M{k} = body.row.{k};" for k in range(1, n + 1))}
      net {name} = [{", ".join(f"M{k}.plus" for k in range(1, n + 1))}]; net GND = [{", ".join(f"M{k}.minus" for k in range(1, n + 1))}];
      wire {name} {{ size = "{size}"; color = "{color}"; spare = {spare / 10} cm; }} simulate op; check runtime >= {hours} min; }}'''
    r = compile_device(text).record
    assert r['wires'][name] == {'size': size, 'color': color, 'spare': spare} and r['checks'][0]['limit'] == hours * 60
    assert [p['at'] for p in r['parts']] == [['row', str(k)] for k in range(1, n + 1)] and len(r['nets'][name]) == n
    json.dumps(r)
