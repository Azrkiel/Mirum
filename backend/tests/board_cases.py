"""Right and wrong boards for each word of Reverie 0.6 (LANGUAGE-0.6.md section 11), frozen by their SHA-256.

A case is a small board with some of its lines changed. A wrong one names the code it is refused with and the text at which
the diagnostic starts.
"""
from __future__ import annotations

import hashlib
import json

BASE = {
    'lets': ['let wide = 0.4 mm;'],
    'stack': [],
    'outline': ['outline { size = [30 mm, 20 mm]; }'],
    'limits': [],
    'hole': [],
    'part': ['part J1 = connector { package = "header-2"; at = [5 mm, 10 mm]; }',
             'part R1 = resistor { package = "0603"; at = [14 mm, 14 mm]; value = 1 kohm; }',
             'part R2 = resistor { package = "0603"; at = [22 mm, 10 mm]; value = 2 kohm; }'],
    'net': ['net IN = [J1.1, R1.1];', 'net OUT = [R1.2, R2.1];', 'net GND = [J1.2, R2.2];'],
    'source': ['source V1 = dc { plus = IN; minus = GND; voltage = 9 V; }'],
    'track': [],
    'via': [],
    'simulate': ['simulate op;'],
    'check': [],
}


def text(head='language mirum "0.6";', unit='board', name='divider', tail='', **changed) -> str:
    parts = {**BASE, **changed}
    lines = [f'  {line}' for section in parts.values() for line in section]
    return '\n'.join([head, f'{unit} {name} {{', *lines, '}']) + '\n' + tail


def one(section: str, line: str, **more) -> str:
    """The small board with one more line in a section."""
    return text(**{section: [*BASE[section], line], **more})


def instead(section: str, *lines: str, **more) -> str:
    return text(**{section: list(lines), **more})


