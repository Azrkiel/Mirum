"""The command and the menu, with the builder and ChatGPT replaced."""
import io
import json
import re
import time

import numpy as np
import pytest
import reference_files as samples

from mirum_terminal import build, cli, reverie, preview, shapes
from mirum_terminal.signin import SignInError, Store


@pytest.fixture
def built(monkeypatch, tmp_path):
    jobs, drawn = [], []

    def run(job, *, name, timeout_s, root=None, say=print, given=None):
        jobs.append(job)
        drawn.append(given)
        say('working')
        return tmp_path / name, {'files': [['part.step', 'the part'], ['view.html', 'the 3D view']], 'notes': [], 'facts': [['Size', '1 mm']],
                                 'checks': [{'name': 'One solid', 'passed': True}]}
    monkeypatch.setattr(build, 'run', run)
    opened = []
    monkeypatch.setattr(cli, 'open_view', lambda screen, folder: opened.append(folder))
    jobs_opened = type('Built', (), {'jobs': jobs, 'opened': opened, 'given': drawn})
    return jobs_opened


def menu(monkeypatch, store, *typed):
    lines = iter(typed)
    monkeypatch.setattr('builtins.input', lambda prompt='': next(lines))
    out = io.StringIO()
    assert cli.menu(cli.Screen(out), store) == 0
    return out.getvalue()


def test_make_sends_the_sizes_and_opens_the_view(built, capsys):
    assert cli.main(['make', 'rocket-chamber', '--set', 'channel_count=40', '--set', 'wall_thickness_mm=8 mm']) == 0
    assert built.jobs[0]['values'] == {'channel_count': 40, 'wall_thickness_mm': 8.0} and len(built.opened) == 1
    assert 'One solid' in capsys.readouterr().out
    assert cli.main(['make', 'motor-housing', '--set', 'fin_count=20', '--no-view']) == 0
    assert 'let fin_count = 20;' in built.jobs[1]['source'] and len(built.opened) == 1


@pytest.mark.parametrize('argv, says', [
    (['make', 'teapot'], 'no shape called'), (['make', 'glider', '--set', 'x=1'], 'no size called'),
    (['make', 'glider', '--set', 'x'], 'name=value'), (['make', 'rocket-chamber', '--set', 'channel_count=2.5'], 'whole'),
    (['build', 'missing.mir'], 'Cannot read'), (['view', '.'], 'no 3D view'),
    (['describe', 'a', 'part', '--yes'], 'mirum login')])
