"""Reverie v0.1 lexer (F04): the lexical rules frozen in LANGUAGE.md (MEL-L001..L023).

Deterministic, single pass, no evaluation of source text. The first error stops lexing.
Order of the whole-input checks: size (L022), byte-order mark (L002), UTF-8 (L001). After decoding,
NUL (L003) and bidirectional controls (L006) are found by a pre-scan; the reported error is the one
at the smallest position, and a NUL/bidi error wins a tie with the scanner's error at the same place.
"""
from __future__ import annotations

import math
import re
from bisect import bisect_right
from dataclasses import dataclass

from .diagnostics import ReverieError, Position, Span, make, snippet

MAX_SOURCE_BYTES = 64 * 1024
MAX_TOKENS = 10_000
MAX_SOURCE_BYTES_V0_10 = 1024 * 1024  # LANGUAGE-0.10.md section 9: a casting with all its holes is long
MAX_TOKENS_V0_10 = 200_000
_LARGE = re.compile(rb'(?:[ \t\r\n]|//[^\n]*\n)*language[ \t]+mirum[ \t]+"0\.1[01]"')
MAX_IDENTIFIER = 64
MAX_NUMBER = 32
MAX_STRING = 4096

KEYWORDS = frozenset({'language', 'mirum', 'design'})
RESERVED = frozenset({'true', 'false', 'null'})
PUNCTUATION = frozenset('{}[]=;,')
# The frozen set (LANGUAGE.md section 7) plus an F04 tightening (section 10): U+061C (Arabic letter
# mark) and the line/paragraph separators U+2028/U+2029.
BIDI = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F,
                                  0x061C, 0x2028, 0x2029))
_ESCAPES = {'"': '"', '\\': '\\', '/': '/', 'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t'}
_HEX = frozenset('0123456789abcdefABCDEF')
_DIGITS = frozenset('0123456789')
_ID_START = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_')
_ID_CHAR = _ID_START | _DIGITS


@dataclass(frozen=True)
class Token:
    kind: str  # 'keyword' | 'ident' | 'number' | 'string' | 'punct' | 'eof'
    text: str  # identifier/keyword/punct text, number text exactly as written, decoded string value
    span: Span


class _Source:
    """Character index -> byte offset, line, column."""

    def __init__(self, text: str):
        self.text = text
        offsets = [0] * (len(text) + 1)
        line_starts = [0]
        total = 0
        for i, ch in enumerate(text):
            offsets[i] = total
            code = ord(ch)
            total += 1 if code < 0x80 else 2 if code < 0x800 else 3 if code < 0x10000 else 4
            if ch == '\n':
                line_starts.append(i + 1)
        offsets[len(text)] = total
        self.offsets = offsets
        self.line_starts = line_starts

    def position(self, index: int) -> Position:
        index = max(0, min(index, len(self.text)))
        line = bisect_right(self.line_starts, index)
        return Position(self.offsets[index], line, index - self.line_starts[line - 1] + 1)

    def span(self, start: int, end: int) -> Span:
        """Characters start..end inclusive (end clamped to start)."""
        return Span(self.position(start), self.position(max(start, end)))


def most_bytes(data: bytes) -> int:
    """How long a source may be, from its first line."""
    return MAX_SOURCE_BYTES_V0_10 if _LARGE.match(data[:4096]) else MAX_SOURCE_BYTES


def _byte_position(data: bytes, offset: int) -> Position:
    """Position of a byte offset inside data whose prefix data[:offset] is valid UTF-8."""
    prefix = data[:offset].decode('utf-8', errors='replace')
    line = prefix.count('\n') + 1
    column = len(prefix) - (prefix.rfind('\n') + 1) + 1
    return Position(offset, line, column)


def _byte_error(code: str, data: bytes, offset: int, message: str | None = None) -> ReverieError:
    pos = _byte_position(data, offset)
    return make(code, Span(pos, pos), message)