def right() -> dict:
    size = 'outline { size = [30 mm, 20 mm]; }'
    four = {'stack': ['stack { layers = 4; }']}
    single = {'stack': ['stack { layers = 1; }']}
    part = lambda kind, package, more='': one('part', f'part X1 = {kind} {{ package = "{package}"; at = [9 mm, 4 mm]; {more} }}')
    return {
        'board': [text(), text(name='b'), text(name='a_1_b'), text(tail='// after it\n'), text(name='x' * 64),
                  text(check=['check rules;']), instead('source', simulate=[]), text(lets=[]),
                  text(head='// first\nlanguage mirum "0.6"; // the version'), text(simulate=[], check=[]),
                  'language mirum "0.6"; board b { outline { size = [9 mm, 9 mm]; } }\n'],
        'stack': [one('stack', f'stack {{ {f} }}') for f in (
            '', 'layers = 1;', 'layers = 2;', 'layers = 4;', 'thickness = 0.8 mm;', 'copper = 70 um;', 'inner_copper = 35 um;',
            'material = "Polyimide";', 'layers = 4; thickness = 1.0 mm; copper = 0.018 mm; inner_copper = 17.5 um; material = "FR4";',
            'thickness = 2 * 0.8 mm;', 'layers = 1 + 1;')],
        'outline': [instead('outline', f'outline {{ {f} }}') for f in (
            'size = [30 mm, 20 mm];', 'size = [3 cm, 20 mm]; corner = 2 mm;', 'size = [30 mm, 20 mm]; corner = 0 mm;',
            'size = [30 mm, 20 mm]; corner = 10 mm;', 'points = [[0 mm, 0 mm], [30 mm, 0 mm], [0 mm, 20 mm]];',
            'points = [[-5 mm, 0 mm], [30 mm, 0 mm], [30 mm, 20 mm], [0 mm, 20 mm]];', 'size = [1 in, 1 in];',
            'size = [75 * wide, 20 mm];', 'corner = wide; size = [30 mm, 20 mm];', 'size = [2 m, 2 m];')],
        'limits': [one('limits', f'limits {{ {f} }}') for f in (
            '', 'clearance = 0.15 mm;', 'track_width = 0.15 mm;', 'edge = 0.3 mm;', 'hole = 0.2 mm;', 'hole_to_hole = 0.5 mm;',
            'via = 0.45 mm;', 'ring = 0.13 mm;', 'drill = 0.2 mm;', 'clearance = wide / 2; edge = 0 mm;')],
        'hole': [one('hole', f'hole {n} {{ at = {p}; drill = {d}; }}') for n, p, d in (
            ('H1', '[3 mm, 3 mm]', '3.2 mm'), ('H2', '[0 mm, 0 mm]', '1 mm'), ('M3_1', '[3 mm, 3 mm]', '3.2 mm'), ('H10', '[27 mm, 17 mm]', '2 * 1.1 mm'),
            ('h1', '[3 mm, 3 mm]', '0.5 mm'), ('H1', '[-3 mm, 3 mm]', '3 mm'), ('H1', '[wide, wide]', 'wide'), ('H007', '[1 cm, 1 cm]', '0.125 in'),
            ('SCREW1', '[3 mm, 3 mm]', '4.3 mm'), ('H1', '[3000 um, 3 mm]', '3200 um'))],
        'part': [part('resistor', '0805', 'value = 4.7 kohm;'), part('capacitor', '0603', 'value = 100 nF;'), part('inductor', '1210', 'value = 10 uH;'),
                 part('polarized_capacitor', 'radial-5', 'value = 100 uF; side = "top";'), part('diode', 'SMA', 'model = ".model d D (IS=1e-14)";'),
                 part('zener', 'SOD-123', 'value = "5V1";'), part('led', 'LED-5', 'turn = 90 deg;'), part('npn', 'SOT-23', 'side = "bottom"; turn = -45 deg;'),
                 part('pnp', 'TO-92', 'pins = [["1", "C"], ["2", "B"], ["3", "E"]];'), part('nmos', 'TO-220'), part('pmos', 'SOT-23'),
                 part('potentiometer', 'trimmer', 'value = "10k";'), part('crystal', 'HC-49', 'value = "16MHz";'), part('fuse', '1206'), part('button', 'button-6'),
                 part('connector', 'screw-2'), part('chip', 'SOIC-8', 'pins = [["8", "VCC", "power_in"], ["4", "GND", "power_in"]];'),
                 part('resistor', 'no-such-package', 'value = 1 ohm;')],
        'net': [one('part', 'part X1 = chip { package = "SOIC-16"; at = [15 mm, 5 mm]; }', net=[*BASE['net'], f'net {n} = [{p}];']) for n, p in (
            ('A', 'X1.1, X1.2'), ('b', 'X1.10, X1.11'), ('NET_1', 'X1.1, X1.2, X1.3'), ('CLK', 'X1.CLK, X1.3'), ('A1', 'X1.1, X1.16'),
            ('via_net', 'X1.1, X1.2'), ('LONG_NAME_OF_A_NET', 'X1.1, X1.9'), ('N', 'X1.via, X1.2'), ('N', 'X1.net, X1.source'), ('N', 'X1.8, X1.9'))],
        'source': [instead('source', s) for s in (
            'source V1 = dc { plus = IN; minus = GND; voltage = 5 V; }', 'source V2 = dc { voltage = -12 V; plus = IN; minus = GND; }',
            'source VIN1 = dc { plus = IN; minus = GND; voltage = 3300 mV; }', 'source V1 = dc { plus = IN; minus = GND; voltage = 9 V + 200 mV; }',
            'source V1 = dc { plus = IN; minus = GND; voltage = 20 mA * 250 ohm; }', 'source V1 = sine { plus = IN; minus = GND; peak = 1 V; frequency = 50 Hz; }',
            'source V1 = sine { plus = IN; minus = GND; peak = 1 V; frequency = 1 kHz; offset = 2.5 V; }', 'source V1 = dc { plus = GND; minus = IN; voltage = 0 V; }',
            'source V1 = sine { plus = IN; minus = GND; peak = 325 V; frequency = 1 / (20 ms); }', 'source V1 = dc { plus = IN; minus = GND; voltage = 1 W / (100 mA); }')],
        'track': [one('track', 'track ' + t) for t in (
            'IN { width = wide; points = [J1.1, R1.1]; }', 'IN { width = 0.3 mm; points = [J1.1, [5 mm, 14 mm], R1.1]; layer = "top"; }',
            'OUT { width = 0.3 mm; points = [R1.2, R2.1]; bend = "x_first"; }', 'OUT { width = 0.3 mm; points = [R1.2, R2.1]; bend = "y_first"; }',
            'OUT { width = 0.3 mm; points = [R1.2, R2.1]; bend = "diagonal"; }', 'OUT { width = 0.3 mm; points = [R1.2, R2.1]; bend = "none"; }',
            'GND { width = 12 * 0.0254 mm; points = [[1 mm, 1 mm], [2 mm, 1 mm]]; layer = "bottom"; }')] + [
            one('track', 'track GND { width = 1 mm; points = [[1 mm, 1 mm], [2 mm, 1 mm]]; layer = "inner1"; }', **four),
            one('track', 'track GND { width = 1 mm; points = [[1 mm, 1 mm], [2 mm, 1 mm]]; layer = "inner2"; }', **four),
            one('track', 'track GND { width = 1 mm; points = [J1.2, R2.2]; }', **single)],
        'via': [one('via', f'via {n} {{ at = {p}; size = {s}; drill = {d}; }}') for n, p, s, d in (
            ('GND', '[10 mm, 5 mm]', '0.6 mm', '0.3 mm'), ('IN', '[10 mm, 5 mm]', '0.5 mm', '0.3 mm'), ('OUT', '[0 mm, 0 mm]', '1 mm', '0.5 mm'),
            ('GND', '[wide, 5 mm]', '2 * wide', 'wide'), ('GND', '[10 mm, 5 mm]', '600 um', '300 um'), ('GND', '[1 in, 5 mm]', '0.8 mm', '0.4 mm'),
            ('GND', '[10 mm, 19 mm]', '0.45 mm', '0.2 mm'), ('IN', '[20 mm, 5 mm]', '3 mm', '1 mm'), ('OUT', '[10 mm, 6 mm]', '0.7 mm', '0.35 mm'))] + [
            one('via', 'via GND { at = [9 mm, 5 mm]; size = 0.6 mm; drill = 0.3 mm; }', **four)],
        'automatic': [text(part=[p.replace(' at = [14 mm, 14 mm];', '') for p in BASE['part']], track=['automatic' + a], **more) for a, more in (
            (';', {}), (' { }', {}), (' { width = 0.3 mm; }', {}), (' { widths = [[GND, 0.5 mm]]; }', {}), (' { widths = [[GND, wide], [IN, 2 * wide]]; width = wide / 2; }', {}),
            (' { via = [0.6 mm, 0.3 mm]; }', {}), (' { via = [2 * wide, wide]; width = 0.2 mm; }', four), ('; // the engine does the rest', {}), (' { width = 300 um; }', single),
            (' { widths = []; }', {}))] + [text(part=[f'part {n} = {k} {{ package = "0603"; }}' for n, k in (('J1', 'chip'), ('R1', 'resistor'), ('R2', 'resistor'))],
                                                 track=['track IN { width = wide; points = [J1.1, R1.1]; }', 'automatic;', 'via GND { at = [9 mm, 5 mm]; size = 0.6 mm; drill = 0.3 mm; }'])],
        'simulate': [instead('simulate', *s) for s in (
            ['simulate op;'], ['simulate transient { step = 1 us; stop = 10 ms; }'], ['simulate ac { from = 10 Hz; to = 1 MHz; points = 20; }'],
            ['simulate op;', 'simulate transient { step = 1 ms; stop = 1 s; }'], ['simulate transient { stop = 3 us; step = 10 ns; }', 'simulate op;'],
            ['simulate op;', 'simulate ac { from = 1 Hz; to = 100 kHz; points = 1; }'], ['simulate op { }'], ['simulate transient { step = 0.5 ms; stop = 2 * 10 ms; }'],
            ['simulate ac { from = 0.1 Hz; to = 1 / (1 us); points = 1000; }'], [])],
        'check voltage': [one('check', f'check voltage({c};') for c in (
            'OUT) <= 7 V', 'OUT) >= 5 V', 'OUT, GND) <= 7 V', 'IN, OUT) >= 1 V', 'GND, OUT) <= 0 V', 'OUT) <= 6000 mV', 'OUT) >= -1 V', 'OUT) <= 9 V * 2 / 3 + 1 mV',
            'IN) <= 0.01 kV', 'IN) <= 1 A * 10 ohm')],
        'check current': [one('check', f'check current({c};') for c in (
            'R1) <= 20 mA', 'R1) >= 1 mA', 'R2) <= 0.02 A', 'V1) <= 1 A', 'R1) <= 9 V / (3 kohm) + 1 uA', 'R1) >= 0 A', 'R2) >= 10 uA', 'R1) <= 5000 uA', 'V1) >= 1 uA',
            'R2) <= 1 W / (5 V)')],
        'check power': [one('check', f'check power({c};') for c in (
            'R1) <= 100 mW', 'R2) <= 0.25 W', 'R1) <= 9 V * 3 mA', 'R1) <= 1 W', 'R2) <= 9 V * 9 V / (3 kohm)', 'R1) <= 0 W', 'R2) <= 62.5 mW', 'R1) <= 100 mW / 2',
            'R1) <= (0.1 W)', 'R2) <= 5 A * 5 A * 1 ohm')],
        'check rules': [one('check', 'check rules;'), instead('source', simulate=[], check=['check rules;']), one('check', 'check rules; // all of them'),
                        text(check=['check rules;', 'check works;']), text(check=['check rules;'], limits=['limits { edge = 1 mm; }']),
                        text(check=['check rules;'], stack=['stack { layers = 1; }']), text(check=['check current(R1) <= 1 A;', 'check rules;']),
                        text(check=['check rules;', 'check current(R1) <= 1 A;']), text(check=['check rules;'], hole=['hole H1 { at = [3 mm, 3 mm]; drill = 1 mm; }']),
                        instead('outline', 'outline { points = [[0 mm, 0 mm], [30 mm, 0 mm], [0 mm, 20 mm]]; }', check=['check rules;'])],
        'check works': [one('check', 'check works;'), text(check=['check works;', 'check rules;']), instead('simulate', 'simulate transient { step = 1 us; stop = 1 ms; }', check=['check works;']),
                        text(check=['check works;'], stack=['stack { copper = 70 um; }']), text(check=['check works;'], limits=['limits { clearance = 1 mm; }']),
                        text(check=['check works;', 'check voltage(OUT) <= 7 V;']), instead('source', 'source V1 = dc { plus = IN; minus = GND; voltage = 230 V; }', check=['check works;']),
                        instead('source', 'source V1 = sine { plus = IN; minus = GND; peak = 325 V; frequency = 50 Hz; }', check=['check works;']),
                        text(check=['check works;'], stack=['stack { material = "Polyimide"; }']), text(check=['check works;'], name='w')],
    } | {'_': [text(outline=[size])]}


