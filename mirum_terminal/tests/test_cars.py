"""``mirum car``: what it reads and refuses, one car judged from its file to its page, and its wiring in Mirum's own circuit engine."""
import contextlib
import copy
import io
import json
from pathlib import Path

import pytest

from mirum_terminal import cars, cli, use_backend
from mirum_terminal.shapes import SizeError

EXAMPLE = Path(__file__).resolve().parents[2] / 'examples' / 'cars' / 'evolved' / 'car.json'


@pytest.fixture
def file(tmp_path):
    path = tmp_path / 'car.json'
    path.write_text(EXAMPLE.read_text(encoding='utf-8'), encoding='utf-8')
    return path


def test_a_car_is_read_from_its_file_or_its_folder(file):
    assert cars.read(file) == cars.read(file.parent) == json.loads(EXAMPLE.read_text(encoding='utf-8'))


@pytest.mark.parametrize('change', ['', '[]', '3', '{"plan": 3}', 'engine', 'wide'])
def test_anything_else_is_refused_in_words(file, change):
    data = copy.deepcopy(json.loads(file.read_text(encoding='utf-8')))
    if change == 'engine':
        data['plan']['engine'] = 'steam'
    elif change == 'wide':
        data['numbers']['wide'] = 9
    file.write_text(json.dumps(data) if change in ('engine', 'wide') else change, encoding='utf-8')
    with pytest.raises(SizeError) as said:
        cars.read(file)
    assert 'Traceback' not in str(said.value) and len(str(said.value)) > 20


def test_a_file_that_is_not_there_is_named(tmp_path):
    with pytest.raises(SizeError, match='nothing.json'):
        cars.read(tmp_path / 'nothing.json')


def test_the_example_is_judged_from_its_file(file, tmp_path):
    out = tmp_path / 'made'
    with contextlib.redirect_stdout(io.StringIO()) as said:
        code = cli.main(['car', str(file), '--no-solid', '--no-view', '--out', str(out)])
    text = said.getvalue()
    assert code == cli.EXIT_OK, text
    folder = next(out.iterdir())
    card = (folder / 'scorecard.md').read_text(encoding='utf-8')
    for name in ('car.json', 'weights.csv', 'wiring.csv', 'wiring.cir', 'lap.csv', 'suspension.csv'):
        assert (folder / name).stat().st_size > 100
    assert '| **no** |' not in card and 'A prediction, not a measurement' in card
    assert cars.read(folder)['plan'] == cars.read(file)['plan']


def test_the_wiring_works_in_the_circuit_engine(file):
    use_backend()
    from cars.car import read
    from cars.wires import check
    from mirum_terminal.circuits.engine import Engine, find
    checks, found = check(read(cars.read(file)), Engine(find(lambda text: None)).run)
    assert all(c['passed'] for c in checks), checks
    assert 9 < found['starter_volts'] < 13


def test_3d_air_is_asked_for_only_where_there_is_a_solver(monkeypatch, file):
    monkeypatch.setattr(cars.shutil, 'which', lambda name: None)
    assert cars.solver(2, print) is None
    assert cli.main(['car', str(file), '--air', '--no-solid', '--no-view']) != cli.EXIT_OK