def decode(source: bytes | str) -> str:
    """Whole-input checks and strict UTF-8 decoding."""
    if isinstance(source, str):
        if len(source) > most_bytes(source[:4096].encode('utf-8', 'replace')):
            # Every character is at least one byte; avoid encoding an oversized string.
            pos = Position(0, 1, 1)
            raise make('MEL-L022', Span(pos, pos))
        try:
            data = source.encode('utf-8')
        except UnicodeEncodeError as exc:  # lone surrogate in a Python str
            data = source.encode('utf-8', 'surrogatepass')
            prefix = source[:exc.start].encode('utf-8', 'surrogatepass')
            raise _byte_error('MEL-L001', data, len(prefix)) from None
    elif isinstance(source, (bytes, bytearray, memoryview)):
        data = bytes(source)
    else:
        raise TypeError('Reverie source must be bytes or str')
    if len(data) > most_bytes(data):
        pos = Position(0, 1, 1)
        raise make('MEL-L022', Span(pos, pos))
    if data.startswith(b'\xef\xbb\xbf'):
        pos = Position(0, 1, 1)
        raise make('MEL-L002', Span(pos, pos))
    try:
        return data.decode('utf-8', errors='strict')
    except UnicodeDecodeError as exc:
        raise _byte_error('MEL-L001', data, exc.start) from None


def _first_global(text: str) -> tuple[int, str] | None:
    for i, ch in enumerate(text):
        if ch == '\x00':
            return i, 'MEL-L003'
        if ch in BIDI:
            return i, 'MEL-L006'
    return None


@dataclass(frozen=True)
class Comment:
    """A // comment kept as trivia by the 0.2 lexer. ``text`` excludes the leading //; ``own_line`` is
    True when only whitespace precedes it on its line."""
    text: str
    span: Span
    own_line: bool


# Reverie 0.2 lexical delta (LANGUAGE-0.2.md section 3).
KEYWORDS_V0_2 = frozenset({'language', 'mirum', 'design', 'let', 'name', 'require'})
PUNCTUATION_V0_2 = frozenset('{}[]=;,.')


def tokenize(source: bytes | str) -> list[Token]:
    """Reverie v0.1 tokens (LANGUAGE.md, frozen)."""
    return _tokenize(source, _Scanner)


def tokenize_v0_2(source: bytes | str) -> tuple[list[Token], list[Comment]]:
    """Reverie 0.2 tokens plus comment trivia (LANGUAGE-0.2.md section 3)."""
    holder: list = []

    def factory(src):
        scanner = _ScannerV0_2(src)
        holder.append(scanner)
        return scanner
    tokens = _tokenize(source, factory)
    return tokens, holder[0].comments


def _tokenize(source, factory) -> list[Token]:
    text = decode(source)
    src = _Source(text)
    found = _first_global(text)
    try:
        tokens = factory(src).run()
    except _ScanError as exc:
        if found is not None and found[0] <= exc.index:
            raise make(found[1], src.span(found[0], found[0])) from None
        raise make(exc.code, src.span(exc.index, exc.end), exc.message) from None
    if found is not None:
        raise make(found[1], src.span(found[0], found[0]))
    return tokens


class _ScanError(Exception):
    def __init__(self, code: str, index: int, end: int | None = None, message: str | None = None):
        super().__init__(code)
        self.code, self.index, self.message = code, index, message
        self.end = index if end is None else end


