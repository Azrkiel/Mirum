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


def test_a_search_goes_on_from_the_best_layout_and_gives_whole_records(monkeypatch):
    """The two halves of a search, with the hunting itself replaced: every layout once from random cars, then the best two again."""
    asked, told = [], []
    late = [(True, True, 1, 4, 0.9)] * 6  # what a search told before it was done, read after that

    class Now:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False

        def submit(self, function, *job):
            season, front, rear, seed, minutes, start, _ = job
            asked.append((front, rear, start))
            value = 0.85 + 0.01 * front + 0.02 * rear - (0.03 if start else 0)

            class Done:
                done = staticmethod(lambda: True)
                result = staticmethod(lambda: {'layout': [season, front, rear], 'name': f'{front} {rear}', 'seed': seed, 'tried': 5, 'value': value, 'u': [value], 'car': {'season': season}})
            return Done()

    class Ways:
        def Manager(self):
            import queue

            class M:
                @staticmethod
                def Queue():
                    class Q:
                        def get(self, timeout):
                            if not late:
                                raise queue.Empty
                            return late.pop()
                    return Q()
                __enter__ = lambda self: self  # noqa: E731
                __exit__ = lambda self, *a: False  # noqa: E731
            return M()
    import multiprocessing
    monkeypatch.setattr(racing, 'ProcessPoolExecutor', Now)
    monkeypatch.setattr(multiprocessing, 'get_context', lambda kind: Ways())
    found = racing.search('2025', 1, cores=4, say=told.append)
    assert [a[:2] for a in asked[:4]] == [(True, True), (True, False), (False, True), (False, False)] and all(a[2] is None for a in asked[:4])
    assert {a[:2] for a in asked[4:]} == {(False, False), (True, False)} and all(a[2] for a in asked[4:])
    assert found[0]['value'] == min(f['value'] for f in found) and len(found) == 8
    assert max(int(t.split()[0]) for t in told) == 5 * 4  # all of the first half, and none of them twice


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