def wrong() -> dict:
    """For each word: (text, code, where the diagnostic starts)."""
    P = 'part X1 = '
    row = lambda section, *cases: [(one(section, line), code, at) for line, code, at in cases]
    alone = lambda section, *cases: [(instead(section, *([line] if isinstance(line, str) else line)), code, at) for line, code, at in cases]
    return {
        'board': [(text(unit='design'), 'MEL-C036', 'design'), (text(unit='part'), 'MEL-C036', 'part divider'), (text(unit='assembly'), 'MEL-C036', 'assembly'),
                  (text(name='Divider'), 'MEL-S010', 'Divider'), (text(name='x' * 65), 'MEL-L007', 'x' * 65), (text(outline=[]), 'MEL-C004', 'divider'),
                  (text(tail='board b { }'), 'MEL-P007', 'board b'), (one('lets', 'sketch s { plane = "XY"; }'), 'MEL-C036', 'sketch'),
                  (one('lets', 'name x = R1;'), 'MEL-C036', 'name x'), (one('check', 'net LATE = [R1.1, R2.1];'), 'MEL-C036', 'net LATE'),
                  (one('net', P + 'chip { package = "SOIC-8"; at = [1 mm, 1 mm]; }'), 'MEL-C036', 'part X1'), (text(head='language mirum "0.5";'), 'MEL-P003', 'language'),
                  (one('lets', 'let wide = 1 mm;'), 'MEL-C005', 'wide = 1 mm'), (one('lets', 'let x = 5 parsecs;'), 'MEL-C011', '5 parsecs'),
                  (one('lets', 'let x = 5 V + 1 A;'), 'MEL-C010', '5 V + 1 A'), (one('lets', 'let x = 1 V / (1 V - 1 V);'), 'MEL-C024', '(1 V - 1 V)')],
        'stack': row('stack', ('stack { layers = 3; }', 'MEL-C012', '3;'), ('stack { layers = "2"; }', 'MEL-C009', '"2"'), ('stack { thickness = 0 mm; }', 'MEL-C012', '0 mm'),
                     ('stack { thickness = 1.6; }', 'MEL-C010', '1.6'), ('stack { copper = 35 uA; }', 'MEL-C010', '35 uA'), ('stack { colour = "green"; }', 'MEL-C003', 'colour'),
                     ('stack { layers = 2; layers = 4; }', 'MEL-C005', 'layers = 4'), ('stack { thickness = 0.05 mm; }', 'MEL-C012', 'stack'), ('stack { material = 4; }', 'MEL-C009', '4;'),
                     ('stack { material = "a\\nb"; }', 'MEL-C021', '"a')) + [(one('stack', 'stack { } stack { }'), 'MEL-C036', 'stack { }\n')],
        'outline': alone('outline', ('outline { }', 'MEL-C004', 'outline'), ('outline { size = [30 mm, 20 mm]; points = [[0 mm, 0 mm], [1 mm, 0 mm], [0 mm, 1 mm]]; }', 'MEL-C003', 'outline'),
                         ('outline { size = [30 mm]; }', 'MEL-C009', '[30 mm]'), ('outline { size = 30 mm; }', 'MEL-C009', '30 mm'), ('outline { size = [30 mm, 20 V]; }', 'MEL-C010', '20 V'),
                         ('outline { size = [0 mm, 20 mm]; }', 'MEL-C012', '0 mm'), ('outline { size = [3 m, 20 mm]; }', 'MEL-C012', '3 m'),
                         ('outline { size = [30 mm, 20 mm]; corner = 11 mm; }', 'MEL-C012', 'outline'), ('outline { points = [[0 mm, 0 mm], [1 mm, 0 mm]]; }', 'MEL-C009', '[[0'),
                         ('outline { points = [[0 mm, 0 mm], [1 mm, 0 mm], [1 mm]]; }', 'MEL-C009', '[1 mm]]'), ('outline { width = 30 mm; }', 'MEL-C003', 'width'),
                         (['outline { size = [30 mm, 20 mm]; }', 'outline { size = [31 mm, 20 mm]; }'], 'MEL-C036', 'outline { size = [31')),
        'limits': row('limits', ('limits { clearance = -0.1 mm; }', 'MEL-C012', '-0.1 mm'), ('limits { clearance = 0.2; }', 'MEL-C010', '0.2'), ('limits { gap = 0.2 mm; }', 'MEL-C003', 'gap'),
                      ('limits { drill = "0.3"; }', 'MEL-C009', '"0.3"'), ('limits { ring = 1 V; }', 'MEL-C010', '1 V'), ('limits { edge = [1 mm, 1 mm]; }', 'MEL-C009', '[1 mm'),
                      ('limits { via = 0.5 mm; via = 0.6 mm; }', 'MEL-C005', 'via = 0.6'), ('limits { hole = tall; }', 'MEL-C006', 'tall'), ('limits { edge = 1 mm }', 'MEL-P005', 'mm }'),
                      ('limits L1 { }', 'MEL-P004', 'L1'), ('limits { } limits { }', 'MEL-C036', 'limits { }\n')),
        'hole': row('hole', ('hole H { at = [1 mm, 1 mm]; drill = 1 mm; }', 'MEL-C037', 'H {'), ('hole H1 { at = [1 mm, 1 mm]; }', 'MEL-C004', 'H1'), ('hole H1 { drill = 1 mm; }', 'MEL-C004', 'H1'),
                    ('hole H1 { at = 1 mm; drill = 1 mm; }', 'MEL-C009', '1 mm;'), ('hole H1 { at = [1 mm, 1 mm]; drill = 0 mm; }', 'MEL-C012', '0 mm'),
                    ('hole H1 { at = [1 mm, 1 mm, 1 mm]; drill = 1 mm; }', 'MEL-C009', '[1 mm, 1 mm, 1'), ('hole H1 { at = [1 mm, 1 mm]; drill = 1 deg; }', 'MEL-C010', '1 deg'),
                    ('hole H1 { at = [1 mm, 1 mm]; drill = 1 mm; plated = "no"; }', 'MEL-C003', 'plated'), ('hole { at = [1 mm, 1 mm]; drill = 1 mm; }', 'MEL-P004', '{ at = [1'),
                    ('hole H1 { at = [1 mm, 1 mm]; drill = 1 mm; } hole H1 { at = [9 mm, 1 mm]; drill = 1 mm; }', 'MEL-C005', 'H1 { at = [9')),
        'part': row('part', (P + 'lamp { package = "0603"; at = [1 mm, 1 mm]; }', 'MEL-C002', 'lamp'), (P + 'resistor { at = [1 mm, 1 mm]; }', 'MEL-C004', 'X1'), (P + 'resistor { package = "0603"; }', 'MEL-C004', 'X1'),
                    ('part X = resistor { package = "0603"; at = [1 mm, 1 mm]; }', 'MEL-C037', 'X ='), ('part R1 = resistor { package = "0603"; at = [9 mm, 9 mm]; }', 'MEL-C005', 'R1 = resistor { package = "0603"; at = [9 mm, 9'),
                    (P + 'resistor { package = "0603"; at = [1 mm, 1 mm]; value = 100 nF; }', 'MEL-C010', '100 nF'), (P + 'capacitor { package = "0603"; at = [1 mm, 1 mm]; value = 1 kohm; }', 'MEL-C010', '1 kohm; }\n  net'),
                    (P + 'resistor { package = "0603"; at = [1 mm, 1 mm]; value = "1k"; }', 'MEL-C009', '"1k"'), (P + 'resistor { package = "0603"; at = [1 mm, 1 mm]; value = 0 ohm; }', 'MEL-C012', '0 ohm'),
                    (P + 'resistor { package = "0603"; at = [1 mm, 1 mm]; model = ".model x R"; }', 'MEL-C003', 'model ='), (P + 'diode { package = "SMA"; at = [1 mm, 1 mm]; model = ".include x.lib"; }', 'MEL-C009', '".include'),
                    (P + 'chip { package = "SOIC-8"; at = [1 mm, 1 mm]; pins = [["1", "A", "sings"]]; }', 'MEL-C013', '"sings"'), (P + 'chip { package = "SOIC-8"; at = [1 mm, 1 mm]; pins = [["1", "A"], ["1", "B"]]; }', 'MEL-C005', '["1", "B"]'),
                    (P + 'chip { package = "SOIC-8"; at = [1 mm, 1 mm]; pins = ["1", "A"]; }', 'MEL-C009', '"1", "A"]; '), (P + 'chip { package = "SOIC-8"; at = [1 mm, 1 mm]; side = "left"; }', 'MEL-C013', '"left"'),
                    (P + 'chip { package = "SOIC-8"; at = [1 mm, 1 mm]; turn = 90; }', 'MEL-C010', '90;'), (P + 'chip { package = SOIC; at = [1 mm, 1 mm]; }', 'MEL-C006', 'SOIC'), ('part X1 { package = "0603"; }', 'MEL-P004', '{ package = "0603"; }\n')),
        'net': row('net', ('net A = [R1.1, R2.1];', 'MEL-C038', 'R1.1, R2.1'), ('net A = [R9.1, R2.1];', 'MEL-C006', 'R9.1'), ('net A = [J1.3];', 'MEL-C038', 'net A'), ('net A = [];', 'MEL-C009', '[]'),
                   ('net A = J1.3;', 'MEL-C009', 'J1.3'), ('net A = [R1, R2];', 'MEL-C009', 'R1, R2'), ('net IN = [J1.3, J1.4];', 'MEL-C005', 'IN = [J1.3'), ('net R1 = [J1.3, J1.4];', 'MEL-C005', 'R1 = [J1.3'),
                   ('net A = [J1.3, J1.3];', 'MEL-C038', 'J1.3]'), ('net A = ["J1.3", J1.4];', 'MEL-C009', '"J1.3"'), ('net A { }', 'MEL-P004', '{ }'), ('net A = [J1.3 J1.4];', 'MEL-P004', 'J1.4]')),
        'source': alone('source', ('source V1 = dc { plus = IN; minus = GND; }', 'MEL-C004', 'V1'), ('source V1 = dc { plus = IN; minus = IN; voltage = 9 V; }', 'MEL-C038', 'V1'),
                        ('source V1 = dc { plus = IN; minus = LOW; voltage = 9 V; }', 'MEL-C006', 'LOW'), ('source V1 = dc { plus = IN; minus = GND; voltage = 9; }', 'MEL-C010', '9;'),
                        ('source V1 = dc { plus = IN; minus = GND; voltage = 9 A; }', 'MEL-C010', '9 A'), ('source B1 = dc { plus = IN; minus = GND; voltage = 9 V; }', 'MEL-C037', 'B1'),
                        ('source V1 = battery { plus = IN; minus = GND; voltage = 9 V; }', 'MEL-C002', 'battery'), ('source V1 = sine { plus = IN; minus = GND; peak = 1 V; }', 'MEL-C004', 'V1'),
                        ('source V1 = sine { plus = IN; minus = GND; peak = 1 V; frequency = 0 Hz; }', 'MEL-C012', '0 Hz'), ('source V1 = sine { plus = IN; minus = GND; peak = 1 V; frequency = 20 ms; }', 'MEL-C010', '20 ms'),
                        ('source V1 = dc { plus = J1.1; minus = GND; voltage = 9 V; }', 'MEL-C009', 'J1.1; minus'), ('source V = dc { plus = IN; minus = GND; voltage = 9 V; }', 'MEL-C037', 'V =')) + [
                  (text(net=['net IN = [J1.1, R1.1];', 'net LOW = [J1.2, R2.2];'], source=['source V1 = dc { plus = IN; minus = LOW; voltage = 9 V; }']), 'MEL-C039', 'V1')],
        'track': row('track', ('track IN { width = wide; points = [J1.1, R2.1]; }', 'MEL-C038', 'R2.1]; }'), ('track MID { width = wide; points = [J1.1, R1.1]; }', 'MEL-C006', 'MID'),
                     ('track IN { points = [J1.1, R1.1]; }', 'MEL-C004', 'IN { points'), ('track IN { width = wide; }', 'MEL-C004', 'IN { width'), ('track IN { width = wide; points = [J1.1]; }', 'MEL-C009', '[J1.1]; }'),
                     ('track IN { width = 0 mm; points = [J1.1, R1.1]; }', 'MEL-C012', '0 mm'), ('track IN { width = wide; points = [J1.1, R1.1]; layer = "inner1"; }', 'MEL-C013', '"inner1"'),
                     ('track IN { width = wide; points = [J1.1, R1.1]; bend = "round"; }', 'MEL-C013', '"round"'), ('track IN { width = wide; points = [J1.1, X9.1]; }', 'MEL-C006', 'X9.1'),
                     ('track IN { width = wide; points = [J1.1, [5 mm, 5 mm, 5 mm]]; }', 'MEL-C009', '[5 mm, 5 mm, 5'), ('track IN { width = wide; points = [[1 mm, 1 mm], [3 m, 1 mm]]; }', 'MEL-C012', '3 m'),
                     ('track IN = { width = wide; }', 'MEL-P004', '= { width')),
        'via': row('via', ('via GND { at = [1 mm, 1 mm]; size = 0.6 mm; }', 'MEL-C004', 'GND { at'), ('via GND { at = [1 mm, 1 mm]; size = 0.3 mm; drill = 0.3 mm; }', 'MEL-C012', 'via GND'),
                   ('via LOW { at = [1 mm, 1 mm]; size = 0.6 mm; drill = 0.3 mm; }', 'MEL-C006', 'LOW'), ('via GND { at = J1.2; size = 0.6 mm; drill = 0.3 mm; }', 'MEL-C006', 'J1.2; size'),
                   ('via GND { size = 0.6 mm; drill = 0.3 mm; }', 'MEL-C004', 'GND { size'), ('via GND { at = [1 mm, 1 mm]; size = 0.6; drill = 0.3 mm; }', 'MEL-C010', '0.6;'),
                   ('via GND { at = [1 mm, 1 mm]; size = 0.6 mm; drill = 0 mm; }', 'MEL-C012', '0 mm; }'), ('via GND { at = [1 mm, 1 mm]; size = 0.6 mm; drill = 0.3 mm; layer = "top"; }', 'MEL-C003', 'layer'),
                   ('via { at = [1 mm, 1 mm]; size = 0.6 mm; drill = 0.3 mm; }', 'MEL-P004', '{ at = [1 mm, 1 mm]; size')) + [
                (one('via', 'via GND { at = [1 mm, 1 mm]; size = 0.6 mm; drill = 0.3 mm; }', stack=['stack { layers = 1; }']), 'MEL-C038', 'via GND')],
        'automatic': row('track', ('automatic { width = 0 mm; }', 'MEL-C012', '0 mm; }'), ('automatic { width = 0.3; }', 'MEL-C010', '0.3; }'), ('automatic { widths = [[LOW, 1 mm]]; }', 'MEL-C006', 'LOW'),
                         ('automatic { widths = [[GND, 1 mm], [GND, 2 mm]]; }', 'MEL-C005', 'GND, 2 mm'), ('automatic { widths = [GND, 1 mm]; }', 'MEL-C009', 'GND, 1 mm'), ('automatic { widths = [[GND, 1 V]]; }', 'MEL-C010', '1 V'),
                         ('automatic { via = 0.6 mm; }', 'MEL-C009', '0.6 mm'), ('automatic { via = [0.3 mm, 0.6 mm]; }', 'MEL-C012', '[0.3 mm'), ('automatic { layers = 2; }', 'MEL-C003', 'layers'),
                         ('automatic; automatic;', 'MEL-C036', 'automatic;\n'), ('automatic GND;', 'MEL-P004', 'GND;'), ('automatic { widths = [[R1.1, 1 mm]]; }', 'MEL-C009', '[R1.1, 1 mm')) + [
                     (text(part=[*BASE['part'], 'part X1 = resistor { package = "0603"; turn = 90 deg; }'], track=['automatic;']), 'MEL-C003', '90 deg; }'),
                     (text(track=['automatic { via = [0.6 mm, 0.3 mm]; }'], stack=['stack { layers = 1; }']), 'MEL-C038', '[0.6 mm'),
                     (text(simulate=['simulate op;', 'automatic;']), 'MEL-C036', 'automatic')],
        'simulate': alone('simulate', ('simulate noise;', 'MEL-C002', 'noise'), ('simulate transient;', 'MEL-C004', 'transient'), ('simulate transient { step = 1 ms; }', 'MEL-C004', 'transient'),
                          ('simulate transient { step = 2 ms; stop = 1 ms; }', 'MEL-C012', 'simulate'), ('simulate transient { step = 1 mm; stop = 1 ms; }', 'MEL-C010', '1 mm; stop'),
                          ('simulate transient { step = 0 s; stop = 1 ms; }', 'MEL-C012', '0 s'), ('simulate ac { from = 1 kHz; to = 1 Hz; points = 10; }', 'MEL-C012', 'simulate'),
                          ('simulate ac { from = 1 Hz; to = 1 kHz; points = 1.5; }', 'MEL-C012', '1.5'), (['simulate op;', 'simulate op;'], 'MEL-C036', 'op;\n}'), ('simulate op { step = 1 ms; }', 'MEL-C003', 'step')) + [
                     (instead('source', simulate=['simulate op;']), 'MEL-C039', 'simulate')],
        'check voltage': row('check', ('check voltage(OUT) <= 7 A;', 'MEL-C010', '7 A'), ('check voltage(OUT) <= 7;', 'MEL-C010', '7;'), ('check voltage(MID) <= 7 V;', 'MEL-C006', 'MID'),
                             ('check voltage(OUT) == 7 V;', 'MEL-C039', 'voltage(OUT)'), ('check voltage(IN, OUT, GND) <= 7 V;', 'MEL-C039', 'GND) <='), ('check voltage(OUT, OUT) <= 7 V;', 'MEL-C005', 'OUT) <='),
                             ('check voltage;', 'MEL-C039', 'voltage;'), ('check voltage(R1.1) <= 7 V;', 'MEL-C009', 'R1.1) <='), ('check voltage() <= 7 V;', 'MEL-P004', ') <= 7 V'), ('check voltage(OUT);', 'MEL-P004', ';\n}')) + [
                          (instead('source', simulate=[], check=['check voltage(OUT) <= 7 V;']), 'MEL-C039', 'voltage(OUT)')],
        'check current': row('check', ('check current(J1) <= 1 A;', 'MEL-C039', 'J1) <='), ('check current(OUT) <= 1 A;', 'MEL-C006', 'OUT) <='), ('check current(R1) <= 1 V;', 'MEL-C010', '1 V'),
                             ('check current(R1) <= -1 A;', 'MEL-C012', '-1 A'), ('check current(R1, R2) <= 1 A;', 'MEL-C039', 'R2) <='), ('check current(R1.1) <= 1 A;', 'MEL-C009', 'R1.1) <='),
                             ('check current(R1) < 1 A;', 'MEL-C039', 'current(R1)'), ('check current;', 'MEL-C039', 'current;'), ('check current(R1) <= "1 A";', 'MEL-C009', '"1 A"'), ('check current(R9) <= 1 A;', 'MEL-C006', 'R9')) + [
                          (instead('simulate', 'simulate ac { from = 1 Hz; to = 1 kHz; points = 10; }', check=['check current(R1) <= 1 A;']), 'MEL-C039', 'current(R1)')],
        'check power': row('check', ('check power(R1) >= 1 W;', 'MEL-C039', 'power(R1)'), ('check power(R1) <= 1 V;', 'MEL-C010', '1 V'), ('check power(V1) <= 1 W;', 'MEL-C006', 'V1) <='), ('check power(J1) <= 1 W;', 'MEL-C039', 'J1) <='),
                           ('check power(R1) <= 1 V * 1 V;', 'MEL-C010', '1 V * 1 V'), ('check power(R1) <= -1 W;', 'MEL-C012', '-1 W'), ('check power;', 'MEL-C039', 'power;'), ('check power(OUT) <= 1 W;', 'MEL-C006', 'OUT) <='),
                           ('check power(R1, R2) <= 1 W;', 'MEL-C039', 'R2) <='), ('check power(R1) <= [1 W];', 'MEL-C009', '[1 W]')),
        'check rules': row('check', ('check rules(R1) <= 1 A;', 'MEL-C039', 'rules(R1)'), ('check rule;', 'MEL-C002', 'rule;'), ('check rules', 'MEL-P005', 'rules'), ('check;', 'MEL-P004', ';\n}'), ('check "rules";', 'MEL-P004', '"rules"'),
                           ('check rules = 1;', 'MEL-P005', 'rules = 1'), ('check no_interference;', 'MEL-C002', 'no_interference'), ('check clearance(R1) >= 1 mm;', 'MEL-C002', 'clearance(R1)'), ('check rules <= 1;', 'MEL-P005', 'rules <= 1'),
                           ('check rules { }', 'MEL-P005', 'rules { }')),
        'check works': row('check', ('check works(OUT) <= 1 V;', 'MEL-C039', 'works(OUT)'), ('check work;', 'MEL-C002', 'work;'), ('check works, rules;', 'MEL-P005', 'works, rules'), ('check Works;', 'MEL-C002', 'Works'),
                           ('check works = "yes";', 'MEL-P005', 'works = '), ('check works()', 'MEL-P004', ')\n'), ('check works 1 V;', 'MEL-P005', 'works 1 V'), ('check works; check;', 'MEL-P004', ';\n}')) + [
                        (instead('source', simulate=[], check=['check works;']), 'MEL-C039', 'works'),
                        (instead('simulate', 'simulate ac { from = 1 Hz; to = 1 kHz; points = 10; }', check=['check works;']), 'MEL-C039', 'works')],
    }