def test_mistakes_get_one_plain_line(argv, says, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv('MIRUM_HOME', str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert cli.main(argv) == 1
    err = capsys.readouterr().err
    assert says in err and 'Traceback' not in err and err.count('\n') == 1


def test_menu_changes_a_size_then_builds(built, monkeypatch, tmp_path):
    text = menu(monkeypatch, Store(tmp_path), '3', '6 5000', '', '6 24', '99', '2', '7 mm', '', 'q')
    source = built.jobs[0]['source']
    assert len(built.jobs) == 1 and 'let fin_count = 24;' in source and 'let wall = 7.0 mm;' in source
    assert '2 to 256' in text and 'Type a number from 1' in text and 'not signed in' in text


def test_menu_lists_every_shape_and_survives_anything_typed(built, monkeypatch, tmp_path):
    text = menu(monkeypatch, Store(tmp_path), '', 'zzz', '0', '999', '1', 'b', 'q')
    assert all(s.title in text for s in shapes.catalog()) and not built.jobs


def test_menu_reports_a_failure_and_stays_open(monkeypatch, tmp_path):
    def run(*args, **kwargs):
        raise build.BuildError('The disk is full')
    monkeypatch.setattr(build, 'run', run)
    assert menu(monkeypatch, Store(tmp_path), '1', '', 'q').count('The disk is full') == 1


def _chatgpt(monkeypatch, *replies):
    class Account:
        asked = []
        pictures = []

        def __init__(self, store, http):
            pass

        def models(self):
            return {'m-1': 'Model One', 'm-2': 'Model Two'}

        def ask(self, model, prompt, instructions, images=()):
            self.asked.append((model, prompt))
            self.pictures.append(len(images))
            return replies[len(self.asked) - 1]
    monkeypatch.setattr(cli, 'Account', Account)
    monkeypatch.setattr(cli, 'http_client', lambda: io.BytesIO())
    return Account


def test_describe_shows_what_it_assumed_and_marks_the_result(built, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv('MIRUM_HOME', str(tmp_path))
    source = (reverie.DESIGNS / 'valve-manifold.mir').read_text(encoding='utf-8')
    account = _chatgpt(monkeypatch, json.dumps({'kind': 'design', 'title': 'Block', 'reverie': source,
                                                'assumed': ['Six stations.']}))
    assert cli.main(['describe', 'a', 'valve', 'block', '--yes', '--model', 'm-2']) == 0
    out = capsys.readouterr().out
    assert account.asked[0][0] == 'm-2' and 'Assumed: Six stations.' in out and 'your ChatGPT plan with Model Two' in out
    notes = ' '.join(built.jobs[0]['notes'])
    assert 'a valve block' in notes and 'not whether it is what you meant' in notes


def test_describe_repairs_after_a_kernel_failure(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv('MIRUM_HOME', str(tmp_path))
    source = (reverie.DESIGNS / 'valve-manifold.mir').read_text(encoding='utf-8')
    reply = json.dumps({'kind': 'design', 'title': 'Block', 'reverie': source})
    account = _chatgpt(monkeypatch, *[reply] * 9)

    def run(*args, **kwargs):
        raise build.BuildError('step fillet failed')
    monkeypatch.setattr(build, 'run', run)
    assert cli.main(['describe', 'a block', '--yes']) == 1
    assert len(account.asked) == 3 and 'step fillet failed' in account.asked[1][1]
    assert 'step fillet failed' in capsys.readouterr().err


def _box_reply():
    folder = reverie.DESIGNS / 'box-with-lid'
    return json.dumps({'kind': 'assembly', 'title': 'Box', 'assembly': (folder / 'box-with-lid.mir').read_text(encoding='utf-8'),
                       'parts': [(folder / 'parts' / f'{n}.mir').read_text(encoding='utf-8') for n in ('box', 'lid', 'screw')]})


def test_described_parts_that_overlap_go_back_and_are_saved_with_the_mark_at_the_end(monkeypatch, tmp_path, capsys):
    """Twice ChatGPT hears which parts overlap. After that the person still gets the assembly, with the check failed."""
    monkeypatch.setenv('MIRUM_HOME', str(tmp_path))
    account = _chatgpt(monkeypatch, *[_box_reply()] * 9)
    jobs, monkeyed = [], 'Parts take up the same space: Lid and Screw overlap by 5 mm3'

    def run(job, *, name, timeout_s, root=None, say=print, given=None):
        jobs.append(job)
        if job.get('strict'):
            raise build.BuildError(monkeyed)
        return tmp_path / name, {'files': [], 'notes': [], 'facts': [], 'checks': [{'name': 'Lid and Screw overlap by 5 mm3', 'passed': False}]}
    monkeypatch.setattr(build, 'run', run)
    assert cli.main(['describe', 'a box', '--yes', '--no-view']) == 1  # a failed check is a failed command
    assert [bool(j.get('strict')) for j in jobs] == [True, True, False] and all(len(j['model']) == 4 for j in jobs)
    assert len(account.asked) == 3 and monkeyed in account.asked[1][1]
    assert 'Lid and Screw overlap' in capsys.readouterr().out


# ------------------------------------------------------------------ added files

@pytest.fixture
def folder(monkeypatch, tmp_path):
    here = tmp_path / 'My parts'
    here.mkdir()
    (here / 'plate.png').write_bytes(samples.picture())
    (here / 'box.stl').write_bytes(samples.stl(samples.box(100, 50, 20)))
    monkeypatch.setenv('MIRUM_HOME', str(tmp_path / 'home'))
    monkeypatch.setattr(cli, 'login', lambda screen, store: None)
    monkeypatch.chdir(here)
    return here


def _read(*sizes):
    return json.dumps({'document_type': 'drawing', 'shape': 'a block', 'units_text': '', 'missing': [], 'dimensions': [
        dict(label=k.replace('_', ' '), kind=k, value=v, unit=u, basis='printed' if t else 'estimated', printed_text=t)
        for k, v, u, t in sizes]})


def _design(**more):
    source = (reverie.DESIGNS / 'valve-manifold.mir').read_text(encoding='utf-8')
    return json.dumps({'kind': 'design', 'title': 'Block', 'reverie': source, **more})


LENGTH, WIDTH = ('overall_length', 80, 'mm', '80 mm'), ('overall_width', 50, 'mm', '')


def test_a_picture_dragged_into_the_menu(built, monkeypatch, tmp_path, folder):
    account = _chatgpt(monkeypatch, _read(LENGTH, WIDTH), _design(changed=[{'id': '1.2', 'words': '55 mm wide'}]))
    text = menu(monkeypatch, Store(tmp_path), 'd', f'"{folder / "plate.png"}" but 55 mm wide', '1', '2 51', '', '', 'q')
    assert 'plate.png' in text and 'printed "80 mm"' in text and 'a guess' in text and 'your own number' in text
    assert account.pictures == [1, 1] and 'My parts' not in str(account.asked) and 'plate.png' not in str(account.asked)
    assert '[file 1] but 55 mm wide' in account.asked[1][1] and '1.1 overall length: 80 mm' in account.asked[1][1]
    job = built.jobs[0]
    assert job['wanted'] == {'models': [], 'skipped': [], 'sizes': [
        {'kind': 'overall_length', 'label': 'overall length', 'value_mm': 80.0, 'name': 'plate.png'}]}
    assert 'plate.png but 55 mm wide' in job['notes'][0] and 'because you wrote "55 mm wide"' in text


def test_a_file_dropped_on_the_main_menu_is_a_part_to_make(built, monkeypatch, tmp_path, folder):
    account = _chatgpt(monkeypatch, _design())
    text = menu(monkeypatch, Store(tmp_path), str(folder / 'box.stl'), 'furlong', 'mm', '', 'q')
    assert 'Measured 100 x 50 x 20 mm' in text and 'What is' not in text.split('box.stl')[0]
    assert 'Make the part shown in [file 1].' in account.asked[0][1] and account.pictures == [1]
    assert built.jobs[0]['wanted']['models'][0]['name'] == 'box.stl'


def test_going_back_from_the_sizes_builds_nothing(built, monkeypatch, tmp_path, folder):
    account = _chatgpt(monkeypatch, *[_read(LENGTH)] * 2)
    menu(monkeypatch, Store(tmp_path), 'd', 'plate.png thicker', 'b', 'd', 'plate.png', '9', 'b', 'q')
    assert not built.jobs and len(account.asked) == 1


def test_sizes_the_person_cannot_check_stay_a_guide(built, monkeypatch, tmp_path, folder):
    account = _chatgpt(monkeypatch, _read(LENGTH), _design())
    menu(monkeypatch, Store(tmp_path), 'plate.png', 's', '', 'q')
    assert 'REQUIRED SIZES' not in account.asked[1][1] and built.jobs[0]['wanted']['sizes'] == []


def test_a_picture_without_a_size_asks_for_one(built, monkeypatch, tmp_path, folder):
    account = _chatgpt(monkeypatch, _read(), _design())
    text = menu(monkeypatch, Store(tmp_path), 'plate.png', '80', '', 'q')
    assert 'No sizes could be read' in text and 'The part is 80 mm long.' in account.asked[1][1]


def test_what_chatgpt_read_is_shown_whole(built, monkeypatch, tmp_path, folder):
    """Long labels were cut in the middle of a word, and the sentences on what was assumed came twice."""
    reading = json.loads(_read(LENGTH, ('hole_diameter', 6.5, 'mm', '2X 6.5 mm')))
    reading['dimensions'][0]['label'] = 'Distance from the front edge of the base plate to the back of the upright'
    _chatgpt(monkeypatch, json.dumps(reading), _design(assumed=['Corners are sharp.']))

    def run(job, *, name, timeout_s, root=None, say=print, given=None):
        built.jobs.append(job)
        return tmp_path / name, {'files': [], 'facts': [], 'checks': [], 'notes': [*job['notes'], 'One more thing.']}
    monkeypatch.setattr(build, 'run', run)
    text = menu(monkeypatch, Store(tmp_path), 'plate.png', '', '', 'q')
    line = next(row for row in text.splitlines() if 'Distance from' in row)
    assert 'front edge of the base ... (overall length)' in line and '80 mm' in line
    assert text.count('Corners are sharp.') == 1 and 'One more thing.' in text
    assert 'Assumed: Corners are sharp.' in built.jobs[0]['notes']  # still kept with the part


def test_guesses_are_called_guesses(built, monkeypatch, tmp_path, folder):
    prompts = []
    _chatgpt(monkeypatch, _read(WIDTH), _design())
    lines = iter(['plate.png', '1 60', '', '', 'q'])
    monkeypatch.setattr('builtins.input', lambda prompt='': prompts.append(prompt) or next(lines))
    cli.menu(cli.Screen(io.StringIO()), Store(tmp_path))
    assert 'These are guesses' in prompts[1] and 'Enter if the printed' not in prompts[1]
    assert built.jobs[0]['wanted']['sizes'][0]['name'] == 'you'  # the number came from the person, not from the file


def test_an_unknown_unit_is_asked_for(built, monkeypatch, tmp_path, folder):
    account = _chatgpt(monkeypatch, _read(('overall_length', 2, 'unknown', '2.0')), _design())
    menu(monkeypatch, Store(tmp_path), 'plate.png', 'in', '', '', 'q')
    assert '1.1 overall length: 50.8 mm' in account.asked[1][1]


def test_where_things_are_is_not_told_when_a_build_breaks(monkeypatch, folder, tmp_path, capsys):
    broken = tmp_path / 'broken.py'
    broken.write_text(f'import json, sys\nsys.stdin.readline()\nprint(json.dumps({{"failed": r"bad file {tmp_path / "out" / "x.step"}", '
                      '"unexpected": True}))\n')
    monkeypatch.setattr(build, 'WORKER', broken)
    account = _chatgpt(monkeypatch, *[_design()] * 3)
    assert cli.main(['describe', 'a block', '--yes', '--out', str(tmp_path / 'out')]) == 1
    assert 'bad file ...' in account.asked[1][1] and str(tmp_path) not in str(account.asked)
    assert 'last-error.txt' not in str(account.asked) and 'last-error.txt' in capsys.readouterr().err


def test_mirum_s_own_question_is_not_the_person_s_words(built, monkeypatch, tmp_path, folder):
    """Two files that disagree: the question names both sizes, so it must not count as what the person wrote."""
    (folder / 'other.png').write_bytes(samples.picture())
    hundred = ('overall_length', 100, 'mm', '100 mm')
    account = _chatgpt(monkeypatch, _read(LENGTH, ('overall_width', 50, 'mm', '50 mm')), _read(hundred), _design(
        changed=[{'id': '1.2', 'words': '100 mm'}]))
    text = menu(monkeypatch, Store(tmp_path), 'plate.png other.png', '', '', 'the first', '', 'q')
    assert 'Which overall length is right: 80 mm and 100 mm?' in account.asked[2][1] and 'the first' in account.asked[2][1]
    assert [s['kind'] for s in built.jobs[0]['wanted']['sizes']] == ['overall_width'] and 'because you wrote' not in text


def test_a_size_changed_by_hand_is_not_held_against_the_file(built, monkeypatch, tmp_path, folder):
    _chatgpt(monkeypatch, _read(LENGTH), _design())
    menu(monkeypatch, Store(tmp_path), 'plate.png', '', '1 7', '', 'q')
    assert 'wanted' not in built.jobs[0] and 'You changed sizes' in ' '.join(built.jobs[0]['notes'])


def test_describe_takes_files_as_a_command(built, monkeypatch, folder, capsys):
    account = _chatgpt(monkeypatch, _read(LENGTH), _design())
    assert cli.main(['describe', 'hold', str(folder / 'plate.png'), 'and', 'box.stl', '--yes', '--as', 'fit',
                     '--units', 'cm']) == 0
    out = capsys.readouterr().out
    assert 'Measured 1,000 x 500 x 200 mm' in out and 'hold [file 1] and [file 2]' in account.asked[1][1]
    assert account.pictures == [1, 2] and 'FILE 2 (STL mesh): the new part has to work with this one' in account.asked[1][1]
    assert built.jobs[0]['wanted'] == {'sizes': [], 'models': [], 'skipped': []}


@pytest.mark.parametrize('argv, says', [
    (['thicker', 'plate.png'], '--as make'), (['thicker', 'plate.png', '--as', 'make', '--as', 'fit'], 'Give --as once'),
    (['a plate', '--as', 'fit'], 'about a file'), (['gone.png'], 'no file "gone.png"'), (['box.stl', 'plate.png', 'x.png'],
                                                                                        'no file "x.png"')])
def test_mistakes_with_files_get_one_plain_line(built, monkeypatch, folder, capsys, argv, says):
    account = _chatgpt(monkeypatch)
    assert cli.main(['describe', *argv, '--yes']) == 1
    err = capsys.readouterr().err
    assert says in err and err.count('\n') == 1 and not account.asked and not built.jobs


def test_an_unknown_model_is_refused(monkeypatch, tmp_path):
    _chatgpt(monkeypatch)
    with pytest.raises(SignInError, match='not available'):
        cli.pick_model(cli.Screen(io.StringIO()), Store(tmp_path), cli.Account(None, None), 'm-9')


def test_colour_only_on_a_terminal():
    assert '\x1b' not in cli.Screen(io.StringIO()).bold('x')


# ------------------------------------------------------------------ the 3D view file

def _view(tmp_path, title='Part', note='n'):
    points = np.array([[0, 0, 0], [10, 0, 0], [0, 20, 0], [0, 0, 30]], dtype=np.float32)
    faces = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]], dtype=np.uint32)
    preview.write_view(tmp_path / 'view.html', title, [('Body', points, faces)], notes=[note], cut=(1, .5))
    return points, faces, (tmp_path / 'view.html').read_text(encoding='utf-8')


def test_view_holds_the_mesh_and_needs_no_network(tmp_path):
    import base64
    import zlib
    points, faces, page = _view(tmp_path)
    data = json.loads(re.search(r'^const data = (.*);$', page, re.M).group(1))
    part = data['parts'][0]
    grid = np.frombuffer(zlib.decompress(base64.b64decode(part['points'])), dtype='<u2').reshape(-1, 3)
    assert np.allclose(np.array(data['low']) + grid / 65535 * np.array(data['span']), points, atol=1e-3)
    assert np.array_equal(np.frombuffer(zlib.decompress(base64.b64decode(part['faces'])), '<u4').reshape(-1, 3), faces)
    # the only addresses are the four names that a 3MF file gives its own parts, which nothing opens
    named = set(re.findall(r'https?://[^"\s<]+', page))
    assert named == {'http://schemas.microsoft.com/3dmanufacturing/core/2015/02', 'http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel',
                     'http://schemas.openxmlformats.org/package/2006/content-types', 'http://schemas.openxmlformats.org/package/2006/relationships'}
    assert not re.search(r'(?:src|href)\s*=|innerHTML|insertAdjacent|\beval\b|importScripts|fetch\(|XMLHttpRequest|WebSocket|sendBeacon', page)
    policy = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page).group(1)
    assert "default-src 'none'" in policy and 'http' not in policy and 'connect-src' not in policy


