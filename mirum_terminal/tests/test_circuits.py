"""Finding a circuit's files, choosing what to run, and running the engine. The engine here is a stand-in that says what it is
told to; with MIRUM_CIRCUIT_ENGINE set, the last tests run the real one."""
import csv
import hashlib
import json
import math
import os
import re
import threading
import time
from pathlib import Path

import pytest
import wasmtime

from mirum_terminal import circuits, cli
from mirum_terminal.circuits import engine, page, project, simulate
from mirum_terminal.circuits.engine import CircuitError, Engine

AMPLIFIER = Path(circuits.__file__).parents[2] / 'examples' / 'circuits' / 'amplifier'
real = pytest.mark.skipif(not os.environ.get('MIRUM_CIRCUIT_ENGINE'), reason='needs the circuit engine')


def stand_in(body: str, imports: str = '', data: str = '') -> bytes:
    """A module with the engine's calls. ``body`` is what a run does."""
    return bytes(wasmtime.wat2wasm(f'''(module {imports} (memory (export "memory") 2) (data (i32.const 16) "{data}")
        (func (export "morpheus_room") (param i32) (result i32) (i32.const 65536))
        (func (export "morpheus_free") (param i32 i32))
        (func (export "morpheus_run") (param i32 i32) (result i64) {body}))'''))


def saying(report: dict) -> bytes:
    text = json.dumps(report).encode()
    return stand_in(f'(i64.const {(16 << 32) | len(text)})', data=''.join(f'\\{b:02x}' for b in text))


class Pretend:
    """An engine that wants files, and then passes."""

    def __init__(self, *wants, report=None):
        self.wants, self.asked, self.report = wants, [], report or {'status': 'pass'}

    def run(self, request):
        self.asked.append(json.loads(json.dumps(request)))
        missing = [w for w in self.wants if w not in request['files']]
        return {'status': 'refused', 'refusal': {'message': 'a file is missing', 'file_wanted': missing[0]}} if missing else self.report


# ------------------------------------------------------------------ the engine

def test_a_report_comes_back_and_nothing_is_given_to_the_module():
    assert Engine(saying({'status': 'pass', 'name': 'µ'})).run({'deck': 'x'}) == {'status': 'pass', 'name': 'µ'}
    with pytest.raises(CircuitError, match='outside itself'):
        Engine(stand_in('(i64.const 0)', '(import "wasi_snapshot_preview1" "fd_write" (func (param i32)))'))
    with pytest.raises(CircuitError, match='cannot be read'):
        Engine(b'no module')


def test_a_crash_is_one_plain_line():
    with pytest.raises(CircuitError, match='engine stopped'):
        Engine(stand_in('unreachable')).run({})


def test_ctrl_c_stops_a_run(monkeypatch):
    ran = Engine(stand_in('(loop (br 0)) (i64.const 0)'))
    join, pressed = threading.Thread.join, []

    def interrupted(self, timeout=None):
        if not pressed:
            pressed.append(self)
            raise KeyboardInterrupt
        return join(self, timeout)
    monkeypatch.setattr(threading.Thread, 'join', interrupted)
    began = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        ran.run({})
    assert not pressed[0].is_alive() and time.monotonic() - began < 4


def test_the_engine_is_fetched_once_and_only_the_pinned_file_is_kept(monkeypatch, tmp_path):
    monkeypatch.delenv('MIRUM_CIRCUIT_ENGINE', raising=False)
    monkeypatch.setenv('MIRUM_HOME', str(tmp_path))
    good, came = b'\0asm good', []
    monkeypatch.setattr(engine, 'ADDRESS', 'https://example.invalid/engine.wasm')
    monkeypatch.setattr(engine, 'SHA256', hashlib.sha256(good).hexdigest())
    monkeypatch.setattr(engine, '_download', lambda: came.append(1) or b'something else')
    with pytest.raises(CircuitError, match='not the one'):
        engine.find()
    assert not list(tmp_path.rglob('*.wasm'))
    monkeypatch.setattr(engine, '_download', lambda: came.append(2) or good)
    assert engine.find() == engine.find() == good and came == [1, 2]
    [kept] = tmp_path.rglob('*.wasm')
    kept.write_bytes(b'changed on the disk')
    assert engine.find() == good and came == [1, 2, 2]


