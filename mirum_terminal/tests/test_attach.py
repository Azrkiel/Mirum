"""Paths in typed text: every way a terminal writes a dragged file, and nothing else taken for one."""
import os
import re
import string
import time

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import attach
from mirum_terminal.shapes import SizeError

POSIX = os.name != 'nt'


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A folder with spaces and brackets in its name, as the current one."""
    here = tmp_path / 'My parts (new)'
    here.mkdir()
    for name in ('part.png', 'top view 2.PDF', "Kevin's clip.mp4", 'a.step', 'README', 'bracket', '.hidden.png'):
        (here / name).write_bytes(b'x')
    monkeypatch.chdir(here)
    return here


def test_a_dragged_file_on_every_system(folder):
    clip, view, part = folder / "Kevin's clip.mp4", folder / 'top view 2.PDF', folder / 'part.png'
    single = str(clip).replace("'", "'\\''"), str(clip).replace("'", "''")  # Linux terminals, PowerShell
    ways = {f'"{view}"': view, f"'{view}'": view, f"'{single[0]}'": clip, f"'{single[1]}'": clip,
            f"& '{view}'": view, f'& "{view}"': view, str(view): view, view.as_uri(): view, f'\u202a{part}': part,
            f'@{part.name}': part, f'@"{view}"': view, f'\u201c{view}\u201d': view, 'part.png': part,
            os.path.join('.', 'part.png'): part, 'top view 2.PDF': view, os.path.join('.', 'README'): folder / 'README'}
    if POSIX:
        ways[re.sub(r"([ ()'])", r'\\\1', str(clip))] = clip  # the macOS Terminal
    for way, path in ways.items():
        assert attach.find([way]) == ('[file 1]', [path]), way
        assert attach.find([f'make {way} but 10 mm longer']) == ('make [file 1] but 10 mm longer', [path]), way
        assert attach.find([way, 'thicker'])[1] == [path], way  # as a word of a command


def test_punctuation_after_a_name_is_not_part_of_it(folder):
    assert attach.find(['like part.png, but longer (see a.step).']) == (
        'like [file 1], but longer (see [file 2]).', [folder / 'part.png', folder / 'a.step'])


def test_words_of_a_command_that_hold_part_of_a_path(folder):
    """An unquoted path with spaces reaches ``mirum describe`` in pieces."""
    assert attach.find(['make', *str(folder / 'top view 2.PDF').split(' '), 'thicker']) == (
        'make [file 1] thicker', [folder / 'top view 2.PDF'])


def test_the_same_file_twice_is_one_file(folder):
    assert attach.find(['part.png and again @part.png']) == ('[file 1] and again [file 1]', [folder / 'part.png'])
    with pytest.raises(SizeError, match='up to 2'):
        attach.find(['part.png a.step "top view 2.PDF"'])


@pytest.mark.parametrize('text', [
    'a bracket, see the README', 'a 2" plate with a 3" hole', "it's 40 mm and that's all", 'M6x1.0 holes, 1/2 in deep',
    'ratio 3.5:1 / 2', 'call it "Mirum" on the side', 'export a .step please', '@home', 'a\\b', '', '~', '&', '"', "'"])
def test_ordinary_words_are_left_alone(folder, text):
    assert attach.find([text]) == (text, [])


@pytest.mark.parametrize('text, says', [
    ('make missing.png', 'no file "missing.png"'), ('"C:\\no such\\place\\a b.step" longer', 'a b.step'),
    ('https://example.com/part.png', 'does not download'), ('@gone.mp4', 'gone.mp4')])
def test_a_path_to_nothing_is_an_error_not_a_description(folder, text, says):
    with pytest.raises(SizeError, match=re.escape(says)):
        attach.find([text])


def test_a_folder_or_a_missing_name_cannot_write_to_the_terminal(folder):
    (folder / 'shot.png').mkdir()
    with pytest.raises(SizeError):
        attach.find(['shot.png'])
    with pytest.raises(SizeError) as caught:
        attach.find(['\x1b]0;x\x07gone.png'])
    assert '\x1b' not in str(caught.value) and '\x07' not in str(caught.value)


def test_a_network_address_is_never_looked_up(folder, monkeypatch):
    """On Windows a look at \\\\server\\file sends that server the person's sign-in."""
    looked = []
    monkeypatch.setattr(attach.Path, 'is_file', lambda path: looked.append(str(path)))
    for path in ('\\\\evil.example\\s\\a.png', '//evil.example/s/a.png', '\\/evil.example\\s\\a.png',
                 'file:////evil.example/s/a.png', '\\\\?\\UNC\\evil.example\\s\\a.png',
                 '\\??\\UNC\\evil.example\\s\\a.png', 'file:///%5C%5Cevil.example/s/a.png'):
        for way in (path, f'"{path}"', f"'{path}'", f'@{path}', f'& "{path}"'):
            for parts in ([way], [f'make {way} thicker'], ['make', way]):
                with pytest.raises(SizeError):
                    attach.find(parts)
    assert not [p for p in looked if re.match(r'[\\/]{2}|[\\/]\?', p)]


@pytest.mark.parametrize('text', ["'/" * 9000, '"/' * 9000, 'a.png ' * 3000, "it's 4.5 mm, " * 1400, 'a/' * 9000, '\\ ' * 9000,
                                  '@' * 18000, '<a/' * 6000],
                         ids=['single', 'double', 'endings', 'prose', 'slashes', 'escapes', 'at', 'angle'])
def test_no_text_keeps_it_busy(folder, text):
    started = time.monotonic()
    try:
        attach.find([text])
    except SizeError:
        pass
    assert time.monotonic() - started < 5
    with pytest.raises(SizeError, match='too much text'):
        attach.find([text, 'x' * 20_000])


def test_a_folder_is_an_error_not_a_description(folder):
    for way in (str(folder), f'"{folder}"', f'{folder}{os.sep}'):
        with pytest.raises(SizeError, match='is a folder'):
            attach.find([way, 'thicker'])


def test_own_words():
    assert attach.own_words('[file 1], but [file 2] 10 mm longer.') == 'but 10 mm longer'


PURE = settings(max_examples=examples(200))
name = st.text(string.ascii_letters + string.digits + " ()_-&#+,;=!'", min_size=1, max_size=20).map(str.strip).filter(
    lambda n: n and not re.fullmatch(r'(?i)(con|prn|aux|nul|com\d|lpt\d)', n))


@PURE
@given(st.text(max_size=60))
def test_any_text_gives_an_answer_or_a_plain_refusal(text):
    """Total: no text makes it fail in another way, and text that names no file comes back as it was typed."""
    try:
        found, files = attach.find([text])
    except SizeError:
        return
    if not files:
        assert found == ' '.join(text.translate(attach._HIDDEN).split())


@settings(max_examples=examples(60))
@given(name)
def test_a_quoted_name_is_always_found_and_never_sent(tmp_path_factory, stem):
    path = tmp_path_factory.mktemp('any') / f'{stem}.png'
    path.write_bytes(b'x')
    for quoted in (f'"{path}"', "'{}'".format(str(path).replace("'", "''")), str(path)):
        text, files = attach.find([f'a plate like {quoted} but thicker'])
        assert files == [path] and text == 'a plate like [file 1] but thicker'
