"""Reverie speed S2: step hashes (pure, no OCP).

Rules pinned here:

* for every edit in the frozen, hand-written S2 edit set, the kernel steps whose hash changes are exactly the
  edit's expected rebuilt set (so a rename, a comment or a blank line changes no hash);
* hashing never changes the IR: its bytes and its hash are the same before and after;
* every part of the build environment (adapter version, OCP wheel hash, tolerance policy, C library) changes
  every step hash;
* the hash depends only on what a step builds: equal steps in two different designs hash equally;
* ``dependents`` is the transitive closure of the references.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from engineering.language.semantic import compile_construction
from engineering.program.ir_v0_2 import canonical_json_v2
from engineering.program.step_hash import BuildEnvironment, dependents, step_hashes
from tests.hypothesis_profiles import examples

ROOT = Path(__file__).resolve().parents[2]
CORPUS = Path(__file__).parent / 'fixtures' / 'mel_v0_2' / 'corpus'
ENV = BuildEnvironment('occt-construct-0.2.0+step-cache', 'a' * 64, 'policy', 'glibc 2.36')


def _s2():
    spec = importlib.util.spec_from_file_location('mel_speed_s2', ROOT / 'scripts' / 'mel_speed_s2.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S2 = _s2()
FROZEN = S2._frozen()


def record(text: str) -> dict:
    return json.loads(canonical_json_v2(compile_construction(text.encode('utf-8')).ir))


def kernel_hashes(rec: dict, env=ENV) -> dict:
    hashes = step_hashes(rec, env)
    return {s['id']: hashes[s['id']] for s in rec['construction']['steps'] if s['operation'] != 'construct.sketch'}


def changed_kernel_steps(before: dict, after: dict) -> list:
    """Kernel steps of ``after`` whose hash is not among ``before``'s kernel hashes (names do not matter)."""
    old = set(kernel_hashes(before).values())
    return sorted(sid for sid, h in kernel_hashes(after).items() if h not in old)


def test_edit_set_is_frozen_and_large_enough():
    assert FROZEN['count'] >= 100 and len(FROZEN['edits']) == FROZEN['count']
    assert sum(1 for e in FROZEN['edits'] if 'rename' in e['id']) >= 10


@pytest.mark.parametrize('edit', FROZEN['edits'], ids=lambda e: e['id'])
def test_changed_hashes_equal_the_hand_written_set(edit):
    base = S2._base_path(edit['base']).read_text(encoding='utf-8')
    edited = S2.apply_edit(base, edit['block'], edit['old'], edit['new'])
    assert changed_kernel_steps(record(base), record(edited)) == edit['expected_rebuilt']


def test_hashing_never_changes_the_ir():
    for path in sorted(CORPUS.glob('*.mir'))[::9]:
        compiled = compile_construction(path.read_bytes())
        before = compiled.ir_bytes
        step_hashes(json.loads(canonical_json_v2(compiled.ir)), ENV)
        assert canonical_json_v2(compiled.ir).encode('ascii') == before


@pytest.mark.parametrize('field', ['adapter_version', 'ocp_wheel_sha256', 'tolerance_policy', 'c_library'])
def test_every_environment_part_changes_every_hash(field):
    rec = record((CORPUS / '096_fillet_4.mir').read_text(encoding='utf-8'))
    other = BuildEnvironment(**dict(ENV.as_dict(), **{field: ENV.as_dict()[field] + 'x'}))
    a, b = step_hashes(rec, ENV), step_hashes(rec, other)
    assert all(a[k] != b[k] for k in a)


def test_equal_steps_in_different_designs_hash_equally():
    one = record((CORPUS / '001_box_1.mir').read_text(encoding='utf-8'))
    text = (CORPUS / '001_box_1.mir').read_text(encoding='utf-8').replace('design box_1', 'design other')
    text = text.replace('sketch s ', 'sketch outline ').replace('profile = s;', 'profile = outline;')
    text = text.replace('extrude body', 'extrude solid')
    two = record(text)
    assert set(kernel_hashes(one).values()) == set(kernel_hashes(two).values())


def test_dependents_is_the_transitive_closure():
    rec = record((S2.FROZEN / S2.DESIGN20).read_text(encoding='utf-8'))
    assert dependents(rec, {'drilled7'}) == {'drilled7', 'drilled8', 'body'}
    assert dependents(rec, {'base'}) >= {'base', 'with_boss', 'drilled1', 'drilled8', 'body'}
    assert 'hole3' not in dependents(rec, {'base'})


@given(st.sampled_from(sorted(p.name for p in CORPUS.glob('*.mir'))), st.sampled_from(['x', 'part', 'q9_z']))
@settings(max_examples=examples(200))
def test_renaming_the_output_changes_no_hash(name, new):
    text = (CORPUS / name).read_text(encoding='utf-8')
    rec = record(text)
    out = rec['output']
    renamed = record(__import__('re').sub(rf'\b{out}\b', new, text))
    assert sorted(kernel_hashes(rec).values()) == sorted(kernel_hashes(renamed).values())
