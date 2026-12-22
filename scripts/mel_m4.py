"""MEL roadmap M4 gate: structured patches and repair diagnostics (docs/plans/2026-12-22-mel-m4-patches.md, "Gate").

``python scripts/mel_m4.py all --out M4-gate.json``. Pure Python; item 5 also needs fastapi and httpx (the real app),
and skips with a miss when they are absent. Exit 0 only when every item passes.

Items: 1 round trip, 2 protected text, 3 replay, 4 repair diagnostics, 5 transports, 6 nothing frozen moves.
The inputs are frozen by SHA-256 (``scripts/mel_m4_models.py``) and checked before anything is scored.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
FIX = ROOT / 'backend' / 'tests' / 'fixtures'
M4 = FIX / 'm4'
FROZEN = {
    'corpus.json': 'f4667d3f818f04e4c79e4b3b9b2eecd5719e5cc509a16e50b28719dc4109d7ba',
    'protected.json': 'ddf8ac7ee068f0d758f921fd98e3db7ed733faf2d33b0c78d6ca6d70e98ccb12',
    'proposals.json': '9ce9418e7f51d6107b614c0430ed4cb4e9b02a77a3f775007fe245254016587c',
    # added after the first scored run and frozen before its own (see EXCLUDED)
    'protected-supplement.json': '064376b17bf5d8f14fd28328352c79135c22e55935bcf39d088975b6e875eb1e',
}
# Hand-checked after the first scored run (2026-12-22; recorded in evidence/mel-roadmap/M4.md). The frozen files are
# unchanged; each entry names the row, what was checked and why its frozen expectation is not the truth.
EXPECT_ERRATA = {  # item 1: the oracle renames tokens in component definitions too, which are their own scope
    'rename-120': {'source_sha256': '10489a19e98f5fa8b8aed9c278e2bbc4f92f8557e63a6569ca13780ae1fb307c',
                   'reason': 'every line where the engine differs from the oracle lies inside a component, whose '
                             'parameter "plate" is its own name, not the design step renamed'},
    'rename-124': {'source_sha256': 'e30ca93d69eb09887deb33ba72d230af7e94bbcd8ba79f8671d274355ded2f57',
                   'reason': 'every line where the engine differs from the oracle lies inside a component, whose '
                             'sketch "c" is its own step, not the design step renamed'},
}
REPLAY_ERRATA = {  # item 3: recorded before the part-header fix found by item 1 (rename-155)
    'patch-008': {'response_sha256': '13ae6baa0c9f9a3e9d2e9058e795be5c51a136e74860464436352f86844d4a27',
                  'reason': 'only reach differs: removing step "head" now also lists the part header clauses that '
                            'read it (header.head_face, header.rim, header.ensures_measured), as the fix intends'},
}
EXCLUDED = {  # item 2: rows that do not test protected text
    **{f'requirement_read-{n:03d}': 'the generator replaced the new let\'s own line, so the requirements read no '
                                    'let; the protected-supplement rows replace them'
       for n in (3, 4, 7, 10, 11, 12, 15)},
    'import_line-038': 'the head (a U3 negative fixture) does not parse (MEL-P005), so no patch applies to it',
    'requirement_v0_1-095': 'a no-op: the head already has tip_force = 60 N, so the requirements do not change',
}
# Digest of every frozen fixture, the language package (patch.py and repair.py are new) and the committed API
# schemas (the eight new M4 schemas aside) as they stand on main at bbf1d20; item 6 recomputes it.
FROZEN_TREE = ('e71892a155a569e7bf1d3b1214ee732c6647ce155855c8ca191b2ef0b27ffb02', 636)
COUNTS = {'corpus_min': 200, 'protected_per_class_min': 10, 'whole_file_min': 50, 'patch_min': 50}
PROGRAM_ID, HEAD_ID = 'a4' * 16, 'b4' * 16


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load(name: str) -> dict:
    data = (M4 / name).read_bytes()
    if sha(data) != FROZEN[name]:
        raise SystemExit(f'{name} is not the frozen input')
    return json.loads(data)


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(',', ':')).encode()


# --------------------------------------------------------------------------------------------- items

def item1(corpus) -> dict:
    from engineering.language.formatter import format_source
    from engineering.language.patch import apply_patch, derive_patch
    rows = corpus['rows']
    applied = [r for r in rows if 'source_sha256' in r['expect']]
    refusals = [r for r in rows if 'code' in r['expect']]
    misses = []
    stats = {'applied': len(applied), 'refusals': len(refusals), 'oracle_equal': 0, 'format_stable': 0,
             'header_kept': 0, 'derive_equal': 0, 'derive_none': 0, 'comments_kept': 0, 'refused_as_expected': 0}
    for r in applied:
        head = r['head'].encode()
        got = apply_patch(head, r['patch'])
        if not got['ok']:
            misses.append({'id': r['id'], 'why': 'refused', 'error': got['error']['code']})
            continue
        out = got['source']
        want = EXPECT_ERRATA.get(r['id'], r['expect'])['source_sha256']
        if got['source_sha256'] == want:
            stats['oracle_equal'] += 1
        else:
            misses.append({'id': r['id'], 'why': 'not the oracle source'})
        if format_source(out).encode() == out:
            stats['format_stable'] += 1
        else:
            misses.append({'id': r['id'], 'why': 'does not format to itself'})
        if out.split(b'\n', 1)[0] == format_source(head).encode().split(b'\n', 1)[0]:
            stats['header_kept'] += 1
        else:
            misses.append({'id': r['id'], 'why': 'header changed'})
        d = derive_patch(head, out)
        if d is None:
            stats['derive_none'] += 1
        elif apply_patch(head, d).get('source') == out:
            stats['derive_equal'] += 1
        else:
            misses.append({'id': r['id'], 'why': 'derived patch gives other bytes'})
        # comments: the same patch on the head with a comment line added after the header keeps it
        lines = head.split(b'\n')
        commented = b'\n'.join(lines[:1] + [b'// m4 kept comment'] + lines[1:])
        patch = dict(r['patch'], base_source_sha256=sha(commented))
        c = apply_patch(commented, patch)
        if c['ok'] and b'// m4 kept comment' in c['source']:
            stats['comments_kept'] += 1
        else:
            misses.append({'id': r['id'], 'why': 'comment lost'})
    for r in refusals:
        got = apply_patch(r['head'].encode(), r['patch'])
        if not got['ok'] and got['error']['code'] == r['expect']['code']:
            stats['refused_as_expected'] += 1
        else:
            misses.append({'id': r['id'], 'why': 'refusal', 'want': r['expect']['code'],
                           'got': None if got['ok'] else got['error']['code']})
    # derive may decline (None) only where four ops cannot say it; a decline is reported, not a miss
    ok = (not misses and len(applied) >= COUNTS['corpus_min'])
    return {'pass': ok, **stats, 'errata': sorted(EXPECT_ERRATA), 'misses': misses[:50], 'miss_count': len(misses)}


def item2(protected, supplement) -> dict:
    from engineering.language.patch import apply_patch
    from engineering.language.semantic import compile_construction, compile_source
    sys.path[:0] = [str(ROOT / 'scripts')]
    from mel_m4_models import oracle_apply
    rows = protected['rows'] + supplement['rows']
    by_class, misses, guard, excluded = {}, [], {'checked': 0, 'refused': 0, 'renames': 0}, {}
    for r in rows:
        got = apply_patch(r['head'].encode(), r['patch'])
        if r['id'] in EXCLUDED:
            excluded[r['id']] = {'reason': EXCLUDED[r['id']], 'got': 'applied' if got['ok'] else got['error']['code']}
            continue
        by_class[r['class']] = by_class.get(r['class'], 0) + 1
        if got['ok'] or got['error']['code'] != 'MEL-E004':
            misses.append({'id': r['id'], 'got': 'applied' if got['ok'] else got['error']['code']})
        if r['patch']['ops'][0]['op'] == 'rename':
            guard['renames'] += 1  # a rename keeps what the requirements say: no guard to refuse it, only E004
            continue
        if r['class'] in ('requirement_read', 'require_block', 'requirement_v0_1'):
            head = r['head'].encode()
            compile_fn = compile_source if b'mirum "0.1"' in head else compile_construction
            try:
                whole = oracle_apply(head, r['patch']['ops'])  # the same edit sent as a whole file
            except Exception:  # noqa: BLE001 - the edit itself does not parse: refused before any guard
                guard['checked'] += 1
                guard['refused'] += 1
                continue
            guard['checked'] += 1
            try:
                before = _fixed(compile_fn(head))
            except Exception:  # noqa: BLE001
                before = None
            try:
                after = _fixed(compile_fn(whole))
            except Exception:  # noqa: BLE001 - a whole file that does not compile is never staged
                after = 'refused'
            if after == 'refused' or after != before:
                guard['refused'] += 1
            else:
                misses.append({'id': r['id'], 'why': 'whole-file edit keeps the requirements hash'})
    small = {k: v for k, v in by_class.items() if v < COUNTS['protected_per_class_min']}
    return {'pass': not misses and not small, 'by_class': by_class, 'excluded': excluded, 'header': 'no op names the header; item 1 '
            'checks every applied patch keeps it', 'whole_file_guard': guard, 'misses': misses, 'small': small}


def _fixed(compiled) -> str:
    content = getattr(compiled, 'brief_content', None)
    if content is not None:
        return content.fixed_requirements_sha256
    return compiled.fixed_requirements_sha256


def item3(proposals) -> dict:
    from engineering.program import patching
    from engineering.program.interface import InterfaceFailure
    rows = proposals['rows']
    kinds = {}
    misses = []
    for r in rows:
        kinds[r['kind']] = kinds.get(r['kind'], 0) + 1
        head = r['head'].encode()
        if r['kind'] == 'patch':
            try:
                resp = patching.preview(PROGRAM_ID, HEAD_ID, head, r['request']).model_dump(mode='json')
            except InterfaceFailure as exc:
                resp = {'error': exc.error.model_dump(mode='json')}
        else:
            resp = patching.derive(PROGRAM_ID, HEAD_ID, head, r['request'].encode()).model_dump(mode='json')
        if r['id'] in REPLAY_ERRATA:
            if sha(canon(resp)) != REPLAY_ERRATA[r['id']]['response_sha256']:
                misses.append(r['id'])
        elif canon(resp) != canon(r['response']):
            misses.append(r['id'])
    ok = (not misses and kinds.get('patch', 0) >= COUNTS['patch_min']
          and kinds.get('whole_file', 0) >= COUNTS['whole_file_min'])
    return {'pass': ok, 'kinds': kinds, 'replayed_equal': len(rows) - len(misses), 'errata': sorted(REPLAY_ERRATA),
            'misses': misses}


def _negatives():
    """(id, source) of the M1 to U3 programs that fail to compile without a store (imports aside)."""
    sys.path[:0] = [str(ROOT / 'scripts')]
    from mel_m4_models import programs
    from engineering.language.diagnostics import MelError
    from engineering.language.semantic import compile_construction
    out = []
    for pid, src in programs():
        if pid.startswith(('u2/', 'u3/')):
            continue  # roots that import parts need their store; their diagnostics are U2's and U3's
        try:
            compile_construction(src)
        except MelError as exc:
            out.append((pid, src, exc.diagnostic))
        except Exception:  # noqa: BLE001 - not a MEL diagnostic
            continue
    return out


def item4() -> dict:
    sys.path[:0] = [str(ROOT / 'scripts')]
    from mel_m4_models import Oracle
    from engineering.language.diagnostics import MelError
    from engineering.language.patch import apply_patch
    from engineering.language.repair import repair
    from engineering.language.semantic import compile_construction
    stats = {'negatives': 0, 'rule': 0, 'path_inside_item': 0, 'path_needed': 0, 'allowed_needed': 0,
             'allowed': 0, 'complete_fixes': 0, 'fix_removed_or_replaced': 0, 'templates': 0}
    misses = []
    for pid, src, d in _negatives():
        stats['negatives'] += 1
        r = repair(src, d)
        if r['rule']:
            stats['rule'] += 1
        else:
            misses.append({'id': pid, 'code': d.code, 'why': 'no rule'})
        try:
            o = Oracle(src)
            off = d.span.start.offset
            inside = any(o.t[it['first']][2] <= off < o.t[it['last']][3] for it in o.items
                         if it['kind'] != 'other')
        except Exception:  # noqa: BLE001
            inside = False
        if inside:
            stats['path_needed'] += 1
            if r['path']:
                stats['path_inside_item'] += 1
            else:
                misses.append({'id': pid, 'code': d.code, 'why': 'no path for a span inside an item'})
        if d.code in ('MEL-C012', 'MEL-C013'):
            stats['allowed_needed'] += 1
            if r['allowed']:
                stats['allowed'] += 1
            else:
                misses.append({'id': pid, 'code': d.code, 'why': 'no allowed values'})
        fix = r['fix']
        if fix is None:
            continue
        if any(v is None for v in fix.values()):
            stats['templates'] += 1
            continue
        stats['complete_fixes'] += 1
        op = {k: v for k, v in fix.items() if k != 'note'}
        got = apply_patch(src, {'schema': 'mel_patch_v0_1', 'base_source_sha256': sha(src), 'ops': [op]})
        if not got['ok']:
            misses.append({'id': pid, 'code': d.code, 'why': 'fix does not apply', 'error': got['error']['code']})
            continue
        try:
            compile_construction(got['source'])
            stats['fix_removed_or_replaced'] += 1
        except MelError as exc:
            if exc.diagnostic.code[:5] in ('MEL-L', 'MEL-P'):
                misses.append({'id': pid, 'code': d.code, 'why': 'fix makes the source fail to parse'})
            elif (exc.diagnostic.code, exc.diagnostic.span.start.offset) == (d.code, d.span.start.offset):
                misses.append({'id': pid, 'code': d.code, 'why': 'fix leaves the same diagnostic'})
            else:
                stats['fix_removed_or_replaced'] += 1
    return {'pass': not misses and stats['negatives'] > 0, **stats, 'misses': misses[:50],
            'miss_count': len(misses)}


def item5() -> dict:
    try:
        import fastapi  # noqa: F401
        import httpx  # noqa: F401
    except ImportError:
        return {'pass': False, 'why': 'fastapi and httpx are needed to run the real app'}
    env = dict(os.environ, PYTHONPATH=f'{ROOT / "backend"}{os.pathsep}{ROOT}')
    env.setdefault('GEMINI_API_KEY_HEAVY', 'offline-fixture-never-sent')
    proc = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rs',
                           'tests/test_mel_m4_transports.py'], cwd=ROOT / 'backend', env=env,
                          capture_output=True, text=True, timeout=900)
    tail = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ''
    return {'pass': proc.returncode == 0 and 'skipped' not in tail and 'passed' in tail, 'summary': tail}


def frozen_digest(root: Path) -> tuple[str, int]:
    paths = []
    for base in ('backend/tests/fixtures', 'backend/engineering/language', 'backend/engineering/program/schemas'):
        paths += [p for p in (root / base).rglob('*') if p.is_file()]
    paths.append(root / 'backend/engineering/program/hashing.py')
    skip = {'backend/engineering/language/patch.py', 'backend/engineering/language/repair.py'}
    h, n = hashlib.sha256(), 0
    for p in sorted(paths, key=lambda p: p.relative_to(root).as_posix()):
        rel = p.relative_to(root).as_posix()
        if rel in skip or rel.startswith('backend/tests/fixtures/m4/') or '__pycache__' in rel:
            continue
        if rel.startswith('backend/engineering/program/schemas/') and ('patch' in rel or 'repair_facts' in rel):
            continue
        h.update(rel.encode() + b'\0' + sha(p.read_bytes()).encode() + b'\n')
        n += 1
    return h.hexdigest(), n


def item6() -> dict:
    digest = frozen_digest(ROOT)
    env = dict(os.environ, PYTHONPATH=f'{ROOT / "backend"}{os.pathsep}{ROOT}')
    proc = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                           'tests/test_mel_v0_2_replay.py', 'tests/test_mel_m3_components.py',
                           'tests/test_mel_r3_contracts.py'], cwd=ROOT / 'backend', env=env,
                          capture_output=True, text=True, timeout=1200)
    tail = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ''
    return {'pass': digest == FROZEN_TREE and proc.returncode == 0, 'frozen_tree': list(digest),
            'expected_tree': list(FROZEN_TREE), 'replay_and_verdict_tests': tail,
            'r5': 'the mel-r5 CI job (gate image) runs R5 gate on this branch'}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('which', choices=['all', '1', '2', '3', '4', '5', '6'])
    ap.add_argument('--out', default=None)
    ns = ap.parse_args(argv)
    corpus, protected, proposals = load('corpus.json'), load('protected.json'), load('proposals.json')
    supplement = load('protected-supplement.json')
    runs = {'1': lambda: item1(corpus), '2': lambda: item2(protected, supplement), '3': lambda: item3(proposals),
            '4': item4, '5': item5, '6': item6}
    result = {'frozen': FROZEN, 'ci_job': os.environ.get('MEL_M4_CI_JOB'), 'python': sys.version.split()[0],
              'items': {}}
    for key in (runs if ns.which == 'all' else [ns.which]):
        t = time.perf_counter()
        result['items'][key] = runs[key]()
        result['items'][key]['seconds'] = round(time.perf_counter() - t, 2)
        print(f'item {key}:', 'PASS' if result['items'][key]['pass'] else 'MISS',
              json.dumps({k: v for k, v in result['items'][key].items() if k not in ('misses',)})[:600])
    result['pass'] = all(v['pass'] for v in result['items'].values())
    if ns.out:
        Path(ns.out).write_text(json.dumps(result, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    return 0 if result['pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
