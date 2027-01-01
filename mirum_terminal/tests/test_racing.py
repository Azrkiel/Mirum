"""``mirum race``: what it reads, what it refuses, and one short search on this computer's cores."""
import json

import pytest

from mirum_terminal import cli, racing, use_backend
from mirum_terminal.shapes import SizeError


def _found(season='2025'):
    use_backend()
    from dragsters.race import cars
    return cars.load(season).record()


def test_a_saved_car_is_read_from_its_file_or_its_folder(tmp_path):
    record = _found()
    file = tmp_path / 'race-car.json'
    file.write_text(json.dumps({'car': record, 'score': {}}), encoding='utf-8')
    assert racing.read(file) == racing.read(tmp_path) == json.loads(json.dumps(record))


@pytest.mark.parametrize('text', ['', '[]', '{"car": 3}', '{"car": {"season": "1999"}}', '{"car": {}}'])
def test_anything_else_is_refused_in_words(tmp_path, text):
    file = tmp_path / 'race-car.json'
    file.write_text(text, encoding='utf-8')
    with pytest.raises(SizeError, match='not a race car that Mirum saved'):
        racing.read(file)


@pytest.mark.parametrize('said', [['--minutes', '0'], ['--beat', '50']])
def test_minutes_and_time_have_limits(said, tmp_path, capsys):
    assert cli.main(['race', '--no-view', '--out', str(tmp_path), *said]) == 1
    assert said[0] in capsys.readouterr().err and not list(tmp_path.iterdir())


def test_a_search_gives_the_fastest_cars_first_or_says_that_there_is_none(monkeypatch, tmp_path):
    import contextlib
    use_backend()
    from dragsters.race import search
    asked = []

    def race(season, **how):
        asked.append((season, how['minutes'], how['keep']))
        return {'cars': [{'value': 0.85, 'name': 'front in, rear out', 'car': {}}] if season == '2025' else []}
    monkeypatch.setattr(search, 'search', race)
    monkeypatch.setattr(racing, '_many', lambda cores: contextlib.nullcontext())
    assert racing.search('2025', 3, log=tmp_path)[0]['value'] == 0.85 and asked == [('2025', 3, tmp_path)]
    with pytest.raises(SizeError, match='more minutes'):
        racing.search('2026', 1)


def test_a_refused_car_gives_way_to_the_next_one(monkeypatch, tmp_path):
    from mirum_terminal.build import BuildError
    made, said = [], []

    def make(record, **kwargs):
        made.append(record['n'])
        if record['n'] < 3:
            raise BuildError(f'Car {record["n"]} failed its own check')
        return tmp_path, {'n': record['n']}
    monkeypatch.setattr(racing, 'make', make)
    found = [{'value': 0.8 + n / 100, 'car': {'n': n}} for n in (1, 2, 3, 4)]
    assert racing.make_best(found, root=None, beat=None, say=None, line=said.append) == (tmp_path, {'n': 3})
    assert made == [1, 2, 3] and len(said) == 2 and '0.810 s was refused. Car 1 failed' in said[0]
    with pytest.raises(BuildError, match='Car 2'):
        racing.make_best(found[:2], root=None, beat=None, say=None, line=said.append)