def test_view_carries_the_slicing_code_once(tmp_path):
    import slicing
    page = _view(tmp_path)[2]
    assert page.count(slicing.script()) == 1 and 'MIRUM_SLICING' not in page and page.count('</script>') == 1
    assert all(m['name'] in page for m in slicing.materials())


def test_files_made_later_are_listed_in_the_view(tmp_path):
    nasty = '</script>\u2028'
    _, _, page = _view(tmp_path, title=nasty)
    before = preview.read_view(tmp_path / 'view.html')
    for what in ('old', 'new'):  # drawn again, the same name is listed once
        preview.add_files(tmp_path / 'view.html', [('x-drawing.pdf', what)])
    after = preview.read_view(tmp_path / 'view.html')
    assert after == {**before, 'files': [['x-drawing.pdf', 'new']]} and after['title'] == nasty
    assert (tmp_path / 'view.html').read_text(encoding='utf-8').count('</script>') == 1
    (tmp_path / 'view.html').write_text('<p>from an older Mirum</p>', encoding='utf-8')
    preview.add_files(tmp_path / 'view.html', [('a', 'b')])
    assert (tmp_path / 'view.html').read_text(encoding='utf-8') == '<p>from an older Mirum</p>'


def test_text_from_a_model_cannot_become_markup(tmp_path):
    nasty = '</script><script>alert(1)</script><!--\u2028'
    _, _, page = _view(tmp_path, title=nasty, note=nasty)
    assert page.count('<script>') == 1 and page.count('</script>') == 1 and 'alert(1)' in page and '\u2028' not in page


