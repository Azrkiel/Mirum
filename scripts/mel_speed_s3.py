"""MEL speed plan, phase S3 (cached checks and incremental recheck): freeze the edit set, run the gate, write evidence.

    PYTHONPATH=.:backend python scripts/mel_speed_s3.py freeze           # once, before any scored run
    PYTHONPATH=.:backend python scripts/mel_speed_s3.py all --out F      # needs OCP (CAD gate image)

Two edit sets are scored. S2's frozen edit set (105 edits, its hand-written rebuilt steps) is reused: the steps
whose content changes are the hand-written rebuilt steps plus the edited sketch, and the obligations to recheck are
those steps' obligations plus the design-wide caps (always rechecked). The S3 edit set below (S3_EDITS) is written
by hand for the R5 requirement designs: each row names the obligations and the predicates that the rechecker must
recheck, and whether the worker must carry or measure the clearance verdict. Mutation rows (limit, companion value,
measure worker version, swapped subjects) must give a fresh verdict. ``freeze`` writes
``backend/tests/fixtures/mel_speed/s3/edits.json``; its SHA-256 is pinned in FROZEN_EDITS_SHA256 and every scored
run refuses to start if anything changed.

Every scored run sets MIRUM_STEP_REPRODUCIBLE=1, starts one warm worker with test hooks, and clears its caches
before each edit's base build, so each edit is scored against its own base only.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import platform
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import mel_speed_s2 as s2  # noqa: E402  (the S2 edit set, its bases and apply_edit)

FROZEN = ROOT / 'backend/tests/fixtures/mel_speed/s3'
R5 = ROOT / 'backend/tests/fixtures/r5/requirements'
CORPUS = s2.CORPUS
# SHA-256 of backend/tests/fixtures/mel_speed/s3/edits.json, recorded before the first scored run.
FROZEN_EDITS_SHA256 = 'ff091fb8a2651058ceb9c317f5ee8cacaeeeda60c1b02754c0213dc6f5636e12'
# Second edit set (Kevin's exception of 2026-12-21, after the first gate run): the first set is kept and scored as
# it was; edits-v2.json differs from it only in the 5 *-b2-offset rows, whose first version lifted the boss off the
# plate so the design no longer built. Every edited design of the second set is built once cold before freezing.
FROZEN_EDITS_V2_SHA256 = 'c623dc3b593aaa7faa1535ba49fd501b2764eaa3689c3c3da4dd0fff808db0bb'
V2_FIXES = {'offset = 6 mm;': 'offset = 4 mm;'}  # b2-offset: sink the boss 1 mm into the plate instead of lifting it
DESIGN_CAPS = ['design.pattern_instances', 'design.steps', 'design.work_units']
VERSION_OVERRIDE = 'mel-speed-s3-mutation-measure-version'

# ---------------------------------------------------------------- the hand-written S3 edit set
# (id, base, block, old, new, rechecked obligations (design caps added), rechecked predicates, clearance
#  'carried' | 'measured', mutation or None). ``block`` '*' = whole file (regex), as in S2. Predicates list every
# evaluated predicate the rechecker must recompute: mass_le and envelope_le are measured on the delivered output and
# are always fresh, so they are always listed; clearance_ge is listed when its subjects' geometry, its predicate or
# the measure version changed.

_BOSS = {'pos_all_mixed.mir': ('1 mm', 70), 'pos_all_pass.mir': ('1 mm', 70), 'pos_clearance_pass.mir': ('30 mm', 70),
         'pos_clearance_fail.mir': ('50 mm', 70), 'pos_clearance_let.mir': (None, 45)}
_DELIVERED = {'pos_all_mixed.mir': ['require.envelope', 'require.mass_max'],
              'pos_all_pass.mir': ['require.envelope', 'require.mass_max']}
CL = 'require.clearance'
S3_EDITS: list = []
for _f, (_limit, _x2) in _BOSS.items():
    _p, _d = _f[4:-4].replace('_', '-'), _DELIVERED.get(_f, [])
    S3_EDITS += [
        (f'{_p}-plate-depth', _f, 'plate', 'distance = 5 mm;', 'distance = 6 mm;', ['plate.distance'], _d,
         'carried', None),
        (f'{_p}-plate-width', _f, 'plate_s', '["line", "du", 100 mm, "horizontal"],',
         '["line", "du", 104 mm, "horizontal"],', ['plate.distance'], _d, 'carried', None),
        (f'{_p}-b1-height', _f, 'b1', 'distance = 10 mm;', 'distance = 12 mm;', ['b1.distance'], _d + [CL],
         'measured', None),
        (f'{_p}-b1-radius', _f, 'b1_s', '["circle", 20 mm, 10 mm, 5 mm]', '["circle", 20 mm, 10 mm, 4 mm]',
         ['b1.distance', 'b1_s.profile.radius'], _d + [CL], 'measured', None),
        (f'{_p}-b2-move', _f, 'b2_s', f'["circle", {_x2} mm, 10 mm, 5 mm]', f'["circle", {_x2 + 2} mm, 10 mm, 5 mm]',
         ['b2.distance', 'b2_s.profile.radius'], _d + [CL], 'measured', None),
        (f'{_p}-b2-offset', _f, 'b2_s', 'offset = 5 mm;', 'offset = 6 mm;', ['b2.distance', 'b2_s.profile.radius'],
         _d + [CL], 'measured', None),
        (f'{_p}-rename-b1', _f, '*', r'\bb1\b', 'boss1', [], _d, 'carried', None),
        (f'{_p}-rename-plate', _f, '*', r'\bplate\b', 'base', [], _d, 'carried', None),
        (f'{_p}-comment', _f, '*', r'(?m)^  require \{$', '  // the requirements\n  require {', [], _d, 'carried',
         None),
        # mutations: each must give a fresh verdict
        (f'{_p}-swap-subjects', _f, 'require', 'clearance = [b1, b2,', 'clearance = [b2, b1,', [], _d + [CL],
         'measured', 'swapped_subjects'),
        (f'{_p}-measure-version', _f, '*', None, None, [], _d + [CL], 'measured', 'measure_version'),
    ]
    if _limit is not None:
        _new = {'1 mm': '2 mm', '30 mm': '31 mm', '50 mm': '49 mm'}[_limit]
        S3_EDITS.append((f'{_p}-clearance-limit', _f, 'require', f'clearance = [b1, b2, {_limit}];',
                         f'clearance = [b1, b2, {_new}];', ['require.clearance.value'], _d + [CL], 'measured',
                         'limit'))
    else:
        S3_EDITS += [
            (f'{_p}-gap-let', _f, '*', r'let gap = 10 mm;', 'let gap = 12 mm;', ['require.clearance.value'],
             [CL], 'measured', 'limit'),
            (f'{_p}-gap-inline', _f, 'require', 'clearance = [b1, b2, gap];', 'clearance = [b1, b2, 10 mm];', [],
             [], 'carried', None),
        ]
    if _d:
        S3_EDITS += [
            (f'{_p}-density', _f, 'require', 'density = 2700 kg_per_m3;', 'density = 2800 kg_per_m3;',
             ['require.density.value'], _d, 'carried', 'companion'),
            (f'{_p}-mass-limit', _f, 'require', 'mass_max = 1 kg;', 'mass_max = 0.9 kg;',
             ['require.mass_max.value'], _d, 'carried', 'limit'),
            (f'{_p}-envelope-limit', _f, 'require', 'envelope = [101 mm, 21 mm, 16 mm];',
             'envelope = [102 mm, 21 mm, 16 mm];', ['require.envelope.value.0'], _d, 'carried', 'limit'),
        ]
_PE = 'pos_pattern_envelope.mir'
_PED = ['require.envelope']
S3_EDITS += [
    # a changed step's obligations are all rechecked, so a spacing edit rechecks pegs.count too
    ('pattern-envelope-spacing', _PE, 'pegs', 'spacing = 25 mm;', 'spacing = 24 mm;', ['pegs.count', 'pegs.spacing'],
     _PED, 'carried', None),
    ('pattern-envelope-count', _PE, 'pegs', 'count = 4;', 'count = 3;', ['pegs.count', 'pegs.spacing'], _PED,
     'carried', None),
    ('pattern-envelope-peg-height', _PE, 'peg', 'distance = 8 mm;', 'distance = 7 mm;',
     ['peg.distance', 'pegs.count', 'pegs.spacing'], _PED + [CL], 'measured', None),
    ('pattern-envelope-peg-radius', _PE, 'peg_s', '["circle", 10 mm, 10 mm, 3 mm]', '["circle", 10 mm, 10 mm, 2 mm]',
     ['peg.distance', 'peg_s.profile.radius', 'pegs.count', 'pegs.spacing'], _PED + [CL], 'measured', None),
    ('pattern-envelope-plate-depth', _PE, 'plate', 'distance = 5 mm;', 'distance = 6 mm;', ['plate.distance'],
     _PED + [CL], 'measured', None),
    ('pattern-envelope-rename-pegs', _PE, '*', r'\bpegs\b', 'studs', [], _PED, 'carried', None),
    ('pattern-envelope-clearance-limit', _PE, 'require', 'clearance = [plate, peg, 0.5 mm];',
     'clearance = [plate, peg, 0.6 mm];', ['require.clearance.value'], _PED + [CL], 'measured', 'limit'),
    ('pattern-envelope-measure-version', _PE, '*', None, None, [], _PED + [CL], 'measured', 'measure_version'),
]


def _base_path(base: str) -> Path:
    return R5 / base if base.startswith('pos_') else s2._base_path(base)


def _apply(text: str, block: str, old, new) -> str:
    if old is None:  # measure-version mutation: the same source, built under another measure version
        return text
    if block == 'require':  # the unnamed require block
        start = text.index('\n  require {')
        end = text.index('\n  }', start + 1)
        part = text[start:end]
        if part.count(old) != 1:
            raise ValueError(f'{old!r} occurs {part.count(old)} times in the require block')
        return text[:start] + part.replace(old, new) + text[end:]
    return s2.apply_edit(text, block, old, new)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _obligation_steps(ob_ids) -> set:
    return {o.split('.', 1)[0] for o in ob_ids}


def freeze(_args) -> int:
    from engineering.language.semantic import compile_construction
    from engineering.program.certificate import obligations_of
    from engineering.program.source_map import source_map
    out = FROZEN / 'edits.json'
    if out.exists():
        print('already frozen; never regenerate a frozen edit set')
        return 2
    s2_payload = s2._frozen()

    def obligation_ids(text: str) -> list:
        data = text.encode('utf-8')
        c = compile_construction(data)
        return [o['id'] for o in obligations_of(c.ir, source_map(data), c.work_units)], c.ir

    rows = []
    for row in s2_payload['edits']:  # S2 edits: the touched steps are S2's hand-written rebuilt steps + the sketch
        text = s2._base_path(row['base']).read_text(encoding='utf-8')
        edited = s2.apply_edit(text, row['block'], row['old'], row['new'])
        ids, ir = obligation_ids(edited)
        sketches = {s.id for s in ir.construction.steps if s.operation == 'construct.sketch'}
        steps = set(row['expected_rebuilt']) | ({row['block']} & sketches)
        expected = sorted([o for o in ids if o.split('.', 1)[0] in steps] + DESIGN_CAPS)
        rows.append({'set': 's2', 'id': row['id'], 'base': row['base'], 'base_sha256': row['base_sha256'],
                     'block': row['block'], 'old': row['old'], 'new': row['new'],
                     'edited_sha256': row['edited_sha256'], 'touched_steps': sorted(steps),
                     'expected_obligations': expected, 'expected_predicates': [], 'expected_clearance': None,
                     'mutation': None})
    for eid, base, block, old, new, obligations, predicates, clearance, mutation in S3_EDITS:
        text = _base_path(base).read_text(encoding='utf-8')
        edited = _apply(text, block, old, new)
        if (edited == text) != (mutation == 'measure_version'):
            raise ValueError(f'{eid}: the edit changes nothing')
        ids, _ir = obligation_ids(edited)
        missing = sorted(set(obligations) - set(ids))
        if missing:
            raise ValueError(f'{eid}: no obligation {missing}')
        rows.append({'set': 's3', 'id': eid, 'base': base, 'base_sha256': _sha(text.encode('utf-8')),
                     'block': block, 'old': old, 'new': new, 'edited_sha256': _sha(edited.encode('utf-8')),
                     'touched_steps': sorted(_obligation_steps(obligations) - {'require', 'design'}),
                     'expected_obligations': sorted(obligations + DESIGN_CAPS),
                     'expected_predicates': sorted(predicates), 'expected_clearance': clearance,
                     'mutation': mutation})
    if len({r['id'] for r in rows}) != len(rows):
        raise ValueError('duplicate edit ids')
    payload = {'plan': 'MEL speed S3', 'frozen': '2026-12-21', 'count': len(rows),
               's2_edits_sha256': s2.FROZEN_EDITS_SHA256, 'corpus_manifest_sha256': s2.CORPUS_MANIFEST_SHA256,
               'r5_manifest_sha256': _sha((ROOT / 'backend/tests/fixtures/r5/manifest.json').read_bytes()),
               'measure_version_override': VERSION_OVERRIDE,
               'rule': ('S2 rows: touched steps = S2 hand-written rebuilt steps + the edited sketch; expected '
                        'obligations = those steps\' obligations + the design caps. S3 rows: hand-written. Design '
                        'caps are always rechecked. mass_le and envelope_le are always fresh.'),
               'protocol': ('per edit: clear the worker caches, build the base with the caches on (certificate '
                            'without a previous one), build the edit with the caches on, certificate and recheck '
                            'with the base certificate as previous, cold one-shot build of the edit, full fresh '
                            'recheck of the edit certificate'),
               'edits': rows}
    FROZEN.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    print(out, _sha(out.read_bytes()), len(rows))
    return 0


def freeze_v2(_args) -> int:
    """The second edit set: the first one with only the b2-offset rows corrected, each edited design built once
    cold (it must build) before the file is written. Nothing else is copied differently."""
    from engineering.language.semantic import compile_construction
    from engineering.program.adapters.occt import OcctConstructAdapter
    out = FROZEN / 'edits-v2.json'
    if out.exists():
        print('already frozen; never regenerate a frozen edit set')
        return 2
    os.environ['MIRUM_STEP_REPRODUCIBLE'] = '1'
    payload = _frozen('v1')
    rows, changed = [], []
    for row in payload['edits']:
        row = dict(row)
        if row['id'].endswith('-b2-offset'):
            row['new'] = V2_FIXES[row['new']]
            text = _base_path(row['base']).read_text(encoding='utf-8')
            edited = _apply(text, row['block'], row['old'], row['new'])
            row['edited_sha256'] = _sha(edited.encode('utf-8'))
            changed.append(row['id'])
        rows.append(row)
    built = []
    for row in rows:  # every edited design of the set must build cold
        if row['set'] != 's3':
            continue
        text = _apply(_base_path(row['base']).read_text(encoding='utf-8'), row['block'], row['old'], row['new'])
        b = OcctConstructAdapter(timeout_s=120).build_sync(compile_construction(text.encode('utf-8')).ir,
                                                         Path(tempfile.mkdtemp(prefix='mel-s3-v2-')))
        if not b.ok:
            raise ValueError(f'{row["id"]}: does not build ({b.diagnostics[0].code})')
        built.append(row['id'])
    payload = dict(payload, edits=rows, frozen='2026-12-21 (second set)', previous_set_sha256=FROZEN_EDITS_SHA256,
                   changed_rows=changed, built_cold_before_freezing=len(built),
                   exception=('approved by Kevin on 2026-12-21 after the first gate run: the 5 b2-offset rows of the '
                              'first set lifted the boss off the plate, so their designs did not build; only those '
                              'rows change (offset 6 mm -> 4 mm); the first set and its result are kept'))
    out.write_text(json.dumps(payload, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    print(out, _sha(out.read_bytes()), len(rows), changed)
    return 0


def _frozen(edit_set: str = 'v1') -> dict:
    name, pinned = ('edits.json', FROZEN_EDITS_SHA256) if edit_set == 'v1' else \
        ('edits-v2.json', FROZEN_EDITS_V2_SHA256)
    data = (FROZEN / name).read_bytes()
    if _sha(data) != pinned:
        raise SystemExit(f'frozen edit set {name} {_sha(data)} != {pinned}; refusing to run')
    payload = json.loads(data)
    s2._frozen()  # S2's edit set, corpus manifest and design20 unchanged
    for row in payload['edits']:
        text = _base_path(row['base']).read_text(encoding='utf-8')
        if _sha(text.encode('utf-8')) != row['base_sha256']:
            raise SystemExit(f'{row["base"]} changed after freezing; refusing to run')
    return payload


def environment() -> dict:
    return {'python': sys.version.split()[0], 'platform': platform.platform(), 'cpu_count': os.cpu_count(),
            'image': os.environ.get('MIRUM_IMAGE_DIGEST'), 'ci_job': os.environ.get('MEL_SPEED_CI_JOB')}


def _measurement(build) -> dict:
    if not build.ok:
        return {'ok': False, 'error': {'code': build.diagnostics[0].code if build.diagnostics else None}}
    m = {'ok': True, 'measured': dict(build.measured), 'reread': dict(build.reread),
         'predicates': [dict(p) for p in build.predicates], 'step_sha256': build.step_sha256}
    if build.measurement_source is not None:
        m['measurement_source'] = build.measurement_source
    return m


def _verdicts(build) -> dict:
    return {p['id']: (p.get('state'), p.get('value')) for p in build.predicates}


def _same_as_cold(a, b) -> bool:
    if not a.ok or not b.ok:  # a refused build agrees with a cold build only by refusing with the same diagnostics
        return not a.ok and not b.ok and [(d.code, d.step) for d in a.diagnostics] == \
            [(d.code, d.step) for d in b.diagnostics]
    return (a.step_sha256 == b.step_sha256 and a.measured == b.measured and a.reread == b.reread
            and _verdicts(a) == _verdicts(b))


def _holds(cert) -> dict:
    return {o['id']: o['holds'] for o in cert['obligations']}


class _Bench:
    def __init__(self):
        os.environ['MIRUM_STEP_REPRODUCIBLE'] = '1'
        import mirum_recheck
        from engineering.language.semantic import compile_construction
        from engineering.program.adapters.occt import OcctConstructAdapter, WarmConstructWorker
        from engineering.program.certificate import certificate
        from engineering.program.source_map import source_map
        self.recheck, self.compile, self.certificate, self.source_map = (mirum_recheck.recheck, compile_construction,
                                                                         certificate, source_map)
        self.Adapter = OcctConstructAdapter
        self.work = Path(tempfile.mkdtemp(prefix='mel-speed-s3-'))
        self.worker = WarmConstructWorker(timeout_s=120, cwd=str(self.work), test_hooks=True)
        self.cached = OcctConstructAdapter(timeout_s=120, worker=self.worker, step_cache=True, verdict_cache=True)
        self.other_version = OcctConstructAdapter(timeout_s=120, worker=self.worker, step_cache=True,
                                                  verdict_cache=True, measure_version_override=VERSION_OVERRIDE)
        found = self.worker.build_environment()
        self.env = found.as_dict() if found is not None else None

    def out(self) -> Path:
        return Path(tempfile.mkdtemp(dir=self.work))

    def cold(self, compiled):
        return self.Adapter(timeout_s=120).build_sync(compiled.ir, self.out())

    def revision(self, text: str, adapter, previous):
        """Build, certify and recheck one revision; returns (compiled, build, certificate, recheck result)."""
        data = text.encode('utf-8')
        compiled = self.compile(data)
        smap = self.source_map(data)
        build = adapter.build_sync(compiled.ir, self.out())
        m = _measurement(build)
        cert = self.certificate(compiled, smap, measurement=m, environment=self.env, previous=previous)
        result = self.recheck(smap, ir_bytes=compiled.ir_bytes, certificate=cert, measurement=m, source=data,
                              previous=previous)
        full = self.recheck(smap, ir_bytes=compiled.ir_bytes, certificate=cert, measurement=m, source=data)
        return compiled, build, cert, result, full, m, smap, data

    def close(self):
        self.worker.close()


def _named(cert, result) -> bool:
    """Every carried entry is named in the certificate by its hash, and the rechecker carried the same ones."""
    carried_obs = sorted(o['id'] for o in cert['obligations'] if o['source'] != 'fresh')
    ok = all(o['source'] in ('fresh', 'cache:' + o['key']) for o in cert['obligations'])
    ok = ok and carried_obs == sorted(result['recheck']['obligations_carried'])
    for p in cert['predicates']:
        if p['source'] != 'fresh':
            ok = ok and p['source'] == 'cache:' + p.get('key', '')
    return ok


def _score(bench: _Bench, row: dict) -> dict:
    text = _base_path(row['base']).read_text(encoding='utf-8')
    edited = _apply(text, row['block'], row['old'], row['new'])
    assert _sha(edited.encode('utf-8')) == row['edited_sha256'], row['id']
    bench.worker.cache_clear()
    _c0, b0, base_cert, base_result, _f0, *_ = bench.revision(text, bench.cached, None)
    adapter = bench.other_version if row['mutation'] == 'measure_version' else bench.cached
    compiled, build, cert, result, full, *_ = bench.revision(edited, adapter, base_cert)
    cold = bench.cold(compiled)
    cold_cert = bench.certificate(compiled, bench.source_map(edited.encode('utf-8')), measurement=_measurement(cold),
                                  environment=bench.env)
    counts = result.get('recheck', {})
    vc = dict(build.verdict_cache) if build.verdict_cache else {}
    clearance = ('carried' if CL in vc.get('carried', []) else 'measured' if CL in vc.get('measured', []) else None)
    out = {
        'id': row['id'], 'set': row['set'], 'mutation': row['mutation'], 'base_ok': b0.ok,
        'base_agree': base_result['agree'], 'ok': build.ok, 'agree': result['agree'],
        'differences': result['differences'][:3],
        'obligations_rechecked': sorted(counts.get('obligations_rechecked', [])),
        'obligations_carried': len(counts.get('obligations_carried', [])),
        'predicates_rechecked': sorted(counts.get('predicates_rechecked', [])),
        'predicates_carried': sorted(counts.get('predicates_carried', [])),
        'clearance': clearance, 'verdict_cache_rejected': vc.get('rejected'),
        'step_cache_rebuilt': sorted(build.cache['rebuilt']) if build.cache else None,
    }
    out['obligations_as_expected'] = out['obligations_rechecked'] == row['expected_obligations']
    out['predicates_as_expected'] = out['predicates_rechecked'] == row['expected_predicates']
    out['clearance_as_expected'] = clearance == row['expected_clearance']
    out['touched_exactly'] = out['obligations_as_expected'] and out['predicates_as_expected']
    out['cached_equals_cold'] = _same_as_cold(build, cold) and _holds(cert) == _holds(cold_cert) and \
        cert['level']['reported'] == cold_cert['level']['reported']
    # every predicate the frozen row expects to be rechecked comes from a fresh measurement, never the cache
    sources = {p['id']: p['source'] for p in cert['predicates']}
    out['fresh_on_mutation'] = row['mutation'] is None or (
        build.ok and all(sources.get(pid) == 'fresh' and pid in out['predicates_rechecked']
                         for pid in row['expected_predicates']))
    out['build_refused'] = None if build.ok else [d.code for d in build.diagnostics]
    out['named'] = _named(cert, result)
    out['full_recheck_same'] = full['agree'] and full['level']['reported'] == result['level']['reported']
    out['level'] = result['level']['reported']
    return out


def edits(bench: _Bench, payload: dict) -> dict:
    rows = [_score(bench, row) for row in payload['edits']]
    mut = [r for r in rows if r['mutation']]
    summary = {
        'edits': len(rows), 's2_edits': sum(r['set'] == 's2' for r in rows),
        's3_edits': sum(r['set'] == 's3' for r in rows), 'mutations': len(mut),
        'agree': sum(r['agree'] and r['base_agree'] for r in rows),
        'touched_exactly': sum(r['touched_exactly'] for r in rows),
        'clearance_as_expected': sum(r['clearance_as_expected'] for r in rows),
        'cached_equals_cold': sum(r['cached_equals_cold'] for r in rows),
        'mutations_fresh': sum(r['fresh_on_mutation'] for r in mut),
        'named': sum(r['named'] for r in rows), 'full_recheck_same': sum(r['full_recheck_same'] for r in rows),
        'obligations_carried_total': sum(r['obligations_carried'] for r in rows),
        'obligations_rechecked_total': sum(len(r['obligations_rechecked']) for r in rows),
        'clearance_carried': sum(r['clearance'] == 'carried' for r in rows),
        'clearance_measured': sum(r['clearance'] == 'measured' for r in rows),
        'builds_refused': sorted(r['id'] for r in rows if r['build_refused']),
    }
    n = len(rows)
    summary['item1_passed'] = summary['touched_exactly'] == n and summary['clearance_as_expected'] == n
    summary['item2_passed'] = summary['cached_equals_cold'] == n and summary['agree'] == n
    summary['item3_passed'] = summary['mutations_fresh'] == len(mut) and len(mut) > 0
    summary['item4_passed'] = summary['named'] == n and summary['full_recheck_same'] == n
    return {'summary': summary, 'rows': rows}


def corpus(bench: _Bench, _payload: dict) -> dict:
    """Every corpus program, cached twice (the second with the first as previous) against a cold build."""
    rows = []
    for entry in json.loads((CORPUS / 'manifest.json').read_bytes())['programs']:
        text = (CORPUS / entry['file']).read_text(encoding='utf-8')
        compiled, first, cert1, r1, _f1, *_ = bench.revision(text, bench.cached, None)
        _c, second, cert2, r2, full2, *_ = bench.revision(text, bench.cached, cert1)
        cold = bench.cold(compiled)
        cold_cert = bench.certificate(compiled, bench.source_map(text.encode('utf-8')),
                                      measurement=_measurement(cold), environment=bench.env)
        rows.append({
            'file': entry['file'], 'agree': r1['agree'] and r2['agree'],
            'cached_equals_cold': all(_same_as_cold(b, cold) for b in (first, second))
            and _holds(cert1) == _holds(cold_cert) == _holds(cert2)
            and cert1['level']['reported'] == cert2['level']['reported'] == cold_cert['level']['reported'],
            'unchanged_rechecks_caps_only': sorted(r2['recheck']['obligations_rechecked']) == DESIGN_CAPS,
            'named': _named(cert2, r2), 'full_recheck_same': full2['agree']
            and full2['level']['reported'] == r2['level']['reported'], 'level': r2['level']['reported']})
    n = len(rows)
    summary = {'programs': n, 'agree': sum(r['agree'] for r in rows),
               'cached_equals_cold': sum(r['cached_equals_cold'] for r in rows),
               'unchanged_rechecks_caps_only': sum(r['unchanged_rechecks_caps_only'] for r in rows),
               'named': sum(r['named'] for r in rows), 'full_recheck_same': sum(r['full_recheck_same'] for r in rows)}
    summary['passed'] = all(summary[k] == n for k in ('agree', 'cached_equals_cold', 'unchanged_rechecks_caps_only',
                                                      'named', 'full_recheck_same'))
    return {'summary': summary, 'rows': rows}


def fresh_delivery(bench: _Bench, _payload: dict) -> dict:
    """Item 5: no level when the delivered output's measurement, or a mass or envelope verdict, came from a cache;
    and a tampered verdict cache entry is detected and measured again, never used."""
    rows = []
    text = (R5 / 'pos_all_pass.mir').read_text(encoding='utf-8')
    bench.worker.cache_clear()
    compiled, build, cert, result, _full, m, smap, data = bench.revision(text, bench.cached, None)
    rows.append({'case': 'fresh', 'certificate_level': cert['level']['reported'],
                 'recheck_level': result['level']['reported'], 'agree': result['agree']})
    seeds = {'measurement_from_cache': lambda x: x.update(measurement_source='cache:' + '0' * 64)}
    for kind in ('mass_le', 'envelope_le'):
        def seed(x, kind=kind):
            for p in x['predicates']:
                if p['kind'] == kind:
                    p['source'] = 'cache:' + '0' * 64
        seeds[f'{kind}_from_cache'] = seed
    for name, seed in seeds.items():
        seeded = copy.deepcopy(m)
        seed(seeded)
        c = bench.certificate(compiled, smap, measurement=seeded, environment=bench.env)
        r = bench.recheck(smap, ir_bytes=compiled.ir_bytes, certificate=c, measurement=seeded, source=data)
        rows.append({'case': name, 'certificate_level': c['level']['reported'],
                     'certificate_blocked_by': c['level'].get('blocked_by'),
                     'recheck_level': r['level']['reported'], 'agree': r['agree'],
                     'no_level': c['level']['reported'] is None and r['level']['reported'] is None})
    # a cached clearance verdict whose state is flipped without its hash
    key = next(p['key'] for p in build.predicates if p['id'] == CL)
    tampered = bench.worker.control({'control': 'cache_tamper', 'how': 'verdict', 'key': key})
    again = bench.cached.build_sync(compiled.ir, bench.out())
    cold = bench.cold(compiled)
    vc = dict(again.verdict_cache)
    rows.append({'case': 'verdict_tampered', 'seeded': bool(tampered and tampered.get('ok')),
                 'rejected': vc.get('rejected'), 'measured': vc.get('measured'),
                 'equals_cold': _same_as_cold(again, cold),
                 'detected': vc.get('rejected') == [key] and vc.get('measured') == [CL] and _same_as_cold(again, cold)})
    seeded_rows = [r for r in rows if r['case'].endswith('_from_cache')]
    passed = (rows[0]['certificate_level'] is not None and all(r['no_level'] for r in seeded_rows)
              and rows[-1]['detected'])
    return {'passed': passed, 'rows': rows}


def delivered_untouched() -> dict:
    """S3.4: the delivered verifier and the evidence module never read the construct worker's caches."""
    pkg = ROOT / 'backend/engineering/program'
    names = ('_CACHE', '_VERDICTS', 'StepCache', 'VerdictCache', 'step_cache', 'verdict_cache',
             '_occt_construct_worker')
    rows = {}
    for rel in ('delivered.py', 'evidence.py', 'adapters/_occt_measure.py'):
        path = pkg / rel
        text = path.read_text(encoding='utf-8') if path.exists() else ''
        rows[rel] = {'exists': path.exists(), 'mentions': sorted(n for n in names if re.search(rf'\b{n}\b', text))}
    return {'passed': all(r['exists'] and not r['mentions'] for r in rows.values()), 'files': rows}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('freeze', 'freeze-v2', 'edits', 'corpus', 'fresh', 'all'))
    parser.add_argument('--out')
    parser.add_argument('--edit-set', choices=('v1', 'v2'), default='v1')
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        return freeze(args)
    if args.command == 'freeze-v2':
        return freeze_v2(args)
    payload = _frozen(args.edit_set)
    bench = _Bench()
    try:
        parts = ('edits', 'corpus', 'fresh') if args.command == 'all' else (args.command,)
        funcs = {'edits': edits, 'corpus': corpus, 'fresh': fresh_delivery}
        result = {name: funcs[name](bench, payload) for name in parts}
    finally:
        bench.close()
    result['delivered_untouched'] = delivered_untouched()
    result['environment'] = environment()
    result['edit_set'] = args.edit_set
    result['frozen_edits_sha256'] = FROZEN_EDITS_SHA256 if args.edit_set == 'v1' else FROZEN_EDITS_V2_SHA256
    text = json.dumps(result, indent=1, sort_keys=True) + '\n'
    if args.out:
        Path(args.out).write_text(text, encoding='utf-8')

    def brief(d):
        return {k: (brief(v) if isinstance(v, dict) else v) for k, v in d.items() if k not in ('rows',)}
    print(json.dumps(brief(result), sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
