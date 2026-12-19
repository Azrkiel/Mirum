"""Offline R20 evidence checks. Supply the SHA256SUMS digest independently."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re


COMMIT = '2247025ecaad5ee5828ddba7ffed638d8b17a88e'
LOCK = '9ecfa306a0a1a357abb6f1eda222d8870d9de972095b4afa970f0f805ee09f02'
IMAGE = 'sha256:976669ddd8ade41cf3ed1213704470597149684928a50ed52c99a87c49a07171'
DIFF = 'c58b726140d897538280dfd357a63e0d682bbf8eec86e03fd9374a383e4890fe'
SLOTS = ['01-baseline', '02-weak', '03-stock-repair', '04-borderline',
         '05-lower-interior', '06-disabled-restart']
DEPTHS = [8, 6, 7.25, 6.56162, 6.25]
GRADES = ['pass', 'fail', 'pass', 'inconclusive', 'fail']


def require(ok, label):
    if not ok:
        raise ValueError(label)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    return sha(path.read_bytes())


def safe(path):
    require(not path.is_symlink() and not (getattr(path.lstat(), 'st_file_attributes', 0) & 0x400), 'unsafe entry')


def snapshot(root):
    safe(root)
    result = {}
    for path in root.iterdir():
        safe(path)
        require(path.is_file() and re.fullmatch(r'[a-zA-Z0-9_.-]+', path.name), 'unsafe entry')
        result[path.name] = path.read_bytes()
    return result


def manifest(root):
    return sums_for(snapshot(root))


def sums_for(files):
    lines = []
    for name, data in sorted(files.items()):
        if name != 'SHA256SUMS':
            lines.append(f'{sha(data)}  {name}\n')
    return ''.join(lines).encode()


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), 'duplicate key')
    return result


def read(data):
    return json.loads(data, object_pairs_hook=unique, parse_constant=lambda v: require(False, v))


def trace(files, expected_commit=COMMIT):
    run = read(files['native.json'])
    require(run['commit'] == expected_commit and run['image'] == IMAGE and type(run['exit']) is int and run['exit'] == 0
            and run['oom'] is False and run['status'] == 'passed', 'native runtime')
    slots = run['slots']
    require([s['slot'] for s in slots] == SLOTS and len({s['revision'] for s in slots}) == 6, 'schedule')
    require(all(re.fullmatch('[0-9a-f]{32}', s['revision']) for s in slots), 'revision')
    require(len({s['attempt'] for s in slots[:5]}) == 5, 'attempt')
    head = accepted = None
    for i, slot in enumerate(slots):
        key = slot['slot']
        require(slot['lock'] == LOCK, 'execution lock')
        require(slot['status'] == 'passed' and slot['parent'] == head, 'parent chain')
        if i < 5:
            receipt = read(files[key + '.receipt.json'])
            seal = receipt.pop('receipt_sha256')
            require(seal == slot['receipt'] == sha(json.dumps(receipt, sort_keys=True,
                    separators=(',', ':'), allow_nan=False).encode()), 'receipt digest')
            step = sha(files[key + '.candidate.step'])
            require(step == slot['step'] == receipt['binding']['step_sha256'], 'candidate STEP')
            archive = files[key + '.manifest.json']
            sealed = read(archive)
            require(sha(archive) == slot['archive'] and sealed['location'] == slot['attempt'], 'archive')
            entries = {entry['path']: entry for entry in sealed['files']}
            require(len(entries) == len(sealed['files']), 'archive duplicates')
            for name in ('candidate.step', 'receipt.json'):
                path = files[key + '.' + name]
                require(entries[name]['sha256'] == sha(path) and entries[name]['bytes'] == len(path),
                        'sealed file')
            require(receipt['geometry']['dimensions_mm'] == [100, 20, DEPTHS[i]] and
                    slot['depth'] == DEPTHS[i], 'geometry record')
            m = receipt['measurement']
            lo, hi = m['displacement_interval_mm']
            x = m['displacement_mm']
            require(m['limit_mm'] == 0.5 and 0 < lo <= x <= hi and math.isfinite(hi)
                    and math.isclose(m['signed_margin_mm'], 0.5 - x), 'measurement')
            verdict = 'pass' if hi < 0.5 else 'fail' if lo > 0.5 else 'inconclusive'
            require(verdict == GRADES[i] == slot['grade'] == m['status'] == receipt['status'], 'verdict')
            require(slot['state'] == ('published' if verdict == 'pass' else 'withheld'), 'publication')
            if verdict == 'pass':
                head, accepted = slot['revision'], step
        else:
            require(slot['journal_unchanged'] is True and slot['runtime_missing'] is True, 'restart')
        require(sha(files[key + '.accepted.step']) == accepted, 'accepted head')
        if i >= 2:
            retained = files[key + '.retained-' + slots[0]['revision'] + '.step']
            require(sha(retained) == slots[0]['step'], 'retained head')


def verify(root, pin, repo=None):
    files = snapshot(root)
    sums = files['SHA256SUMS']
    require(sha(sums) == pin, 'manifest pin')
    require(sums == sums_for(files), 'package contents')
    source = read(files['source.json'])
    require(len(source) == 1661 and all(re.fullmatch('[a-f0-9]{64}', h) for h in source.values()), 'source')
    if repo:
        expected = {n: h for n, h in source.items() if not n.startswith('tools/handbook_audit/')}
        actual = {}
        safe(repo)
        for p in repo.rglob('*'):
            safe(p)
            if p.is_file():
                actual[p.relative_to(repo).as_posix()] = digest(p)
        require(len(expected) == 1648 and actual == expected, 'public source bytes')
    review = read(files['review.json'])
    v = review['verdict']
    require(review['commit'] == COMMIT and review['diff_sha256'] == DIFF and v['passed'] is True
            and v['logic_errors'] == [] and v['security_concerns'] == [], 'review')
    for name, count in [('study', 76), ('integrated', 815), ('audit', 45)]:
        tests = read(files[name + '.json'])
        require(len(tests['passed']) == len(set(tests['passed'])) == count, name)
        require(tests['skipped'] == (['test_mq13_native_http_trace'] if name == 'integrated' else []), name)
    rows = read(files['clauses.json'])
    require(len(rows) == len({r['id'] for r in rows}) == 2012 and
            all(r['verified_source_commit'] in ('', COMMIT) for r in rows), 'clauses')
    expected = {r['id'] for r in rows if r['predicate_kind'] == 'archived_recorded_data'}
    controls = read(files['controls.json'])
    require(len(controls) == len(expected) == 44 and {c['id'] for c in controls} == expected, 'controls')
    for c in controls:
        require(type(c['exit']) is int and c['exit'] == 0 and c['match'] is True and c['record']['atom'] == c['id']
                and c['record']['source_commit'] == COMMIT, 'controls')
    trace(files)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pin')
    parser.add_argument('evidence', type=Path)
    parser.add_argument('--source', type=Path, help='clean extracted public source, without .git')
    args = parser.parse_args()
    verify(args.evidence, args.pin, args.source)
    print('PASS: pinned R20 records and artifact consistency; public source bytes checked:', bool(args.source))
    print('HOLD: engineering release. No solver rerun, physical validation or human approval implied.')
