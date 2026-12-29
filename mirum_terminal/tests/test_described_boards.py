"""Circuit boards from a description. The model is a stand-in: nothing here calls OpenAI. Where the engine is a stand-in too, the test says what the
simulation shows. With MIRUM_CIRCUIT_ENGINE set, the last tests run the real one."""
import json
import math
import os
import re
from pathlib import Path

import pytest
from hypothesis import example, given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import build, cli, describe
from mirum_terminal.circuits import board, described
from mirum_terminal.circuits.engine import Engine
from mirum_terminal.shapes import SizeError
from mirum_terminal.signin import Store
from mirum_terminal.tests.test_board import Pretend, data_of, made, report
from mirum_terminal.tests.test_circuits import real
from mirum_terminal.tests.test_cli import _chatgpt, menu
from mirum_terminal.tests.test_describe import replies

SERVO = described.example()
LAMP = Path(board.__file__).parents[2] / 'examples' / 'assemblies' / 'lamp-case'


def text(parts=(), nets=(), rest='', head='outline { size = [40 mm, 30 mm]; }'):
    lines = ['language mirum "0.6";', 'board small {', head, *parts, *nets, rest, '}']
    return '\n'.join(lines)


# A resistor on a supply. What Mirum asks of a described board is tried by leaving something out.
DIVIDER = {
    'parts': ['part J1 = connector { package = "header-2"; }', 'part J2 = connector { package = "header-2"; }',
              'part R1 = resistor { package = "0805"; value = 1 kohm; }', 'part R2 = resistor { package = "0805"; value = 2 kohm; }'],
    'nets': ['net VCC = [J1.1, R1.1];', 'net OUT = [R1.2, R2.1, J2.1];', 'net GND = [J1.2, R2.2, J2.2];'],
    'rest': 'source V1 = dc { plus = VCC; minus = GND; voltage = 9 V; } automatic; simulate op; check voltage(OUT) >= 5 V; check rules; check works;'}


def divider(**change):
    return text(**{**DIVIDER, **change})


def answer(source=SERVO, **more):
    return json.dumps({'kind': 'board', 'title': 'Servo board', 'reverie': source, 'assumed': ['It runs from 5 V.'], **more})


# ------------------------------------------------------------------ what comes back from ChatGPT

def test_a_board_is_an_answer_with_values_that_can_be_changed():
    drafted = describe.draft(replies(answer()), 'a servo board')
    assert drafted.board and drafted.shape.id == 'servo-board' and drafted.assumed == ('It runs from 5 V.',) and drafted.asked == 1
    sizes = {s.key: (s.label, s.default, s.unit) for s in drafted.shape.sizes}
    assert sizes['supply'] == ('Supply', 5.0, 'V') and sizes['R7'] == ('R7, resistor 0805', 2.2, 'kohm') and 'Q1' not in sizes and 'small' not in sizes
    changed = drafted.shape.spec({'R7': 2.7, 'supply': 6.0}).decode()
    assert changed == SERVO.replace('value = 2.2 kohm; }   // sets how', 'value = 2.7 kohm; }   // sets how').replace('supply = 5 V', 'supply = 6.0 V')
    assert drafted.shape.spec({}) == SERVO.encode()
    with pytest.raises(SizeError, match='above zero'):
        drafted.shape.spec({'R7': 0.0})
    assert describe.draft(replies(json.dumps(drafted.reply)), 'x').source == drafted.source  # what goes back is what came


def test_a_slip_in_a_board_goes_back_with_the_compilers_words():
    ask = replies(answer(SERVO.replace('net DRIVE = [R4.2,', 'net DRIVE = [R4.1,')), answer())
    assert describe.draft(ask, 'a servo board').asked == 2
    assert 'R4.1 is already in the net SECOND' in ask.calls[1] and 'MEL-C038' in ask.calls[1]


@pytest.mark.parametrize('source, says', [
    (divider(rest='automatic; check rules;'), 'no source or no simulation'),
    (divider(rest=DIVIDER['rest'].replace('check works;', '')), 'needs check works;'),
    (divider(rest=DIVIDER['rest'].replace('check rules; check works;', '')), 'check rules; and check works;'),
    (divider(rest=DIVIDER['rest'].replace('check voltage(OUT) >= 5 V;', '')), 'No check says what'),
    (divider(rest=DIVIDER['rest'].replace('simulate op;', 'simulate transient { step = 1 us; stop = 1 ms; }')), 'Every source is dc'),
    (divider(rest=DIVIDER['rest'].replace('simulate op;', 'simulate transient { step = 1 ns; stop = 1 s; }')), 'more than 100,000 steps'),
    (divider(rest=DIVIDER['rest'].replace('9 V', '230 V')), 'only up to 60 V'),
    (divider(rest=DIVIDER['rest'].replace('dc { plus = VCC; minus = GND; voltage = 9 V; }', 'sine { plus = VCC; minus = GND; peak = 325 V; frequency = 50 Hz; }')), 'only up to 60 V'),
    (divider(parts=[*DIVIDER['parts'], 'part D1 = led { package = "0805"; }']), 'D1 has no model'),
    (text(['part J1 = connector { package = "header-2"; }'], [], 'automatic;'), 'check rules;'), (text(), 'no parts'),
    (SERVO.replace('"0.6"', '"0.5"'), 'language mirum "0.6"'), ('import os', 'language mirum "0.6"'),
    (SERVO.replace('let supply = 5 V;', 'let supply = 5 V; let a = 3.3333; ' + ' '.join(f'let {q} = {p} * {p};' for p, q in zip('abcdefghijklmnop', 'bcdefghijklmnopq'))), 'too long to work')],
    ids=['no-simulation', 'no-works', 'neither', 'no-measure', 'nothing-moves', 'too-long', 'mains', 'mains-sine', 'no-model', 'no-rules', 'empty', 'old-language', 'python', 'huge-number'])