@pytest.mark.parametrize(('answers', 'asked', 'said'), [
    ([503, 200], 2, None), ([429, 502, 200], 3, None), ([503] * 5, 5, 'the server answered 503'), ([None, None], 2, 'ConnectError'), ([None, 200], 2, None), ([404], 1, 'the server answered 404')])
def test_a_server_that_is_busy_for_a_moment_is_asked_again_for_the_engine(monkeypatch, answers, asked, said):
    httpx, left, waits = pytest.importorskip('httpx'), list(answers), []

    def answer(request):
        code = left.pop(0)
        if code is None:
            raise httpx.ConnectError('no network')
        return httpx.Response(code, content=b'the engine')

    def stream(method, address, **more):
        return httpx.Client(transport=httpx.MockTransport(answer)).stream(method, address)
    monkeypatch.setattr(httpx, 'stream', stream)
    monkeypatch.setattr(engine.time, 'sleep', waits.append)
    if said:
        with pytest.raises(engine.CircuitError, match=said):
            engine._download()
    else:
        assert engine._download() == b'the engine'
    assert len(answers) - len(left) == asked and len(waits) == asked - 1


def test_an_own_build_is_used_when_the_person_names_it(monkeypatch, tmp_path):
    monkeypatch.setenv('MIRUM_CIRCUIT_ENGINE', str(tmp_path / 'mine.wasm'))
    with pytest.raises(CircuitError, match='cannot be read'):
        engine.find()
    (tmp_path / 'mine.wasm').write_bytes(b'mine')
    assert engine.find() == b'mine'


# ------------------------------------------------------------------ its files

def lay(folder: Path, *names, text='(kicad_sch)'):
    for name in names:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding='utf-8')
    return folder


def test_the_circuit_in_a_folder(tmp_path):
    both = lay(tmp_path / 'a', 'board.kicad_pro', 'board.kicad_sch', 'supply.kicad_sch')
    assert project.find(both).file.name == project.find(both / 'board.kicad_pro').file.name == 'board.kicad_sch'
    assert project.find(lay(tmp_path / 'b', 'only.cir')).drawn is False
    with pytest.raises(CircuitError, match='2 circuits.*one.cir, two.cir'):
        project.find(lay(tmp_path / 'c', 'one.cir', 'two.cir'))
    for path, says in ((lay(tmp_path / 'd', 'notes.txt'), 'no circuit'), (tmp_path / 'd' / 'notes.txt', 'not a circuit'), (tmp_path / 'x.cir', 'not there')):
        with pytest.raises(CircuitError, match=says):
            project.find(path)


def test_files_are_handed_over_one_by_one_and_only_those_asked_for(tmp_path):
    lay(tmp_path, 'top.kicad_sch', 'sub.kicad_sch', 'models/diode.lib', 'secret.txt')
    circuit, asked = project.find(tmp_path / 'top.kicad_sch'), Pretend('top.kicad_sch', 'sub.kicad_sch', 'models\\diode.lib', '${KIPRJMOD}/models/diode.lib')
    assert circuit.ask(asked, ['.op'], quick=True)['status'] == 'pass'
    assert sorted(asked.asked[-1]['files']) == ['${KIPRJMOD}/models/diode.lib', 'models\\diode.lib', 'sub.kicad_sch', 'top.kicad_sch']
    assert asked.asked[-1]['analyses'] == ['.op'] and asked.asked[-1]['quick'] is True


