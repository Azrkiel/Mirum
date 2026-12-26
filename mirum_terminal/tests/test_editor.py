"""The editor behind ``mirum edit``: who may talk to it, what it builds after an edit, and what it keeps."""
import http.client
import io
import json
import math
import sys
from urllib.parse import urlsplit

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis_profiles import examples

from mirum_terminal import build, cli, edit_worker, editor, preview, reverie, shapes, steps
from mirum_terminal.shapes import SizeError
from mirum_terminal.signin import Store

BLOCK = b'''language mirum "0.3";
design block {
  let height = 20 mm;
  sketch outline { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "u", 40 mm, "horizontal"],
    ["line", "vertical", "v", 30 mm], ["line", "u", 0 mm, "horizontal"], ["close"]]; }
  extrude body { profile = outline; distance = height; }
}
'''
FULL = 40 * 30 * 20
FACES = [([20, 15, 20], [0, 0, 1], 20), ([20, 15, 0], [0, 0, -1], 20), ([40, 15, 10], [1, 0, 0], 40),
         ([0, 15, 10], [-1, 0, 0], 40), ([20, 30, 10], [0, 1, 0], 30), ([20, 0, 10], [0, -1, 0], 30)]
S = steps.nice(48 / 12)  # what an added feature is sized by when the part is 48 mm


@pytest.fixture(scope='module')
def engine():
    made = editor.Engine()
    yield made
    made.close()


def session(engine, root, source=BLOCK, name='block'):
    return editor.Session(editor.Opened(source, 'Block', name), root, engine=engine)


def edit(s, **asked):
    answer = s.edit({'number': s.number, **asked})
    assert 'refused' not in answer, answer
    return answer['state']


# ------------------------------------------------------------------ what is built

@pytest.mark.parametrize('at, normal, through', FACES, ids=['top', 'bottom', 'right', 'left', 'back', 'front'])
def test_a_feature_added_on_any_face_has_the_volume_of_its_formula(engine, tmp_path, at, normal, through):
    """Each one goes the right way from the face it was put on: into the part or out of it."""
    r = S / 2
    expected = {'hole': -math.pi * r * r * through, 'cut': -(2 * S) ** 2 * S, 'extrude': (2 * S) ** 2 * S,
                'loft': math.pi * 2 * S / 3 * (S * S + S * r + r * r), 'sweep': math.pi * r * r * (S + math.pi / 2 * 2 * S)}
    for kind, change in expected.items():
        s = session(engine, tmp_path)
        edit(s, do='add', kind=kind, at=at, normal=normal, size=48, through=through)
        seen = s.look({})
        assert seen['failed'] is None, (kind, seen['failed'])
        assert seen['model']['volume'] - FULL == pytest.approx(change, rel=1e-6), kind


def test_edges_and_faces_picked_on_the_part_can_be_used(engine, tmp_path):
    s = session(engine, tmp_path)
    edit(s, do='add', kind='hole', at=[20, 15, 20], normal=[0, 0, 1], size=48, through=20)
    picks = s.look({'choices': True})['model']['choices']
    assert len(picks['edges']['body.side_edges']) == 4 and len(picks['edges']['hole_1_shape.end_edge_1']) == 1
    edit(s, do='add', kind='chamfer', edges=['hole_1_shape.end_edge_1'], size=48)
    c, r = steps.nice(S / 3), S / 2
    assert s.look({})['model']['volume'] == pytest.approx(FULL - math.pi * r * r * 20 - math.pi * c * c * (r + c / 3), rel=1e-6)
    s = session(engine, tmp_path)
    edit(s, do='add', kind='shell', faces=['body.end_cap'], size=48)
    wall = steps.nice(S / 3)
    assert s.look({})['model']['volume'] == pytest.approx(FULL - (40 - 2 * wall) * (30 - 2 * wall) * (20 - wall), rel=1e-6)


def test_a_step_that_cannot_be_built_shows_the_part_before_it_and_why(engine, tmp_path):
    s = session(engine, tmp_path)
    edit(s, do='add', kind='fillet', edges=['body.side_edges'], size=48)
    good = s.look({})
    edit(s, do='set', step='fillet_1', field='radius', text='400')
    bad = s.look({})
    assert good['failed'] is None and bad['failed']['step'] == 'fillet_1' and 'smaller radius' in bad['failed']['why']
    assert bad['at'] == 'body' and bad['model']['volume'] == pytest.approx(FULL)
    edit(s, do='undo')
    assert s.look({})['model']['volume'] == good['model']['volume']
    before = s.look({'at': 'body'})
    assert before['at'] == 'body' and before['model']['volume'] == pytest.approx(FULL)


