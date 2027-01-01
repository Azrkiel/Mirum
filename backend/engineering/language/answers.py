"""Tables of answers for the questions of Reverie 0.11 (LANGUAGE-0.11.md section 3).

A design says what it needs from outside (``ask steel: density = "steel";``) and never where that comes from. Whoever compiles
it hands over a table. This module reads and checks such a table and looks things up in it. It opens nothing itself.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field

__all__ = ['SCHEMA', 'TYPES', 'AnswersError', 'Answers', 'quantity_text']

SCHEMA = 'mirum_answers_v0_1'
TYPES = ('length', 'angle', 'mass', 'density', 'temperature', 'number', 'count')  # the value types of component parameters
MAX_BYTES = 256 * 1024
MAX_ANSWERS = 10_000
MAX_TEXT = 200  # characters of a question or a name
_ANSWER = re.compile(r'(-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)(?: ?([A-Za-z_][A-Za-z0-9_]*))?')


class AnswersError(ValueError):
    """The table cannot be used. The message is for whoever wrote it."""


def quantity_text(text: str) -> tuple[str, str | None] | None:
    """(number, unit) of an answer as it would stand in a file, or None."""
    found = _ANSWER.fullmatch(text)
    return None if found is None or len(found.group(1)) > 32 else (found.group(1), found.group(2))


def _plain(text, what: str) -> str:
    if not isinstance(text, str) or not text or len(text) > MAX_TEXT or \
            any(unicodedata.category(c) in ('Cc', 'Cf', 'Zl', 'Zp') for c in text):
        raise AnswersError(f'{what} is text of 1 to {MAX_TEXT} characters, without control characters')
    return text


def _once(pairs: list) -> dict:
    out = dict(pairs)
    if len(out) != len(pairs):
        names = [k for k, _ in pairs]
        raise AnswersError(f'{next(n for n in names if names.count(n) > 1)!r} stands there twice')
    return out


@dataclass(frozen=True)
class Answers:
    name: str
    rows: dict = field(default_factory=dict)  # type -> {what is asked for: the answer as text}

    def __post_init__(self):
        _plain(self.name, 'The name of a table')
        if not isinstance(self.rows, dict):
            raise AnswersError('answers is an object with one object for each type')
        if sum(len(r) for r in self.rows.values() if isinstance(r, dict)) > MAX_ANSWERS:
            raise AnswersError(f'A table holds at most {MAX_ANSWERS:,} answers')
        for kind, row in self.rows.items():
            if kind not in TYPES:
                raise AnswersError(f'{str(kind)[:40]!r} is no type of answer; use {", ".join(TYPES)}')
            if not isinstance(row, dict):
                raise AnswersError(f'{kind} is an object: what is asked for, and its answer')
            for what, answer in row.items():
                _plain(what, 'What is asked for')
                if not isinstance(answer, str) or quantity_text(answer) is None:
                    raise AnswersError(f'The answer to {kind} {what!r} is a number with its unit in quotes, such as "7850 kg_per_m3"')

    @classmethod
    def read(cls, data: bytes) -> 'Answers':
        if len(data) > MAX_BYTES:
            raise AnswersError(f'A table of answers is at most {MAX_BYTES // 1024} KB')
        try:
            record = json.loads(data.decode('utf-8'), object_pairs_hook=_once)
        except AnswersError:
            raise
        except (ValueError, RecursionError):
            raise AnswersError('A table of answers is a JSON file') from None
        return cls.of(record)

    @classmethod
    def of(cls, record) -> 'Answers':
        if not isinstance(record, dict) or record.get('schema') != SCHEMA or set(record) != {'schema', 'name', 'answers'}:
            raise AnswersError(f'A table of answers holds "schema": "{SCHEMA}", "name" and "answers", and nothing else')
        return cls(record['name'], record['answers'])

    def record(self) -> dict:
        return {'schema': SCHEMA, 'name': self.name, 'answers': {k: dict(v) for k, v in self.rows.items()}}

    @property
    def sha256(self) -> str:
        return hashlib.sha256(json.dumps(self.record(), sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')).hexdigest()

    def answer(self, kind: str, what: str) -> str | None:
        return self.rows.get(kind, {}).get(what)

    def close(self, kind: str, what: str) -> list[str]:
        """What stands in the table and looks like ``what``, for the message."""
        from difflib import get_close_matches
        known = {k.lower(): k for k in self.rows.get(kind, {})}
        return [known[k] for k in get_close_matches(what.lower(), list(known), n=3, cutoff=0.6)]