def right_areas() -> list:
    """The word area came later, so its cases are frozen by themselves."""
    four, single = {'stack': ['stack { layers = 4; }']}, {'stack': ['stack { layers = 1; }']}
    return [one('track', 'area ' + a) for a in (
        'GND { layer = "bottom"; }', 'GND { }', 'GND { layer = "top"; points = [[1 mm, 1 mm], [9 mm, 1 mm], [9 mm, 9 mm]]; }',
        'OUT { points = [[1 mm, 1 mm], [29 mm, 1 mm], [29 mm, 19 mm], [1 cm, 19 mm]]; clearance = 0.5 mm; }', 'IN { pads = "solid"; }',
        'GND { pads = "spokes"; gap = wide; spoke = 2 * wide; }', 'GND { least_width = wide; }', 'GND { clearance = 0 mm; gap = 0 mm; } // no gaps of its own')] + [
        one('track', 'area GND { layer = "inner1"; }', **four), one('track', 'area GND { layer = "inner2"; least_width = 0.3 mm; spoke = 0.3 mm; }', **four),
        one('track', 'area GND { }', **single),
        text(track=['area GND { layer = "bottom"; }', 'track IN { width = wide; points = [J1.1, R1.1]; }', 'area OUT { layer = "bottom"; }', 'automatic;']),
        text(lets=['let area = 1 mm;', 'let wide = 0.4 mm;'], track=['area GND { clearance = area; }'])]