class _Scanner:
    def __init__(self, src: _Source):
        self.src = src
        self.text = src.text
        self.n = len(self.text)
        self.tokens: list[Token] = []
        self.most = MAX_TOKENS

    def _add(self, kind: str, value: str, start: int, end: int) -> None:
        if kind != 'eof' and len(self.tokens) >= self.most:
            raise _ScanError('MEL-L023', start, end)
        self.tokens.append(Token(kind, value, self.src.span(start, end)))
        if len(self.tokens) == 3 and [t.text for t in self.tokens[:2]] == ['language', 'mirum'] and value in ('0.10', '0.11'):
            self.most = MAX_TOKENS_V0_10

    def run(self) -> list[Token]:
        text, n, i = self.text, self.n, 0
        while i < n:
            ch = text[i]
            if ch in ' \t\n':
                i += 1
            elif ch == '\r':
                if i + 1 < n and text[i + 1] == '\n':
                    i += 2
                else:
                    raise _ScanError('MEL-L004', i)
            elif ch == '/':
                i = self._comment(i)
            elif ch in PUNCTUATION:
                self._add('punct', ch, i, i)
                i += 1
            elif ch == '"':
                i = self._string(i)
            elif ch in _DIGITS or ch == '-':
                i = self._number(i)
            elif ch in _ID_START:
                i = self._identifier(i)
            elif ch in '+.' and i + 1 < n and text[i + 1] in _DIGITS:
                raise _ScanError('MEL-L009', i, i + 1, 'Malformed number: no leading + or bare decimal point')
            else:
                raise _ScanError('MEL-L005', i, i, f'Disallowed character {snippet(ch)!r}')
        self._add('eof', '', n, n)
        return self.tokens

    def _comment(self, i: int) -> int:
        text, n = self.text, self.n
        if i + 1 < n and text[i + 1] == '*':
            raise _ScanError('MEL-L020', i, i + 1)
        if not (i + 1 < n and text[i + 1] == '/'):
            raise _ScanError('MEL-L005', i, i, "Disallowed character '/'")
        j = i + 2
        while j < n:
            ch = text[j]
            if ch == '\n' or (ch == '\r' and j + 1 < n and text[j + 1] == '\n'):
                return j
            code = ord(ch)
            if (code < 0x20 and ch != '\t') or code == 0x7f:
                raise _ScanError('MEL-L021', j)
            j += 1
        return j

    def _identifier(self, i: int) -> int:
        text, n = self.text, self.n
        j = i + 1
        while j < n and text[j] in _ID_CHAR:
            j += 1
        word = text[i:j]
        if len(word) > MAX_IDENTIFIER:
            raise _ScanError('MEL-L007', i, j - 1)
        if word in RESERVED:
            raise _ScanError('MEL-L008', i, j - 1, f'{word!r} is reserved')
        self._add('keyword' if word in KEYWORDS else 'ident', word, i, j - 1)
        return j

    def _number(self, i: int) -> int:
        text, n = self.text, self.n
        j = i
        if text[j] == '-':
            j += 1
            if j >= n or text[j] not in _DIGITS:
                raise _ScanError('MEL-L009', i, i, "Malformed number: '-' must be followed by a digit")
        int_start = j
        while j < n and text[j] in _DIGITS:
            j += 1
        int_part = text[int_start:j]
        if j < n and text[j] == '.':
            if j + 1 >= n or text[j + 1] not in _DIGITS:
                raise _ScanError('MEL-L009', i, j, 'Malformed number: digits required after the decimal point')
            j += 1
            while j < n and text[j] in _DIGITS:
                j += 1
        if j < n and text[j] in 'eE':
            k = j + 1
            if k < n and text[k] in '+-':
                k += 1
                if k >= n or text[k] not in _DIGITS:
                    raise _ScanError('MEL-L009', i, k - 1, 'Malformed number: exponent needs digits')
            if k < n and text[k] in _DIGITS:
                while k < n and text[k] in _DIGITS:
                    k += 1
                j = k
            # Otherwise the letter starts a unit identifier (e.g. "5 em" or "5em").
        if j < n and (text[j] == '.' or text[j] in _DIGITS):
            raise _ScanError('MEL-L009', i, j)
        literal = text[i:j]
        if len(literal) > MAX_NUMBER:
            raise _ScanError('MEL-L011', i, j - 1)
        if len(int_part) > 1 and int_part[0] == '0':
            raise _ScanError('MEL-L010', i, j - 1)
        if not math.isfinite(float(literal)):
            raise _ScanError('MEL-L012', i, j - 1)
        self._add('number', literal, i, j - 1)
        return j

    def _string(self, i: int) -> int:
        text, n = self.text, self.n
        out: list[str] = []
        count = 0
        j = i + 1
        while True:
            if j >= n:
                raise _ScanError('MEL-L013', i, max(i, n - 1))
            ch = text[j]
            if ch == '"':
                self._add('string', ''.join(out), i, j)
                return j + 1
            if ch in '\n\r':
                raise _ScanError('MEL-L014', j)
            code = ord(ch)
            if code < 0x20 or code == 0x7f:
                raise _ScanError('MEL-L015', j)
            if ch == '\\':
                if j + 1 >= n:
                    raise _ScanError('MEL-L013', i, j)
                esc = text[j + 1]
                if esc in _ESCAPES:
                    out.append(_ESCAPES[esc])
                    j += 2
                elif esc == 'u':
                    value, j = self._unicode_escape(j)
                    out.append(value)
                else:
                    raise _ScanError('MEL-L016', j, j + 1)
            else:
                out.append(ch)
                j += 1
            count += 1
            if count > MAX_STRING:
                raise _ScanError('MEL-L019', i, j - 1)

    def _hex4(self, j: int) -> int:
        """Value of the \\uXXXX escape starting at j (the backslash)."""
        digits = self.text[j + 2:j + 6]
        if len(digits) != 4 or any(c not in _HEX for c in digits):
            raise _ScanError('MEL-L017', j, min(j + 5, self.n - 1))
        return int(digits, 16)

    def _unicode_escape(self, j: int) -> tuple[str, int]:
        code = self._hex4(j)
        if 0xDC00 <= code <= 0xDFFF:
            raise _ScanError('MEL-L018', j, j + 5, 'Unpaired low surrogate escape')
        if 0xD800 <= code <= 0xDBFF:
            k = j + 6
            if not (self.text.startswith('\\u', k)):
                raise _ScanError('MEL-L018', j, j + 5, 'High surrogate escape without a low surrogate')
            low = self._hex4(k)
            if not 0xDC00 <= low <= 0xDFFF:
                raise _ScanError('MEL-L018', j, k + 5, 'High surrogate escape without a low surrogate')
            return chr(0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)), k + 6
        return chr(code), j + 6


