"""MEL scale plan: generated multi-file stand-in models and their single-step edit sets (U1).

A model is a set of part files, one design each, joined by the benchmark until U2 gives real units. Each part is
a row of cylinders on a plate, some with a rectangular pocket, joined by a balanced tree of booleans, so a step's
true dependents are the booleans above it (about log2 of the part's size). Every file stays inside today's caps
(64 KiB, 10,000 tokens, 2,000 steps). Files are MEL 0.2, with one in eight in MEL 0.3 (a few lets with arithmetic).

Everything here is a pure function of the seed: ``model(seed, steps)`` gives the same bytes on every machine, and
``edits(seed, files, count)`` the same edits. ``freeze`` writes the manifest (each file's name and SHA-256, the
model hash) and the edit sets to ``backend/tests/fixtures/mel_scale/u1/`` before the first scored run.

    PYTHONPATH=.:backend python scripts/mel_scale_models.py freeze
"""
from __future__ import annotations

import hashlib
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / 'backend/tests/fixtures/mel_scale/u1'
SEED = 20261225
SIZES = {'10k': 10_000, '100k': 100_000, '1m': 1_000_000}
EDIT_COUNT = 1000


def part(rng: random.Random, name: str) -> tuple[bytes, int]:
    """One part file and its step count."""
    v3 = rng.random() < 0.125
    m = rng.randint(90, 140)  # cylinders
    lines = [f'language mirum "{"0.3" if v3 else "0.2"}";', f'design {name} {{']
    if v3:
        lines.append(f'  let pitch = {rng.randint(8, 12)} mm;')
        lines.append('  let half = pitch / 2;')
    lines.append(f'  sketch plate_s {{ plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", '
                 f'"du", {m * 12 + 20} mm, "horizontal"], ["line", "vertical", "dv", 30 mm], ["line", "horizontal", '
                 '"u", 0 mm], ["close"]]; }')
    lines.append(f'  extrude plate {{ profile = plate_s; distance = {rng.randint(4, 9)} mm; }}')
    steps = 2
    level = []
    for i in range(m):
        x = 10 + 12 * i
        r = rng.randint(2, 5)
        lines.append(f'  sketch s{i} {{ plane = "XY"; offset = 0 mm; profile = [["circle", {x} mm, 15 mm, {r} mm]]; }}')
        lines.append(f'  extrude e{i} {{ profile = s{i}; distance = {rng.randint(12, 30)} mm; }}')
        steps += 2
        level.append(f'e{i}')
    k = 0
    while len(level) > 1:
        nxt = []
        for j in range(0, len(level) - 1, 2):
            lines.append(f'  boolean b{k} {{ operation = "union"; target = {level[j]}; tool = {level[j + 1]}; }}')
            nxt.append(f'b{k}')
            k += 1
            steps += 1
        if len(level) % 2:
            nxt.append(level[-1])
        level = nxt
    lines.append(f'  boolean out {{ operation = "union"; target = plate; tool = {level[0]}; }}')
    steps += 1
    lines.append('}')
    return ('\n'.join(lines) + '\n').encode(), steps


def model(seed: int, steps: int) -> dict:
    """File name -> bytes, adding parts until the model has at least ``steps`` steps."""
    rng = random.Random(f'{seed}:{steps}')
    files, total, i = {}, 0, 0
    while total < steps:
        name = f'p{i:05d}'
        data, n = part(rng, name)
        files[f'{name}.mir'] = data
        total += n
        i += 1
    return files


EDIT_KINDS = ('radius', 'distance', 'position', 'operation', 'plate')


def edits(seed: int, files: dict, count: int) -> list:
    """Random single-step edits, applied in order: one file, one step, one number or choice, each a whole-line
    swap at a line number of the model as the earlier edits left it."""
    rng = random.Random(f'{seed}:edits:{len(files)}')
    files = dict(files)
    names = sorted(files)
    out = []
    while len(out) < count:
        name = rng.choice(names)
        lines = files[name].decode().split('\n')
        kind = rng.choice(EDIT_KINDS)
        cand = {'radius': [i for i, ln in enumerate(lines) if '"circle"' in ln],
                'position': [i for i, ln in enumerate(lines) if '"circle"' in ln],
                'distance': [i for i, ln in enumerate(lines) if ln.startswith('  extrude e')],
                'operation': [i for i, ln in enumerate(lines) if ln.startswith('  boolean b')],
                'plate': [i for i, ln in enumerate(lines) if ln.startswith('  extrude plate')]}[kind]
        i = rng.choice(cand)
        old = lines[i]
        if kind == 'radius':
            r = int(old.split(' mm, 15 mm, ')[1].split(' mm]]')[0])
            new = old.replace(f'15 mm, {r} mm]]', f'15 mm, {r + rng.choice((-1, 1)) if r > 2 else r + 1} mm]]')
        elif kind == 'position':
            new = old.replace(' mm, 15 mm, ', ' mm, 16 mm, ')
        elif kind == 'distance' or kind == 'plate':
            d = int(old.split('distance = ')[1].split(' mm;')[0])
            new = old.replace(f'distance = {d} mm;', f'distance = {d + 1} mm;')
        else:
            new = old.replace('"union"', '"subtract"')
        if new == old:
            continue
        out.append({'id': f'e{len(out) + 1:04d}', 'file': name, 'kind': kind, 'line': i + 1, 'old': old, 'new': new})
        lines[i] = new
        files[name] = '\n'.join(lines).encode()
    return out


def manifest(files: dict) -> dict:
    rows = [[n, hashlib.sha256(files[n]).hexdigest()] for n in sorted(files)]
    return {'files': rows, 'model_sha256': hashlib.sha256(json.dumps(rows, separators=(',', ':')).encode()).hexdigest()}


def build_all(seed: int = SEED) -> dict:
    out = {}
    for label, n in SIZES.items():
        files = model(seed, n)
        out[label] = {'files': files, 'steps_requested': n}
    return out


def freeze() -> int:
    if (FROZEN / 'manifest.json').exists():
        print('already frozen; never regenerate a frozen input')
        return 2
    FROZEN.mkdir(parents=True, exist_ok=True)
    payload = {'plan': 'MEL scale plan U1 (docs/plans/2026-12-22-mel-u1-query.md)', 'seed': SEED,
               'generator_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), 'models': {}}
    edit_sets = {}
    for label, n in SIZES.items():
        files = model(SEED, n)
        payload['models'][label] = {'steps_requested': n, 'file_count': len(files), **manifest(files)}
        edit_sets[label] = edits(SEED, files, EDIT_COUNT if label == '1m' else 100)
    (FROZEN / 'manifest.json').write_text(json.dumps(payload, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    (FROZEN / 'edits.json').write_text(json.dumps({'seed': SEED, 'sets': edit_sets}, indent=1, sort_keys=True) + '\n',
                                       encoding='utf-8')
    for f in ('manifest.json', 'edits.json'):
        print(f, hashlib.sha256((FROZEN / f).read_bytes()).hexdigest())
    return 0


if __name__ == '__main__':
    sys.exit(freeze() if sys.argv[1:] == ['freeze'] else 2)
