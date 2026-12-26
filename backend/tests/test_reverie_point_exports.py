"""A point that a part exports is written as its exact decimal length, whatever its denominator."""
from __future__ import annotations

import random
from decimal import Decimal
from fractions import Fraction

import pytest

from engineering.language.diagnostics import ReverieError
from engineering.language.lower_construct import _decimal_text
from engineering.language.semantic import compile_construction


def test_every_length_with_an_end_is_exact():
    rng = random.Random(8)
    for _ in range(5000):
        x = Fraction(rng.randint(-10**9, 10**9), 2 ** rng.randint(0, 9) * 5 ** rng.randint(0, 9))
        text = _decimal_text(x, None)
        assert Fraction(Decimal(text)) == x and (text == '0' or not text.startswith(('.', '-.')))
        assert '.' not in text or not text.endswith('0')


def part(at: str) -> str:
    return (f'language mirum "0.5";\npart p\n  export tip = [{at}, 0 mm, 0 mm];\n{{\n  sketch s {{ plane = "XY"; offset = 0 mm; '
            'profile = [["circle", 0 mm, 0 mm, 1 mm]]; }\n  extrude b { profile = s; distance = 1 mm; }\n}\n')


def test_a_point_at_8_8975_mm():
    """400 = 2^4 5^2 was taken for a denominator that never ends: tens went first, and the twos left over were not looked at."""
    for text, want in (('8.8975 mm', '8.8975'), ('1 mm / 400', '0.0025'), ('0.0025 mm', '0.0025'), ('7 mm / 16', '0.4375'), ('-3.0004 mm', '-3.0004')):
        assert compile_construction(part(text)).interface['exports'][0]['point'][0] == want


def test_a_length_without_an_end_stays_refused():
    for text in ('1 mm / 3', '1 mm / 700'):
        with pytest.raises(ReverieError) as err:
            compile_construction(part(text))
        assert err.value.diagnostic.code == 'MEL-C012'
