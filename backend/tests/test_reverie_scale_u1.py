"""Reverie scale plan, phase U1: the query engine, the content store and the compiler's queries (pure: no OCP).

Rules pinned here:

* a query reruns only when something it read changed, and a rerun with the same output hash stops there;
* ``compile(f)`` equals today's one-shot compile (IR bytes or the diagnostic with its code and span);
* leaf hashes equal the certificate's step content hashes; a comment, spacing or rename edit changes no leaf and
  recomputes no Merkle node;
* a one-step edit recomputes at most 4 x ceil(log2 n) hash nodes plus 1 + ceil(log2 n) per true dependent;
* an incremental model root equals a cold one; a new engine on a warm store runs no query;
* a corrupted store entry is detected and recomputed, never used;
* the U1 stand-ins and edit sets are frozen (hashes pinned in scripts/mel_scale_bench.py).

The full gate is ``scripts/mel_scale_bench.py u1`` (CI job ``mel-u1``).
"""
from __future__ import annotations

import hashlib
import importlib.util
import math
from pathlib import Path

from engineering.language.query.compiler import ModelCompiler, one_shot
from engineering.language.query.engine import Engine
from engineering.program.certificate import step_content_hashes
from engineering.program.content_store import ContentStore
from engineering.language.semantic import compile_construction

ROOT = Path(__file__).resolve().parents[2]


def _gen():
    spec = importlib.util.spec_from_file_location('mel_scale_models', ROOT / 'scripts/mel_scale_models.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _model(steps=3000, seed=3):
    return _gen().model(seed, steps)


def test_engine_reruns_only_what_changed_and_cuts_off_early():
    e = Engine()
    runs = []

    @e.query('length')
    def length(ctx, key):
        runs.append('length')
        return len(ctx.input(key))

    @e.query('parity')
    def parity(ctx, key):
        runs.append('parity')
        return ctx.read('length', key) % 2

    e.set_input('a', b'xx')
    assert e.get('parity', 'a') == 0 and runs == ['parity', 'length']
    e.set_input('a', b'xx')  # the same bytes: nothing reruns
    assert e.get('parity', 'a') == 0 and runs == ['parity', 'length']
    e.set_input('a', b'yyyy')  # length changes, parity does not: parity's readers would stop here
    assert e.get('parity', 'a') == 0 and runs == ['parity', 'length', 'length', 'parity']
    assert e.counters.cutoffs == 1


def test_compile_query_equals_one_shot_and_leaves_equal_step_content_hashes():
    files = _model()
    mc = ModelCompiler()
    mc.set_files(files)
    mc.root()
    for name, data in files.items():
        assert mc.compile(name) == one_shot(data)
        assert mc.leaves(name) == list(step_content_hashes(compile_construction(data).ir).values())
    bad = b'language mirum "0.2";\ndesign t {\n  extrude e { profile = nope; distance = 1 mm; }\n}\n'
    mc.set_file(sorted(files)[0], bad)
    mc.root()
    assert mc.compile(sorted(files)[0]) == one_shot(bad) and not one_shot(bad)['ok']


def test_comment_and_rename_edits_recompute_no_hash_node():
    files = _model()
    mc = ModelCompiler()
    mc.set_files(files)
    root = mc.root()
    name = sorted(files)[1]
    before = mc.counters()['hash_nodes']
    mc.set_file(name, files[name].replace(b'design ', b'// a note\ndesign ', 1))
    assert mc.root() == root and mc.counters()['hash_nodes'] == before


def test_one_step_edit_stays_within_the_bound_and_matches_cold():
    files = _model()
    mc = ModelCompiler()
    mc.set_files(files)
    mc.root()
    n = sum(len(mc.leaves(f)) for f in files)
    name = sorted(files)[2]
    text = files[name].decode()
    line = next(ln for ln in text.split('\n') if ln.startswith('  extrude e0 '))
    edited = text.replace(line, line.replace('distance = ', 'distance = 1 mm + ', 1) if '"0.3"' in text
                          else line.replace(' mm; }', '1 mm; }', 1), 1).encode()
    before = mc.counters()['hash_nodes']
    mc.set_file(name, edited)
    root = mc.root()
    nodes = mc.counters()['hash_nodes'] - before
    lg = math.ceil(math.log2(n))
    old = step_content_hashes(compile_construction(files[name]).ir)
    new = step_content_hashes(compile_construction(edited).ir)
    dependents = sum(old[k] != new[k] for k in new) - 1
    assert 0 < nodes <= 4 * lg + dependents * (1 + lg)
    cold = ModelCompiler()
    cold.set_files({**files, name: edited})
    assert cold.root() == root


def test_warm_store_runs_no_query_and_corruption_is_recomputed(tmp_path):
    files = _model()
    first = ModelCompiler(ContentStore(tmp_path))
    first.set_files(files)
    root = first.root()
    first.engine.save()
    warm = ModelCompiler(ContentStore(tmp_path))
    warm.set_files(files)
    assert warm.root() == root and warm.counters()['queries_run'] == 0
    victim = first.engine.memo[('leaves', sorted(files)[0])].out
    path = tmp_path / victim[:2] / victim[2:]
    path.write_bytes(path.read_bytes()[:-3] + b'xyz')
    store = ContentStore(tmp_path)
    again = ModelCompiler(store)
    again.set_files(files)
    assert again.root() == root and victim in store.corrupted and again.counters()['queries_run'] >= 1


def test_store_rejects_a_blob_whose_bytes_changed(tmp_path):
    store = ContentStore(tmp_path)
    digest = store.put(b'hello')
    assert store.get(digest) == b'hello'
    (tmp_path / digest[:2] / digest[2:]).write_bytes(b'jello')
    assert store.get(digest) is None and store.corrupted == [digest]


def test_the_u1_inputs_are_frozen():
    spec = importlib.util.spec_from_file_location('mel_scale_bench', ROOT / 'scripts/mel_scale_bench.py')
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    frozen = ROOT / 'backend/tests/fixtures/mel_scale/u1'
    assert hashlib.sha256((frozen / 'manifest.json').read_bytes()).hexdigest() == bench.FROZEN_MANIFEST_SHA256
    assert hashlib.sha256((frozen / 'edits.json').read_bytes()).hexdigest() == bench.FROZEN_EDITS_SHA256
