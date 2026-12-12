"""Isolated browser replay of the historical wide-beam session against a copied capture.

Needs the offline capture: MIRUM_WIDE_BEAM_SEED_DB (standalone SQLite backup, no -wal/-shm) and
MIRUM_WIDE_BEAM_SEED_BUNDLES (bundle directory); optional MIRUM_WIDE_BEAM_SEED_ARCHIVE (wide-beam-study/archive).
Skipped without them. Runs in a subprocess because the fixture app sets process environment variables.
Does not use the compose stack."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def test_retention_at_snapshot_boundary():
    from wide_beam_acceptance import retention_only

    kept = dict.fromkeys(('job_id', 'capability', 'brief_sha256', 'fixed_requirements_sha256',
                          'lifecycle', 'outcome', 'created_at', 'updated_at'), 'fixture')
    before = {'job': dict(expires=15, reserved=4, record=json.dumps(dict(kept, schema_version='engineering_run_v1')))}
    after = {'job': dict(expires=15, reserved=0, record=json.dumps(dict(kept, schema_version='engineering_expired_run_v1', expired=True)))}
    assert not retention_only(before, after, set(), 14)
    assert retention_only(before, after, set(), 15)
    assert not retention_only(before, after, {'job'}, 16)


def test_historical_wide_beam_session_replays_in_browser(tmp_path):
    db, bundles = os.environ.get('MIRUM_WIDE_BEAM_SEED_DB'), os.environ.get('MIRUM_WIDE_BEAM_SEED_BUNDLES')
    if not db or not bundles:
        pytest.skip('MIRUM_WIDE_BEAM_SEED_DB and MIRUM_WIDE_BEAM_SEED_BUNDLES are not set')
    out = tmp_path / 'run'
    command = [sys.executable, str(HERE / 'wide_beam_acceptance.py'), '--seed-db', db, '--seed-bundles', bundles,
               '--out', str(out)]
    if os.environ.get('MIRUM_WIDE_BEAM_SEED_ARCHIVE'):
        command += ['--seed-archive', os.environ['MIRUM_WIDE_BEAM_SEED_ARCHIVE']]
    result = subprocess.run(command, cwd=HERE, capture_output=True, text=True, timeout=1200)
    report = json.loads((out / 'acceptance.json').read_text(encoding='utf-8'))
    failed = [row for row in report['checks'] if not row['passed']]
    assert result.returncode == 0 and report['passed'], (failed, result.stdout[-4000:], result.stderr[-4000:])
    assert report['external_requests'] == []
    assert report['fixture']['database_sha256']
