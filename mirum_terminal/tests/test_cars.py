"""``mirum car``: what it reads and refuses, one car judged from its file to its page, and its wiring in Mirum's own circuit engine."""
import contextlib
import copy
import io
import json
from dataclasses import MISSING, fields

import pytest

from mirum_terminal import cars, cli, use_backend
from mirum_terminal.shapes import SizeError

from mirum_terminal.tests.plain_car import plain


@pytest.fixture
def file(tmp_path):
    path = tmp_path / 'car.json'
    path.write_text(json.dumps(plain()), encoding='utf-8')
    return path


def test_a_car_is_read_from_its_file_or_its_folder(file):
    assert cars.read(file) == cars.read(file.parent) == plain()


@pytest.mark.parametrize('change', ['', '[]', '3', '{"plan": 3}', 'engine', 'wide'])
def test_anything_else_is_refused_in_words(file, change):
    data = copy.deepcopy(json.loads(file.read_text(encoding='utf-8')))
    if change == 'engine':
        data['engine'] = 'steam'
    elif change == 'wide':
        data['numbers']['wide'] = 9
    file.write_text(json.dumps(data) if change in ('engine', 'wide') else change, encoding='utf-8')
    with pytest.raises(SizeError) as said:
        cars.read(file)
    assert 'Traceback' not in str(said.value) and len(str(said.value)) > 20


def test_a_file_that_is_not_there_is_named(tmp_path):
    with pytest.raises(SizeError, match='nothing.json'):
        cars.read(tmp_path / 'nothing.json')


def test_a_car_is_judged_from_its_file(file, tmp_path):
    out = tmp_path / 'made'
    with contextlib.redirect_stdout(io.StringIO()) as said:
        code = cli.main(['car', str(file), '--no-solid', '--no-view', '--out', str(out)])
    text = said.getvalue()
    assert code == cli.EXIT_FAILED and 'checks passed' in text, text  # the plain car breaks limits, and that is told
    folder = next(out.iterdir())
    card = (folder / 'scorecard.md').read_text(encoding='utf-8')
    for name in ('car.json', 'weights.csv', 'wiring.csv', 'wiring.cir', 'lap.csv', 'suspension.csv', 'crash.csv', 'panels.csv'):
        assert (folder / name).stat().st_size > 100
    assert '| **no** |' in card and 'A prediction, not a measurement' in card
    use_backend()
    from cars.car import Plan
    left_out = {f.name: f.default for f in fields(Plan) if f.default is not MISSING}
    assert cars.read(folder)['plan'] == {**left_out, **cars.read(file)['plan']}  # a file from before a choice existed is still the same car


def test_another_engine_goes_into_a_given_car(file, tmp_path):
    use_backend()
    data = plain()['engine']
    data['numbers']['bore'] *= 0.97
    path = tmp_path / 'engine.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    engine = cars.engine(path)
    assert engine.key == 'w15' and cars.engine(tmp_path).card is engine.card
    file.write_text(json.dumps({**plain(), 'solved': [{}, {}]}), encoding='utf-8')
    changed = cars.read(file, engine)
    assert changed['engine']['numbers']['bore'] == data['numbers']['bore'] and 'solved' not in changed  # its air was another car's
    path.write_text('{"layout": 3}', encoding='utf-8')
    with pytest.raises(SizeError, match='engine.json: Not an engine'):
        cars.engine(path)


def test_a_car_without_its_engines_numbers_says_what_is_missing(file):
    file.write_text(json.dumps({k: x for k, x in plain().items() if k != 'engine'}), encoding='utf-8')
    with pytest.raises(SizeError, match='--engine'):
        cars.read(file)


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


def test_a_search_keeps_its_cars_and_what_became_of_the_others(tmp_path, monkeypatch):
    use_backend()
    from cars import search
    from evolution.ladder import Rules
    monkeypatch.setitem(search.EFFORT, 'quick', dict(designs=150, first=2, heats=((2, 1.0),), finalists=1))
    monkeypatch.setattr(search.Cars, 'rules', Rules(rung=2, most=1, window=2))
    monkeypatch.setattr(cars, '_many', lambda cores: contextlib.nullcontext(type('Here', (), {'map': staticmethod(map)})))
    engine, log = cars.Path(tmp_path / 'engine.json'), tmp_path / 'log'
    engine.write_text(json.dumps(plain()['engine']), encoding='utf-8')
    engines, lines = [cars.engine(engine)], []
    with pytest.raises(SizeError, match='more effort'):  # so few cars, and none that keeps its limits: that is said, and all of them are kept
        cars.search(search.Brief(), engines=engines, effort='quick', seed=1, cores=1, air=False, say=lines.append, log=log)
    assert {'ladder.json', 'ladder.npz', 'limits.json', 'designs-0001.npz'} <= {p.name for p in log.iterdir()}
    assert len(cars.near([log])) >= 2 and len(cars.near([log])[0]) == len(search.NAMES)
    told = json.loads((log / 'ladder.json').read_text(encoding='utf-8'))
    assert told['designs']['scored'] == sum(told['designs'][k] for k in ('to the end', 'impossible', 'left early')) >= 100


def test_going_on_needs_a_search_that_was_kept(tmp_path):
    assert cli.main(['car', '--go-on', '--log', str(tmp_path)]) != cli.EXIT_OK
    assert cli.main(['car', '--go-on']) != cli.EXIT_OK


def test_every_3d_solution_of_a_search_is_written_down(tmp_path, file):
    from mirum_terminal import cars
    cars.use_backend()
    from cars.car import read as known
    solve = cars.remembered(lambda car, fast, short=False: {'drag': 0.5, 'front': 0.2, 'rear': 0.3, 'swing': 0.01}, tmp_path / 'log')
    car = known(cars.read(file))
    assert solve(car, False, short=True)['drag'] == 0.5 and solve(car, True)['rear'] == 0.3
    rows = [json.loads(line) for line in (tmp_path / 'log' / 'air.jsonl').read_text(encoding='utf-8').splitlines()]
    assert [(r['fast'], r['short'], r['down']) for r in rows] == [(False, True, 0.5), (True, False, 0.5)]
    assert cars.remembered(None, tmp_path) is None