class _ScannerV0_2(_Scanner):
    """0.2 scanner: adds the keywords let/name/require, the '.' of references, and keeps comments."""

    def __init__(self, src: _Source):
        super().__init__(src)
        self.comments: list[Comment] = []

    def run(self) -> list[Token]:
        text, n, i = self.text, self.n, 0
        while i < n:
            ch = text[i]
            if ch in ' \t\n':
                i += 1
            elif ch == '\r':
                if i + 1 < n and text[i + 1] == '\n':
                    i += 2
                else:
                    raise _ScanError('MEL-L004', i)
            elif ch == '/':
                end = self._comment(i)
                self._keep_comment(i, end)
                i = end
            elif ch == '.' and i + 1 < n and text[i + 1] in _DIGITS:
                raise _ScanError('MEL-L009', i, i + 1, 'Malformed number: no bare decimal point')
            elif ch in PUNCTUATION_V0_2:
                self._add('punct', ch, i, i)
                i += 1
            elif ch == '"':
                i = self._string(i)
            elif ch in _DIGITS or ch == '-':
                i = self._number(i)
            elif ch in _ID_START:
                i = self._identifier(i)
            elif ch == '+' and i + 1 < n and text[i + 1] in _DIGITS:
                raise _ScanError('MEL-L009', i, i + 1, 'Malformed number: no leading +')
            else:
                raise _ScanError('MEL-L005', i, i, f'Disallowed character {snippet(ch)!r}')
        self._add('eof', '', n, n)
        return self.tokens

    def _keep_comment(self, start: int, end: int) -> None:
        line_start = self.text.rfind('\n', 0, start) + 1
        own_line = self.text[line_start:start].strip(' \t') == ''
        body = self.text[start + 2:end]
        if body.endswith('\r'):
            body = body[:-1]
        self.comments.append(Comment(body, self.src.span(start, max(start, end - 1)), own_line))

    def _identifier(self, i: int) -> int:
        text, n = self.text, self.n
        j = i + 1
        while j < n and text[j] in _ID_CHAR:
            j += 1
        word = text[i:j]
        if len(word) > MAX_IDENTIFIER:
            raise _ScanError('MEL-L007', i, j - 1)
        if word in RESERVED:
            raise _ScanError('MEL-L008', i, j - 1, f'{word!r} is reserved')
        self._add('keyword' if word in KEYWORDS_V0_2 else 'ident', word, i, j - 1)
        return j


# ---------------------------------------------------------------- Reverie 0.3 (LANGUAGE-0.3.md)

KEYWORDS_V0_3 = KEYWORDS_V0_2 | {'sqrt'}
PUNCTUATION_V0_3 = PUNCTUATION_V0_2 | frozenset('+-*/()')


def tokenize_v0_3(source: bytes | str) -> tuple[list[Token], list[Comment]]:
    """Reverie 0.3 tokens plus comment trivia: 0.2 plus the operators + - * / ( ) and the keyword sqrt. '-' is
    always an operator; numbers carry no sign."""
    holder: list = []

    def factory(src):
        scanner = _ScannerV0_3(src)
        holder.append(scanner)
        return scanner
    tokens = _tokenize(source, factory)
    return tokens, holder[0].comments