HOLE = st.fixed_dictionaries({'do': st.just('add'), 'kind': st.sampled_from(['hole', 'extrude', 'cut']), 'size': st.just(48), 'through': st.just(20),
                              'at': st.tuples(st.integers(8, 32), st.integers(8, 22), st.just(20)), 'normal': st.just([0, 0, 1])})
HEIGHT = st.fixed_dictionaries({'do': st.just('size'), 'name': st.just('height'), 'text': st.integers(10, 40).map(str)})
MOVE = st.fixed_dictionaries({'do': st.just('move'), 'name': st.integers(0, 9), 'after': st.integers(0, 9)})
DROP = st.fixed_dictionaries({'do': st.just('delete'), 'name': st.integers(0, 9)})


@given(st.lists(st.one_of(HOLE, HEIGHT, MOVE, DROP), min_size=2, max_size=5))
@settings(max_examples=examples(8), deadline=None, suppress_health_check=list(HealthCheck))
def test_a_part_rebuilt_step_by_step_is_the_part_built_from_nothing(asked):
    """The bodies kept from the picture before never leak into the next one."""
    from engineering.program.adapters import _occt_construct_worker as occt
    from engineering.program.ir_v0_2 import canonical_json_v2
    source, kept = BLOCK, {}
    for one in asked:
        names = [n for n, _ in steps.Design(source).tree()[0]]
        one = {k: names[v % len(names)] if k in ('name', 'after') and isinstance(v, int) else v for k, v in one.items()}
        try:
            source = steps.change(source, one).source
        except steps.EditError:
            continue
        job = {'ir': json.loads(canonical_json_v2(reverie.compile_design(source).ir)), 'choices': True}
        edit_worker._kept.clear()
        fresh = edit_worker.run(job, occt)
        edit_worker._kept.clear()
        edit_worker._kept.update(kept)
        again = edit_worker.run(job, occt)
        kept = dict(edit_worker._kept)
        for made in (fresh, again):
            made.get('model', {}).pop('reused', None)
        assert again == fresh


def test_only_the_steps_after_a_change_are_rebuilt(engine, tmp_path):
    s = session(engine, tmp_path, (reverie.DESIGNS / 'motor-housing.mir').read_bytes(), 'motor-housing')
    s.look({})
    last = s.state()['design']['tree'][-1][0]
    solids = [k for k, v in s.state()['design']['steps'].items() if v['kind'] != 'sketch']
    edit(s, do='add', kind='hole', after=last, at=[0, 0, 50], normal=[0, 0, 1], size=48, through=5)
    assert s.look({})['model']['reused'] == len(solids)


def test_the_kernel_starts_again_after_it_was_stopped(engine, tmp_path):
    s = session(engine, tmp_path)
    assert s.look({})['model']
    engine.stop()
    engine._process.wait(timeout=20)
    assert s.look({})['model']['volume'] == pytest.approx(FULL)


# ------------------------------------------------------------------ what is kept

def test_undo_goes_back_and_a_new_edit_forgets_what_was_undone(engine, tmp_path):
    s = session(engine, tmp_path)
    assert not s.unsaved and s.state()['undo'] is None
    edit(s, do='size', name='height', text='25')
    state = edit(s, do='size', name='height', text='30')
    assert s.unsaved and state['undo'] and state['redo'] is None
    assert edit(s, do='undo')['redo'] and b'height = 25 mm' in s.source
    edit(s, do='undo')
    assert s.source == BLOCK and not s.unsaved and edit(s, do='undo')['undo'] is None
    edit(s, do='redo')
    assert edit(s, do='size', name='height', text='35')['redo'] is None and b'35 mm' in s.source


def test_an_edit_made_to_an_older_design_is_refused(engine, tmp_path):
    s = session(engine, tmp_path)
    edit(s, do='size', name='height', text='25')
    answer = s.edit({'number': 0, 'do': 'size', 'name': 'height', 'text': '99'})
    assert 'another window' in answer['refused'] and answer['state']['number'] == s.number and b'25 mm' in s.source