def wrong_areas() -> list:
    return [(one('track', line), code, at) for line, code, at in (
        ('area LOW { layer = "bottom"; }', 'MEL-C006', 'LOW'), ('area GND { layer = "inner1"; }', 'MEL-C013', '"inner1"'), ('area GND { layer = bottom; }', 'MEL-C006', 'bottom; }'),
        ('area GND { points = [[1 mm, 1 mm], [9 mm, 1 mm]]; }', 'MEL-C009', '[[1 mm'), ('area GND { clearance = 0.3; }', 'MEL-C010', '0.3; }'), ('area GND { clearance = -1 mm; }', 'MEL-C012', '-1 mm'),
        ('area GND { least_width = 0 mm; }', 'MEL-C012', '0 mm'), ('area GND { pads = "cross"; }', 'MEL-C013', '"cross"'), ('area GND { width = 1 mm; }', 'MEL-C003', 'width'),
        ('area GND { spoke = 0.2 mm; }', 'MEL-C012', '0.2 mm'), ('area GND { pads = "solid"; gap = 1 mm; }', 'MEL-C003', '1 mm'), ('area { layer = "bottom"; }', 'MEL-P004', '{ layer'),
        ('area GND = [J1.2];', 'MEL-P004', '= ['), ('area GND;', 'MEL-P004', ';\n'), ('area GND { layer = "top"; layer = "bottom"; }', 'MEL-C005', 'layer = "bottom"'))] + [
        (text(simulate=['simulate op;', 'area GND { }']), 'MEL-C036', 'area GND'),
        (one('track', 'area GND { layer = "top"; }', stack=['stack { layers = 1; }']), 'MEL-C013', '"top"')]


