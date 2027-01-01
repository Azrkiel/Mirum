"""Static checks of the J3 live workflow (.github/workflows/j3-live.yml) and Dockerfile.j3, mirroring
test_f09_live_workflow.py.

Text-based on purpose: nothing here runs Docker, the network or a provider. Repo-level workflow files are
absent from the native gate image, so this module is skipped there.
"""
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if os.environ.get('MIRUM_NATIVE_GATE_IMAGE') == '1':
    pytest.skip('native gate image has no repo-level workflow files', allow_module_level=True)

WORKFLOW = ROOT / '.github' / 'workflows' / 'j3-live.yml'
DOCKERFILE = ROOT / 'Dockerfile.j3'
FREECAD_SHA = '4b1c53e7f444a7897875064e059be84c0ebb8848dd58bc034dcdd1ccc407dbc7'


def text():
    return WORKFLOW.read_text(encoding='utf-8')


def active_lines():
    return [l for l in text().splitlines() if l.strip() and not l.strip().startswith('#')]


def steps():
    body = text().split('\n    steps:\n', 1)[1]
    return [s for s in re.split(r'\n      - ', '\n' + body) if s.strip()]


def step_index(fragment):
    found = [i for i, s in enumerate(steps()) if fragment in s]
    assert len(found) == 1, (fragment, found)
    return found[0]


def test_header_states_the_spend_plainly():
    head = text().split('\non:\n', 1)[0].lower()
    for phrase in ('manual only', "owner's gemini key", '530 provider calls', 'one cumulative run',
                   '2026-12-20 chatgpt run', 'new owner authorization'):
        assert phrase in head, phrase


def test_dispatch_only_with_run_id_and_authorization():
    on = text().split('\non:\n', 1)[1].split('\npermissions:', 1)[0]
    assert re.findall(r'^  (\w+):', on, re.M) == ['workflow_dispatch']
    assert re.findall(r'^      (\w+):', on, re.M) == ['run_id', 'authorization']
    joined = '\n'.join(active_lines())
    for forbidden in ('pull_request', 'pull_request_target', 'push:', 'schedule', 'workflow_run', 'issue_comment'):
        assert forbidden not in joined, forbidden


def test_main_only_protected_environment_and_minimal_permissions():
    t = text()
    assert "if: github.ref == 'refs/heads/main'" in t
    assert re.search(r'^    environment: b13-live$', t, re.M)
    assert re.search(r'^permissions: \{\}\s*$', t, re.M)
    job_perms = re.search(r'^    permissions:\n((?:      .+\n)+)', t, re.M).group(1)
    assert [l.strip() for l in job_perms.splitlines()] == [
        'contents: write   # only to create the atomic reservation tag', 'actions: read']
    assert re.search(r'^  group: b13-live$', t, re.M) and 'cancel-in-progress: false' in t
    assert re.search(r'^    timeout-minutes: 350$', t, re.M)


def test_inner_timeouts_fit_inside_the_job_timeout():
    secs = [int(s) for s in re.findall(r'timeout --signal=TERM --kill-after=10s (\d+)s', text())]
    assert len(secs) == 2
    assert sum(secs) + 10 * 60 < 350 * 60


def test_secret_reaches_only_the_live_step_through_a_private_file():
    t = text()
    assert t.count('secrets.') == 1
    live = steps()[step_index('secrets.B13_GEMINI_API_KEY')]
    assert live.startswith('name: Live run')
    assert 'umask 077' in live and 'unset KEY' in live and 'rm -f "$cred"' in live and 'trap ' in live
    assert '-v "$cred:/run/existing-provider.env:ro"' in live
    for blank in ('GEMINI_API_KEY_HEAVY=', 'GEMINI_API_KEY=', 'GOOGLE_API_KEY=', 'GEMINI_API_KEY_PRO='):
        assert '-e %s ' % blank in live
    assert '--mode live' in live and '--provider gemini' in live and '--model registry' in live
    assert '--credential-file /run/existing-provider.env' in live


def test_live_command_has_cap_530_and_identity_arguments():
    live = steps()[step_index('--mode live')]
    assert '--cap 530' in live and len(re.findall(r'--cap \d+', live)) == 1
    for arg in ('--out /out', '--run-id "$RUN_ID"', '--authorization "$AUTHORIZATION"',
                '--source-sha "$GITHUB_SHA"', '--image-id "$image_id"'):
        assert arg in live, arg


def test_rehearsal_runs_offline_before_the_reservation_and_the_live_run():
    rehearsal = step_index('--mode rehearsal')
    reserve = step_index('git/refs')
    live = step_index('--mode live')
    assert rehearsal < reserve < live
    # the reservation is the last step before the live run
    assert reserve + 1 == live
    body = steps()[rehearsal]
    assert '--network none' in body and 'secrets.' not in body and '--credential-file' not in body
    assert '--require-freecad' in body
    for blank in ('GEMINI_API_KEY_HEAVY=', 'GEMINI_API_KEY=', 'GOOGLE_API_KEY='):
        assert '-e %s ' % blank in body