def test_saving_makes_a_new_part_and_leaves_the_first_one_alone(engine, tmp_path):
    job = {'title': 'My block', 'notes': ['Assumed: aluminium'], 'source': BLOCK.decode(), 'name': 'block', 'shape': None, 'sizes': []}
    first, _ = build.run(job, name='block', timeout_s=300, root=tmp_path, say=lambda _: None)
    before = {p.name: p.read_bytes() for p in first.iterdir()}
    opened = editor.open_design(str(first), tmp_path)
    assert (opened.title, opened.name, opened.notes) == ('My block', 'block', ('Assumed: aluminium',))
    s = editor.Session(opened, tmp_path, engine=engine)
    edit(s, do='add', kind='hole', at=[20, 15, 20], normal=[0, 0, 1], size=48, through=20)
    said = s.save()
    assert 'refused' not in said and not said['wrong'] and not s.unsaved
    assert s.folder != first and {p.name: p.read_bytes() for p in first.iterdir()} == before
    assert next(s.folder.glob('*.mir')).read_bytes() == s.source and next(s.folder.glob('*.step')).stat().st_size
    assert editor.recent(tmp_path)[0] == s.folder and editor.open_design(str(s.folder), tmp_path).title == 'My block'
    listed = preview.read_view(s.folder / 'view.html')['steps']
    assert [x[0] if isinstance(x, list) else x for x in listed] and 'Hole' in json.dumps(listed)
    edit(s, do='set', step='hole_1_shape', field='distance', text='1', own=True)
    assert s.unsaved


def test_a_part_that_cannot_be_built_is_not_saved(engine, tmp_path):
    s = session(engine, tmp_path)
    edit(s, do='add', kind='fillet', edges=['body.side_edges'], size=48)
    edit(s, do='set', step='fillet_1', field='radius', text='400')
    assert s.save()['refused'] and s.unsaved and s.folder is None and not list(tmp_path.glob('*/*.step'))


@pytest.mark.parametrize('what, says', [('glider', 'fixed code'), ('nope', 'no part'), ('empty', 'no steps'), ('part.step', 'no steps'), ('bad.mir', '')])
def test_what_has_no_steps_is_said_before_a_window_opens(what, says, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'empty').mkdir()
    (tmp_path / 'part.step').write_text('ISO-10303-21;')
    (tmp_path / 'bad.mir').write_text('language mirum "0.3"; design x {')
    with pytest.raises(SizeError, match=says):
        editor.open_design(what, tmp_path)
    monkeypatch.setattr(cli.webbrowser, 'open', lambda url: pytest.fail('a window opened'))
    assert cli.main(['edit', what, '--out', str(tmp_path)]) == 1
    assert 'Traceback' not in capsys.readouterr().err


def test_an_older_design_opens_with_the_same_part():
    old = BLOCK.replace(b'"0.3"', b'"0.2"')
    assert reverie.compile_design(steps.newest(old)).ir.construction == reverie.compile_design(BLOCK).ir.construction


# ------------------------------------------------------------------ from the terminal

def ask(address, path, body=None, method=None, headers=None):
    """(status, answer), with the headers that the page sends unless others are given."""
    at = urlsplit(address)
    line = http.client.HTTPConnection(at.hostname, at.port, timeout=60)
    base = {'Host': at.netloc, 'Origin': f'http://{at.netloc}', 'X-Mirum': 'edit'}
    sent = {k: v for k, v in {**base, **(headers or {})}.items() if v is not None}
    data = body if isinstance(body, bytes) else None if body is None else json.dumps(body).encode()
    line.putrequest(method or ('GET' if body is None else 'POST'), path if path.startswith('/') else at.path + path, skip_host=True)
    for name, value in {**sent, **({} if data is None or 'Content-Length' in sent else {'Content-Length': str(len(data))})}.items():
        line.putheader(name, value)
    line.endheaders(data)
    answer = line.getresponse()
    text = answer.read()
    line.close()
    return answer, text


def test_the_menu_opens_a_part_and_work_that_was_not_saved_is_kept(monkeypatch, tmp_path):
    root = tmp_path / 'parts'
    for name in ('bracket-1', 'block-1'):
        (root / name).mkdir(parents=True)
        (root / name / 'block.mir').write_bytes(BLOCK)
    monkeypatch.setattr(build, 'default_root', lambda: root)
    monkeypatch.setattr(sys, 'stdin', type('Typed', (io.StringIO,), {'isatty': lambda self: True})())
    opened = []

    def browse(address):
        opened.append(address)
        answer, text = ask(address, 'edit', {'number': 0, 'do': 'size', 'name': 'height', 'text': str(30 + len(opened))})
        assert answer.status == 200 and b'"unsaved": true' in text
        return True
    monkeypatch.setattr(cli.webbrowser, 'open', browse)

    def typed(*lines):
        lines = iter(lines)

        def answer(prompt=''):
            line = next(lines)
            if line is KeyboardInterrupt:
                raise KeyboardInterrupt
            return line
        monkeypatch.setattr('builtins.input', answer)
        out = io.StringIO()
        assert cli.menu(cli.Screen(out), Store(tmp_path)) in (0, 130)
        return out.getvalue()
    assert 'Block is open in your browser' in typed('e', '7', '1', '', '', 'q') and not list(root.glob('*.mir'))  # dropped, as asked
    for _ in range(2):  # stopped with Ctrl+C, twice
        with pytest.MonkeyPatch.context():
            try:
                typed('e', '1', KeyboardInterrupt, 'q')
            except KeyboardInterrupt:
                pass
    kept = sorted(root.glob('*.mir'))
    assert [p.name for p in kept] == ['block-unsaved-2.mir', 'block-unsaved.mir']
    assert b'33 mm' in kept[0].read_bytes() and b'32 mm' in kept[1].read_bytes()
    assert len(opened) == 3 and 'e' in typed('e', '', 'q')