def digest_of_areas() -> str:
    return hashlib.sha256(json.dumps([right_areas(), wrong_areas()], sort_keys=True).encode()).hexdigest()


# The words load, swing, frequency and pulse came with describing boards in plain words, and are frozen by themselves too.
_OUT = {'part': [*BASE['part'], 'part J2 = connector { package = "header-3"; at = [26 mm, 10 mm]; }'],
        'net': ['net IN = [J1.1, R1.1, J2.2];', 'net OUT = [R1.2, R2.1, J2.1];', 'net GND = [J1.2, R2.2, J2.3];']}
_FED = 'source V1 = dc { plus = IN; minus = GND; voltage = 9 V; }'
_TIME = 'simulate transient { step = 10 us; stop = 20 ms; }'


def _plugged(line: str, **more) -> str:
    return text(**{**_OUT, 'source': [_FED, line], **more})


def _wound(line: str, **more) -> str:
    return text(**{**_OUT, 'net': ['net IN = [J1.1, R1.1];', 'net OUT = [R1.2, R2.1, J2.1];', 'net GND = [J1.2, R2.2, J2.3];'], 'source': [_FED, line], **more})


def _moving(line: str, **more) -> str:
    return text(**{'simulate': [_TIME], 'check': [line], **more})


def right_loads() -> list:
    named = [*BASE['part'], 'part J2 = connector { package = "header-3"; at = [26 mm, 10 mm]; pins = [["1", "SIG"], ["2", "PLUS"], ["3", "MINUS"]]; }']
    two = [*_OUT['part'], 'part J3 = connector { package = "screw-2"; at = [26 mm, 16 mm]; }']
    return [_plugged(f'load J2 {{ {f} }}') for f in (
        'from = J1; current = 500 mA;', 'current = 0.5 A; from = J1;', 'from = J1; current = 100 uA;', 'from = J1; current = 5 V / (10 ohm);',
        'from = J1; current = 2 * 250 mA;')] + [
        _plugged('load J2 { from = J1; current = 1 A; } // while it starts'),
        _plugged('load J2 { from = J1; current = 1 A; }', part=named, net=['net IN = [J1.1, R1.1, J2.PLUS];', 'net OUT = [R1.2, R2.1, J2.SIG];', 'net GND = [J1.2, R2.2, J2.MINUS];']),
        text(part=two, net=['net IN = [J1.1, R1.1, J2.2, J3.1];', 'net OUT = [R1.2, R2.1, J2.1];', 'net GND = [J1.2, R2.2, J2.3, J3.2];'],
             source=[_FED, 'load J2 { from = J1; current = 1 A; }', 'load J3 { from = J1; current = 2 A; }']),
        text(**_OUT, lets=['let load = 1 A;', 'let wide = 0.4 mm;'], source=[_FED, 'load J2 { from = J1; current = load; }']),
        _plugged('load J2 { from = J1; current = 1 A; }', simulate=[_TIME], check=['check works;']),
        _plugged('load J1 { from = J2; current = 1 A; }')]