class _ScannerV0_3(_ScannerV0_2):
    PUNCT = PUNCTUATION_V0_3
    WORDS = KEYWORDS_V0_3
    PAIRS: frozenset = frozenset()  # two-character punctuation (Reverie 0.4 comparisons); none in 0.3

    def run(self) -> list[Token]:
        text, n, i = self.text, self.n, 0
        while i < n:
            ch = text[i]
            if ch in ' \t\n':
                i += 1
            elif ch == '\r':
                if i + 1 < n and text[i + 1] == '\n':
                    i += 2
                else:
                    raise _ScanError('MEL-L004', i)
            elif ch == '/' and i + 1 < n and text[i + 1] in '/*':
                end = self._comment(i)
                self._keep_comment(i, end)
                i = end
            elif ch == '.' and i + 1 < n and text[i + 1] in _DIGITS:
                raise _ScanError('MEL-L009', i, i + 1, 'Malformed number: no bare decimal point')
            elif self.PAIRS and ch in '<>=!' and text[i:i + 2] in self.PAIRS:
                self._add('punct', text[i:i + 2], i, i + 1)
                i += 2
            elif ch in self.PUNCT:
                self._add('punct', ch, i, i)
                i += 1
            elif ch == '"':
                i = self._string(i)
            elif ch in _DIGITS:
                i = self._number(i)
            elif ch in _ID_START:
                i = self._identifier(i)
            else:
                raise _ScanError('MEL-L005', i, i, f'Disallowed character {snippet(ch)!r}')
        self._add('eof', '', n, n)
        return self.tokens

    def _identifier(self, i: int) -> int:
        text, n = self.text, self.n
        j = i + 1
        while j < n and text[j] in _ID_CHAR:
            j += 1
        word = text[i:j]
        if len(word) > MAX_IDENTIFIER:
            raise _ScanError('MEL-L007', i, j - 1)
        if word in RESERVED:
            raise _ScanError('MEL-L008', i, j - 1, f'{word!r} is reserved')
        self._add('keyword' if word in self.WORDS else 'ident', word, i, j - 1)
        return j


# ---------------------------------------------------------------- Reverie 0.4 (LANGUAGE-0.4.md)

KEYWORDS_V0_4 = KEYWORDS_V0_3 | {'component', 'use', 'where', 'requires', 'ensures', 'and'}  # R3: contracts
KEYWORDS_V0_4 = KEYWORDS_V0_4 | {'part', 'export'}  # U2: part units and imports (LANGUAGE-0.4.md section 13)
PUNCTUATION_V0_4 = PUNCTUATION_V0_3 | frozenset(':<>')
PAIRS_V0_4 = frozenset({'<=', '>=', '==', '!='})  # R3: comparisons in contract clauses


def tokenize_v0_4(source: bytes | str) -> tuple[list[Token], list[Comment]]:
    """Reverie 0.4 tokens plus comment trivia: 0.3 plus the keywords component, use, where, requires, ensures and and,
    and the punctuation : < > <= >= == !=."""
    holder: list = []

    def factory(src):
        scanner = _ScannerV0_4(src)
        holder.append(scanner)
        return scanner
    tokens = _tokenize(source, factory)
    return tokens, holder[0].comments


class _ScannerV0_4(_ScannerV0_3):
    PUNCT = PUNCTUATION_V0_4
    WORDS = KEYWORDS_V0_4
    PAIRS = PAIRS_V0_4

    def _identifier(self, i: int) -> int:
        """U2: ``sha256:`` followed at once by letters or digits is one ``hash`` token (a content hash); the
        parser and compiler check that it is 64 lower-case hex digits. Every other word lexes as in 0.3."""
        text, n = self.text, self.n
        if text.startswith('sha256:', i) and i + 7 < n and text[i + 7] in _ID_CHAR:
            j = i + 7
            while j < n and text[j] in _ID_CHAR:
                j += 1
            if j - i > 7 + MAX_IDENTIFIER:
                raise _ScanError('MEL-L007', i, j - 1)
            self._add('hash', text[i:j], i, j - 1)
            return j
        return super()._identifier(i)


# ---------------------------------------------------------------- Reverie 0.5 (LANGUAGE-0.5.md)