# ------------------------------------------------------------------ who may talk to it

@pytest.fixture
def page(engine, tmp_path):
    kept, engine.close = engine.close, lambda: None  # the other tests go on with it
    try:
        with editor.serving(session(engine, tmp_path)) as server:
            yield server
    finally:
        engine.close = kept


def test_the_page_gets_what_it_asks_for(page):
    answer, text = ask(page.address, '')
    assert answer.status == 200 and b'<title>' in text
    policy = answer.getheader('Content-Security-Policy')
    nonce = policy.split("'nonce-")[1].split("'")[0]
    assert "default-src 'none'" in policy and f'<script nonce="{nonce}">'.encode() in text and text.count(b'<script') == 1
    assert nonce not in ask(page.address, '')[1].decode()
    assert json.loads(ask(page.address, 'state')[1])['title'] == 'Block'
    assert json.loads(ask(page.address, 'edit', {'number': 0, 'do': 'size', 'name': 'height', 'text': '25'})[1])['state']['number'] == 1
    assert json.loads(ask(page.address, 'look', {})[1])['model']['volume'] == pytest.approx(30000)
    assert json.loads(ask(page.address, 'open', {})[1])['refused'] == 'Save the part first'


@pytest.mark.parametrize('headers', [{'Host': 'evil.example'}, {'Host': 'localhost:80'}, {'Host': None}, {'Origin': 'https://evil.example'}, {'Origin': 'null'},
                                     {'X-Mirum': None}], ids=str)
def test_another_web_site_cannot_use_it(page, headers):
    answer, text = ask(page.address, 'edit', {'number': 0, 'do': 'size', 'name': 'height', 'text': '25'}, headers=headers)
    assert (answer.status, text) == (404, b'Not here') and page.session.source == BLOCK
    assert not [h for h in answer.getheaders() if h[0].lower().startswith('access-control')]
    if 'X-Mirum' not in headers:
        assert ask(page.address, '', headers=headers)[0].status == 404


def test_the_address_cannot_be_guessed_or_used_to_read_files(page):
    assert page.server_address[0] == '127.0.0.1' and len(page.token) >= 32
    for path in ('/', '/state', f'/{page.token[:-1]}/state', f'/{page.token}x/state', '//state', f'/{page.token}/../../etc/passwd', f'/{page.token}/editor.py', f'/{page.token}'):
        assert ask(page.address, path)[0].status == 404
    assert ask(page.address, 'nope', {})[0].status == 404


def test_nonsense_gets_a_line_and_the_editor_goes_on(page):
    assert ask(page.address, 'edit', b'{', headers={'Content-Length': str(10**9)})[0].status == 413
    assert ask(page.address, 'edit', b'', headers={'Content-Length': '-5'})[0].status == 413
    for body in (b'{', b'[]', b'5', b'[' * 100_000, b'\xff'):
        assert ask(page.address, 'edit', body)[0].status == 400
    for body in ({}, {'number': 0}, {'number': 0, 'do': ['set']}, {'number': 0, 'do': 'set', 'step': {}}, {'number': 0, 'do': 'add', 'kind': 'hole', 'at': 'x', 'normal': None}):
        answer, text = ask(page.address, 'edit', body)
        assert answer.status == 200 and json.loads(text)['refused'], text
    assert ask(page.address, 'look', {'at': {'x': 1}})[0].status == 200
    assert json.loads(ask(page.address, 'look', {})[1])['model']['volume'] == pytest.approx(FULL)
    assert page.session.source == BLOCK


def test_a_mistake_in_mirum_is_one_line_and_a_file(page, monkeypatch, tmp_path):
    monkeypatch.setattr(page.session, 'edit', lambda _: 1 / 0)
    answer, text = ask(page.address, 'edit', {})
    assert answer.status == 500 and 'last-error.txt' in json.loads(text)['refused'] and b'ZeroDivisionError' not in text
    assert 'ZeroDivisionError' in (tmp_path / 'last-error.txt').read_text()


def test_every_ready_made_design_opens():
    for shape in shapes.catalog():
        if isinstance(shape.spec({}), bytes):
            assert editor.open_design(shape.id, reverie.DESIGNS).shape == shape.id
