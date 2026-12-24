r"""Finds the files in what someone typed, pasted or dragged into the terminal.

A dragged file arrives as text, and every system writes it differently: ``"C:\My parts\a.png"`` on Windows, ``& 'C:\...'``
from some PowerShell windows, ``/Users/me/My\ parts/a.png`` on macOS, ``'/home/me/My parts/a.png'`` on Linux. A path is
taken only when the file exists, and it is replaced by ``[file 1]``, so no path or file name is sent to ChatGPT.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .shapes import SizeError, plain

MAX_FILES = 2
# What someone may mean as a file. The ones Mirum cannot read are here too: they get a refusal that names an export.
_ENDINGS = ('png jpg jpeg jfif webp bmp pdf dxf step stp iges igs stl obj 3mf mp4 m4v mov webm mkv avi '
            'dwg heic heif avif gif svg tif tiff sldprt sldasm ipt f3d glb gltf ply zip 3gp mts wmv').split()
_END = re.compile(r'\.(?:%s)(?![\w.-]*\w)' % '|'.join(_ENDINGS), re.I)
_PAIRS = {'"': '"', "'": "'", '\u201c': '\u201d', '\u2018': '\u2019', '\u201e': '\u201c', '<': '>', '`': '`'}
_HIDDEN = dict.fromkeys(map(ord, '\u200e\u200f\u202a\u202b\u202c\u2066\u2067\u2068\u2069\ufeff'))  # Windows copies these
_LONGEST = 1024
_MOST_TEXT = 20_000
_MOST_LOOKUPS = 1500  # of the disk for one description; ordinary ones need a few dozen
_NETWORK = re.compile(r'[\\/]{2}|[\\/]\?')


class _Lookups:
    """Finds files, with a limit on how often it asks the disk, so no text can keep the app busy."""

    def __init__(self):
        self.left = _MOST_LOOKUPS

    def find(self, text: str, quote: str = '') -> Path | None:
        for spelling in _spellings(text, quote):
            self.left -= 1
            if self.left < 0:
                raise SizeError('Mirum cannot tell where the file names are in that text. Put each path in double quotes.')
            if path := _file(spelling):
                return path
        return None


def _file(text: str) -> Path | None:
    """The existing ordinary file that ``text`` names, or None. Never raises."""
    text = text.strip()
    if not text or len(text) > _LONGEST or '\0' in text:
        return None
    if text[:8].lower() == 'file:///' or text[:17].lower() == 'file://localhost/':
        text = unquote(urlsplit(text).path)
        if re.match(r'/[A-Za-z]:', text):  # file:///C:/parts/a.png
            text = text[1:]
    # Asking Windows about a file on \\server signs the person in there, and the text may be pasted from anywhere.
    if _NETWORK.match(text):
        return None
    try:
        path = Path(text).expanduser()
        return path.absolute() if path.is_file() else None
    except (OSError, ValueError, RuntimeError):
        return None


def _is_folder(text: str) -> bool:
    text = text.strip().strip('"\'')
    try:
        return bool(re.search(r'[\\/].*\w', text)) and not _NETWORK.match(text) and len(text) <= _LONGEST \
            and Path(text).expanduser().is_dir()
    except (OSError, ValueError, RuntimeError):
        return False


def _spellings(text: str, quote: str = ''):
    """What a shell's way of writing ``text`` can stand for."""
    yield text
    if quote == "'":
        yield text.replace("'\\''", "'").replace("''", "'")
    if os.name != 'nt' and '\\' in text:
        yield re.sub(r'\\(.)', r'\1', text)


def _looks_like_path(text: str) -> bool:
    return bool(re.search(r'[\\/]', text) or _END.search(text))