def wrong_loads() -> list:
    sine = 'source V1 = sine { plus = IN; minus = GND; peak = 9 V; frequency = 50 Hz; }'
    return [(_plugged(line), code, at) for line, code, at in (
        ('load J9 { from = J1; current = 1 A; }', 'MEL-C006', 'J9'), ('load R1 { from = J1; current = 1 A; }', 'MEL-C039', 'R1 {'), ('load J2 { from = J9; current = 1 A; }', 'MEL-C006', 'J9'),
        ('load J2 { from = R1; current = 1 A; }', 'MEL-C039', 'R1; current'), ('load J2 { from = J2; current = 1 A; }', 'MEL-C038', 'J2; current'), ('load J2 { from = J1.1; current = 1 A; }', 'MEL-C009', 'J1.1; current'),
        ('load J2 { current = 1 A; }', 'MEL-C004', 'J2 {'), ('load J2 { from = J1; }', 'MEL-C004', 'J2 {'), ('load J2 { from = J1; current = 1 V; }', 'MEL-C010', '1 V'),
        ('load J2 { from = J1; current = 0 A; }', 'MEL-C012', '0 A'), ('load J2 { from = J1; current = 1 A; power = 1 W; }', 'MEL-C003', 'power'), ('load J2;', 'MEL-P004', ';\n'),
        ('load J2 { from = J1; current = 1 A; } load J2 { from = J1; current = 2 A; }', 'MEL-C005', 'J2 { from = J1; current = 2 A'))] + [
        (_plugged('load J2 { from = J1; current = 1 A; }', source=['load J2 { from = J1; current = 1 A; }', _FED]), 'MEL-C039', 'J2 {'),
        (_plugged('', source=[sine, 'load J2 { from = J1; current = 1 A; }']), 'MEL-C039', 'J2 {'),
        (_plugged('', net=['net IN = [J1.1, R1.1];', 'net OUT = [R1.2, R2.1, J2.1];', 'net GND = [J1.2, R2.2, J2.3];'], source=[_FED, 'load J2 { from = J1; current = 1 A; }']), 'MEL-C039', 'J2 {'),
        (_plugged('', source=[_FED], simulate=['simulate op;', 'load J2 { from = J1; current = 1 A; }']), 'MEL-C036', 'load J2')]


