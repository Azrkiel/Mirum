"""Numbers in printed dimension text, read without a model.

A model that transcribes a drawing returns both the text it saw and the value it took from it. These
rules decide whether the value really is in that text, so an estimate cannot pass as a printed size.
"""
from __future__ import annotations

import re
import unicodedata
from fractions import Fraction

_FRACTION = re.compile(r'(?<![\d.,/])(?:(\d{1,4})(?:\s+|\s*-\s*))?(\d{1,3})\s*/\s*(\d{1,3})(?![\d/])')
_NUMBER = re.compile(r'(?<![\d.,])(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?|[.,]\d+)(?![\d])')
# A count ("4X" before a symbol) and a tolerance ("±0.1", "+0.2/-0.1") are printed numbers but not the size.
_COUNT = re.compile(r'(?<![\d.,])\d{1,3}\s*[xX\u00d7]\s*(?=[\u00d8\u00f8\u2300\u03c6RrM])')
_TOLERANCE = re.compile(r'\u00b1\s*[\d.,]+|\+\s*[\d.,]+(?:\s*(?:/\s*)?[-\u2212]\s*[\d.,]+)?')
# "in" is also a preposition ("DIMENSIONS IN MM", "6 IN PLATE"): it is a unit only right after a number.
_INCH = re.compile(r'\d\s*(?:"|\u2033|\'\')|\d\s*in\b\.?(?!\s*[a-z])|\binch(?:es)?\b', re.I)
_MM = re.compile(r'(?:(?<=\d)|\b)mm\b|\bmillimet(?:er|re)s?\b', re.I)


_NUMBER_WORD = re.compile(
    r'\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen'
    r'|(?:twen|thir|for|fif|six|seven|eigh|nine)ty|hundred|thousand|half|quarter)\b', re.I)


def new_numbers(text: str, known: str = '') -> set[str]:
    """Numbers in ``text``, as digits or English words, that ``known`` does not hold."""
    def found(s: str) -> set[str]:
        s = normalise(s)
        return set(re.findall(r'\d+(?:[.,]\d+)*', s)) | {w.lower() for w in _NUMBER_WORD.findall(s)} \
            | {c for c in s if c.isnumeric() and not c.isdecimal()}
    return found(text) - found(known)


def normalise(text: str) -> str:
    # NFKC turns a vulgar fraction into digits, so "1½" must be split first or it reads as 11/2.
    text = re.sub(r'(\d)([\u00bc-\u00be\u2150-\u215e])', r'\1 \2', text)
    return unicodedata.normalize('NFKC', text).replace('\u2044', '/').replace('\u2032\u2032', '"')


def numbers(text: str) -> list[float]:
    """Every number that ``text`` can be read as, fractions included. Never raises."""
    if not isinstance(text, str):
        return []
    text = _TOLERANCE.sub(' ', _COUNT.sub(' ', normalise(text[:20000])))
    found: list[float] = []

    def take_fraction(m: re.Match) -> str:
        if int(m.group(3)):
            found.append(float(int(m.group(1) or 0) + Fraction(int(m.group(2)), int(m.group(3)))))
        return ' '

    rest = _FRACTION.sub(take_fraction, text)
    for m in _NUMBER.finditer(rest):
        token = m.group(0)
        if re.fullmatch(r'\d{1,3}(?:,\d{3})+(?:\.\d+)?', token):
            found.append(float(token.replace(',', '')))
            if token.count(',') == 1 and '.' not in token:
                found.append(float(token.replace(',', '.')))  # 1,250 can be 1250 or 1.25
        else:
            found.append(float(token.replace(',', '.')))
    return found


def states(text: str, value: float) -> bool:
    """True when ``value`` is one of the numbers printed in ``text`` (rounding error only)."""
    return any(abs(n - value) <= 1e-9 * max(1.0, abs(value)) for n in numbers(text))


def stated_unit(text: str) -> str | None:
    """``'mm'`` or ``'in'`` when the text names exactly one of them."""
    text = normalise(text) if isinstance(text, str) else ''
    inch, metric = bool(_INCH.search(text)), bool(_MM.search(text))
    return 'in' if inch and not metric else 'mm' if metric and not inch else None
