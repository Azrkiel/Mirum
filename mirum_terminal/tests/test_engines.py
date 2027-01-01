"""``mirum engine``: what it reads and refuses, one engine judged from its file to its page, and the coil in Mirum's own circuit engine."""
import contextlib
import json
import re
from pathlib import Path

import numpy as np
import pytest

from mirum_terminal import cli, engines, use_backend
from mirum_terminal.shapes import SizeError

NUMBERS = dict(bore=.092, stroke=.080, rod_ratio=1.8, ratio=10.0, speed=21.0, valve_share=.74, valve_split=.55, lift_in=.31, lift_ex=.33, open_in=250, open_ex=250, mid_in=108, mid_ex=112, length_in=.15, pipe_in=.95, length_ex=.35, pipe_ex=1.0,
               flare=1.15, phi=1.12, pressure=2.2)
TWIN = {'layout': {'spokes': 2, 'rows': 1, 'shafts': 1, 'gap': 90, 'kind': 'crank'}, 'turbo': True, 'fuel': 'petrol', 'grade': 'supercar', 'numbers': NUMBERS}


@pytest.fixture
def file(tmp_path):
    path = tmp_path / 'engine.json'
    path.write_text(json.dumps(TWIN), encoding='utf-8')
    return path


def test_an_engine_is_read_from_its_file_or_its_folder(file):
    assert engines.read(file) == engines.read(file.parent) == TWIN


@pytest.mark.parametrize('text', ['', '[]', '3', '{"layout": 3}', json.dumps({**TWIN, 'numbers': {}}), json.dumps({**TWIN, 'numbers': {**NUMBERS, 'bore': 3}})])
def test_anything_else_is_refused_in_words(file, text):
    file.write_text(text, encoding='utf-8')
    with pytest.raises(SizeError, match='engine'):
        engines.read(file)
    with pytest.raises(SizeError, match='cannot be read'):
        engines.read(file.parent / 'none.json')


@pytest.mark.parametrize('said', [['--power', '5'], ['--power', '900', '--most', '800'], ['--most', '9000']])
def test_power_has_limits(said, tmp_path, capsys):
    assert cli.main(['engine', '--no-view', '--out', str(tmp_path / 'out'), *said]) == 1
    assert '--power' in capsys.readouterr().err


@pytest.mark.parametrize('said', ['beauty=3', 'weight', 'weight=-1', 'weight=0', 'weight=1,weight=2', 'weight=nan', 'weight=x', ','])
def test_a_mix_that_makes_no_sense_is_refused_in_words(said, tmp_path, capsys):
    assert cli.main(['engine', '--no-view', '--out', str(tmp_path / 'out'), '--weights', said]) == 1
    assert '--weights: like weight=40' in capsys.readouterr().err


def test_the_search_hands_its_best_engine_on(monkeypatch, tmp_path, capsys):
    """The search itself is tested in the backend; here it is replaced, and the best one that keeps to the limits is delivered."""
    use_backend()
    from engines import engine, layout, search
    q = layout.Layout(2, 1, gap=90)
    numbers = engine.encode({k: np.array([v]) for k, v in NUMBERS.items()}, q)[0]
    good, bad = ({'idea': search.Idea(q, True, 0, n), 'numbers': numbers, 'per_kg': 5e3, 'power': 7e5, 'bad': b, 'misses': {'knock': b} if b else {}} for n, b in ((2, 0.0), (1, 0.04)))
    asked, handed = [], []

    @contextlib.contextmanager
    def many(cores):
        yield 'the pool'
    monkeypatch.setattr(engines, '_many', many)
    monkeypatch.setattr(search, 'evolve', lambda wanted, **how: asked.append((wanted, how)) or {'finalists': [bad, good], 'history': [{'generation': 0}]})
    monkeypatch.setattr(engines, 'deliver', lambda data, wanted, **how: handed.append((data, how)) or (tmp_path, {'title': 'x', 'facts': [], 'checks': [], 'files': [], 'note': ''}))
    assert cli.main(['engine', '--no-view', '--effort', 'quick', '--fuel', 'e85', '--engines', '2', '--seed', '7', '--out', str(tmp_path), '--weights', 'weight=1, life=3', '--duty', 'race']) == 0
    wanted, how = asked[0]
    assert (wanted.fuel, wanted.engines, wanted.power, wanted.most) == ('e85', 2, 600e3, 1500e3) and wanted.duty == 'race' and {k: w for k, w in wanted.mix.items() if w} == {'weight': 0.25, 'life': 0.75} and (how['effort'], how['seed'], how['pool']) == ('quick', 7, 'the pool')
    data, more = handed[0]
    assert data['engines'] == 2 and data['numbers']['bore'] == pytest.approx(.092) and more['history'] == [{'generation': 0}]
    assert 'misses a limit: knock' in capsys.readouterr().out
    monkeypatch.setattr(search, 'evolve', lambda *a, **k: {'finalists': [{**bad, 'bad': 1.0}], 'history': []})
    assert cli.main(['engine', '--no-view', '--out', str(tmp_path)]) == 1


