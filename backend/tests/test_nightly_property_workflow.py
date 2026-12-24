"""The nightly property search covers every property file, randomly, in the gate's sandbox.

Text-based (the schema-tests job has no YAML parser). The gate image ships no workflows, so
this module is skipped there and runs from a full checkout in ci.yml's schema-tests job. Its
name must not start with test_property_: the nightly search would pick it up, every test would
be skipped, and pytest reports that as a failure (exit code 5).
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


def test_every_file_the_search_picks_up_is_a_property_test():
    # A file with no random tests, or one that skips itself in the gate image, turns every nightly
    # run red (pytest exits 5 when nothing ran), and a run that is always red hides a real failure.
    files = sorted((ROOT / 'backend' / 'tests').glob('test_property_*.py'))
    assert files
    for path in files:
        text = path.read_text(encoding='utf-8')
        assert re.search(r'^@given\(', text, re.M), f'{path.name} has no @given test: rename it'
        assert 'allow_module_level=True' not in text, f'{path.name} skips itself: the search would run nothing'


def test_a_failing_search_turns_the_run_red():
    # pytest's exit code must reach the job unchanged, exit 5 (nothing ran) included.
    text = WF.read_text(encoding='utf-8')
    assert 'continue-on-error' not in text
    run = _docker_run(text)
    assert not re.search(r'\|\||;|&&|\|', run), run
    assert text.rstrip().endswith('"$FILE"')  # nothing after pytest can replace its exit code


def test_uses_the_same_offline_sandbox_as_the_gate():
    run = _docker_run(WF.read_text(encoding='utf-8'))
    for flag in ('--network none', '--read-only', '--cap-drop ALL', '--security-opt no-new-privileges',
                 '-e MIRUM_NATIVE_GATE_IMAGE=1', '-e MIRUM_NATIVE_REQUIRE_BINARY=1', '-e MIRUM_NATIVE_KERNEL=1',
                 '-e MIRUM_NATIVE_BIN=/opt/mirum-native/bin/mirum-native',):
            assert flag in run, flag
    for bad in ('--privileged', '--cap-add', '--network host', '--network=host', '/var/run/docker.sock'):
        assert bad not in run, bad
