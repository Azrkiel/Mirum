"""Reverie speed S3: the verdict cache in the warm OCCT worker. Needs OCP: runs in the CAD gate image.

Rules pinned here (a sample of the frozen S3 edit set; the whole set is the S3 evidence run):

* an edit that leaves the clearance subjects' geometry alone carries the clearance verdict, one that changes it
  measures again, and the rechecker rechecks exactly the hand-written obligations and predicates;
* every mutation (limit, companion value, measure worker version, swapped subjects) gives a fresh verdict;
* a cached build's verdicts, measurements and STEP equal a cold one-shot build's;
* a tampered verdict entry is rejected and measured again, never used;
* with the verdict cache off, the worker reports no verdict sources and no level is blocked.
"""
from __future__ import annotations

import importlib.util
import os
import tempfile
from pathlib import Path

import pytest

pytest.importorskip('OCP')
if os.name != 'posix':
    pytest.skip('the warm worker needs POSIX process groups', allow_module_level=True)

from engineering.language.semantic import compile_construction  # noqa: E402
from engineering.program.adapters.occt import OcctConstructAdapter, WarmConstructWorker  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def _s3():
    spec = importlib.util.spec_from_file_location('mel_speed_s3', ROOT / 'scripts' / 'mel_speed_s3.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


S3 = _s3()
EDITS = {e['id']: e for e in S3._frozen()['edits']}
SAMPLE = ['all-mixed-plate-depth', 'all-mixed-b2-move', 'all-mixed-rename-b1', 'all-mixed-clearance-limit',
          'all-mixed-density', 'all-mixed-measure-version', 'all-mixed-swap-subjects', 'pattern-envelope-spacing',
          'pattern-envelope-peg-height', 'clearance-let-gap-let', 'd20-hole4-radius', 'd20-rename-base']


@pytest.fixture(scope='module')
def bench():
    b = S3._Bench()
    yield b
    b.close()


@pytest.mark.parametrize('edit_id', SAMPLE)
def test_sample_edit(bench, edit_id):
    row = S3._score(bench, EDITS[edit_id])
    assert row['agree'] and row['base_agree'], row['differences']
    assert row['obligations_as_expected'], (row['obligations_rechecked'], EDITS[edit_id]['expected_obligations'])
    assert row['predicates_as_expected'], (row['predicates_rechecked'], EDITS[edit_id]['expected_predicates'])
    assert row['clearance_as_expected'], row['clearance']
    assert row['cached_equals_cold']
    assert row['fresh_on_mutation']
    assert row['named'] and row['full_recheck_same']


def test_fresh_delivery_and_tamper(bench):
    result = S3.fresh_delivery(bench, None)
    assert result['passed'], result['rows']


def test_verdict_cache_off_reports_no_sources(tmp_path):
    text = (ROOT / 'backend/tests/fixtures/r5/requirements/pos_all_pass.mir').read_bytes()
    ir = compile_construction(text).ir
    worker = WarmConstructWorker(timeout_s=120, cwd=str(tmp_path))
    try:
        build = OcctConstructAdapter(timeout_s=120, worker=worker, step_cache=True).build_sync(
            ir, Path(tempfile.mkdtemp(dir=tmp_path)))
    finally:
        worker.close()
    assert build.ok and build.verdict_cache is None and build.measurement_source is None
    assert all('source' not in p and 'key' not in p for p in build.predicates)
