"""MEL scale U4 (local half): inputs for the gate, frozen with their SHA-256 before the first scored run.

- The slice: U3's mixed assembly generator at 1,000 distinct parts (10 groups of 100), 100,000 placements.
- The slice edit: one seeded part whose depth changes (one step, the sketch; its interface holds).
- The 10,000,000-step edits: 20 seeded one-step edits to parts of U3's 10,000,000-step model, each moving one
  peg's sketch circle (its interface, the top face, holds).
- The poisoned-store cases: which entries are damaged, and how.

``python scripts/mel_u4_models.py freeze`` writes ``backend/tests/fixtures/u4/edits.json`` and ``manifest.json``.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import mel_u3_models as M  # noqa: E402

FROZEN = ROOT / 'backend' / 'tests' / 'fixtures' / 'u4'
SEED = 20261222
SLICE = {'parts': 1000, 'groups': 10, 'per': 100}
TEN_MILLION_PARTS = 100_000
EDITS = 20
POISON = ('step_bytes', 'manifest_bytes', 'other_ocp_wheel', 'other_c_library', 'forged_certificate')


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def slice_model():
    return M.mixed(parts=SLICE['parts'], groups=SLICE['groups'], per=SLICE['per'])


def edit_depth(text: bytes, new: int) -> bytes:
    """small_block's depth (the sketch's dv), one step; its exports (top face, corner) hold."""
    out, n = re.subn(rb'("vertical", "dv", )(\d+)( mm)', lambda m: m.group(1) + str(new).encode() + m.group(3),
                     text, 1)
    assert n == 1
    return out


def edit_peg(text: bytes, k: int, x: int) -> bytes:
    """big_part's peg k: its sketch circle moves to x (one step); the exported top face holds."""
    out, n = re.subn(rb'(  sketch s' + str(k).encode() + rb' \{ plane = "XY"; offset = 5 mm; profile = \[\["circle", )'
                     rb'(\d+)( mm)', lambda m: m.group(1) + str(x).encode() + m.group(3), text, 1)
    assert n == 1
    return out


def repin(texts: dict, links: dict, importers: dict, changed: str, old: dict) -> set:
    """Content addressing: write the changed unit's new hash into each import line above it, imports first.
    ``texts`` (name -> bytes) is updated; returns every unit rewritten (the changed one and its ancestors)."""
    out, frontier = {changed}, [changed]
    while frontier:
        x = frontier.pop()
        for p in importers[x]:
            t = texts[p]
            for c in links[p]:
                t = t.replace(sha(old[c]).encode(), sha(texts[c]).encode())
            texts[p] = t
            if p not in out:
                out.add(p)
                frontier.append(p)
    return out


def edits() -> dict:
    rng = random.Random(SEED)
    slice_edit = {'group': rng.randrange(SLICE['groups']), 'index': rng.randrange(SLICE['per']),
                  'depth': rng.randint(10, 19)}
    ten = []
    for _ in range(EDITS):
        ten.append({'part': rng.randrange(TEN_MILLION_PARTS), 'peg': rng.randint(1, 32), 'x': rng.randint(5, 44)})
    rng2 = random.Random(SEED + 1)
    poison = [{'case': c, 'part_rank': rng2.randrange(SLICE['parts'])} for c in POISON]
    return {'seed': SEED, 'slice': SLICE, 'slice_edit': slice_edit, 'ten_million_parts': TEN_MILLION_PARTS,
            'ten_million_edits': ten, 'poison': poison}


def freeze() -> dict:
    FROZEN.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(edits(), indent=1, sort_keys=True) + '\n').encode()
    (FROZEN / 'edits.json').write_bytes(data)
    root, store, _ = slice_model()
    u3 = json.loads((ROOT / 'backend' / 'tests' / 'fixtures' / 'u3' / 'manifest.json').read_text())
    manifest = {'files': {'edits.json': sha(data)},
                'generator_sha256': sha((ROOT / 'scripts' / 'mel_u4_models.py').read_bytes()),
                'u3_generator_sha256': sha((ROOT / 'scripts' / 'mel_u3_models.py').read_bytes()),
                'slice_root_sha256': sha(root), 'slice_units': len(store) + 1,
                'ten_million_root_sha256': u3['ten_million']}
    text = (json.dumps(manifest, indent=1, sort_keys=True) + '\n').encode()
    (FROZEN / 'manifest.json').write_bytes(text)
    return {'manifest_sha256': sha(text), **manifest}


if __name__ == '__main__':
    if sys.argv[1:] == ['freeze']:
        print(json.dumps(freeze(), indent=1))
    else:
        raise SystemExit('usage: mel_u4_models.py freeze')