def test_a_board_that_could_hide_a_failure_is_not_taken(source, says):
    ask = replies(answer(source), answer(source), answer(source))
    with pytest.raises(SizeError, match=re.escape(says)):
        describe.draft(ask, 'a board')
    assert len(ask.calls) == 3 and says in ask.calls[1]


def test_a_board_around_a_chip_needs_no_simulation_and_says_so():
    chip = text(['part J1 = connector { package = "header-2"; }', 'part U1 = chip { package = "SOIC-8"; pins = [["1", "GND"], ["8", "VCC"]]; }'],
                ['net VCC = [J1.1, U1.VCC];', 'net GND = [J1.2, U1.GND];'], 'automatic; check rules;')
    compiled = board.compile_source(chip.encode())
    assert describe.draft(replies(answer(chip)), 'x').board and 'nobody knows yet whether it does its job' in described.untested(compiled)[0]
    assert '    pin 8 (VCC): VCC' in '\n'.join(described.listing(compiled))


def test_a_question_that_comes_too_late_is_an_ordinary_message():
    """It once left the program with a traceback: a repair is not where questions are answered."""
    first = describe.draft(replies(answer()), 'a board')
    with pytest.raises(SizeError, match='ChatGPT asks: Which supply\\? Add the answer'):
        describe.repair(replies('{"kind": "question", "question": "Which supply?"}'), 'a board', first, 'it does nothing')
    with pytest.raises(SizeError, match='could not model this: Too big'):
        describe.repair(replies('{"kind": "cannot", "reason": "Too big"}'), 'a board', first, 'it does nothing')


def test_the_guide_is_short_enough_and_names_every_word():
    from engineering.language.board import CHECKS, KINDS
    assert len(describe.instructions(True)) < 65_536  # the limit the sign-in service sets
    guide = described.GUIDE
    assert all(f'check {c}' in guide for c in CHECKS) and all(re.search(rf'\b{k}\b', guide) for k in KINDS)
    assert described.shape(SERVO.encode(), 'Servo')  # the example passes what Mirum asks of others
    assert json.dumps(SERVO) not in guide and SERVO in describe.instructions()


# ------------------------------------------------------------------ what a voltage does over time

def wave(period, duty, low, high, rounds=12, edge=0.01, points=400):
    """A signal with straight edges that is up for ``duty`` of each round, between the middles of its edges."""
    x = [k * period / points for k in range(rounds * points + 1)]

    def at(t):
        p = (t / period) % 1
        near = lambda c: (p - c + edge / 2) / edge
        rise, fall = near(0.25), near(0.25 + duty)
        return low + (high - low) * (0 if rise <= 0 else rise if rise < 1 else 1 if fall <= 0 else 1 - fall if fall < 1 else 0)
    return x, [at(t) for t in x]


@settings(max_examples=examples(100))
@given(st.floats(1e-6, 10), st.floats(0.05, 0.7), st.floats(-50, 50), st.floats(0.01, 50))
def test_a_wave_is_measured_as_it_was_made(period, duty, low, size):
    found = board.movement(*wave(period, duty, low, low + size))
    assert found['hertz'] == pytest.approx(1 / period, rel=1e-3)
    assert found['pulse'] == pytest.approx((duty * period,) * 2, rel=0.02)
    assert (found['low'], found['high']) == pytest.approx((low, low + size), abs=1e-9 * (abs(low) + size) + 1e-12)


@settings(max_examples=examples(100))
@given(st.floats(-60, 60), st.lists(st.floats(-1, 1), min_size=20, max_size=60))
@example(4.192, [0.0] * 20)
def test_a_net_that_stands_still_never_repeats(volts, noise):
    x = list(range(len(noise)))
    found = board.movement(x, [volts + 1e-5 * n for n in noise])
    assert found['hertz'] is None and found['pulse'] is None


def test_what_stops_or_moves_once_does_not_repeat():
    x, y = wave(1, 0.5, 0, 5, rounds=20)
    assert board.movement(x, [v if t < 14 else 0 for t, v in zip(x, y)])['hertz'] is None  # it stops
    assert board.movement(x, [5 * min(1, max(0, t - 15)) for t in x])['hertz'] is None  # one step
    assert board.movement(x, [5 * math.exp(-t) * math.sin(2 * math.pi * t) for t in x])['hertz'] is None  # it dies away
    late = board.movement(x, [0 if t < 12.6 else v for t, v in zip(x, y)])  # it starts late, in the middle of a round
    assert late['pulse'] == pytest.approx((0.5, 0.5), rel=0.02) and late['hertz'] == pytest.approx(1, rel=1e-3)


@pytest.mark.parametrize('op', ['<=', '>='])
@pytest.mark.parametrize('kind', ['frequency', 'pulse'])
def test_a_dead_net_fails_whichever_way_the_limit_goes(kind, op):
    assert board._worst({'kind': kind, 'op': op}, [(None, [5.0]), ([0, 1, 2, 3], [5.0] * 4)]) is None