# ------------------------------------------------------------------ the build process

def test_the_worker_gets_no_secrets(monkeypatch):
    for name in ('OPENAI_API_KEY', 'GH_PAT', 'DATABASE_URL', 'HTTPS_PROXY', 'my_password', 'PYTHONPATH'):
        monkeypatch.setenv(name, 'x')
    env = build._environment()
    assert 'PATH' in {k.upper() for k in env} and not [k for k, v in env.items() if v == 'x']


def test_a_worker_that_fails_leaves_no_folder(tmp_path):
    with pytest.raises(build.BuildError):
        build.run({'title': 'x', 'shape': 'nope', 'values': {}}, name='x', timeout_s=60, root=tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ['last-error.txt']


def test_a_slow_worker_is_stopped(tmp_path, monkeypatch):
    slow = tmp_path / 'slow.py'
    slow.write_text('import time\ntime.sleep(60)\n')
    started = time.monotonic()
    monkeypatch.setattr(build, 'WORKER', slow)
    with pytest.raises(build.BuildError, match='longer than'):
        build.run({'title': 'x'}, name='x', timeout_s=2, root=tmp_path / 'out')
    assert not list((tmp_path / 'out').iterdir()) and time.monotonic() - started < 30


def test_a_planted_link_is_replaced_not_followed(tmp_path):
    mine = tmp_path / 'mine.txt'
    mine.write_text('keep')
    root = tmp_path / 'out'
    root.mkdir()
    try:
        (root / 'last-error.txt').symlink_to(mine)
    except OSError:
        pytest.skip('this Windows account may not make links')
    with pytest.raises(build.BuildError):
        build.run({'title': 'x', 'shape': 'nope', 'values': {}}, name='x', timeout_s=60, root=root)
    assert mine.read_text() == 'keep' and not (root / 'last-error.txt').is_symlink()


def test_the_worker_stops_when_its_parent_is_gone(tmp_path):
    """The parent is killed without a chance to clean up, as a closed terminal window does."""
    import os
    import signal
    import subprocess
    import sys
    from pathlib import Path
    alive = tmp_path / 'alive.txt'
    worker = tmp_path / 'worker.py'
    root = Path(cli.__file__).resolve().parents[1]
    worker.write_text(f'''
import sys, time
sys.path.insert(0, {str(root)!r})
from mirum_terminal import worker
sys.stdin.buffer.readline()
worker._stop_with_parent()
for n in range(600):
    open({str(alive)!r}, "w").write(str(n))
    time.sleep(0.05)
''')
    pid = tmp_path / 'pid.txt'
    parent = subprocess.Popen([sys.executable, '-c', f'''
import os, sys
open({str(pid)!r}, "w").write(str(os.getpid()))
sys.path.insert(0, {str(root)!r})
from pathlib import Path
from mirum_terminal import build
build.WORKER = Path({str(worker)!r})
build.run({{}}, name="x", timeout_s=60, root=Path({str(tmp_path / "out")!r}))
'''])
    deadline = time.monotonic() + 30
    while not alive.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert alive.exists()
    # Not parent.pid: a Windows virtual environment starts Python through a launcher.
    os.kill(int(pid.read_text()), signal.SIGTERM if os.name == 'nt' else signal.SIGKILL)
    parent.wait()
    time.sleep(2)
    before = alive.read_text()
    time.sleep(0.5)
    assert alive.read_text() == before


def test_a_file_name_cannot_write_to_the_terminal(built, tmp_path, capsys):
    source = (reverie.DESIGNS / 'valve-manifold.mir').read_bytes()
    for name in ('CON block.mir', *(['ok\x1b]0;PWN\x07.mir'] if __import__('os').name != 'nt' else [])):
        (tmp_path / name).write_bytes(source)
        assert cli.main(['build', str(tmp_path / name)]) == 0
    out = capsys.readouterr().out
    assert '\x1b' not in out and '\x07' not in out
    assert all(set(job['name']) <= set('abcdefghijklmnopqrstuvwxyz0123456789-') for job in built.jobs)


def test_a_failed_check_is_a_failed_command(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(build, 'run', lambda *a, **k: (tmp_path, {
        'files': [], 'notes': [], 'facts': [], 'checks': [{'name': 'Overall size limit', 'passed': False}]}))
    assert cli.main(['make', 'valve-manifold']) == 1
    assert 'did not pass' in capsys.readouterr().out


# ------------------------------------------------------------------ the 2D drawing

SIZES = [{'name': 'Ø20', 'value': 20.0, 'mark': 'Ø', 'takes': 'hole', 'where': 'the note "Ø20 THRU"'},
         {'name': '10#1', 'value': 10.0, 'mark': '', 'takes': '', 'where': 'left to right'}]


@pytest.fixture
def drew(monkeypatch, tmp_path):
    """The builder and the drawer replaced; what each was asked for."""
    part = tmp_path / 'housing'
    part.mkdir()
    (part / 'housing.step').write_text('step')
    seen = []

    def run(job, *, given=None, **_):
        seen.append(given)
        return part, {'files': [['housing.step', 'the part']], 'notes': [], 'facts': [], 'draw': 'housing.step',
                      'draw_title': 'Housing', 'sizes': SIZES, 'checks': [{'name': 'One solid', 'passed': True}]}

    def draw(step, *, title, given, into, root, say):
        seen.append((step.name, title, given, into))
        return into or tmp_path / 'new', {'files': [['housing-drawing.pdf', 'the drawing']], 'notes': []}
    monkeypatch.setattr(build, 'run', run)
    monkeypatch.setattr(build, 'draw', draw)
    return type('Drew', (), {'seen': seen, 'part': part})


def test_what_only_the_person_knows_is_passed_on(drew, capsys):
    assert cli.main(['make', 'motor-housing', '--material', 'Steel', '--thread', '5=M6x1', '--note', 'A', '--note', 'B']) == 0
    assert drew.seen == [{'material': 'Steel', 'tolerance': '', 'finish': '', 'threads': ['5=M6x1'], 'fits': [], 'notes': ['A', 'B'],
                          'paper': 'letter', 'first_angle': False, 'own': []}]
    out = capsys.readouterr().out
    assert 'NOT GIVEN for tolerance and finish' in out and 'mirum drawing' in out
    assert cli.main(['make', 'motor-housing', '--material', 'x', '--tolerance', 'y', '--finish', 'z']) == 0
    assert 'NOT GIVEN' not in capsys.readouterr().out


def test_the_menu_offers_to_complete_the_drawing(drew, monkeypatch, tmp_path):
    out = menu(monkeypatch, Store(tmp_path), '3', '', 'd', '6061-T6', '', 'as machined', 'nonsense', '5=M6, 6=M7x1', '', 'q')
    assert 'Write a thread as' in out  # and it asks again
    assert drew.seen[1] == ('housing.step', 'Housing', {'material': '6061-T6', 'finish': 'as machined',
                                                       'threads': ['5=M6', '6=M7x1']}, drew.part)
    drew.seen.clear()
    menu(monkeypatch, Store(tmp_path), '3', '', '', 'q')
    assert len(drew.seen) == 1  # Enter leaves the drawing as it is


@pytest.mark.parametrize('argv, says', [
    (['--thread', '6=M6'], 'hole of about'), (['--material', 'x' * 99], 'too long'), (['--note', '\u9ed1'], 'Latin')])
def test_what_a_drawing_cannot_carry_stops_before_the_build(drew, argv, says, capsys):
    assert cli.main(['make', 'motor-housing', *argv]) == 1
    assert says in capsys.readouterr().err and not drew.seen


def test_drawing_of_a_folder_and_of_a_file(drew, tmp_path, capsys):
    assert cli.main(['drawing', str(drew.part), '--finish', 'as machined']) == 0
    assert drew.seen[0][:2] == ('housing.step', 'Housing') and drew.seen[0][3] == drew.part
    assert cli.main(['drawing', str(drew.part / 'housing.step'), '--title', 'Lid']) == 0
    assert drew.seen[1][1] == 'Lid' and drew.seen[1][3] is None
    capsys.readouterr()
    (drew.part / 'other.STP').write_text('step')
    (tmp_path / 'mesh.stl').write_text('stl')
    for path, says in ((drew.part, '2 STEP files'), (tmp_path, 'no STEP file'), (tmp_path / 'mesh.stl', 'not a STEP file')):
        assert cli.main(['drawing', str(path)]) == 1
        assert says in capsys.readouterr().err
    (drew.part / 'tray.step').write_text('step')
    assert cli.main(['drawing', str(drew.part)]) == 0
    assert drew.seen[-1][:2] == ('tray.step', 'Equipment bay tray')


def test_a_fit_is_picked_from_the_list_of_sizes(drew, monkeypatch, tmp_path):
    out = menu(monkeypatch, Store(tmp_path), '3', '', 'd', '', '', '', '', 'y', '9 H7', '1 g6', '1 loose', '2 H7', '1 H7',
               '2 ±0.05', '', 'q')
    assert '  1  Ø20' in out and 'the note "Ø20 THRU"' in out
    for says in ('from 1 to 2', 'G6, not g6', '"loose" is not a tolerance', '10#1 is not the size of a hole', 'Ø20 H7'):
        assert says in out
    assert drew.seen[1][2] == {'fits': ['Ø20=H7', '10#1=±0.05']}


def test_a_fit_that_the_drawing_refuses_can_be_given_again(drew, monkeypatch, tmp_path):
    draw, tries = build.draw, []

    def picky(step, **more):
        tries.append(more['given'])
        if len(tries) == 1:
            raise build.BuildError('10#1 follows from other sizes')
        return draw(step, **more)
    monkeypatch.setattr(build, 'draw', picky)
    out = menu(monkeypatch, Store(tmp_path), '3', '', 'd', 'Steel', '', '', '', 'y', '2 ±0.05', '', 'y', '1 H7', '', 'q')
    assert 'follows from other sizes' in out
    assert tries == [{'material': 'Steel', 'fits': ['10#1=±0.05']}, {'material': 'Steel', 'fits': ['Ø20=H7']}]


def test_fits_as_a_command(drew, capsys):
    assert cli.main(['make', 'motor-housing', '--fit', 'Ø90=H7', '--fit', '68=+0.1/0']) == 0
    assert drew.seen[0]['fits'] == ['Ø90=H7', '68=+0.1/0']
    capsys.readouterr()
    assert cli.main(['make', 'motor-housing', '--fit', '90=snug']) == 1
    assert 'is not a tolerance' in capsys.readouterr().err and len(drew.seen) == 1
