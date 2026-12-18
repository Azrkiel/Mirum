"""The nightly property search covers every property file, randomly, in the gate's sandbox.

Text-based (the schema-tests job has no YAML parser). The gate image ships no workflows, so
this module is skipped there and runs from a full checkout in ci.yml's schema-tests job.
"""
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if os.environ.get('MIRUM_NATIVE_GATE_IMAGE') == '1':
    pytest.skip('native gate image has no workflow files', allow_module_level=True)

WF = ROOT / '.github' / 'workflows' / 'property-nightly.yml'


def _docker_run(text):
    """The docker run command, with its backslash continuations joined."""
    m = re.search(r'docker run (?:[^\n]*\\\n)*[^\n]*', text)
    assert m, 'no docker run in the nightly workflow'
    return re.sub(r'\\\n\s*', ' ', m.group(0))


def test_runs_on_a_schedule_and_by_hand():
    text = WF.read_text(encoding='utf-8')
    assert re.search(r'^  schedule:\n    - cron: "[^"]+"', text, re.M)
    assert '\n  workflow_dispatch:' in text
    assert re.search(r'^permissions:\n  contents: read$', text, re.M)


def test_searches_every_property_file_with_the_nightly_profile():
    text = WF.read_text(encoding='utf-8')
    assert 'glob.glob("backend/tests/test_property_*.py")' in text  # new property files join automatically
    assert 'fromJSON(needs.files.outputs.files)' in text and 'fail-fast: false' in text
    run = _docker_run(text)
    assert '-e HYPOTHESIS_PROFILE=nightly' in run
    assert run.rstrip().endswith('"$FILE"')


def test_uses_the_same_offline_sandbox_as_the_gate():
    run = _docker_run(WF.read_text(encoding='utf-8'))
    for flag in ('--network none', '--read-only', '--cap-drop ALL', '--security-opt no-new-privileges',
                 '-e MIRUM_NATIVE_GATE_IMAGE=1', '-e MIRUM_NATIVE_REQUIRE_BINARY=1', '-e MIRUM_NATIVE_KERNEL=1',
                 '-e MIRUM_NATIVE_BIN=/opt/mirum-native/bin/mirum-native', '-e GEMINI_API_KEY= ', '-e GOOGLE_API_KEY= '):
            assert flag in run, flag
    for bad in ('--privileged', '--cap-add', '--network host', '--network=host', '/var/run/docker.sock'):
        assert bad not in run, bad
