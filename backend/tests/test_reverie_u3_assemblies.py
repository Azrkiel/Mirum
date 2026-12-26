"""Reverie 0.5 (U3): assembly units, their records, the rechecker, the spatial index and (where OCP is installed) the
build, certificate and STEP. The gate is scripts/mel_u3.py; these are the fast checks."""
from __future__ import annotations

import hashlib
import json
import sys
from fractions import Fraction
from itertools import product
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))

import mel_u3_models as M  # noqa: E402
from engineering.language.diagnostics import ReverieError  # noqa: E402
from engineering.language.units import compile_units  # noqa: E402


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _compile(case: dict):
    store = {h: s.encode() for h, s in case['store'].items()}
    return compile_units(case['root'].encode(), store.get, verify=case['verify'])


@pytest.fixture(scope='module')
def cases():
    return M.fixtures()


def test_fixture_counts(cases):
    per: dict = {}
    for c in cases:
        k = (c['construct'], c['expect'] == 'ok')
        per[k] = per.get(k, 0) + 1
    assert len(per) == 10 and all(v >= 10 for v in per.values())


def test_every_fixture_at_its_code(cases):
    for c in cases:
        if c['expect'] == 'ok':
            g = _compile(c)
            assert g.units[g.root].compiled.unit_kind == 'assembly', c['id']
        else:
            with pytest.raises(ReverieError) as err:
                _compile(c)
            assert err.value.diagnostic.code == c['expect'], (c['id'], err.value.diagnostic)
            assert err.value.diagnostic.span.start.line >= 1


def test_rechecker_agrees_on_positives(cases):
    import mirum_recheck
    from engineering.program.source_map import source_map
    for c in cases:
        if c['expect'] != 'ok':
            continue
        g = _compile(c)
        store = {h: s.encode() for h, s in c['store'].items()}
        sources = {**store, g.root: c['root'].encode()}
        res = mirum_recheck.recheck_units({h: source_map(sources[h]) for h in g.units}, g.root,
                                          ir_bytes={h: u.compiled.ir_bytes for h, u in g.units.items()},
                                          sources=sources)
        assert all(r['agree'] for r in res.values()), (c['id'], [r['differences'] for r in res.values()])


def test_orientation_numbers_agree_with_the_rechecker():
    from engineering.language.assembly import ORIENTATIONS
    from mirum_recheck.sweep import ORIENT
    assert [tuple(map(tuple, m)) for m in ORIENTATIONS] == [tuple(map(tuple, m)) for m in ORIENT]
    assert ORIENT[0] == ((1, 0, 0), (0, 1, 0), (0, 0, 1)) and len(set(ORIENT)) == 24


def test_arrays_are_not_expanded():
    root, store = M.bolt_field()
    g = compile_units(root, store.get)
    rec = g.units[g.root].compiled.record
    assert rec['leaves'] == 1_000_000 and len(rec['arrays']) == 1
    assert len(json.dumps(rec)) < 2000


def test_interface_ignores_child_content():
    """A one-step edit of a part that keeps its interface leaves the assembly's interface hash unchanged."""
    a = M.small_block('p', 5, 6, 7)
    b = M.small_block('p', 5, 9, 7)
    src = lambda p: M.asm('x', [('part', 'p', p)], '  place q = p;\n')  # noqa: E731
    ga = compile_units(src(a), {sha(a): a}.get)
    gb = compile_units(src(b), {sha(b): b}.get)
    assert ga.units[sha(a)].compiled.interface_sha256 == gb.units[sha(b)].compiled.interface_sha256
    assert ga.units[ga.root].compiled.interface_sha256 == gb.units[gb.root].compiled.interface_sha256


def _boxed(root, boxes):
    from engineering.program import assembly_tree as T
    for p in T.parts_of(root).values():
        p.box = boxes[p.content_sha256]


def test_index_equals_all_pairs_and_the_rechecker_sweep():
    """Scattered places in sub-assemblies, a grid and a ring of 30 degree steps (not exact): the index's pairs
    equal every pair tested, and the rechecker's own sweep finds the same pose classes."""
    import mirum_recheck.sweep as RS
    from engineering.program import assembly_tree as T
    from engineering.program import spatial as S
    smp = M.samples(count=1, placements=500)[0]
    store = {h: s.encode() for h, s in smp['store'].items()}
    g = compile_units(smp['root'].encode(), store.get)
    root, _ = T.load(g)
    boxes = {}
    for h in T.parts_of(root):  # stand-in boxes from the part's name: the index is tested, not the kernel
        boxes[h] = (-3.0, -3.0, 0.0, 3.0, 3.0, 13.0) if b'part bolt' in store[h] else \
            (0.0, 0.0, 0.0, 100.0, 100.0, 8.0) if b'part plate' in store[h] else \
            (0.0, 0.0, 0.0, 5.0, 5.0, 5.0) if b'part cube' in store[h] else (-1.5, -1.5, 0.0, 1.5, 1.5, 8.0)
    _boxed(root, boxes)
    index = S.Index(root)
    names = S.placement_nodes(index, root)
    top = S.Search(index).node(root, T.IDENTITY, ())
    records = {h: u.compiled.record for h, u in g.units.items() if u.compiled.unit_kind == 'assembly'}
    for check in g.units[g.root].compiled.record['checks']:
        found = S.find(index, top, check, names, explicit=True)
        brute = S.brute_force(index, top, check, names)
        assert sorted(found.explicit) == sorted(brute), check['text']
        mine = RS.candidates(records, g.root, check, boxes)
        theirs = {json.dumps(RS.pose_json(k), sort_keys=True): c['count'] for k, c in found.classes.items()}
        assert mine['pairs'] == found.pairs and mine['classes'] == theirs, check['text']