# ------------------------------------------------------------------ the command and the menu

def running(hertz=50.0, up=1.5e-3):
    """What the simulation answers for a servo board that works, or for a dead one."""
    x, y = wave(1 / hertz, up * hertz, 0.1, 4.2) if hertz else ([0, 0.1, 0.2, 0.3], [4.2] * 4)
    return {'status': 'pass', 'results': [{'x': {'values': x}, 'signals': None}]}, y


@pytest.fixture
def tried(monkeypatch, tmp_path):
    """The command with an engine that shows ``shown``, one after the other for each board it is given."""
    monkeypatch.setenv('MIRUM_HOME', str(tmp_path))
    engines, folders = [], []

    def go(*shown):
        left = list(shown)

        def circuit(request):
            said, y = running(*engines[0].now)
            x = said['results'][0]['x']
            still = lambda w: [0.001 if w.startswith(('I', 'P')) else 0.0] * len(y)
            return {**said, 'results': [{'x': x, 'signals': [{'name': w, 'values': y if w == 'V(SIGNAL)' else still(w)} for w in request['watch']]}]}

        def make(request):
            engine.now = left.pop(0) if len(left) > 1 else left[0]
            engine.boards.append(request['board'])
            return {**made(), 'files': {f'servo_pulse.{e}': '' for e in ('kicad_pcb', 'kicad_sch', 'kicad_pro')}}
        engine = Pretend(make=make, board=report(), circuit=circuit)
        engine.boards = []
        engines[:] = [engine]
        monkeypatch.setattr(board, 'find_engine', lambda say: b'')
        monkeypatch.setattr(board, 'Engine', lambda module: engine)

        def run(job, *, name, timeout_s, root=None, say=print, given=None):
            raise build.BuildError('no CAD here')
        monkeypatch.setattr(build, 'run', run)
        monkeypatch.setattr(build, 'default_root', lambda: tmp_path / 'out')
        monkeypatch.setattr(cli, 'open_view', lambda screen, folder: folders.append(folder))
        return engine
    go.folders = folders
    return go


GOOD, DEAD = (50.0,), (0,)


def test_a_described_board_is_tried_shown_and_saved(tried, monkeypatch, capsys):
    engine = tried(GOOD)
    account = _chatgpt(monkeypatch, answer())
    assert cli.main(['describe', 'a servo board', '--yes']) == 0
    out = capsys.readouterr().out
    assert len(account.asked) == 1 and len(engine.boards) == 1
    assert 'Assumed: It runs from 5 V.' in out and 'V1: 5 V between VCC and GND' in out and '    pin 1: SIGNAL' in out and 'draws 500 mA from J1' in out
    assert 'SIGNAL goes between 100 mV and 4.2 V at 50 Hz, and is up for 1.5 ms each time.' in out and 'ok  frequency(SIGNAL) >= 40 Hz  50 Hz' in out
    notes = ' '.join(data_of(tried.folders[0])['notes'])
    assert 'ChatGPT wrote this board from: "a servo board"' in notes and 'Nobody has built this board' in notes and 'SIGNAL goes between' in notes
    assert (tried.folders[0] / 'servo_pulse.mir').read_text(encoding='utf-8') == SERVO


def test_a_board_that_does_nothing_goes_back_with_what_the_simulation_showed(tried, monkeypatch, capsys):
    tried(DEAD, GOOD)
    account = _chatgpt(monkeypatch, answer(), answer())
    assert cli.main(['describe', 'a servo board', '--yes']) == 0
    sent = account.asked[1][1]
    assert 'frequency(SIGNAL) >= 40 Hz does not hold' in sent and 'SIGNAL does not move. It stays at 4.2 V' in sent and '"board"' in sent
    assert 'it is not right yet' in capsys.readouterr().out


def test_a_board_that_stays_dead_is_shown_and_marked(tried, monkeypatch, capsys):
    tried(DEAD)
    account = _chatgpt(monkeypatch, *[answer()] * 9)
    assert cli.main(['describe', 'a servo board', '--yes', '--no-view']) == 1
    out = capsys.readouterr().out
    assert len(account.asked) == 1 + describe.MAX_REPAIRS and 'does not move. It stays at 4.2 V' in out and 'does not do what was asked for' in out
    assert 'no  pulse(SIGNAL) >= 1.4 ms' in out and 'ok  works' in out  # the copper stands it, and that says nothing about the job


def test_the_menu_asks_shows_the_values_and_tries_them_again(tried, monkeypatch, tmp_path):
    engine = tried(GOOD, (40.0, 2e-3), GOOD)
    question = json.dumps({'kind': 'question', 'question': 'The board that drives a servo, or its mechanism?'})
    account = _chatgpt(monkeypatch, question, answer())
    monkeypatch.setattr(cli, 'login', lambda *a, **k: None)
    said = menu(monkeypatch, Store(tmp_path), 'd', 'a servo motor', 'the board', '9 2.7', '', '', 'q')
    assert 'The board that drives a servo, or its mechanism? the board' in account.asked[1][1]
    first, second = said.index('is up for 1.5 ms'), said.index('With your values:')
    assert first < said.index('R7, resistor 0805   2.2 kohm') < second < said.index('is up for 2 ms') and 'no  pulse(SIGNAL) <= 1.6 ms' in said[second:]
    assert [next(p['value'] for p in b['parts'] if p['name'] == 'R7') for b in engine.boards] == ['2.2k', '2.7k'] and len(tried.folders) == 1
    assert 'value = 2.7 kohm' in (tried.folders[0] / 'servo_pulse.mir').read_text(encoding='utf-8')


