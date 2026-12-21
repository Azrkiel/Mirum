"""MEL speed plan, phase S2 (step cache and incremental rebuild): freeze the edit set, measure, write evidence.

    PYTHONPATH=.:backend python scripts/mel_speed_s2.py freeze           # once, before any scored run
    PYTHONPATH=.:backend python scripts/mel_speed_s2.py all --out F      # needs OCP (CAD gate image)

The edit set is written by hand below (EDITS): each edit names a base program, where to change it, and the
steps it must rebuild, worked out by reading the program, not by running the cache. ``freeze`` applies every
edit, checks that it changes the source, and writes ``backend/tests/fixtures/mel_speed/s2/edits.json``; its
SHA-256 is then pinned in FROZEN_EDITS_SHA256 and every scored run refuses to start if anything changed.

The cache lives in one warm worker process (the lead's decision of 2026-12-20, option 1 in
evidence/mel-speed/S2.md): live shapes, never serialized. Every scored run sets MIRUM_STEP_REPRODUCIBLE=1.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / 'backend/tests/fixtures/mel_v0_2/corpus'
FROZEN = ROOT / 'backend/tests/fixtures/mel_speed/s2'
CORPUS_MANIFEST_SHA256 = 'c661d5eb9e6cc0442010beb678d0cfa4a20fa10ad26f460b637c25ffeb2daff4'
# SHA-256 of backend/tests/fixtures/mel_speed/s2/edits.json, recorded before the first scored run.
FROZEN_EDITS_SHA256 = 'f169e5618691d1c0c92bc401a0dd8bbef0fc70a2df91c30fd7e7002ba449fa50'
DESIGN20 = 'design20.mir'
LAST_STEP_SHARE_MAX = 0.25  # (proposed) one-field edit to the last step <= 25% of a full build
TIMING_REPEATS = 10
TAMPERS = ('shape', 'signatures', 'env', 'cache_version', 'step_hash')
TAMPER_STEPS = ('base', 'hole2', 'with_boss', 'drilled4', 'body')

# ---------------------------------------------------------------- the hand-written edit set
# (id, base, block, old, new, expected rebuilt steps). ``block`` is the step whose text is edited ('*' = whole
# file, a rename or a comment). Expected sets list kernel steps only (sketches are not kernel builds).

_D20_HOLES = {1: (10, 10), 2: (30, 10), 3: (70, 10), 4: (90, 10), 5: (10, 50), 6: (30, 50), 7: (70, 50),
              8: (90, 50)}


def _drilled_from(i: int) -> list:
    return [f'drilled{k}' for k in range(i, 9)] + ['body']


ALL_DRILLED = [f'drilled{k}' for k in range(1, 9)]
EDITS: list = [
    ('d20-fillet-3', DESIGN20, 'body', 'radius = 4 mm;', 'radius = 3 mm;', ['body']),
    ('d20-fillet-5', DESIGN20, 'body', 'radius = 4 mm;', 'radius = 5 mm;', ['body']),
    ('d20-fillet-2.5', DESIGN20, 'body', 'radius = 4 mm;', 'radius = 2.5 mm;', ['body']),
    ('d20-base-width', DESIGN20, 'base_profile', '["line", "du", 100 mm, "horizontal"],',
     '["line", "du", 104 mm, "horizontal"],', ['base', 'with_boss'] + ALL_DRILLED + ['body']),
    ('d20-base-depth', DESIGN20, 'base_profile', '["line", "vertical", "dv", 60 mm],',
     '["line", "vertical", "dv", 62 mm],', ['base', 'with_boss'] + ALL_DRILLED + ['body']),
    ('d20-boss-height', DESIGN20, 'boss', 'distance = 10 mm;', 'distance = 12 mm;',
     ['boss', 'with_boss'] + ALL_DRILLED + ['body']),
    ('d20-boss-width', DESIGN20, 'boss_profile', '["line", "du", 30 mm, "horizontal"],',
     '["line", "du", 28 mm, "horizontal"],', ['boss', 'with_boss'] + ALL_DRILLED + ['body']),
]
for _i, (_x, _y) in _D20_HOLES.items():
    EDITS += [
        (f'd20-hole{_i}-radius', DESIGN20, f'hole{_i}_profile', f'["circle", {_x} mm, {_y} mm, 3 mm]',
         f'["circle", {_x} mm, {_y} mm, 2.5 mm]', [f'hole{_i}'] + _drilled_from(_i)),
        (f'd20-hole{_i}-move', DESIGN20, f'hole{_i}_profile', f'["circle", {_x} mm, {_y} mm, 3 mm]',
         f'["circle", {_x + 2} mm, {_y} mm, 3 mm]', [f'hole{_i}'] + _drilled_from(_i)),
        (f'd20-hole{_i}-depth', DESIGN20, f'hole{_i}', 'distance = 20 mm;', 'distance = 25 mm;',
         [f'hole{_i}'] + _drilled_from(_i)),
    ]
EDITS += [
    ('d20-rename-base', DESIGN20, '*', r'\bbase\b', 'plate', []),
    ('d20-rename-body', DESIGN20, '*', r'\bbody\b', 'result', []),
    ('d20-rename-hole3', DESIGN20, '*', r'\bhole3\b', 'bore3', []),
    ('d20-rename-drilled5', DESIGN20, '*', r'\bdrilled5\b', 'cut5', []),
    ('d20-rename-with-boss', DESIGN20, '*', r'\bwith_boss\b', 'merged', []),
    ('d20-rename-boss', DESIGN20, '*', r'\bboss\b', 'knob', []),
    ('d20-rename-sketch', DESIGN20, '*', r'\bhole1_profile\b', 'h1p', []),
    ('d20-rename-design', DESIGN20, '*', r'\bplate20\b', 'plate_twenty', []),
    ('d20-comment', DESIGN20, '*', r'(?m)^  fillet body \{$', '  // round the four outer corners\n  fillet body {', []),
    ('d20-blank-line', DESIGN20, '*', r'(?m)^  extrude boss \{$', '\n  extrude boss {', []),
    ('d20-comment-top', DESIGN20, '*', r'(?m)^design plate20 \{$', 'design plate20 {\n  // plate with a boss and eight holes', []),
]
for _f, _block_d, _pin_d, _circle, _small in (
        ('070_bore_1.mir', 10, 10, '["circle", 20 mm, 10 mm, 5 mm]', '["circle", 20 mm, 10 mm, 4 mm]'),
        ('071_bore_2.mir', 5, 5, '["circle", 10 mm, 10 mm, 3 mm]', '["circle", 10 mm, 10 mm, 2 mm]'),
        ('072_bore_3.mir', 8, 8, '["circle", 45 mm, 10 mm, 6 mm]', '["circle", 45 mm, 10 mm, 5 mm]'),
        ('073_bore_4.mir', 25, 25, '["circle", 12.5 mm, 12.5 mm, 10 mm]', '["circle", 12.5 mm, 12.5 mm, 9 mm]')):
    EDITS += [
        (f'{_f[:3]}-block-depth', _f, 'block', f'distance = {_block_d} mm;', f'distance = {_block_d + 2} mm;',
         ['block', 'body']),
        (f'{_f[:3]}-pin-radius', _f, 'c', _circle, _small, ['pin', 'body']),
        (f'{_f[:3]}-pin-depth', _f, 'pin', f'distance = {_pin_d} mm;', f'distance = {_pin_d - 1} mm;',
         ['pin', 'body']),
    ]
for _f, _d in (('080_union_1.mir', 10), ('082_union_2.mir', 10), ('084_union_3.mir', 5),
               ('081_intersect_1.mir', 10)):
    EDITS += [
        (f'{_f[:3]}-one-depth', _f, 'one', f'distance = {_d} mm;', f'distance = {_d - 2} mm;', ['one', 'body']),
        (f'{_f[:3]}-two-depth', _f, 'two', f'distance = {_d} mm;', f'distance = {_d + 2} mm;', ['two', 'body']),
    ]
for _f, _field, _old, _new, _block_d in (
        ('090_fillet_1.mir', 'radius', 3, 2.5, 10), ('091_chamfer_1.mir', 'distance', 3, 2.5, 10),
        ('092_fillet_2.mir', 'radius', 5, 4, 5), ('093_chamfer_2.mir', 'distance', 5, 4, 5)):
    EDITS += [
        (f'{_f[:3]}-{_field}', _f, 'body', f'{_field} = {_old} mm;', f'{_field} = {_new} mm;', ['body']),
        (f'{_f[:3]}-block-depth', _f, 'block', f'distance = {_block_d} mm;', f'distance = {_block_d + 2} mm;',
         ['block', 'body']),
    ]
for _f, _t, _d in (('110_shell_1.mir', 2, 20), ('111_shell_2.mir', 1, 20), ('112_shell_3.mir', 3, 10)):
    EDITS += [
        (f'{_f[:3]}-thickness', _f, 'body', f'thickness = {_t} mm;', f'thickness = {_t + 0.5} mm;', ['body']),
        (f'{_f[:3]}-block-depth', _f, 'block', f'distance = {_d} mm;', f'distance = {_d + 2} mm;',
         ['block', 'body']),
    ]
for _f, _plate, _boss_d, _field, _old, _new in (
        ('120_pattern_linear_1.mir', 'plate', 5, 'spacing', '20 mm', '18 mm'),
        ('121_pattern_linear_2.mir', 'plate', 2, 'spacing', '12 mm', '11 mm'),
        ('130_pattern_polar_1.mir', 'disc', 5, 'step', '90 deg', '80 deg'),
        ('131_pattern_polar_2.mir', 'disc', 4, 'step', '60 deg', '55 deg')):
    _plate_d = 5 if _plate == 'plate' else 4
    EDITS += [
        (f'{_f[:3]}-{_plate}-depth', _f, _plate, f'distance = {_plate_d} mm;', f'distance = {_plate_d + 1} mm;',
         [_plate, 'body']),
        (f'{_f[:3]}-boss-height', _f, 'boss', f'distance = {_boss_d} mm;', f'distance = {_boss_d + 1} mm;',
         ['boss', 'bosses', 'body']),
        (f'{_f[:3]}-{_field}', _f, 'bosses', f'{_field} = {_old};', f'{_field} = {_new};', ['bosses', 'body']),
    ]
EDITS += [
    ('050-angle', '050_revolve_rect_1.mir', 'body', 'angle = 360 deg;', 'angle = 270 deg;', ['body']),
    ('060-angle', '060_cone_1.mir', 'body', 'angle = 360 deg;', 'angle = 180 deg;', ['body']),
    ('065-tube-radius', '065_torus_1.mir', 's', '["circle", 20 mm, 0 mm, 5 mm]', '["circle", 20 mm, 0 mm, 4 mm]',
     ['body']),
]
for _n in range(1, 11):
    _f = sorted(p.name for p in CORPUS.glob(f'{_n:03d}_box_*.mir'))[0] if CORPUS.exists() else f'{_n:03d}_box_{_n}.mir'
    EDITS.append((f'{_n:03d}-depth', _f, 'body', None, None, ['body']))  # distance + 1 mm, filled in by freeze
EDITS += [
    ('090-rename-body', '090_fillet_1.mir', '*', r'\bbody\b', 'part', []),
    ('110-rename-block', '110_shell_1.mir', '*', r'\bblock\b', 'cube', []),
    ('080-rename-one', '080_union_1.mir', '*', r'\bone\b', 'first', []),
    ('120-rename-plate', '120_pattern_linear_1.mir', '*', r'\bplate\b', 'base', []),
]


def _base_path(name: str) -> Path:
    return FROZEN / name if name == DESIGN20 else CORPUS / name


def _block_range(text: str, block: str):
    m = re.search(rf'(?m)^  [a-z]+ {re.escape(block)} \{{$', text)
    if not m:
        raise ValueError(f'no step {block!r}')
    end = text.index('\n  }', m.end())
    return m.start(), end


def apply_edit(text: str, block: str, old, new) -> str:
    if block == '*':
        out, n = re.subn(old, new, text)
        if n == 0:
            raise ValueError(f'pattern {old!r} not found')
        return out
    start, end = _block_range(text, block)
    part = text[start:end]
    if part.count(old) != 1:
        raise ValueError(f'{old!r} occurs {part.count(old)} times in step {block!r}')
    return text[:start] + part.replace(old, new) + text[end:]


def freeze(_args) -> int:
    from engineering.language.semantic import compile_construction
    out = FROZEN / 'edits.json'
    if out.exists():
        print('already frozen; never regenerate a frozen edit set')
        return 2
    rows = []
    for eid, base, block, old, new, expected in EDITS:
        text = _base_path(base).read_text(encoding='utf-8')
        if old is None:  # box depth: one extrude, distance + 1 mm
            m = re.search(r'distance = ([0-9.]+) mm;', text[_block_range(text, block)[0]:])
            old = m.group(0)
            new = f'distance = {float(m.group(1)) + 1:g} mm;'
        edited = apply_edit(text, block, old, new)
        if edited == text:
            raise ValueError(f'{eid}: the edit changes nothing')
        compile_construction(edited.encode('utf-8'))  # every edited source must compile
        rows.append({'id': eid, 'base': base, 'base_sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(),
                     'block': block, 'old': old, 'new': new,
                     'edited_sha256': hashlib.sha256(edited.encode('utf-8')).hexdigest(),
                     'expected_rebuilt': sorted(expected)})
    if len({r['id'] for r in rows}) != len(rows):
        raise ValueError('duplicate edit ids')
    payload = {'plan': 'MEL speed S2', 'frozen': '2026-12-20', 'count': len(rows),
               'design20_sha256': hashlib.sha256((FROZEN / DESIGN20).read_bytes()).hexdigest(),
               'corpus_manifest_sha256': CORPUS_MANIFEST_SHA256,
               'rule': 'expected sets are written by hand from the program structure (kernel steps only)',
               'protocol': {
                   'edits': 'one warm worker with the step cache; per edit: clear the cache, build the base, build '
                            'the edited source; compare its rebuilt steps with the expected set and its STEP bytes, '
                            'measurements, re-read and verdicts with a cold one-shot build of the edited source',
                   'timing': f'design20 and its d20-fillet-3 edit, {TIMING_REPEATS} repeats each, median: '
                             'incremental (cache holds the base) against a full build of the edited source in the '
                             'same warm worker with an empty cache; the one-shot cold build is also reported',
                   'poison': f'for each tamper {list(TAMPERS)} and each step {list(TAMPER_STEPS)} of design20: '
                             'build, damage that entry, build again; the entry must be rejected and rebuilt and '
                             'the result must equal the cold build',
                   'corpus': 'every corpus program built twice in one warm worker with the cache; the second '
                             'build reuses every kernel step and equals the cold build'},
               'edits': rows}
    text = json.dumps(payload, indent=1, sort_keys=True) + '\n'
    out.write_text(text, encoding='utf-8')
    print(f'{len(rows)} edits; frozen edits sha256', hashlib.sha256(text.encode('utf-8')).hexdigest())
    return 0


def _frozen() -> dict:
    data = (FROZEN / 'edits.json').read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != FROZEN_EDITS_SHA256:
        raise SystemExit(f'frozen edit set {digest} != {FROZEN_EDITS_SHA256}; refusing to run')
    payload = json.loads(data)
    if hashlib.sha256((CORPUS / 'manifest.json').read_bytes()).hexdigest() != CORPUS_MANIFEST_SHA256:
        raise SystemExit('corpus manifest changed; refusing to run')
    if hashlib.sha256((FROZEN / DESIGN20).read_bytes()).hexdigest() != payload['design20_sha256']:
        raise SystemExit('design20.mir changed after freezing; refusing to run')
    for row in payload['edits']:
        text = _base_path(row['base']).read_text(encoding='utf-8')
        if hashlib.sha256(text.encode('utf-8')).hexdigest() != row['base_sha256']:
            raise SystemExit(f'{row["base"]} changed after freezing; refusing to run')
    return payload


def environment() -> dict:
    return {'python': sys.version.split()[0], 'platform': platform.platform(), 'cpu_count': os.cpu_count(),
            'image': os.environ.get('MIRUM_IMAGE_DIGEST'), 'ci_job': os.environ.get('MEL_SPEED_CI_JOB')}


def _same(a, b) -> bool:
    return (a.ok and b.ok and a.step_sha256 == b.step_sha256 and a.measured == b.measured
            and a.reread == b.reread and a.predicates == b.predicates
            and a.step_path.read_bytes() == b.step_path.read_bytes())


class _Bench:
    def __init__(self):
        os.environ['MIRUM_STEP_REPRODUCIBLE'] = '1'
        from engineering.language.semantic import compile_construction
        from engineering.program.adapters.occt import OcctConstructAdapter, WarmConstructWorker
        self.compile = compile_construction
        self.Adapter = OcctConstructAdapter
        self.work = Path(tempfile.mkdtemp(prefix='mel-speed-s2-'))
        self.worker = WarmConstructWorker(timeout_s=120, cwd=str(self.work), test_hooks=True)
        self.cached = OcctConstructAdapter(timeout_s=120, worker=self.worker, step_cache=True)
        self.uncached = OcctConstructAdapter(timeout_s=120, worker=self.worker)

    def out(self) -> Path:
        return Path(tempfile.mkdtemp(dir=self.work))

    def ir(self, text: str):
        return self.compile(text.encode('utf-8')).ir

    def cold(self, ir):
        return self.Adapter(timeout_s=120).build_sync(ir, self.out())

    def close(self):
        self.worker.close()


def edits(bench: _Bench, payload: dict) -> dict:
    rows = []
    for row in payload['edits']:
        base_text = _base_path(row['base']).read_text(encoding='utf-8')
        edited = apply_edit(base_text, row['block'], row['old'], row['new'])
        assert hashlib.sha256(edited.encode('utf-8')).hexdigest() == row['edited_sha256'], row['id']
        bench.worker.cache_clear()
        first = bench.cached.build_sync(bench.ir(base_text), bench.out())
        second = bench.cached.build_sync(bench.ir(edited), bench.out())
        cold = bench.cold(bench.ir(edited))
        rebuilt = sorted(second.cache['rebuilt']) if second.cache else None
        rows.append({'id': row['id'], 'base_ok': first.ok, 'ok': second.ok, 'expected': row['expected_rebuilt'],
                     'rebuilt': rebuilt, 'rejected': second.cache['rejected'] if second.cache else None,
                     'rebuilt_as_expected': rebuilt == row['expected_rebuilt'],
                     'identical_to_cold': _same(second, cold), 'step_sha256': second.step_sha256})
    return {'count': len(rows), 'rebuilt_as_expected': sum(r['rebuilt_as_expected'] for r in rows),
            'identical_to_cold': sum(r['identical_to_cold'] for r in rows),
            'renames': sum(1 for r in rows if 'rename' in r['id']),
            'renames_rebuilt_nothing': sum(1 for r in rows if 'rename' in r['id'] and r['rebuilt'] == []),
            'rows': rows}


def timing(bench: _Bench, payload: dict) -> dict:
    base_text = (FROZEN / DESIGN20).read_text(encoding='utf-8')
    row = next(r for r in payload['edits'] if r['id'] == 'd20-fillet-3')
    edited_ir = bench.ir(apply_edit(base_text, row['block'], row['old'], row['new']))
    base_ir = bench.ir(base_text)
    incremental, full, cold = [], [], []
    for _ in range(TIMING_REPEATS):
        bench.worker.cache_clear()
        bench.cached.build_sync(base_ir, bench.out())
        t0 = time.perf_counter_ns()
        r = bench.cached.build_sync(edited_ir, bench.out())
        incremental.append(time.perf_counter_ns() - t0)
        assert r.ok and r.cache['rebuilt'] == ['body'], r.cache
        bench.worker.cache_clear()
        t0 = time.perf_counter_ns()
        f = bench.uncached.build_sync(edited_ir, bench.out())
        full.append(time.perf_counter_ns() - t0)
        assert _same(r, f)
    for _ in range(3):
        t0 = time.perf_counter_ns()
        bench.cold(edited_ir)
        cold.append(time.perf_counter_ns() - t0)
    inc, ful, col = (statistics.median(v) / 1e6 for v in (incremental, full, cold))
    return {'incremental_ms': [v / 1e6 for v in incremental], 'full_warm_ms': [v / 1e6 for v in full],
            'one_shot_cold_ms': [v / 1e6 for v in cold], 'median_incremental_ms': inc, 'median_full_warm_ms': ful,
            'median_one_shot_cold_ms': col, 'share_of_full_warm': inc / ful, 'share_of_one_shot_cold': inc / col,
            'target_share': LAST_STEP_SHARE_MAX, 'passed': inc / ful <= LAST_STEP_SHARE_MAX}


def poison(bench: _Bench, _payload: dict) -> dict:
    from engineering.program.step_hash import step_hashes
    from engineering.program.ir_v0_2 import canonical_json_v2
    text = (FROZEN / DESIGN20).read_text(encoding='utf-8')
    ir = bench.ir(text)
    hashes = step_hashes(json.loads(canonical_json_v2(ir)), bench.worker.build_environment())
    cold = bench.cold(ir)
    want_reason = {'shape': 'fingerprint', 'signatures': 'fingerprint', 'env': 'version',
                   'cache_version': 'version', 'step_hash': 'version'}
    rows = []
    for how in TAMPERS:
        for step in TAMPER_STEPS:
            bench.worker.cache_clear()
            bench.cached.build_sync(ir, bench.out())
            tampered = bench.worker.cache_tamper(hashes[step], how)
            r = bench.cached.build_sync(ir, bench.out())
            rejected = r.cache['rejected'] if r.cache else []
            ok = (tampered and r.ok and rejected == [{'step': step, 'reason': want_reason[how]}]
                  and r.cache['rebuilt'] == [step] and _same(r, cold))
            rows.append({'tamper': how, 'step': step, 'seeded': tampered, 'rejected': rejected,
                         'rebuilt': r.cache['rebuilt'] if r.cache else None, 'identical_to_cold': _same(r, cold),
                         'detected_and_rebuilt': ok})
    return {'seeded': len(rows), 'detected_and_rebuilt': sum(r['detected_and_rebuilt'] for r in rows), 'rows': rows}


def corpus(bench: _Bench, _payload: dict) -> dict:
    rows = []
    for entry in json.loads((CORPUS / 'manifest.json').read_bytes())['programs']:
        ir = bench.ir((CORPUS / entry['file']).read_text(encoding='utf-8'))
        first = bench.cached.build_sync(ir, bench.out())
        second = bench.cached.build_sync(ir, bench.out())
        cold = bench.cold(ir)
        kernel = sorted(s.id for s in ir.construction.steps if s.operation != 'construct.sketch')
        rows.append({'file': entry['file'], 'first_identical_to_cold': _same(first, cold),
                     'second_identical_to_cold': _same(second, cold),
                     'second_reused_all': bool(second.cache) and sorted(second.cache['reused']) == kernel
                     and second.cache['rebuilt'] == []})
    return {'programs': len(rows), 'identical': sum(r['first_identical_to_cold'] and r['second_identical_to_cold']
                                                    for r in rows),
            'second_reused_all': sum(r['second_reused_all'] for r in rows), 'rows': rows}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('freeze', 'edits', 'timing', 'poison', 'corpus', 'all'))
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        return freeze(args)
    payload = _frozen()
    bench = _Bench()
    try:
        parts = ('edits', 'timing', 'poison', 'corpus') if args.command == 'all' else (args.command,)
        funcs = {'edits': edits, 'timing': timing, 'poison': poison, 'corpus': corpus}
        result = {name: funcs[name](bench, payload) for name in parts}
    finally:
        bench.close()
    result['environment'] = environment()
    result['frozen_edits_sha256'] = FROZEN_EDITS_SHA256
    text = json.dumps(result, indent=1, sort_keys=True) + '\n'
    if args.out:
        Path(args.out).write_text(text, encoding='utf-8')

    def brief(d):
        return {k: (brief(v) if isinstance(v, dict) else v) for k, v in d.items()
                if k not in ('rows', 'incremental_ms', 'full_warm_ms', 'one_shot_cold_ms')}
    print(json.dumps(brief(result), sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
