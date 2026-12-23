"""Static checks of the B13 step-12 rehearsal workflow and of where the AI draft flag may be set.

Text-based on purpose: the schema-tests job in ci.yml has only a hashed pytest, no YAML parser. Nothing here
runs Docker, the network or a provider. Like test_picogk_dockerfiles.py, repo-level files are absent from the
native gate image, so this module is skipped there and runs from a full checkout in ci.yml's schema-tests job.
"""
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if os.environ.get('MIRUM_NATIVE_GATE_IMAGE') == '1':
    pytest.skip('native gate image has no repo-level workflow files', allow_module_level=True)

WORKFLOWS = ROOT / '.github' / 'workflows'
WORKFLOW = WORKFLOWS / 'b13-step12-rehearsal.yml'
LOCK = ROOT / '.github' / 'ci-requirements' / 'b13-step12-playwright.lock'
AI_FLAG = 'MIRUM_ENGINEERING_AI_DRAFTS'


def text(path=WORKFLOW):
    return path.read_text(encoding='utf-8')


def steps():
    body = text().split('\n    steps:\n', 1)[1]
    parts = re.split(r'\n      - ', '\n' + body)
    return [p for p in parts if p.strip()]


def step(fragment):
    found = [s for s in steps() if fragment in s]
    assert len(found) == 1, (fragment, len(found))
    return found[0]


def active_lines(path):
    return [l for l in text(path).splitlines() if l.strip() and not l.strip().startswith('#')]


def test_driver_tooling_comes_from_hashed_locks():
    install = step('Install the driver tooling')
    for line in install.splitlines():
        if 'pip install' in line:
            assert '--require-hashes' in line and '--only-binary=:all:' in line and '--no-deps' in line, line
    assert 'b13-step12-playwright.lock' in install and 'playwright install' not in text()
    lock = text(LOCK)
    pins = re.findall(r'^([A-Za-z0-9_.-]+)==\S+ \\$', lock, re.M)
    assert {'playwright', 'pyee', 'typing_extensions', 'greenlet'} <= set(pins)
    assert lock.count('--hash=sha256:') >= len(pins)
    for block in re.split(r'\n(?=[A-Za-z])', lock):
        if '==' in block and not block.startswith('#'):
            assert re.search(r'--hash=sha256:[0-9a-f]{64}', block), block


# ---------------------------------------------------------------- the AI flag

def test_ai_flag_is_set_only_in_named_files_and_off_in_production():
    # Every file of any type at the repo root (docker-compose*.yml, compose*.yml, .env*, fly.toml...),
    # every */fly.toml, and the e2e, CI, deploy and scripts trees. Matched on raw bytes (UTF-8 and
    # UTF-16), so a re-encoded or renamed file cannot slip past; a commented-out line does not set it.
    # Markdown only documents the flag, and e2e Python tests only assert on it against e2e stacks.
    def sets_flag(data):
        if any(AI_FLAG.encode(enc) in data for enc in ('utf-16-le', 'utf-16-be')):
            return True
        if AI_FLAG.encode() not in data:
            return False
        return any(AI_FLAG in line and not line.lstrip().startswith('#')
                   for line in data.decode('utf-8', 'replace').splitlines())

    files = [p for p in ROOT.iterdir() if p.is_file()] + list(ROOT.glob('*/fly.toml'))
    for tree in ('e2e', '.github', 'deploy', 'scripts'):
        files += [p for p in (ROOT / tree).rglob('*')
                  if p.is_file() and '__pycache__' not in p.parts and not (tree == 'e2e' and p.suffix == '.py')]
    holders, env_refs = set(), set()
    for path in files:
        if path.suffix == '.md':
            continue
        data = path.read_bytes()
        rel = path.relative_to(ROOT).as_posix()
        if sets_flag(data):
            holders.add(rel)
        if b'e05-ai-offline.env' in data and rel != 'e2e/compose/e05-ai-offline.env':
            env_refs.add(rel)
    # The E05 offline e2e env file (nobody signed in, no egress), the E05 qualification script and the F09
    # rehearsal set it for themselves. The production backend config names it only to turn it off; its whole
    # [env] is pinned by e2e/test_fly_release.py.
    assert holders == {'e2e/compose/e05-ai-offline.env', 'deploy/fly/backend.fly.toml',
                       'scripts/e05_live_eval.py', 'scripts/f09_live_proposal.py'}, sorted(holders)
    assert re.search(r'^  ' + AI_FLAG + r' = "0"$', text(ROOT / 'deploy' / 'fly' / 'backend.fly.toml'), re.M)
    # That env file is loaded only by its own e2e override, never by a release/prod compose or Fly config.
    assert env_refs == {'e2e/compose/e05-ai-offline.override.yml'}, sorted(env_refs)
    assert AI_FLAG not in text(ROOT / 'compose.release.yml')


def test_release_compose_and_other_workflows_keep_the_flag_off():
    for path in WORKFLOWS.glob('*.yml'):
        assert AI_FLAG not in text(path), path.name
    assert 'GEMINI' not in text(ROOT / 'compose.release.yml')


# ---------------------------------------------------------------- the provider-free rehearsal workflow

REHEARSAL = WORKFLOWS / 'b13-step12-rehearsal.yml'
REHEARSAL_OVERRIDE = ROOT / 'e2e' / 'compose' / 'b13-step12-rehearsal.override.yml'


def test_rehearsal_has_no_secret_no_environment_no_flag_and_read_only_permissions():
    t = text(REHEARSAL)
    live = chr(10).join(active_lines(REHEARSAL))
    for forbidden in ('secrets.', 'environment:', AI_FLAG, 'GEMINI', 'B13_', 'contents: write', 'workflow_run',
                      'pull_request_target', 'git/refs'):
        assert forbidden not in live, forbidden
    assert re.search(r'^permissions: \{\}\s*$', t, re.M)
    assert t.count('permissions:') == 2 and 'contents: read' in t
    assert 'GEMINI' not in text(REHEARSAL_OVERRIDE) and AI_FLAG not in text(REHEARSAL_OVERRIDE)
    assert '-f compose.release.yml -f e2e/compose/b13-step12-rehearsal.override.yml' in t


def test_rehearsal_triggers_and_paths():
    on = text(REHEARSAL).split(chr(10) + 'on:' + chr(10), 1)[1].split(chr(10) + 'permissions:', 1)[0]
    assert re.findall(r'^  (\w+):', on, re.M) == ['pull_request', 'workflow_dispatch']
    for path in ('scripts/b13_step12_ui.py', '.github/ci-requirements/b13-step12-playwright.lock',
                 'frontend/engineering_ui.py'):
        assert '- "%s"' % path in on, path


def test_rehearsal_runs_the_driver_in_rehearsal_mode_and_uploads_json_and_png_only():
    t = text(REHEARSAL)
    assert '--rehearsal' in t and 'scripts/b13_step12_ui.py' in t and '--tb=short' in t
    assert 'MIRUM_ACCESS_TOKEN=$token' in t and '::add-mask::' in t
    assert '/**/*.json' in t and '/**/*.png' in t
    for banned in ('sqlite', '.zip', '.step', '.glb', 'downloads/**'):
        assert banned not in t.split('Upload evidence', 1)[1].split('Tear down', 1)[0], banned
    assert '$COMPOSE_CMD down -v --remove-orphans' in t
    for uses in re.findall(r'uses: (\S+)', t):
        assert uses.startswith('./') or re.fullmatch(r'[\w./-]+@[0-9a-f]{40}', uses), uses