def test_going_back_saves_nothing(tried, monkeypatch, tmp_path):
    tried(GOOD)
    _chatgpt(monkeypatch, answer())
    monkeypatch.setattr(cli, 'login', lambda *a, **k: None)
    menu(monkeypatch, Store(tmp_path), 'd', 'a servo board', 'b', 'q')
    assert not tried.folders and not (tmp_path / 'out').exists()


def test_what_the_engine_refuses_goes_back_with_its_line(tried, monkeypatch, capsys):
    engine = tried(GOOD)
    engine.answers['make'] = {'status': 'refused', 'refusal': {'message': 'R7 has the package 0805x, which is not known'}}
    account = _chatgpt(monkeypatch, *[answer()] * 9)
    assert cli.main(['describe', 'a servo board', '--yes']) == 1
    assert len(account.asked) == 3 and 'MEL-X006' in account.asked[1][1] and 'line 26' in account.asked[1][1]
    assert 'could not write a board that Mirum can make' in capsys.readouterr().err


def test_a_note_names_what_no_simulation_knows_and_what_nothing_is_plugged_into():
    source = divider(parts=[*DIVIDER['parts'], 'part U1 = chip { package = "SOIC-8"; }', 'part S1 = button { package = "button-6"; }'])
    it = board.from_reverie(source.encode(), Pretend(make=made()))
    assert it.notes == ['U1 (chip) and S1 (button) are not simulated: the simulation runs as if they were not on the board. So nothing here says whether the board does its job with them.']
    assert described.untested(it.compiled) == ['Nothing was plugged into J2 in the simulation, so a current that something draws there is not in these results.']


# ------------------------------------------------------------------ which way a current takes

def test_a_supply_with_two_connectors_is_known_where_the_board_leaves_no_doubt():
    fed = lambda source: board.feeders(board.compile_source(source.encode()))
    assert fed(divider()) == {'V1': 'J1'} and fed(SERVO) == {'V1': 'J1'}
    assert fed(SERVO.replace('load J2 { from = J1; current = servo_current; }', '')) == {}  # either could be the supply
    assert fed(SERVO.replace('load J2 { from = J1;', 'load J1 { from = J2;')) == {'V1': 'J2'}


def test_every_current_that_enters_a_net_leaves_it():
    """Of the servo board, with a stand-in that gives each part a current of its own."""
    it = board.from_reverie(SERVO.encode(), Pretend(make={**made(), 'files': {'servo_pulse.kicad_sch': ''.join(
        f'(property "Reference" "{q}" x) (property "Sim.Pins" "1=B 2=E 3=C")' for q in ('Q1', 'Q2', 'Q3')) + '(property "Reference" "D1") (property "Sim.Pins" "1=K 2=A")'}}))
    amps = {}

    def circuit(request):
        amps.update({w: 0.001 * (k + 1) for k, w in enumerate(request['watch'])})
        return {'status': 'pass', 'results': [{'x': {'values': [0, 1]}, 'signals': [{'name': w, 'values': [v, v]} for w, v in amps.items()]}]}
    ways = {(f['from'], f['to']): f['amps'] for f in board.flows(it, Pretend(circuit=circuit))['currents']}
    assert ways['J1.1', 'J2.2'] == ways['J2.3', 'J1.2'] == 0.5  # the servo
    assert ways['J1.1', 'R6.1'] == amps['I(R6)'] and ways['R3.2', 'J1.2'] == amps['I(R3)']  # what the board draws is there beside it
    assert ways['J1.2', 'Q3.2'] == amps['Ie(Q3)'] and all('J1.' in a + b for a, b in ways)


# ------------------------------------------------------------------ the real engine

@pytest.fixture(scope='module')
def engine():
    return Engine(Path(os.environ['MIRUM_CIRCUIT_ENGINE']).read_bytes())


def attempt(source, engine):
    return board.attempt(board.from_reverie(source.encode(), engine), engine)


@real
def test_the_example_in_the_guide_does_its_job(engine):
    found = attempt(SERVO, engine)
    assert found.good and not board.trouble(found), found.checks
    assert re.fullmatch(r'SIGNAL goes between .* at 49\.\d+ Hz, and is up for 1\.4\d+ ms each time\.', found.shown[0])


@real
@pytest.mark.parametrize('part', ['R4 = resistor { package = "0805"; value = 10', 'R8 = resistor { package = "0805"; value = 150'])
def test_a_dead_servo_board_is_found_out_though_its_copper_works(engine, part):
    found = attempt(SERVO.replace(f'{part} kohm', f'{part} Mohm'), engine)
    verdicts = {c['text']: c['verdict'] for c in found.checks}
    assert verdicts['works'] == verdicts['rules'] == 'passed' and verdicts['frequency(SIGNAL) >= 40 Hz'] == 'failed'
    assert board.trouble(found) and 'SIGNAL' in found.shown[0]