def test_lattice_counts_on_a_large_grid():
    from engineering.program import assembly_tree as T
    from engineering.program import spatial as S
    root_src, store = M.bolt_field(1000)
    g = compile_units(root_src, store.get)
    root, _ = T.load(g)
    _boxed(root, {h: (-3.0, -3.0, 0.0, 3.0, 3.0, 13.0) for h in store})
    index = S.Index(root)
    found = S.find(index, S.Search(index).node(root, T.IDENTITY, ()),
                   g.units[g.root].compiled.record['checks'][0], S.placement_nodes(index, root))
    # neighbours within 4 mm + pad of a 6 mm head on a 10 mm pitch: the 4 orthogonal and diagonal offsets
    n = 1000
    assert found.pairs == 2 * n * (n - 1) + 2 * (n - 1) * (n - 1) and len(found.classes) == 4


def test_pose_classes_use_exact_relative_transforms():
    from engineering.program.spatial import pose_of
    from engineering.program.assembly_tree import IDENTITY, rotation
    t = (rotation('Z', 90), (Fraction(10), Fraction(0), Fraction(0)))
    u = (rotation('Z', 90), (Fraction(30), Fraction(0), Fraction(0)))
    k1 = pose_of('a', IDENTITY, 'a', t)
    k2 = pose_of('a', (IDENTITY[0], (Fraction(20), Fraction(0), Fraction(0))), 'a', u)
    assert k1 == k2
    assert pose_of('a', IDENTITY, 'a', (rotation('Z', 30), (0.0, 0.0, 0.0))) is None


def test_rechecker_imports_only_the_standard_library():
    import ast
    for f in (ROOT / 'backend' / 'mirum_recheck').glob('*.py'):
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                assert node.module.split('.')[0] in sys.stdlib_module_names, (f.name, node.module)
            if isinstance(node, ast.Import):
                for a in node.names:
                    assert a.name.split('.')[0] in sys.stdlib_module_names, (f.name, a.name)




def _have_ocp() -> bool:
    try:
        import OCP  # noqa: F401
    except ImportError:
        return False
    return True


@pytest.mark.skipif(not _have_ocp(), reason='needs OCP (the gate image)')
def test_certify_and_reread_a_small_assembly(tmp_path):
    import mirum_recheck
    from engineering.program import assembly_build as B
    from engineering.program.source_map import source_map
    case = next(c for c in M.fixtures() if c['id'] == 'array.pos.7')
    g = _compile(case)
    store = {h: s.encode() for h, s in case['store'].items()}
    sources = {**store, g.root: case['root'].encode()}
    out = B.certify(g, sources, tmp_path)
    assert out['part_builds'] == 2 and out['part_certificates'] == 2
    m = out['measurements'][g.root]
    assert m['step']['matches'] and m['step']['reread_instances'] == 17 and m['step']['brep']['solids'] == 17
    states = {c['text']: c['state'] for c in out['certificates'][g.root]['checks']}
    assert states == {'check clearance(g) >= 10 mm;': 'passed', 'check clearance(g, base) >= 0 mm;': 'passed'}
    res = mirum_recheck.recheck_units({h: source_map(sources[h]) for h in g.units}, g.root,
                                      ir_bytes={h: u.compiled.ir_bytes for h, u in g.units.items()},
                                      certificates=out['certificates'], measurements=out['measurements'],
                                      sources=sources)
    assert all(r['agree'] for r in res.values())


@pytest.mark.skipif(not _have_ocp(), reason='needs OCP (the gate image)')
def test_the_step_file_can_call_parts_by_name(tmp_path):
    """Only what things are called differs: the same parts are in the same places."""
    from engineering.program import assembly_build as B
    case = next(c for c in M.fixtures() if c['id'] == 'array.pos.7')
    g = _compile(case)
    names = {h: f'design_{k}' for k, h in enumerate(g.units)}
    plain = B.run(g, step_path=tmp_path / 'plain.step')['step']
    named = B.run(g, step_path=tmp_path / 'named.step', names=names)['step']
    assert named['matches'] and named['brep']['solids'] == plain['brep']['solids'] == 17
    text = (tmp_path / 'named.step').read_text()
    assert all(f"PRODUCT('{n}'" in text for n in names.values()) and "PRODUCT('part " not in text
    assert "PRODUCT('design_" not in (tmp_path / 'plain.step').read_text()
    with pytest.raises(ValueError, match='same name'):
        B.run(g, step_path=tmp_path / 'twice.step', names={h: 'one' for h in g.units})


def test_grid_element_offsets_cover_every_neighbour():
    """The lattice's offset bound keeps every offset whose moved box meets the box."""
    from engineering.program.spatial import _offset_bounds
    rows = [(Fraction(10), Fraction(0), Fraction(0)), (Fraction(3), Fraction(10), Fraction(0))]
    ext = [6 + 4 + 1e-6, 6 + 4 + 1e-6, 13 + 4 + 1e-6]
    bounds = _offset_bounds(rows, ext, (50, 50))
    for o in product(range(-6, 7), repeat=2):
        off = [o[0] * 10 + o[1] * 3, o[1] * 10, 0]
        if all(abs(off[c]) < ext[c] for c in range(3)):
            assert abs(o[0]) <= bounds[0] and abs(o[1]) <= bounds[1], o