@pytest.mark.parametrize('name', ['../secret.txt', '..\\secret.txt', 'models/../../secret.txt', '{outside}', 'link.lib'])
def test_a_circuit_cannot_reach_files_outside_its_folder(tmp_path, name):
    lay(tmp_path, 'secret.txt', 'mine/top.cir', 'mine/models/a.lib')
    if name == 'link.lib':
        try:
            (tmp_path / 'mine' / name).symlink_to(tmp_path / 'secret.txt')
        except OSError:
            return  # Windows allows links only to some
    circuit = project.find(tmp_path / 'mine')
    with pytest.raises(CircuitError, match='outside its folder.*--models'):
        circuit.ask(Pretend(name.format(outside=(tmp_path / 'secret.txt').as_posix())), ['.op'])
    assert not circuit.texts
    circuit = project.find(tmp_path / 'mine', [tmp_path])  # the person said so
    circuit.ask(Pretend(name.format(outside=(tmp_path / 'secret.txt').as_posix())), ['.op'])
    assert len(circuit.texts) == 1


def test_models_that_come_with_kicad(tmp_path, monkeypatch):
    lay(tmp_path, 'kicad/Simulation_SPICE.sp', 'mine/top.cir')
    circuit, wants = project.find(tmp_path / 'mine'), Pretend('${KICAD97_SYMBOL_DIR}/Simulation_SPICE.sp')
    monkeypatch.setattr(project, '_kicad', lambda word: None)
    with pytest.raises(CircuitError, match='does not say where KICAD97_SYMBOL_DIR is'):
        circuit.ask(wants, ['.op'])
    monkeypatch.setenv('KICAD97_SYMBOL_DIR', str(tmp_path / 'kicad'))
    assert circuit.ask(wants, ['.op'])['status'] == 'pass'


@pytest.mark.parametrize('coding', ['utf-8', 'utf-8-sig', 'utf-16', 'latin-1'])
def test_texts_in_the_codings_that_simulators_write(tmp_path, coding):
    (tmp_path / 'a.cir').write_bytes('10 µF, 20 °C'.encode(coding))
    assert project._text(tmp_path / 'a.cir') == '10 µF, 20 °C'


# ------------------------------------------------------------------ what to run

def report_with(*texts):
    return {'status': 'pass', 'picture': {'sheets': [{'texts': [{'text': t} for t in texts], 'labels': []}], 'nets': []}}


def test_who_decides_on_the_analysis(tmp_path):
    lay(tmp_path, 'top.kicad_sch')
    circuit = project.find(tmp_path)
    book = {'version': 6, 'tabs': [{'analysis': 'S', 'commands': ['.pss 1k 1u V(/out) 1024 10 50 5e-3']}, {'analysis': 'TRAN', 'commands': ['.kicad adjustpaths', '.tran 1n 2u\n.option gmin=1p'],
            'traces': [{'signal': 'V(/out) (gain)'}, {'signal': 'V(/out) (phase)'}, {'signal': 'I(R1)'}, {}]}]}
    assert simulate.choose(circuit, report_with('hello'), None)[0].analysis == '.op'
    (tmp_path / 'top.wbk').write_text(json.dumps(book))
    setup, offered, _ = simulate.choose(circuit, report_with('hello'), None)
    assert (setup.analysis, setup.signals, offered) == ('.tran 1n 2u', ['V(/out)', 'I(R1)'], ['.tran 1n 2u', '.op'])
    setup, offered, _ = simulate.choose(circuit, report_with('.param a=1\n.ac dec 5 1 1k'), None)
    assert (setup.analysis, setup.signals, offered) == ('.ac dec 5 1 1k', ['V(/out)', 'I(R1)'], ['.ac dec 5 1 1k', '.tran 1n 2u', '.op'])
    saved = {'mirum_circuit': 1, 'analysis': '.dc V1 0 5 1', 'signals': ['V(/a)'], 'values': {'R1': 4700}, 'series': 'E96'}
    (tmp_path / 'top.mirum-circuit.json').write_text(json.dumps(saved))
    setup, _, notes = simulate.choose(circuit, report_with('.ac dec 5 1 1k'), None)
    assert (setup.analysis, setup.signals, setup.values, setup.series) == ('.dc V1 0 5 1', ['V(/a)'], {'R1': 4700.0}, 'E96')
    assert 'top.mirum-circuit.json' in notes[0]
    assert simulate.choose(circuit, report_with(), ' .op ')[0].analysis == '.op'
    # What works on a run over time goes with it.
    saved['analysis'] = ''
    (tmp_path / 'top.mirum-circuit.json').unlink()
    assert simulate.choose(circuit, report_with('.tran 1u 1m\n.four 1k V(/a)'), None)[0].analysis == '.tran 1u 1m .four 1k V(/a)'
    asked = Pretend()
    circuit.ask(asked, ['.tran 1u 1m .four 1k V(/a)'])
    assert asked.asked[0]['analyses'] == ['.tran 1u 1m', '.four 1k V(/a)']
    with pytest.raises(CircuitError, match='not an analysis'):
        simulate.choose(circuit, report_with(), 'tran 1u 1m')