@real
def test_every_package_and_model_of_the_guide_is_one_that_the_engine_knows(engine):
    listed = described.GUIDE.split('Packages: ')[1].split('Models,')[0]
    names = [n for n in re.findall(r'[A-Za-z0-9.\-]+', listed) if re.search(r'\d', n) or n.endswith(('-n', 'xn')) or n in ('SMA', 'SMB', 'trimmer')]
    pins = {'n': 8, 'LQFP-32': 32, 'LQFP-48': 48, 'LQFP-64': 64, 'SOT-23': 3, 'SOT-23-5': 5, 'SOT-23-6': 6, 'SOT-223': 3, 'TO-92': 3, 'TO-220': 3, 'trimmer': 3}
    assert len(names) > 35
    for name in names:
        many = 16 if name.endswith('2xn') else 8 if name.endswith('-n') else pins.get(name, 2)
        kind = 'chip' if many > 3 or name.startswith(('SOT', 'TO')) else 'potentiometer' if many == 3 else 'button'
        kind = 'connector' if name.startswith(('header', 'screw')) else kind
        package = name[:-1] + '8' if name.endswith('n') else name
        source = text([f'part X1 = {kind} {{ package = "{package}"; }}', 'part R1 = resistor { package = "0805"; value = 1 ohm; }'],
                      [f'net A = [X1.{many}, R1.1];'], 'automatic; check rules;', 'outline { size = [90 mm, 60 mm]; }')
        assert board.from_reverie(source.encode(), engine), name
    models = re.findall(r'"(\.model (\w+) (\w+) [^"]*)"', described.GUIDE)
    assert len(models) == 7
    for line, name, what in models:
        # A diode carries 10 mA in the way it is used, and a transistor is on.
        if what == 'D':
            parts, nets = [f'part D1 = diode {{ package = "SMA"; model = "{line}"; }}'], ['net VCC = [J1.1, R1.1];', 'net OUT = [R1.2, D1.cathode];' if name == 'z5v1' else 'net OUT = [R1.2, D1.anode];',
                                                                                        'net GND = [J1.2, D1.anode];' if name == 'z5v1' else 'net GND = [J1.2, D1.cathode];']
            low, high = {'fast': (0.6, 1), 'schottky': (0.15, 0.4), 'z5v1': (4.9, 5.4), 'red': (1.7, 2.1), 'white': (2.8, 3.4)}[name]
        else:
            nmos = what == 'NMOS'
            parts = [f'part Q1 = {what.lower()} {{ package = "SOT-23"; model = "{line}"; }}', 'part R2 = resistor { package = "0805"; value = 10 kohm; }']
            gate, top, bottom = ('G', 'D', 'S') if nmos else ('B', 'C', 'E')
            nets = [f'net VCC = [J1.1, R1.1, R2.1];', f'net OUT = [R1.2, Q1.{top}];', f'net BASE = [R2.2, Q1.{gate}];', f'net GND = [J1.2, Q1.{bottom}];']
            low, high = 0, 0.2
        source = text([DIVIDER['parts'][0], DIVIDER['parts'][2], *parts], nets, 'source V1 = dc { plus = VCC; minus = GND; voltage = 12 V; } automatic; simulate op; '
                      f'check voltage(OUT) >= {low} V; check voltage(OUT) <= {high} V; check rules; check works;')
        assert attempt(source, engine).good, (line, attempt(source, engine).checks)


@real
def test_the_currents_of_a_shared_supply_are_what_the_engine_finds_without_the_second_connector(engine):
    """The servo board without the servo on its supply: there the engine works out the nets by itself."""
    alone = SERVO.replace('load J2 { from = J1; current = servo_current; }', '').replace('J1.1, J2.2,', 'J1.1,').replace('J1.2, J2.3,', 'J1.2,')
    theirs = {n['name']: n.get('amps') for n in attempt(alone, engine).report['nets']}
    small = board.from_reverie(SERVO.replace('servo_current = 500 mA', 'servo_current = 0.001 uA').encode(), engine)
    ways = board.flows(small, engine)['currents']
    for net, pad in (('VCC', 'J1.1'), ('GND', 'J1.2')):
        whole = sum(f['amps'] * (1 if (f['from'] == pad) == (net == 'VCC') else -1) for f in ways if pad in (f['from'], f['to']))
        assert theirs[net] <= whole * 1.001 and whole == pytest.approx(theirs[net], rel=0.1), net  # never less than there is
    big = {n['name']: n.get('amps') for n in attempt(SERVO.replace('servo_current = 500 mA', 'servo_current = 2 A'), engine).report['nets']}
    assert big['VCC'] == pytest.approx(2, rel=0.01) and big['SIGNAL'] == pytest.approx(theirs['SIGNAL'], rel=1e-3)


@real
def test_a_board_with_two_sources_and_a_transistor_is_decided(engine):
    source = text(['part J1 = connector { package = "screw-2"; }', 'part J2 = connector { package = "header-2"; }', 'part D1 = led { package = "0805"; model = ".model red D (IS=1e-18 N=1.6 RS=2)"; }',
                   'part Q1 = nmos { package = "TO-220"; model = ".model power NMOS (VTO=1.5 KP=20 RD=0.02 RS=0.02)"; }', 'part R1 = resistor { package = "2512"; value = 100 ohm; }',
                   'part R2 = resistor { package = "0805"; value = 10 kohm; }'],
                  ['net VCC = [J1.1, D1.anode];', 'net MIDDLE = [D1.cathode, R1.1];', 'net LOW = [R1.2, Q1.D];', 'net SIGNAL = [J2.1, R2.1, Q1.G];', 'net GND = [J1.2, J2.2, R2.2, Q1.S];'],
                  'source V1 = dc { plus = VCC; minus = GND; voltage = 12 V; } source V2 = dc { plus = SIGNAL; minus = GND; voltage = 5 V; } automatic; simulate op; '
                  'check current(D1) >= 90 mA; check rules; check works;')
    found = attempt(source, engine)
    assert found.good, (found.checks, board.unsettled(found.report))
    assert next(n['amps'] for n in found.report['nets'] if n['name'] == 'GND') == pytest.approx(0.1, rel=0.05)