def test_an_engine_is_judged_saved_and_tuned(file, tmp_path, capsys):
    """The whole way with a small engine: every file is there, the page holds what it needs, and other maps give another curve."""
    out = tmp_path / 'made'
    cli.main(['engine', str(file), '--no-view', '--no-solid', '--out', str(out)])
    said = capsys.readouterr().out
    folder = next(out.iterdir())
    assert 'checks passed' in said and 'not ready to build' in said and 'V2, 90 degrees' in said
    assert {p.name for p in folder.iterdir()} == {'engine.html', 'scorecard.md', 'engine.json', 'tune.json', 'curve.csv', 'fuel-line.csv', 'car.csv', 'ignition.cir', 'twist.csv', 'oil.csv', 'piston-shape.csv'}
    page = (folder / 'engine.html').read_text(encoding='utf-8')
    data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.S)[1])
    assert len(data['scene']['cylinders']) == 2 and len(data['tune']['power']) == len(data['tune']['spark']) and page.count('://') == 1  # the name of SVG, and no address
    twist = np.genfromtxt(folder / 'twist.csv', delimiter=',', names=True)
    assert twist['reserve_as_it_is'].min() == pytest.approx(100 / max(data['twist']['bare']), rel=0.05) and data['twist']['rpm'][-1] == pytest.approx(twist['rpm'][-1], abs=1)
    assert 'The crankshaft stands its own twisting at every speed' in {c['name'] for c in data['checks']} and all(f'## How {what}' in (folder / 'scorecard.md').read_text(encoding='utf-8') for what in ('the crankshaft twists', 'other parts ring', 'the heat bends the parts'))
    shape = np.genfromtxt(folder / 'piston-shape.csv', delimiter=',', names=True)
    assert shape['smaller_than_iron_bore_mm'][0] > shape['smaller_than_aluminium_bore_mm'][0] > 0 and (np.diff(shape['mm_from_crown']) > 0).all()
    kept = engines.read(folder)
    assert kept['numbers'] == pytest.approx(NUMBERS) and (kept['goal'], kept['duty']) == ('all', 'sports')
    card = (folder / 'scorecard.md').read_text(encoding='utf-8')
    for text in ('## Score: ', 'Torque and power curve', 'Hours to a rebuild: likely', 'Bores and rings', 'of all the fuel', 'of the fuel that finds air', 'Oil keeps the shaft off its bearings'):
        assert text in card, text
    coil = [c for c in data['checks'] if 'coil jumps' in c['name']]
    assert coil and coil[0]['passed'], coil  # by Mirum's circuit engine
    tune = json.loads((folder / 'tune.json').read_text(encoding='utf-8'))
    tune['spark'] = [[x - 12 for x in row] for row in tune['spark']]
    (tmp_path / 'late.json').write_text(json.dumps(tune), encoding='utf-8')
    cli.main(['engine', str(folder), '--tune', str(tmp_path / 'late.json'), '--no-view', '--no-solid', '--out', str(tmp_path / 'late')])
    curve = [np.genfromtxt(next(where.iterdir()) / 'curve.csv', delimiter=',', names=True)['power_kw'].max() for where in (out, tmp_path / 'late')]
    assert curve[1] < 0.97 * curve[0]
    (tmp_path / 'late.json').write_text('{}', encoding='utf-8')
    assert cli.main(['engine', str(folder), '--tune', str(tmp_path / 'late.json'), '--no-view', '--out', str(out)]) == 1


def test_a_saved_engine_with_an_unknown_duty_is_refused(file, tmp_path, capsys):
    file.write_text(json.dumps({**TWIN, 'duty': 'tractor'}), encoding='utf-8')
    assert cli.main(['engine', str(file), '--no-view', '--no-solid', '--out', str(tmp_path / 'made')]) == 1
    assert 'duty: one of' in capsys.readouterr().err


def test_the_table_of_real_engines_in_the_docs_is_the_one_that_was_worked_out():
    use_backend()
    from engines import prove, published
    rows = json.loads(Path(published.__file__).with_name('checked.json').read_text(encoding='utf-8'))
    docs = Path(__file__).parents[2] / 'docs/engines'
    assert published.table(rows) in (docs / 'checked.md').read_text(encoding='utf-8')
    power = prove.band()['power']
    assert f'{power["low"]:.2f} to {power["high"]:.2f} times' in (docs / 'engine.md').read_text(encoding='utf-8').replace('\n', ' ')
    text = (docs / 'life.md').read_text(encoding='utf-8')
    assert published.life_table(json.loads(Path(published.__file__).with_name('checked_life.json').read_text(encoding='utf-8'))) in text
    hours = prove.band()['hours']
    assert f'{hours["low"]:.2f} to {hours["high"]:.2f} times' in text.replace('\n', ' ')