def test_rehearsal_and_live_use_the_same_freecad_image():
    t = text()
    build = steps()[step_index('docker build -f Dockerfile.j3')]
    assert 'docker build -f Dockerfile.verify -t mirum-j3-verify .' in build
    assert '--build-arg BASE=mirum-j3-verify -t mirum-j3-live' in build
    for fragment in ('--mode rehearsal', '--mode live'):
        body = steps()[step_index(fragment)]
        assert re.search(r'^\s+mirum-j3-live \\$', body, re.M), fragment
    assert 'mirum-j3-verify ' not in re.sub(r'docker build[^\n]*', '', t).replace('mirum-j3-verify .', '')


def test_reservation_is_atomic_with_cumulative_cap_one():
    body = steps()[step_index('git/refs')]
    assert 'refs/tags/j3-live-${RUN_ID}' in body
    assert 'matching-refs/tags/j3-live-' in body and '-lt 1' in body
    assert 'POST' in body
    validate = steps()[0]
    assert 'matching-refs/tags/j3-live-' in validate and '-lt 1' in validate
    assert '^[a-z0-9][a-z0-9-]{5,62}$' in validate and '^[A-Za-z0-9._-]{6,80}$' in validate


def test_actions_are_pinned_by_full_sha():
    uses = re.findall(r'^\s*(?:- )?uses: (\S+)', text(), re.M)
    assert len(uses) == 2
    for u in uses:
        assert re.fullmatch(r'[\w./-]+@[0-9a-f]{40}', u), u


def test_inputs_never_interpolated_inside_a_run_block():
    t = text()
    for block in re.findall(r'^\s+run: \|\n((?:\s{10,}.*\n|\n)+)', t, re.M):
        assert '${{' not in block, block
    assert not re.search(r'^\s+run: .*\$\{\{', t, re.M)
    # inputs only appear as env values and the artifact name
    for line in active_lines():
        if 'inputs.' in line:
            assert re.search(r'^\s+(RUN_ID|AUTHORIZATION): \$\{\{ inputs\.\w+ \}\}$|^\s+name: j3-\$\{\{ inputs\.run_id \}\}$',
                             line), line


def test_containers_are_hardened_and_sized():
    for fragment in ('--mode rehearsal', '--mode live'):
        body = steps()[step_index(fragment)]
        for flag in ('--read-only', '--cap-drop ALL', '--security-opt no-new-privileges', '--pids-limit 256',
                     '--init', '--memory 6g', '--tmpfs /tmp:rw,exec,size=1g,mode=1777'):
            assert flag in body, (fragment, flag)


def test_uploads_exactly_the_three_safe_json_files_and_fails_unless_complete():
    upload = steps()[step_index('upload-artifact')]
    assert 'if: always()' in upload
    paths = re.findall(r'^\s+(\$\{\{ runner\.temp \}\}/\S+)\s*$', upload, re.M)
    assert paths == [
        '${{ runner.temp }}/rehearsal/j3-rehearsal.json',
        '${{ runner.temp }}/evidence/j3-live.json',
        '${{ runner.temp }}/evidence/run.json',
    ]
    for banned in ('cases', 'rows', 'ledger', '*'):
        assert banned not in '\n'.join(paths), banned
    gate = steps()[-1]
    assert 'j3-live.json' in gate and 'verdict == "complete"' in gate and 'run["exit"] == 0' in gate


def test_dockerfile_pins_freecad_and_verifies_before_extracting():
    d = DOCKERFILE.read_text(encoding='utf-8')
    assert 'ARG BASE=mirum-j3-verify:local' in d and re.search(r'^FROM \$\{BASE\}', d, re.M)
    assert 'FreeCAD_1.0.0-conda-Linux-x86_64-py311.AppImage' in d
    assert 'releases/download/1.0.0/' in d
    assert 'ARG FREECAD_SHA256=' + FREECAD_SHA in d
    check = d.index('sha256sum -c')
    assert check < d.index('--appimage-extract')
    assert check < d.index('/opt/freecad-dl/FreeCAD.AppImage --appimage-extract')
    assert d.index('urlretrieve') < check
    assert 'rm -rf /opt/freecad-dl' in d
    assert 'exec /opt/freecad/squashfs-root/AppRun freecadcmd "$@"' in d
    assert 'MIRUM_FREECAD_BIN=/usr/local/bin/FreeCADCmd' in d and 'MIRUM_XFOIL_BIN=/usr/bin/xfoil' in d
    assert d.rstrip().endswith('USER 10001:10001')
    assert len(re.findall(r'^FROM ', d, re.M)) == 2  # multi-stage: the download layer is not kept


def test_containers_run_as_the_runner_user_so_the_private_credential_file_is_readable():
    t = text()
    assert t.count('docker run ') == 2 and t.count('--user "$(id -u):$(id -g)"') == 2
    assert 'umask 077' in t and 'chmod 777' not in t
