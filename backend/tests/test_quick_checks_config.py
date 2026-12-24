"""The quick-checks lane stays wired together: one aggregate job, one pinned ruff, one rule set.

Text-based on purpose (the schema-tests job has no YAML parser). The native gate image ships no
repo-level config, so this module is skipped there and runs from a full checkout in schema-tests.
"""
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if os.environ.get('MIRUM_NATIVE_GATE_IMAGE') == '1':
    pytest.skip('native gate image has no repo-level CI config', allow_module_level=True)

CI = ROOT / '.github' / 'workflows' / 'ci.yml'
# Jobs that are not quick: the docs classifier, the native CAD gate, the aggregate itself, and the Reverie speed S1
# and S2 evidence jobs (gate image, mel-speed branches only, not merge gates).
NOT_QUICK = {'changes', 'quick-checks', 'native-image', 'native-shard', 'native-integration-sum', 'mel-speed-s1',
             'mel-speed-s2', 'mel-r5', 'mel-speed-s3', 'mel-r3-measured',
             'mel-u1', 'mel-u2-measured', 'mel-r4-measured', 'mel-u3-measured',
             'mel-u3-bolt-field', 'mel-u3-ten-million', 'mel-u4-ten-million', 'mel-u4-local',
             'mel-m5-faces', 'mel-u4-shared-builds'}


def _jobs(text):
    """Top-level job name -> its block of lines."""
    body = text.split('\njobs:\n', 1)[1]
    jobs, name = {}, None
    for line in body.splitlines():
        m = re.match(r'^  ([A-Za-z0-9_-]+):\s*$', line)
        if m:
            name = m.group(1)
            jobs[name] = []
        elif name:
            jobs[name].append(line)
    return {k: '\n'.join(v) for k, v in jobs.items()}


def _ruff_pin(text):
    pins = re.findall(r'ruff==([0-9][0-9A-Za-z.]*)', text)
    assert len(set(pins)) == 1, pins
    return pins[0]


def test_quick_checks_needs_every_fast_job():
    jobs = _jobs(CI.read_text(encoding='utf-8'))
    needs = re.search(r'^    needs: \[([^\]]*)\]', jobs['quick-checks'], re.M)
    assert needs, jobs['quick-checks']
    listed = {n.strip() for n in needs.group(1).split(',')}
    assert listed == set(jobs) - NOT_QUICK
    assert 'if: always()' in jobs['quick-checks']  # a failed or skipped dependency must fail it, not skip it
    assert 'all(x == "success" for x in r)' in jobs['quick-checks']


def test_lint_job_installs_the_hashed_pin_and_uses_ruff_toml():
    lint = _jobs(CI.read_text(encoding='utf-8'))['lint']
    assert '--require-hashes --only-binary=:all: -r requirements-lint.txt' in lint
    run = [l.strip() for l in lint.splitlines() if 'ruff check' in l]
    assert run == ['run: ruff check --output-format=github .']  # no --select: rules live in ruff.toml
    assert re.search(r'^\s+--hash=sha256:[0-9a-f]{64}', (ROOT / 'requirements-lint.txt').read_text(encoding='utf-8'), re.M)


def test_pre_commit_and_ci_use_the_same_ruff():
    ci_pin = _ruff_pin((ROOT / 'requirements-lint.txt').read_text(encoding='utf-8'))
    hook_pin = _ruff_pin((ROOT / '.pre-commit-config.yaml').read_text(encoding='utf-8'))
    assert ci_pin == hook_pin


def test_ruff_rules_cover_at_least_the_runtime_errors():
    text = (ROOT / 'ruff.toml').read_text(encoding='utf-8')
    select = re.search(r'^select = \[([^\]]*)\]', text, re.M)
    assert select
    rules = {r.strip().strip('"') for r in select.group(1).split(',') if r.strip()}
    assert {'E9', 'F63', 'F7', 'F82'} <= rules
