"""Run with python -I -B after verifying the archive digest externally."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from verify_r20 import read, require, sha, snapshot, trace, verify

PUBLIC = 'f828d27cb4aa9310510fb2102c3fb47de611fe1f'
PIN = '84e30d830db3df8ac894cf1469f6f8e125afbf6bcb9b13033a745df196ac1b08'


def check(root, source):
    evidence = root / 'evidence'
    verify(evidence, PIN, source)
    data = read((root / 'public-regression.json').read_bytes())
    tests = set()
    for name in ('study', 'integrated'):
        suite = read((evidence / (name + '.json')).read_bytes())
        require(sorted(suite['passed']) == sorted(data[name]['passed']) and
                suite['skipped'] == data[name]['skipped'], 'test selection')
        tests.update(data[name]['passed'])
    require(len(tests) == 891, 'test identities')
    citations = read((root / 'clause-addendum.json').read_bytes())
    ids = {r['id'] for r in read((evidence / 'clauses.json').read_bytes()) if r['disposition'] == 'NOT IMPLEMENTED'}
    for section, start, end in [(20, 6, 11), (21, 4, 5), (208, 1, 5)]:
        ids.update(f'B{section}.{n:02}' for n in range(start, end + 1))
    require(citations['source_commit'] == PUBLIC and set(citations['items']) == ids and len(ids) == 43, 'citation IDs')
    allowed = read((evidence / 'source.json').read_bytes())
    for item in citations['items'].values():
        path = item['source']
        require(path in allowed and not path.startswith('tools/handbook_audit/'), 'citation path')
        body = (source / path).read_bytes()
        require(sha(body) == item['sha256'] == allowed[path] and 1 <= item['line'] <= len(body.splitlines())
                and set(item['related_tests']) <= tests and item['acceptance'] == 'HOLD', 'citation reference')
    files = snapshot(root / 'native')
    trace(files, PUBLIC)
    require(read(files['native.json'])['run'] == 'mq13-20261219T043016610706Z', 'native run')


if __name__ == '__main__':
    check(ROOT, ROOT.parent / 'source')
    print('PASS: source bytes, recorded test selections, trace artifacts and citation references.')
    print('HOLD: engineering release. This is not solver execution or substantive clause acceptance.')
