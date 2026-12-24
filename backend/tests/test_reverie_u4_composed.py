"""Reverie scale U4.1 and U4.4 (local half): parallel part builds give the one-process outputs byte for byte, and the
composed recheck rechecks only an edited part and its ancestor assemblies."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))


def _have_ocp() -> bool:
    try:
        import OCP  # noqa: F401
        return True
    except ImportError:
        return False


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _model():
    import mel_u3_models as M
    return M.mixed(parts=4, groups=2, per=2)


def _edit(root: bytes, store: dict) -> tuple[bytes, dict, str]:
    """Change the depth of the first part (its sketch only, so its interface holds) and re-pin every unit above
    it by its new hash. Returns (root, store, the new part's hash)."""
    store = dict(store)
    part = next(s for s in store.values() if b'part p0\n' in s)
    new = re.sub(rb'"dv", (\d+) mm', lambda m: b'"dv", ' + str(int(m.group(1)) + 1).encode() + b' mm', part, 1)
    assert new != part
    old_h, new_h = sha(part), sha(new)
    del store[old_h]
    store[new_h] = new
    for h, s in list(store.items()):
        if old_h.encode() in s:
            s2 = s.replace(old_h.encode(), new_h.encode())
            del store[h]
            store[sha(s2)] = s2
            root = root.replace(h.encode(), sha(s2).encode())
    return root, store, new_h


def _certify(root, store, out_dir, workers=1):
    from engineering.language.units import compile_units
    from engineering.program import assembly_build as B
    graph = compile_units(root, store.get, verify=True)
    sources = {**store, graph.root: root}
    return graph, sources, B.certify(graph, sources, out_dir, workers=workers)


def _recheck(graph, sources, out, memo, counts):
    import mirum_recheck
    from engineering.program.source_map import source_map
    maps = {h: source_map(sources[h]) for h in graph.units}
    irb = {h: u.compiled.ir_bytes for h, u in graph.units.items()}
    return mirum_recheck.recheck_units(maps, graph.root, ir_bytes=irb, certificates=out['certificates'],
                                       measurements=out['measurements'], sources=sources, memo=memo, counts=counts)


@pytest.mark.skipif(not _have_ocp(), reason='needs OCP (the gate image)')
def test_parallel_matches_one_process(tmp_path, monkeypatch):
    monkeypatch.setenv('MIRUM_STEP_REPRODUCIBLE', '1')
    root, store, _ = _model()
    digests = []
    for w in (1, 3):
        d = tmp_path / f'w{w}'
        _, _, out = _certify(root, store, d, workers=w)
        digests.append((sha(json.dumps(out['certificates'], sort_keys=True).encode()),
                        sha((d / 'model.step').read_bytes()),
                        sorted(sha(p.read_bytes()) for p in d.glob('part-*/model.step'))))
    assert digests[0] == digests[1]


@pytest.mark.skipif(not _have_ocp(), reason='needs OCP (the gate image)')
def test_composed_recheck_touches_edited_part_and_ancestors(tmp_path, monkeypatch):
    monkeypatch.setenv('MIRUM_STEP_REPRODUCIBLE', '1')  # a part's certificate cites its STEP's hash
    root, store, _ = _model()
    memo: dict = {}
    graph, sources, out = _certify(root, store, tmp_path / 'a')
    first: dict = {}
    res = _recheck(graph, sources, out, memo, first)
    assert all(r.get('agree') for r in res.values())
    assert sorted(first['rechecked']) == sorted(graph.units) and 'carried' not in first
    again: dict = {}
    import copy
    timed = copy.deepcopy(out)
    for m in timed['measurements'].values():  # another run of the same build: only its wall-clock times differ
        if 'seconds' in m:
            m['seconds'] = {k: v + 1.0 for k, v in m['seconds'].items()}
    _recheck(graph, sources, timed, memo, again)
    assert sorted(again['carried']) == sorted(graph.units) and 'rechecked' not in again
    root2, store2, part = _edit(root, store)
    graph2, sources2, out2 = _certify(root2, store2, tmp_path / 'b')
    after: dict = {}
    res2 = _recheck(graph2, sources2, out2, memo, after)
    assert all(r.get('agree') for r in res2.values())
    changed = set(graph2.units) - set(graph.units)
    assert part in changed and graph2.root in changed and len(changed) == 3  # the part, its group, the root
    assert sorted(after['rechecked']) == sorted(changed)
    assert sorted(after['carried']) == sorted(set(graph2.units) - changed)