@real
@pytest.mark.parametrize('names', [
    {'D1': 'cathode', 'D2': 'K', 'D3': 'cathode', 'C2': 'minus', 'Q1': 'E', 'Q2': 'E', 'M1': 'S', 'L1': '2'},
    {'D1': '1', 'D2': '1', 'D3': '1', 'C2': '2', 'Q1': '3', 'Q2': '1', 'M1': '2', 'L1': '2'}], ids=['by-name', 'by-number'])
def test_every_kind_of_part_can_stand_on_a_shared_supply(engine, names):
    """Each part between its own resistor and GND, which two connectors have. The engine takes each way of a current only at a pin that is there."""
    small, red = '.model small NPN (IS=2e-14 BF=250)', '.model red D (IS=2e-18 N=2 RS=2)'
    parts = {'D1': f'led {{ package = "LED-5"; model = "{red}"; }}', 'D2': f'diode {{ package = "DO-41"; model = "{red}"; }}', 'D3': 'zener { package = "SOD-123"; model = ".model z D (IS=1e-14 BV=5)"; }',
             'C2': 'polarized_capacitor { package = "radial-5"; value = 10 uF; }', 'L1': 'inductor { package = "1206"; value = 1 mH; }', 'Q1': f'npn {{ package = "TO-220"; model = "{small}"; }}',
             'Q2': f'npn {{ package = "TO-92"; model = "{small}"; pins = [["1", "E"], ["2", "B"], ["3", "C"]]; }}',
             'M1': 'nmos { package = "SOT-23"; model = ".model m NMOS (VTO=2 KP=1)"; }'}
    other = {'D1': 'anode', 'D2': 'anode', 'D3': 'anode', 'C2': 'plus', 'L1': '1', 'Q1': 'C', 'Q2': 'C', 'M1': 'D'}
    lines = [DIVIDER['parts'][0], DIVIDER['parts'][1], *(f'part {n.replace("M1", "Q3")} = {what}' for n, what in parts.items())]
    nets, supply, ground, gates = [], ['J1.1'], ['J1.2', 'J2.2'], []
    for k, n in enumerate(parts, 1):
        real_name = n.replace('M1', 'Q3')
        lines.append(f'part R{k} = resistor {{ package = "0805"; value = {k} kohm; }}')
        nets.append(f'net N{k} = [R{k}.2, {real_name}.{other[n]}];')
        supply.append(f'R{k}.1')
        ground.append(f'{real_name}.{names[n]}')
        if n in ('Q1', 'Q2', 'M1'):
            lines.append(f'part R{k + 20} = resistor {{ package = "0805"; value = 100 kohm; }}')
            supply.append(f'R{k + 20}.1')
            gates.append(f'net B{k} = [R{k + 20}.2, {real_name}.{"G" if n == "M1" else "B"}];')
    source = text(lines, [f'net VCC = [{", ".join(supply)}];', *nets, *gates, f'net GND = [{", ".join(ground)}];'],
                  'source V1 = dc { plus = VCC; minus = GND; voltage = 9 V; } automatic; simulate op; check rules; check works;', 'outline { size = [80 mm, 60 mm]; }')
    it = board.from_reverie(source.encode(), engine)
    ways = board.flows(it, engine)['currents']
    leaves = sum(f['amps'] * (1 if f['to'] == 'J1.2' else -1) for f in ways if 'J1.2' in (f['from'], f['to']))
    supplied = board.ask(it, engine, {'schematic': 'small.kicad_sch', 'analyses': ['.op'], 'watch': ['I(V1)']})['results'][0]['signals'][0]['values'][0]
    assert leaves == pytest.approx(-supplied, rel=1e-6)  # what the supply gives comes back, so no part counts the wrong way round
    assert board.look_at(it, engine)['answer'] == 'works'


