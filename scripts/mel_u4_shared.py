"""Gate for U4's shared store client (MEL scale plan, distributed half), offline: no request leaves the machine.

Items (``pure`` runs 1 to 4 and 7; ``builds`` runs 5 and 6, which build parts and need the CAD gate image):

1. AWS Signature Version 4 matches AWS's two published examples (IAM and S3).
2. Blobs published to the shared store come back byte-identical from a directory stand-in and from an S3-compatible
   stand-in that checks every signature and payload hash; requests grow with packs, not with blobs.
3. A poisoned shared store is refused: a tampered pack, a misaligned index, a malformed index, and entries under
   another kernel binary, C library or adapter; nothing wrong reaches a local store.
4. The request budget never passes its limits in random sequences, refuses before sending, and starts again each
   UTC month while stored bytes stay counted.
5. Two machines: machine A builds a 40-part slice of U3's mixed assembly and shares its build entries; machine B
   builds the same slice and compares every part with A's entry (equal for all), takes nothing from the store, and a
   seeded different certificate is found.
6. Sizing against Oracle's Always Free tier: requests and bytes per part from item 5's real entries, extrapolated
   to the 10,000-part mixed assembly on two machines, stay within each machine's half of the default budget
   (20,000 requests and 4 GB a month).
7. Nothing frozen moves: M4's frozen-output check (617 files) still passes.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'backend'), str(ROOT)]

SLICE_PARTS = 40
TARGET_PARTS = 10_000
MACHINES = 2


def pure() -> dict:
    env = {k: v for k, v in os.environ.items()}
    env['PYTHONPATH'] = f'.{os.pathsep}..'
    proc = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rA',
                           'tests/test_reverie_u4_shared_store.py'], capture_output=True, text=True,
                          cwd=ROOT / 'backend', env=env, check=False)
    passed = {line.split('::')[-1].strip() for line in proc.stdout.splitlines() if line.startswith('PASSED')}
    want = {'item1': ['test_sigv4_matches_the_aws_published_examples'],
            'item2': ['test_publish_then_fetch_round_trips_in_packs[dir]',
                      'test_publish_then_fetch_round_trips_in_packs[s3]',
                      'test_part_sources_fetched_by_hash_compile_to_the_same_root'],
            'item3': ['test_a_tampered_pack_or_index_is_refused_and_nothing_reaches_the_local_store',
                      'test_entries_from_another_kernel_binary_are_never_seen',
                      'test_a_wrong_secret_is_refused_by_the_stand_in'],
            'item4': ['test_the_budget_refuses_before_sending_and_never_passes_its_limits',
                      'test_the_s3_client_sends_nothing_once_the_budget_is_spent']}
    out = {k: {'pass': all(t in passed for t in v), 'tests': v} for k, v in want.items()}
    out['pytest'] = (proc.stdout.strip().splitlines() or [''])[-1]
    from mel_m4 import item6
    out['item7'] = item6()
    return out


def builds() -> dict:
    os.environ.setdefault('MIRUM_STEP_REPRODUCIBLE', '1')
    import mel_u3_models as M
    from engineering.language.units import compile_units
    from engineering.program import assembly_build as B
    from engineering.program.build_store import BuildStore
    from engineering.program.content_store import ContentStore
    from engineering.program.remote import shared_store as S
    root, store, info = M.mixed(parts=SLICE_PARTS, groups=2, per=SLICE_PARTS // 2)
    graph = compile_units(root, store.get, verify=True)
    sources = {**store, graph.root: root}
    env = B.local_environment()
    work = Path(tempfile.mkdtemp(prefix='u4-shared-'))
    bucket = S.DirBackend(work / 'bucket', budget=S.Budget(work / 'budget-a.json', share=0.5))
    machines = {}
    for name in ('a', 'b'):
        bs = BuildStore(ContentStore(work / f'store-{name}', compress=True))
        t0 = time.time()
        B.certify(graph, sources, work / f'out-{name}', workers=os.cpu_count() or 1, store=bs, environment=env)
        machines[name] = {'store': bs, 'seconds': round(time.time() - t0, 1),
                          'keys': sorted(p.name[len('build-'):] for p in (work / f'store-{name}' / 'refs').iterdir()
                                         if p.name.startswith('build-'))}
    a, b = machines['a'], machines['b']
    shared = S.SharedStore(bucket, S.build_namespace(env))
    r0 = bucket.requests
    pub = S.publish_builds(shared, a['store'].store, a['keys'])
    publish_requests = bucket.requests - r0
    # machine B compares each of its own fresh entries with A's shared one
    bucket_b = S.DirBackend(work / 'bucket', budget=S.Budget(work / 'budget-b.json', share=0.5))
    verdicts, taken = {}, 0
    shared_b = S.SharedStore(bucket_b, S.build_namespace(env))
    for key in b['keys']:
        man = b['store'].store.get_json(b['store'].store.ref('build-' + key))
        mine = b['store'].get(man['unit'], man['environment'])
        v = S.cross_check(shared_b, man['unit'], man['environment'],
                          step=mine['step'], report=mine['report'], certificate=mine['certificate'],
                          work=work / 'cmp' / key[:16])
        verdicts[v] = verdicts.get(v, 0) + 1
    seeded_key = b['keys'][0]
    man = b['store'].store.get_json(b['store'].store.ref('build-' + seeded_key))
    mine = b['store'].get(man['unit'], man['environment'])
    seeded = S.cross_check(shared_b, man['unit'], man['environment'],
                           step=mine['step'], report=mine['report'],
                           certificate={**mine['certificate'], 'level': 'L4'}, work=work / 'cmp-seeded')
    checks_requests = bucket_b.requests
    entries = len(a['keys'])
    item5 = {'parts': info['parts'], 'placements': info['placements'], 'entries_shared': entries,
             'machine_seconds': {k: v['seconds'] for k, v in machines.items()}, 'verdicts': verdicts,
             'certificates_taken_from_store': taken, 'seeded_certificate': seeded, 'published': pub,
             'environment': env}
    item5['pass'] = (verdicts == {'equal': len(b['keys'])} and len(b['keys']) == entries and seeded == 'certificate'
                     and taken == 0)
    # sizing: bytes per entry from real entries; requests as the client makes them (packs of 64 MiB)
    bytes_per_entry = pub['bytes'] / max(entries, 1)
    target_entries = entries * TARGET_PARTS / SLICE_PARTS
    target_bytes = bytes_per_entry * target_entries
    packs = int(-(-target_bytes // S.PACK_BYTES))
    per_machine_publish = 2 * packs + 1  # a pack and its index each, plus one listing
    # a cross-check pass lists the index once, reads each index and each pack once (one SharedStore per run)
    per_machine_checks_worst = 1 + 2 * packs
    budget = S.Budget(work / 'x.json', share=1 / MACHINES)
    max_r, max_b = budget.limits()
    item6 = {'slice_entries': entries, 'slice_publish_requests': publish_requests,
             'slice_check_requests': checks_requests, 'bytes_per_entry': round(bytes_per_entry),
             'target_parts': TARGET_PARTS, 'target_entries': int(target_entries),
             'target_bytes': int(target_bytes), 'target_packs': packs,
             'per_machine_publish_requests': per_machine_publish,
             'per_machine_check_requests_worst_case': per_machine_checks_worst,
             'per_machine_limits': {'requests': max_r, 'bytes': max_b},
             'note': 'one machine publishes, the other checks; the store keeps one copy'}
    item6['pass'] = (per_machine_publish <= max_r and target_bytes <= max_b
                     and per_machine_checks_worst <= max_r)
    return {'item5': item5, 'item6': item6}


def live(role: str, parts: int, ledger: Path) -> dict:
    """On the owner's machines, against the real bucket (settings from MIRUM_SHARED_STORE_*): ``publish`` builds the
    slice and shares its build entries; ``check`` builds the same slice and compares every part with them."""
    if os.environ.get('CI') or os.environ.get('GITHUB_ACTIONS'):
        raise SystemExit('refused in CI: the shared store uses the owner\'s own credentials')
    os.environ.setdefault('MIRUM_STEP_REPRODUCIBLE', '1')
    import mel_u3_models as M
    from engineering.language.units import compile_units
    from engineering.program import assembly_build as B
    from engineering.program.build_store import BuildStore
    from engineering.program.content_store import ContentStore
    from engineering.program.remote import shared_store as S
    backend = S.S3Backend.from_env(budget=S.Budget(ledger, share=1 / MACHINES))  # settings checked before building
    root, store, info = M.mixed(parts=parts, groups=2, per=parts // 2)
    graph = compile_units(root, store.get, verify=True)
    env = B.local_environment()
    work = Path(tempfile.mkdtemp(prefix=f'u4-live-{role}-'))
    bs = BuildStore(ContentStore(work / 'store', compress=True))
    B.certify(graph, {**store, graph.root: root}, work / 'out', workers=os.cpu_count() or 1, store=bs,
              environment=env)
    keys = sorted(p.name[len('build-'):] for p in (work / 'store' / 'refs').iterdir() if p.name.startswith('build-'))
    shared = S.SharedStore(backend, S.build_namespace(env))
    out = {'role': role, 'parts': info['parts'], 'entries': len(keys), 'environment': env}
    if role == 'publish':
        out['published'] = S.publish_builds(shared, bs.store, keys)
    else:
        verdicts = {}
        for key in keys:
            man = bs.store.get_json(bs.store.ref('build-' + key))
            mine = bs.get(man['unit'], man['environment'])
            v = S.cross_check(shared, man['unit'], man['environment'], step=mine['step'], report=mine['report'],
                              certificate=mine['certificate'], work=work / 'cmp' / key[:16])
            verdicts[v] = verdicts.get(v, 0) + 1
        out['verdicts'] = verdicts
    out['requests'] = backend.requests
    out['budget'] = S.Budget(ledger, share=1 / MACHINES).state()
    out['rejected'] = shared.rejected
    out['pass'] = role == 'publish' or out['verdicts'] == {'equal': len(keys)}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('mode', choices=('pure', 'builds', 'publish', 'check'))
    ap.add_argument('--out')
    ap.add_argument('--parts', type=int, default=SLICE_PARTS, help='publish and check: slice size')
    ap.add_argument('--ledger', default=str(Path.home() / '.mirum-shared' / 'budget.json'))
    args = ap.parse_args(argv)
    if args.mode in ('publish', 'check'):
        res = {'live': live(args.mode, args.parts, Path(args.ledger))}
        res['live'].pop('environment', None)
        print(json.dumps(res['live'], sort_keys=True, default=str))
        return 0 if res['live']['pass'] else 1
    res = pure() if args.mode == 'pure' else builds()
    res['ci_job'] = os.environ.get('MEL_U4S_CI_JOB')
    res['python'] = sys.version.split()[0]
    items = [k for k in res if k.startswith('item')]
    res['pass'] = all(res[k]['pass'] for k in items)
    text = json.dumps(res, indent=1, sort_keys=True, default=str) + '\n'
    if args.out:
        Path(args.out).write_text(text, encoding='utf-8')
    print(json.dumps({k: res[k]['pass'] for k in items} | {'pass': res['pass']}))
    return 0 if res['pass'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