def _at(text: str, i: int, disk: _Lookups) -> tuple[Path, int] | None:
    """(file, where its text ends) for a path written at ``text[i]``."""
    start = i + 1 if text[i] == '@' and i + 1 < len(text) else i  # "@part.png", as in Claude Code and Codex
    quote = text[start]
    if quote in _PAIRS:
        end = start
        for _ in range(8):
            end = text.find(_PAIRS[quote], end + 1)
            if end == -1 or end - start > _LONGEST:
                break
            inside = text[start + 1:end]
            if _looks_like_path(inside) and (path := disk.find(inside, quote)):
                return path, end + 1
            if quote != "'":  # only single quotes hold an escaped one of their own
                break
        return None
    if start == i and i and not text[i - 1].isspace() and text[i - 1] not in '([,;:="\'\u201c\u2018':
        return None  # the middle of a word
    if text[start].isspace():
        return None
    # Without quotes a path may still have spaces in it, so try every ending from here on, the nearest first.
    for m in _END.finditer(text, start, start + _LONGEST):
        if path := disk.find(text[start:m.end()]):
            return path, m.end()
    word = re.match(r'(?:\\.|\S)+', text[start:]).group(0)
    if start > i or re.search(r'[\\/]', word):  # any other file, when it is clearly written as one
        for shorter in (word, word.rstrip('.,;:!?)]')):
            if path := disk.find(shorter):
                return path, start + len(shorter)
    return None


def _missing(text: str) -> None:
    """Refuses a path to nothing, so a typing mistake is not sent as if it were part of the description."""
    if m := re.search(r'(?:file:)?[\\/]{2,}[^\s\\/]+[\\/][^"\'\n]*', text):
        if _END.search(m.group(0)) and not re.search(r'https?:$', text[:m.start()]):
            raise SizeError('Mirum does not open files from a network address. Copy the file to this computer first.')
    if m := re.search(r'\bhttps?://\S+', text):
        if _END.search(m.group(0)):
            raise SizeError('Mirum does not download files. Save the file on this computer and add it from there.')
        text = text.replace(m.group(0), ' ')
    for m in re.finditer(r'''"([^"]+)"|'([^']+)'|@?(\S+)''', text):
        name = (m.group(1) or m.group(2) or m.group(3)).strip('([,;:!?)]')
        if _END.search(name) and not name.startswith('.'):
            raise SizeError(f'There is no file "{plain(name, 200)}". Check the name, or drag the file into this window.')


def find(parts) -> tuple[str, list[Path]]:
    """(description with ``[file N]`` where each path was, files in order). ``parts`` are the words of a command, where
    a path is often a word of its own whatever is in it, or one typed line."""
    files: list[Path] = []

    def mark(path: Path) -> str:
        same = next((n for n, known in enumerate(files, 1) if known == path), None)
        if same is None:
            files.append(path)
            same = len(files)
        return f'[file {same}]'

    if sum(map(len, parts := list(parts))) > _MOST_TEXT:
        raise SizeError('That is too much text. Say what the part is in a few sentences.')
    disk = _Lookups()
    out: list[str] = []
    typed: list[str] = []

    def scan() -> None:
        text, i, plain_from = ' '.join(typed), 0, 0
        typed.clear()
        left = []
        while i < len(text):
            if found := _at(text, i, disk):
                before = text[plain_from:i]
                left += [re.sub(r'(?:^|(?<=\s))&\s*$', '', before), mark(found[0])]  # PowerShell's "& 'C:\...'"
                i = plain_from = found[1]
            else:
                i += 1
        left.append(text[plain_from:])
        if text:
            out.append(''.join(left))

    for part in parts:
        part = part.translate(_HIDDEN)
        whole = part[1:] if part.startswith('@') else part
        if _looks_like_path(whole) and (path := _file(whole)):
            scan()
            out.append(mark(path))
        elif _is_folder(whole):
            raise SizeError(f'{plain(whole, 200)} is a folder. Add the file itself.')
        else:
            typed.append(part)
    scan()
    text = ' '.join(' '.join(out).split())
    _missing(re.sub(r'\[file \d\]', ' ', text))
    if len(files) > MAX_FILES:
        raise SizeError(f'Add up to {MAX_FILES} files at a time')
    return text, files


def own_words(text: str) -> str:
    """The description without the marks."""
    return ' '.join(re.sub(r'\[file \d\]', ' ', text).split()).strip(' .,;:')
