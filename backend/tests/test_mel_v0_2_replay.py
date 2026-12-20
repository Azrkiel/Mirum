"""Gate G4: every v0.1 source in the repository compiles and formats byte-identically to main (b2526e1).

The golden digest was made with the code at b2526e1 by scripts/mel_v0_1_replay_digest.py.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from engineering.language.formatter import format_source
from engineering.language.semantic import compile_source
from engineering.program.hashing import canonical_json

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = json.loads((Path(__file__).resolve().parent / 'fixtures' / 'mel_v0_2' / 'replay_v0_1_golden.json')
                    .read_text(encoding='utf-8'))


def test_golden_covers_beam_plate_bay_and_thermal():
    names = ' '.join(GOLDEN)
    for part in ('structural/cantilever.mir', 'editable_plate/', 'equipment_bay/', 'thermal/bar.mir'):
        assert part in names


@pytest.mark.parametrize('rel', sorted(GOLDEN))
def test_v0_1_source_replays_byte_identical(rel):
    data = (ROOT / rel).read_bytes()
    compiled = compile_source(data, source_id='replay')
    got = {
        'ir_sha256': hashlib.sha256(canonical_json(compiled.ir).encode('utf-8')).hexdigest(),
        'semantic_sha256': compiled.semantic_sha256, 'source_sha256': compiled.source_sha256,
        'brief_sha256': compiled.brief_sha256, 'language_version': compiled.language_version,
        'format_sha256': hashlib.sha256(format_source(data).encode('utf-8')).hexdigest(),
    }
    assert got == GOLDEN[rel]