@pytest.mark.parametrize('text', ['', '[]', '{"mirum_circuit": 1}', '{"mirum_circuit": 1, "analysis": "rm", "signals": [], "values": {}, "series": "E24"}',
                                  '{"mirum_circuit": 1, "analysis": ".op", "signals": [], "values": {"R1": 1e999}, "series": "E24"}', '[' * 100000],
                         ids=['empty', 'a list', 'incomplete', 'no analysis', 'an endless value', 'deep'])
def test_a_damaged_setup_is_named(tmp_path, text):
    lay(tmp_path, 'top.kicad_sch')
    (tmp_path / 'top.mirum-circuit.json').write_text(text)
    with pytest.raises(CircuitError, match='top.mirum-circuit.json'):
        project.saved_setup(project.find(tmp_path))


@pytest.mark.parametrize('text', ['[]', '{}', '{"tabs": 3}', '{"tabs": [3, {"commands": "x"}, {"commands": [3, ".tran 1 2"], "traces": 5}]}'])
def test_an_odd_workbook_does_no_harm(tmp_path, text):
    lay(tmp_path, 'top.kicad_sch')
    (tmp_path / 'top.wbk').write_text(text)
    book = project.workbook(project.find(tmp_path))
    assert book is None or (book.analysis, book.signals) == ('.tran 1 2', [])


def test_the_first_signals_are_those_with_a_name():
    label = [{'text': t} for t in ('middle', 'in', 'out')]
    said = {'picture': {'sheets': [{'labels': label}], 'nets': ['Net-(R1-Pad1)', '/middle', 'GND', '/sub/in', '/out', '+5V']}}
    assert project.worth_showing(said) == ['V(/out)', 'V(/sub/in)', 'V(/middle)']
    assert project.worth_showing({'nets': ['0', 'a', 'x1.b', 'vout']}) == ['V(vout)', 'V(a)']


# ------------------------------------------------------------------ the page

def test_nothing_in_a_circuit_can_leave_its_place_in_the_page(tmp_path):
    evil = '</script><script>alert(1)</script>\u2028' + page.MARK + page.LOGIC_MARK
    page.write(tmp_path / 'p.html', {'title': evil, 'request': {'files': {evil: evil}}}, b'engine')
    text = (tmp_path / 'p.html').read_text(encoding='utf-8')
    assert text.count('</script>') == 2 and 'alert(1)<' not in text
    data = json.JSONDecoder().raw_decode(text, text.index('const data = ') + len('const data = '))[0]
    assert data['title'] == evil and data['request']['files'] == {evil: evil}


def test_the_page_asks_for_nothing_from_outside():
    text = page.TEMPLATE.read_text(encoding='utf-8') + page.LOGIC.read_text(encoding='utf-8')
    assert "default-src 'none'" in text and "connect-src" not in text
    assert not [w for w in ('http://', 'https://') if w in text.replace('http://www.w3.org/2000/svg', '')]
    assert 'innerHTML =' not in text


# ------------------------------------------------------------------ with the real engine

@real
def test_the_example_amplifier(tmp_path, capsys):
    assert cli.main(['circuit', str(AMPLIFIER), '--no-view', '--out', str(tmp_path)]) == 0
    said = capsys.readouterr().out
    assert '/emitter             1.42 V' in said and 'V(/out)' in said
    [folder] = tmp_path.iterdir()
    assert sorted(p.name for p in folder.iterdir()) == ['circuit.cir', 'circuit.html', 'signals.csv']
    # The deck that it saves is the same circuit.
    assert cli.main(['circuit', str(folder / 'circuit.cir'), '--no-view', '--out', str(tmp_path / 'deck')]) == 0
    assert '1.42 V' in capsys.readouterr().out