KEYWORDS_V0_5 = KEYWORDS_V0_4 | {'assembly', 'place', 'array', 'check'}  # U3: assembly units (sections 3 to 7)


def tokenize_v0_5(source: bytes | str) -> tuple[list[Token], list[Comment]]:
    """Reverie 0.5 tokens: 0.4 plus the keywords assembly, place, array and check."""
    holder: list = []

    def factory(src):
        scanner = _ScannerV0_5(src)
        holder.append(scanner)
        return scanner
    tokens = _tokenize(source, factory)
    return tokens, holder[0].comments


class _ScannerV0_5(_ScannerV0_4):
    WORDS = KEYWORDS_V0_5


# ---------------------------------------------------------------- Reverie 0.6 (LANGUAGE-0.6.md)

KEYWORDS_V0_6 = KEYWORDS_V0_5 | {'board', 'net', 'source', 'track', 'via', 'hole', 'simulate'}


def tokenize_v0_6(source: bytes | str) -> tuple[list[Token], list[Comment]]:
    """Reverie 0.6 tokens: 0.5 plus the keywords of a board. A pin may be a number: ``J1.1`` is a name, a dot and the
    name ``1``."""
    holder: list = []

    def factory(src):
        scanner = _ScannerV0_6(src)
        holder.append(scanner)
        return scanner
    tokens = _tokenize(source, factory)
    return tokens, holder[0].comments


class _ScannerV0_6(_ScannerV0_5):
    WORDS = KEYWORDS_V0_6

    def _identifier(self, i: int) -> int:
        text, n = self.text, self.n
        i = super()._identifier(i)
        if self.tokens[-1].kind == 'ident' and i + 1 < n and text[i] == '.' and text[i + 1] in _DIGITS:
            j = i + 1
            while j < n and text[j] in _ID_CHAR:
                j += 1
            if j - i > MAX_IDENTIFIER:
                raise _ScanError('MEL-L007', i + 1, j - 1)
            self._add('punct', '.', i, i)
            self._add('ident', text[i + 1:j], i + 1, j - 1)
            return j
        return i


# ---------------------------------------------------------------- Reverie 0.7 (LANGUAGE-0.7.md)

KEYWORDS_V0_7 = KEYWORDS_V0_5 | {'joint', 'solid'}


def tokenize_v0_7(source: bytes | str) -> tuple[list[Token], list[Comment]]:
    """Reverie 0.7 tokens: 0.5 plus the keywords joint and solid. Nothing of 0.6 is in it."""
    holder: list = []

    def factory(src):
        scanner = _ScannerV0_7(src)
        holder.append(scanner)
        return scanner
    tokens = _tokenize(source, factory)
    return tokens, holder[0].comments


class _ScannerV0_7(_ScannerV0_5):
    WORDS = KEYWORDS_V0_7


# ---------------------------------------------------------------- Reverie 0.11 (LANGUAGE-0.11.md)

KEYWORDS_V0_11 = KEYWORDS_V0_7 | {'ask'}


def tokenize_v0_11(source: bytes | str) -> tuple[list[Token], list[Comment]]:
    """Reverie 0.11 tokens: those of 0.10, which are those of 0.7, plus the keyword ask."""
    holder: list = []

    def factory(src):
        scanner = _ScannerV0_11(src)
        holder.append(scanner)
        return scanner

    tokens = _tokenize(source, factory)
    return tokens, holder[0].comments


class _ScannerV0_11(_ScannerV0_7):
    WORDS = KEYWORDS_V0_11


# ---------------------------------------------------------------- Reverie 0.8 (LANGUAGE-0.8.md)

KEYWORDS_V0_8 = KEYWORDS_V0_5 | {'device', 'net', 'simulate'}


def tokenize_v0_8(source: bytes | str) -> tuple[list[Token], list[Comment]]:
    """Reverie 0.8 tokens: 0.5 plus the keywords of a device. As in 0.6 a name may go on with a number after a dot: ``body.lamps.2``."""
    holder: list = []

    def factory(src):
        scanner = _ScannerV0_8(src)
        holder.append(scanner)
        return scanner
    tokens = _tokenize(source, factory)
    return tokens, holder[0].comments


class _ScannerV0_8(_ScannerV0_6):
    WORDS = KEYWORDS_V0_8