def right_resistances() -> list:
    named = [*BASE['part'], 'part J2 = connector { package = "header-3"; at = [26 mm, 10 mm]; pins = [["1", "SIG"], ["2", "PLUS"], ["3", "FREE"]]; }']
    nets = ['net IN = [J1.1, R1.1, J2.PLUS];', 'net OUT = [R1.2, R2.1, J2.SIG];', 'net GND = [J1.2, R2.2];']
    three = [*_OUT['part'], 'part J3 = connector { package = "screw-2"; at = [26 mm, 16 mm]; }']
    return [_wound(f'load J2 {{ {f} }}') for f in (
        'resistance = 8 ohm;', 'resistance = 6 ohm; inductance = 2 mH;', 'inductance = 330 uH; resistance = 0.5 kohm;', 'resistance = 9 V / (300 mA);', 'resistance = 100 mohm;',
        'resistance = 2 * 4 ohm;')] + [
        _wound('load J2 { resistance = 8 ohm; } // a motor that is held still'),
        _wound('load J2 { resistance = 8 ohm; }', check=['check current(J2) <= 2 A;']),
        _wound('load J2 { resistance = 8 ohm; }', check=['check current(J2) >= 1 mA; check current(R1) <= 1 A;']),
        _wound('load J2 { resistance = coil; inductance = 2 mH; }', lets=['let coil = 8 ohm;', 'let wide = 0.4 mm;'], simulate=[_TIME]),
        text(part=named, net=nets, source=[_FED, 'load J2 { resistance = 8 ohm; }']),
        text(part=three, net=['net IN = [J1.1, R1.1, J3.1];', 'net OUT = [R1.2, R2.1, J2.1];', 'net GND = [J1.2, R2.2, J2.3, J3.2];'],
             source=[_FED, 'load J2 { resistance = 8 ohm; }', 'load J3 { from = J1; current = 1 A; }'])]


def wrong_resistances() -> list:
    return [(_wound(line), code, at) for line, code, at in (
        ('load J2 { inductance = 2 mH; }', 'MEL-C004', 'J2 {'), ('load J2 { }', 'MEL-C004', 'J2 {'), ('load J2 { resistance = 8 ohm; current = 1 A; }', 'MEL-C003', '1 A'),
        ('load J2 { from = J1; resistance = 8 ohm; }', 'MEL-C003', 'J1; res'), ('load J2 { from = J1; current = 1 A; inductance = 2 mH; }', 'MEL-C003', 'J1; cur'),
        ('load J2 { resistance = 0 ohm; }', 'MEL-C012', '0 ohm'), ('load J2 { resistance = 8 ohm; inductance = 0 mH; }', 'MEL-C012', '0 mH'), ('load J2 { resistance = 8 V; }', 'MEL-C010', '8 V'),
        ('load J2 { resistance = 8 ohm; inductance = 2 mF; }', 'MEL-C010', '2 mF'), ('load R1 { resistance = 8 ohm; }', 'MEL-C039', 'R1 {'), ('load J2 { resistance = 8 ohm; watts = 1 W; }', 'MEL-C003', 'watts'))] + [
        (_wound('load J2 { resistance = 8 ohm; }', check=['check current(J1) <= 2 A;']), 'MEL-C039', 'J1) <='),
        (_plugged('load J2 { from = J1; current = 1 A; }', check=['check current(J2) <= 2 A;']), 'MEL-C039', 'J2) <='),
        (_wound('load J2 { resistance = 8 ohm; }', check=['check power(J2) <= 2 W;']), 'MEL-C039', 'J2) <='),
        (_plugged('load J2 { resistance = 8 ohm; }'), 'MEL-C039', 'J2 {'),  # a third pin is wired too
        (_wound('load J2 { resistance = 8 ohm; }', net=['net IN = [J1.1, R1.1];', 'net OUT = [R1.2, R2.1];', 'net GND = [J1.2, R2.2, J2.3, J2.1];']), 'MEL-C039', 'J2 {')]


_LIMITS = {'swing': ('3 V', '10 mV', '0.004 kV', '20 mA * 250 ohm', '1 V + 2 V', '0 V', '9 V / 3', '2500 mV', '9 V - 1 uV'),
           'frequency': ('50 Hz', '1 kHz', '2 MHz', '1 / (20 ms)', '45 Hz + 5 Hz', '0.5 Hz', '0 Hz', '2 * 25 Hz', '3 / (1 s)'),
           'pulse': ('1.5 ms', '10 us', '800 ns', '1 s', '1 ms + 500 us', '0 s', '3 ms / 2', '1 / (1 kHz)', '10 kohm * 100 nF')}


def right_moving() -> dict:
    return {word: [_moving(f'check {word}(OUT) {"<=" if k % 2 else ">="} {limit};') for k, limit in enumerate(limits)] + [
        _moving(f'check {word}(IN) >= {limits[0]};', simulate=['simulate op;', _TIME]),
        _moving(f'check {word}(OUT) <= {limits[1]};', lets=[f'let {word} = 1 mm;', 'let wide = 0.4 mm;'])] for word, limits in _LIMITS.items()}


def wrong_moving() -> dict:
    out = {}
    for word, limits in _LIMITS.items():
        good = limits[0]
        out[word] = [(_moving(line), code, at) for line, code, at in (
            (f'check {word}(OUT) >= 7 A;', 'MEL-C010', '7 A'), (f'check {word}(OUT) >= 7;', 'MEL-C010', '7;'), (f'check {word}(LOW) >= {good};', 'MEL-C006', 'LOW'),
            (f'check {word}(OUT) == {good};', 'MEL-C039', f'{word}(OUT)'), (f'check {word}(OUT, GND) >= {good};', 'MEL-C039', 'GND) >='), (f'check {word};', 'MEL-C039', f'{word};'),
            (f'check {word}(R1.1) >= {good};', 'MEL-C009', 'R1.1)'), (f'check {word}(R1) >= {good};', 'MEL-C006', 'R1)'), (f'check {word}(OUT) >= -{good};', 'MEL-C012', f'-{good}'),
            (f'check {word}(OUT) >= "{good}";', 'MEL-C009', f'"{good}"'))] + [
            (text(check=[f'check {word}(OUT) >= {good};']), 'MEL-C039', f'{word}(OUT)'),
            (_moving(f'check {word}(OUT) >= {good};', simulate=['simulate ac { from = 1 Hz; to = 1 kHz; points = 10; }']), 'MEL-C039', f'{word}(OUT)')]
    return out


def digest_of_loads_and_moving() -> str:
    return hashlib.sha256(json.dumps([right_loads(), wrong_loads(), right_moving(), wrong_moving()], sort_keys=True).encode()).hexdigest()


def digest_of_resistances() -> str:
    return hashlib.sha256(json.dumps([right_resistances(), wrong_resistances()], sort_keys=True).encode()).hexdigest()


def digest() -> str:
    return hashlib.sha256(json.dumps([right(), wrong()], sort_keys=True).encode()).hexdigest()