COUNTER = AMPLIFIER.parent / 'counter.cir'


@real
def test_the_example_counter(tmp_path, capsys):
    assert cli.main(['circuit', str(COUNTER), '--no-view', '--out', str(tmp_path)]) == 0
    said = capsys.readouterr().out
    assert re.search(r'q0 +16 changes, low at the end', said) and 'distortion' in said and 'unknown' not in said
    [folder] = tmp_path.iterdir()
    assert sorted(p.name for p in folder.iterdir()) == ['circuit.html', 'digital.csv', 'harmonics.csv', 'signals.csv', 'spectrum.csv']
    # Two flip-flops count to four: the gate is low for one clock in four.
    rows = list(csv.reader((folder / 'digital.csv').open(encoding='utf-8', newline='')))
    full = [(float(t), level) for net, t, level, _ in rows[1:] if net == 'full']
    low = [b[0] - a[0] for a, b in zip(full, full[1:]) if a[1] == 'low']
    assert low and all(t == pytest.approx(4e-6, rel=1e-6) for t in low)
    times = [t for t, level in full if level == 'low']
    assert all(b - a == pytest.approx(16e-6, rel=1e-6) for a, b in zip(times, times[1:]))


@real
def test_noise_poles_and_ports(tmp_path, capsys):
    deck = 't\nV1 in 0 DC 0 AC 1\nR1 in out 1k\nC1 out 0 1n\n.end'
    (tmp_path / 'rc.cir').write_text(deck)
    run = lambda analysis: (cli.main(['circuit', str(tmp_path / 'rc.cir'), '--run', analysis, '--no-view', '--out', str(tmp_path / 'out')]), capsys.readouterr().out)
    good, said = run('.noise V(out) V1 dec 50 1 1g')
    # Whatever the resistor, a capacitor holds the square root of kT/C.
    volts = re.search(r'noise at the output +(\S+) µV RMS', said)
    assert good == 0 and float(volts[1]) == pytest.approx(math.sqrt(1.380649e-23 * 300.15 / 1e-9) * 1e6, rel=2e-3) and 'from R1' in said
    good, said = run('.pz in 0 out 0 vol pz')
    assert good == 0 and re.search(r'pole at 159\.2 kHz +-1 M', said) and 'zero at' not in said
    (tmp_path / 'rc.cir').write_text('t\nV1 a 0 DC 0 AC 1 portnum 1 z0 50\nR1 a b 50\nV2 b 0 DC 0 portnum 2 z0 50\n.end')
    good, said = run('.sp dec 5 1meg 1g')
    assert good == 0 and re.search(r'S_2_1 +-3\.5 dB to -3\.5 dB', said) and re.search(r'S_1_1 +-9\.5 dB', said) and 'Z_1' not in said


@real
def test_gains_weights_and_distortion(tmp_path, capsys):
    (tmp_path / 'stage.cir').write_text('t\nV1 in 0 DC 5 AC 0.1\nR1 in out 1k\nR2 out 0 3k\nB1 out 0 I=0.1m*V(out)^2\n.end')
    run = lambda analysis: (cli.main(['circuit', str(tmp_path / 'stage.cir'), '--run', analysis, '--no-view', '--out', str(tmp_path / 'out')]), capsys.readouterr().out)
    good, said = run('.op')
    assert good == 0 and re.search(r'out +3\.\d+ V', said)
    # At rest (V - 5) / 1k + V / 3k + 0.1m V^2 = 0.
    out = (-4 / 3 + math.sqrt(16 / 9 + 2)) / 0.2
    gain = 1 / (4 / 3 + 0.2 * out)
    good, said = run('.tf V(out) V1')
    assert good == 0 and float(re.search(r'v\(out\) for one more of V1 +(\S+) m', said)[1]) == pytest.approx(1000 * gain, rel=1e-3)
    good, said = run('.sens V(out)')
    # One percent of 5 V, and the strongest of all.
    first = re.search(r'this much\n +(\S+) +\+(\S+) mV', said)
    assert good == 0 and first[1] == 'V1' and float(first[2]) == pytest.approx(50 * gain, rel=1e-3)
    good, said = run('.disto dec 5 1k 100k')
    # For a small v the output moves by g v - 0.1 g^3 v^2, so the second harmonic is 0.05 g^3 a^2 beside g a.
    # It is told with three digits.
    share = 0.05 * gain ** 2 * 0.1 * 100
    found = re.search(r'V\(out\) +second harmonic at most (\S+) % of f1', said, re.I)
    assert good == 0 and float(found[1]) == pytest.approx(share, abs=6e-4) and 'takes the size that is given for .ac, at V1' in said


