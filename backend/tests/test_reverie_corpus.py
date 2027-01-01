"""Every design in the repository, compiled and compared with the saved list (LANGUAGE-0.11.md section 10).

``fixtures/reverie_corpus.json`` says of each ``.mir`` file what comes of it: ``ir`` with the SHA-256 of its record, ``text`` with that of
its formatted text where only the parser runs here (boards, chips, devices, and designs that place others), or the code of the refusal.
A change to the compiler that changes any of them shows here by the name of the file. When the change is meant, write the list anew:

    PYTHONPATH=.:backend python backend/tests/test_reverie_corpus.py

``KNOWN_FAILURES`` are designs that should compile and do not, each with the reason. One that compiles after all fails the test too, so
that it leaves the list.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SAVED = Path(__file__).with_name('fixtures') / 'reverie_corpus.json'
MADE_TO_FAIL = ('backend/tests/fixtures/', 'mirum_terminal/tests/')  # where a refusal is what the file is for
KNOWN_FAILURES: dict[str, str] = {}
SKIP = {'node_modules', '.git', '.venv', 'venv', '__pycache__', 'dist'}


def designs() -> dict[str, Path]:
    out = {}
    for folder, inside, names in os.walk(ROOT):
        inside[:] = sorted(d for d in inside if d not in SKIP and not d.startswith('.'))
        out.update({(Path(folder) / n).relative_to(ROOT).as_posix(): Path(folder) / n for n in sorted(names) if n.endswith('.mir')})
    return out


def _answers():
    from engineering.language.answers import Answers
    return Answers('corpus', {'density': {'petg': '1270 kg_per_m3'}})


def outcome(data: bytes) -> str:
    from engineering.language.diagnostics import ReverieError
    from engineering.language.formatter import format_source
    from engineering.language.parser import CONSTRUCTION_VERSIONS, parse_construction, sniff_version
    from engineering.language.semantic import compile_construction, compile_source
    from engineering.language.syntax import ImportDecl
    data = data.replace(b'\r\n', b'\n')
    try:
        version = sniff_version(data)
        if version in CONSTRUCTION_VERSIONS:
            program = parse_construction(data)
            if program.unit_kind != 'solid' and not any(isinstance(i, ImportDecl) for i in program.items):
                return f'ir {hashlib.sha256(compile_construction(data, answers=_answers()).ir_bytes).hexdigest()}'
        elif version == '0.1' and b'capability = "wide_beam"' not in data:  # which has a compiler of its own
            return f'ir {compile_source(data).semantic_sha256}'
        return f'text {hashlib.sha256(format_source(data).encode()).hexdigest()}'
    except ReverieError as exc:
        return exc.diagnostic.code


FOUND = designs()


def test_the_list_and_the_files_name_each_other():
    saved = json.loads(SAVED.read_text(encoding='ascii'))
    assert not sorted(set(FOUND) - set(saved)), 'new designs that the list does not have yet'
    # an image that holds only some folders of the repository has only the designs in them
    assert not [n for n in saved if n not in FOUND and (ROOT / n).parent.is_dir()], 'designs on the list that are gone'


def test_every_design_gives_what_it_gave():
    saved = json.loads(SAVED.read_text(encoding='ascii'))
    differ = {n: (saved.get(n), now) for n, p in FOUND.items() if (now := outcome(p.read_bytes())) != saved.get(n)}
    assert not differ, f'{len(differ)} designs changed'


def test_only_designs_made_to_fail_and_known_failures_are_refused():
    saved = json.loads(SAVED.read_text(encoding='ascii'))
    refused = {n for n, what in saved.items() if what.startswith('MEL-') and not n.startswith(MADE_TO_FAIL)}
    assert refused == set(KNOWN_FAILURES)


@pytest.mark.parametrize('spoil, says', [(lambda t: t.replace(b'80 mm', b'81 mm'), 'ir '), (lambda t: t.replace(b'"petg"', b'"glass"'), 'MEL-C047')], ids=['size', 'question'])
def test_the_comparison_notices_a_change(spoil, says):
    source = ('language mirum "0.11"; design d { ask m: density = "petg"; sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 80 mm]]; } '
              'extrude e { profile = s; distance = 80 mm; } }').encode()
    assert outcome(source).startswith('ir ') and outcome(spoil(source)) != outcome(source) and outcome(spoil(source)).startswith(says)


if __name__ == '__main__':
    SAVED.write_text(json.dumps({n: outcome(p.read_bytes()) for n, p in FOUND.items()}, indent=0, sort_keys=True) + '\n', encoding='ascii')
    print(f'{len(FOUND)} designs')