@real
def test_an_assembly_is_described_with_a_board_that_works(engine, monkeypatch, tmp_path, capsys):
    read = lambda name: (LAMP / name).read_text(encoding='utf-8')
    reply = {'kind': 'assembly', 'title': 'Lamp', 'parts': [read('case.mir'), read('cover.mir'), read('screw.mir')], 'boards': [read('lamp.mir')], 'assembly': read('lamp-case.mir'),
             'wires': [{'from': 'lamp_board.J1', 'to': 'outside'}]}
    drafted = describe.draft(replies(json.dumps(reply)), 'a lamp in a case')
    assert [n for n, _ in drafted.model.boards] == ['lamp'] and drafted.model.boards[0][1].good
    back = describe.draft(replies(json.dumps(drafted.reply)), 'x')  # what goes back is what came
    assert (back.model, back.wires) == (drafted.model, drafted.wires) and drafted.wires == ({'board': 'lamp_board', 'plug': 'J1', 'to': 'outside'},)
    weak = {**reply, 'boards': [read('lamp.mir').replace('value = 33 ohm', 'value = 330 ohm')]}
    ask = replies(json.dumps(weak), json.dumps(reply))
    assert describe.draft(ask, 'a lamp').asked == 2 and 'the circuit board lamp does not do its job. current(D1) >= 15 mA does not hold' in ask.calls[1]
    last = describe.draft(replies(*[json.dumps(weak)] * 5), 'a lamp')  # better than nothing: the build marks it
    assert last.asked == 5 and not last.model.boards[0][1].good
    misplaced = {**reply, 'parts': [*reply['parts'], reply['boards'][0]], 'boards': []}
    with pytest.raises(SizeError, match='belongs in "boards"'):
        describe.draft(replies(*[json.dumps(misplaced)] * 3), 'a lamp')
    jobs = []
    monkeypatch.setenv('MIRUM_HOME', str(tmp_path))
    monkeypatch.setattr(build, 'run', lambda job, **more: (jobs.append(job), (tmp_path, {'files': [], 'notes': [], 'facts': [], 'checks': []}))[1])
    _chatgpt(monkeypatch, json.dumps(reply))
    assert cli.main(['describe', 'a lamp in a case', '--yes', '--no-view']) == 0
    out = capsys.readouterr().out
    assert jobs[0]['wires'] == [{'board': 'lamp_board', 'plug': 'J1', 'to': 'outside'}] and '  Wires: J1 to the outside' in out
    assert 'Circuit board Lamp:' in out and 'pin 1: VCC' in out and 'ok  current(D1) >= 15 mA' in out and jobs[0]['model']['boards'][0][0] == 'lamp'


# ------------------------------------------------------------------ a device: a housing with the board that works in it

UNIT = described.device()


@pytest.fixture
def known_board(monkeypatch):
    """The motor's board with its solid made up, so that no engine is needed to read a reply."""
    from mirum_terminal.assembly import BoardRecord, Model
    from mirum_terminal.circuits import mount
    from mirum_terminal.tests.test_board_in_assembly import SCREWED, alone
    look = {**SCREWED, 'holes': [{'at': at, 'width': 3.2, 'plated': False, 'via': False} for at in ([5, 5], [35, 15])]}

    def from_text(source, say):
        it = board.compile_source(source)
        made_up = alone(it.description['name'], look)
        record = {**made_up.boards[0][1].record(), 'source': source.decode()}
        return Model(made_up.units, ((made_up.root, BoardRecord.of(record)),)), []
    monkeypatch.setattr(mount, 'from_text', from_text)


def unit(**change):
    return json.dumps({**UNIT, **change})


def test_a_device_says_where_every_wire_goes(known_board):
    drafted = describe.draft(replies(unit()), 'make me a motor')
    assert drafted.device and drafted.repairs == describe.DEVICE_REPAIRS and drafted.asked == 1
    assert drafted.wires == ({'board': 'pcb', 'plug': 'J1', 'to': 'outside'}, {'board': 'pcb', 'plug': 'J2', 'to': 'drive'})
    assert drafted.reply['wires'] == UNIT['wires'] and drafted.reply['boards'] == UNIT['boards']
    twice = describe.draft(replies(unit(wires=[*UNIT['wires'], UNIT['wires'][0], {'from': 'pcb.J2', 'to': 'outside'}])), 'x')
    assert len(twice.wires) == 3  # two wires may leave one connector, and the same one counts once


@pytest.mark.parametrize('wires, says', [
    (None, 'does not say where the wires of pcb.J1 and pcb.J2 go'),
    ([], 'does not say where the wires of pcb.J1 and pcb.J2 go'),
    (UNIT['wires'][:1], 'does not say where the wires of pcb.J2 go'),
    ([{'from': 'pcb.J9', 'to': 'outside'}], "'pcb.J9', and no placed circuit board has that connector. There are pcb.J1, pcb.J2"),
    ([{'from': 'body.J1', 'to': 'outside'}], "'body.J1', and no placed"),
    ([{'from': 'pcb', 'to': 'outside'}], "'pcb', and no placed"),
    ([{'from': 'pcb.J1', 'to': 'motor'}], "to 'motor', which is neither"),  # the design and not its placement
    ([{'from': 'pcb.J1', 'to': 'pcb'}], "to 'pcb', which is neither"),
    ({'pcb.J1': 'outside'}, '"wires" must be a list'), ([['pcb.J1', 'outside']], '"wires" must be a list'), ([{'from': 'pcb.J1'}], '"wires" must be a list'),
    ([{'from': 1, 'to': 'outside'}], '"wires" must be a list')])
def test_wires_that_lead_nowhere_go_back(known_board, wires, says):
    ask = replies(unit(wires=wires), unit())
    assert describe.draft(ask, 'make me a motor').asked == 2 and says in ask.calls[1]


def test_a_device_gets_more_repairs_and_is_built_without_its_wires_at_the_end(known_board):
    ask = replies(*[unit(wires=None)] * 5)
    drafted = describe.draft(ask, 'make me a motor')
    assert (drafted.asked, drafted.wires, len(ask.calls)) == (5, None, 5) and 'wires' not in drafted.reply
    kept = cli._boards_in(cli.Screen(), drafted.model, drafted.wires)
    assert kept[-1].startswith('ChatGPT did not say where the wires go')
    with pytest.raises(SizeError, match='in the main assembly'):
        inside = UNIT['assembly'].replace('assembly motor_unit', 'assembly inner')
        outer = 'language mirum "0.5"; assembly whole { use assembly inner = inner; place all = inner; check no_interference; }'
        from mirum_terminal import assembly
        described.wires(assembly.make_model([s.encode() for s in (*UNIT['parts'], *UNIT['boards'], inside, outer)], say=print), None)