@real
def test_transistors_inside_chips(tmp_path):
    # A made-up process whose cards say nothing of short channels and strong fields, so that the textbook holds at 100 um.
    plain = ('tox=10n k1=0.5 k2=0 k3=0 nlx=0 u0=400 ua=0 ub=0 uc=0 vsat=1e9 a0=0 keta=0 rdsw=0 lint=0 wint=0 pclm=1',
             'toxe=10n k1=0.5 k2=0 k3=0 lpe0=0 u0=0.04 ua=0 ub=0 uc=0 ud=0 vsat=1e9 a0=0 keta=0 rdsw=0 lint=0 wint=0 minv=0 ados=0 dtox=0')
    (tmp_path / 'process.lib').write_text('.lib tt\n' + '\n'.join(
        f'.model {name}.{k} nmos level={level} vth0={0.4 + 0.1 * k} lmin={low}u lmax={high}u wmin=0.1u wmax=1m\n+ {values}'
        for name, level, values in (('old', 49, plain[0]), ('new', 54, plain[1])) for k, low, high in ((1, 0.1, 10), (2, 10, 1000))) + '\n.endl\n')
    for name in 'old', 'new':
        (tmp_path / 'chip.cir').write_text(f't\n.lib process.lib tt\nVD d 0 0.2\nVG g 0 2.6\nM1 d g 0 0 {name} l=100u w=100u\n.op\n.end')
        assert cli.main(['circuit', str(tmp_path / 'chip.cir'), '--no-view', '--out', str(tmp_path / name)]) == 0
        table = next((tmp_path / name).rglob('signals.csv')).read_text().splitlines()
        current = float(table[1].split(',')[table[0].split(',').index('id(M1) (A)')])
        # The size belongs to the second range, whose threshold is 0.6 V: u Cox ((2.6 - 0.6) 0.2 - 0.2^2 / 2)
        assert current == pytest.approx(0.04 * 3.9 * 8.854e-12 / 10e-9 * 0.38, rel=0.02)


@real
def test_every_computer_gives_the_same_digits():
    ran = Engine(engine.find())
    circuit = project.find(AMPLIFIER)
    reports = [circuit.ask(ran, [a], measure=True) for a in ('.tran 5u 10m', '.ac dec 20 10 10meg', '.dc V2 0 20 0.1')]
    assert hashlib.sha256(json.dumps([r['results'] for r in reports]).encode()).hexdigest() == SAME


SAME = '88b630b0eef88a3c7ca23f2ca411e8d1ea2002b90967672cf06ceddf5054dab9'


@real
@pytest.mark.parametrize('deck, says', [('t\nI1 0 lost 1\n.end', 'lost'), ('t\nV1 a 0 1\nV2 a 0 2\n.end', 'V'), ('t\nQ1 a b c nothing\n.end', 'nothing')])
def test_a_circuit_that_cannot_be_says_why_and_still_gets_a_page(tmp_path, capsys, deck, says):
    (tmp_path / 'bad.cir').write_text(deck)
    assert cli.main(['circuit', str(tmp_path / 'bad.cir'), '--no-view', '--out', str(tmp_path / 'out')]) == 1
    assert says in capsys.readouterr().out
    assert (next((tmp_path / 'out').iterdir()) / 'circuit.html').is_file()