def test_a_board_that_does_not_fit_goes_back_and_is_marked_at_the_end(known_board, monkeypatch, tmp_path, capsys):
    from mirum_terminal import assembly
    asked, jobs = [], []

    class ChatGPT:
        def __init__(self, *_):
            pass

        def models(self):
            return {'m': 'Stand-in'}

        def ask(self, model, prompt, instructions, *_):
            asked.append(prompt)
            return unit()

    def run(job, **more):
        jobs.append(job)
        if job.get('strict'):
            raise build.BuildError(f'{assembly.MISFIT}: a wire of 2 mm finds no way')
        return tmp_path, {'files': [], 'notes': [], 'facts': [], 'checks': [{'name': 'a wire', 'passed': False}]}
    monkeypatch.setenv('MIRUM_HOME', str(tmp_path))
    monkeypatch.setattr(build, 'run', run)
    monkeypatch.setattr(cli, 'Account', ChatGPT)
    assert cli.main(['describe', 'make me a motor', '--yes', '--no-view']) == 1
    out = capsys.readouterr().out
    assert len(asked) == 5 and 'Mirum refused it: A circuit board does not fit in its housing: a wire of 2 mm finds no way' in asked[1]
    assert [bool(j.get('strict')) for j in jobs] == [True] * 4 + [False] and all(len(j['wires']) == 2 for j in jobs)
    assert '1 of 1 checks did not pass' in out and 'CAD kernel could not build' not in out


def test_chatgpt_is_told_that_a_device_is_a_board_and_its_housing():
    said = describe.instructions()
    assert '"make me a motor" is the motor\n  in its housing with the board that drives it' in said and 'the mechanism or both' not in said
    assert json.dumps(UNIT) in said and len(describe.instructions(True)) < 65_536


@real
def test_what_is_plugged_in_counts_in_the_simulation(engine):
    """A lamp of 30 ohm on a transistor, by Ohm's law, and the tracks to it are judged with its current."""
    source = text(['part J1 = connector { package = "screw-2"; }', 'part J2 = connector { package = "screw-2"; }', 'part R1 = resistor { package = "0805"; value = 1 ohm; }'],
                  ['net VCC = [J1.1, R1.1];', 'net OUT = [R1.2, J2.1];', 'net GND = [J1.2, J2.2];'],
                  'source V1 = dc { plus = VCC; minus = GND; voltage = 6 V; } load J2 { resistance = 5 ohm; } automatic { width = 1 mm; } simulate op; '
                  'check current(J2) >= 999 mA; check current(J2) <= 1.001 A; check current(R1) >= 999 mA; check voltage(OUT) >= 4.99 V; check voltage(OUT) <= 5.01 V; check rules; check works;')
    it = board.from_reverie(source.encode(), engine)
    given = board.flows(it, engine)
    assert {(f['from'], f['to']): round(f['amps'], 4) for f in given['currents']} == {('J1.1', 'R1.1'): 1, ('R1.2', 'J2.1'): 1, ('J2.2', 'J1.2'): 1}
    assert given['volts']['OUT'] == pytest.approx([5, 5], abs=1e-3)
    tried = board.attempt(it, engine)
    assert not board.trouble(tried) and 'What is plugged into J2 gets 1 A.' in tried.shown
    thin = board.attempt(board.from_reverie(source.replace('width = 1 mm', 'width = 0.15 mm').replace('5 ohm', '1 ohm').encode(), engine), engine)
    assert any('works' in w for w in board.trouble(thin))  # 3 A in a track of 0.15 mm
    assert not any('Nothing was plugged into' in n for n in described.untested(it.compiled))
    # With two connectors that could be the supply, nobody knows the way of the current, so the test says so and does not pass.
    unclear = source.replace('part R1', 'part J3 = connector { package = "screw-2"; } part R1').replace('J1.1, R1.1', 'J1.1, J3.1, R1.1').replace('J1.2, J2.2', 'J1.2, J2.2, J3.2')
    it = board.from_reverie(unclear.encode(), engine)
    assert board.flows(it, engine) == {} and board.look_at(it, engine)['answer'] == 'cannot_be_told'


@real
def test_the_motor_that_chatgpt_is_shown_fits_and_turns(tmp_path, monkeypatch):
    """The whole example, for real: the circuit in the engine, and every part in the CAD kernel."""
    pytest.importorskip('cadquery')
    drafted = describe.draft(replies(unit()), 'make me a motor')
    job = {'title': 'Motor', 'notes': [], 'model': drafted.model.record(), 'name': 'motor', 'shape': 'motor', 'sizes': [], 'wires': list(drafted.wires), 'strict': True}
    _, result = build.run(job, name='motor', timeout_s=600, root=tmp_path)
    names = [c['name'] for c in result['checks']]
    assert all(c['passed'] for c in result['checks'])
    for end in ('its 8 checks hold', 'it is held at each of its 2 screw holes', 'a wire finds its way from J1 to the outside', 'a wire finds its way from J2 to Drive'):
        assert f'Motor drive circuit board: {end}' in names
    assert 'Turning: nothing in the way from 0 deg to 360 deg' in names
