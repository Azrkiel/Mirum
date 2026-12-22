"""Mirum makes no Gemini request: its library, address and key are nowhere in the code, packages or settings.

Owner instruction, 2026-12-22: "gemini requests are completely removed, no gemini requests, only option is sign
in with chat gpt account". This file fails when any of them comes back, and when another hosted model comes in
beside the ChatGPT sign-in. It reads files only, so CI's schema job runs it on a full checkout; the native gate
image has fewer files and checks those it has. What a request does at run time is in test_chatgpt_only.py.
"""
import ast
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# Prose and records of earlier work. Nothing in them runs.
SKIPPED_DIRS = {'docs', 'output', '.claude', '.git', '__pycache__', 'node_modules', '.venv', 'venv', '.ruff_cache',
                '.pytest_cache', '.mypy_cache'}
# A developer's own settings, never committed. Its values are secrets and must not show in a test report.
SKIPPED_FILES = {'.env', '.env.local'}
SUFFIXES = {'.py', '.ipynb', '.yml', '.yaml', '.toml', '.txt', '.in', '.lock', '.sh', '.ps1', '.ini', '.cfg', '.env',
            '.example', '.json', '.js', '.cjs', '.mjs', '.ts', '.tsx', '.html', '.cs', '.csproj', '.config', '.hcl', '.verify'}

# The library, the address and the keys of Google's model APIs, and the same of other hosted models. Mirum's only
# model access is the person's own ChatGPT sign-in, which has no key.
ADDRESSES = re.compile(r'generativelanguage\.googleapis|aiplatform\.googleapis|openrouter\.ai|api\.openai\.com'
                       r'|api\.anthropic\.com|litellm', re.I)
WAYS_IN = re.compile(
    ADDRESSES.pattern + r'|google[._-]generativeai|google[._-]genai|google-ai-generativelanguage|generativelanguage'
    r'|vertexai|aiplatform|from\s+google\s+import|GEMINI_[A-Z_]*KEY|GOOGLE_API_KEY|AIzaSy|openrouter'
    r'|OPENAI_API_KEY|ANTHROPIC_API_KEY', re.I)
MODEL_PACKAGES = {'google', 'openai', 'anthropic', 'litellm', 'openrouter', 'mistralai', 'cohere', 'groq', 'together',
                  'ollama', 'vertexai'}

# Every line outside tests that may match, by a part of the line.
ALLOWED_LINES = {
    'backend/cost_analysis.py': ['# List prices of the model used until 2026-12 (gemini-2.5-flash), for old telemetry'],
    'backend/engineering/program/__init__.py': ['google.genai, fastapi or httpx (a test pins this)'],
    'backend/engineering/proposer.py': ["# 'gemini' is only ever read back: audit records written before 2026-12-22",
                                        "provider: Literal['chatgpt', 'gemini', 'fixture']"],
    'backend/process_runner.py': ["'SIG', 'COOKIE', 'SESSION', 'GOOGLE_', 'GEMINI_')"],
    'chatgpt_connection/provider.py': ['RESOURCE = "https://api.openai.com/v1"'],
    'data_pipeline/deepcad_to_cadquery.py': ['Switched off (2026-12-22): this used Gemini',
                                             'DeepCAD annotation used Gemini and is switched off'],
    'scripts/b13_step12_ui.py': ['The live and preflight modes drove the 2026-11 Gemini', 'left with Gemini on 2026-12-22',
                                 'the live Gemini proposal was removed on 2026-12-22'],
    'scripts/f09_live_proposal.py': ["spent the owner's Gemini key; that mode left with", 'Gemini on 2026-12-22. Provider'],
    # Strips the key before it starts the developer's own signed-in Codex.
    'scripts/mel_j3_repair.py': ["if k not in ('OPENAI_API_KEY', 'CODEX_API_KEY')}"],
    'training/rlaif_machinist.py': ['switched off (2026-12-22). It used Gemini'],
    '.github/workflows/b13-step12-rehearsal.yml': ['the paid Gemini dispatch it prepared left on 2026-12-22'],
    '.github/workflows/ci.yml': ['backend/tests/test_no_gemini.py'],
}
# Tests may name a library or a key, to prove that a child process or a pure module doesn't get it. An address in a
# test could be called, so only these may hold one.
TESTS_WITH_AN_ADDRESS = {'backend/tests/test_no_gemini.py', 'e2e/test_negative_api.py'}


def files():
    for folder, dirs, names in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIPPED_DIRS]
        for name in names:
            path = Path(folder) / name
            if name in SKIPPED_FILES:
                continue
            if path.suffix in SUFFIXES or name.startswith(('Dockerfile', '.env')) or not path.suffix:
                yield path.relative_to(ROOT).as_posix(), path.read_text(encoding='utf-8', errors='replace')


def is_test(name):
    return '/tests/' in name or '/fixtures/' in name or Path(name).name.startswith('test_') or name.startswith('e2e/')


def way_in(line):
    return bool(WAYS_IN.search(line) or re.search('gemini', line, re.I))


def test_only_listed_lines_name_gemini_or_a_model_api():
    found = [(name, line.strip()[:160]) for name, text in files() if not is_test(name) for line in text.splitlines()
             if way_in(line) and not any(part in line for part in ALLOWED_LINES.get(name, ()))]
    assert found == []


def test_every_listed_line_is_still_there():
    seen = dict(files())
    gone = [(name, part) for name, parts in ALLOWED_LINES.items() if name in seen for part in parts
            if part not in seen[name]]
    assert gone == [], 'remove these from ALLOWED_LINES'


def test_no_test_holds_a_model_address():
    assert {name for name, text in files() if is_test(name) and ADDRESSES.search(text)} <= TESTS_WITH_AN_ADDRESS


def imported(source):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            yield from (alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level:
            yield (node.module or '').split('.')[0]


def test_no_module_imports_a_model_package():
    found = [(name, package) for name, text in files() if name.endswith('.py')
             for package in MODEL_PACKAGES & set(imported(text))]
    assert found == []


@pytest.mark.skipif(os.environ.get('MIRUM_NATIVE_GATE_IMAGE') == '1', reason='the gate image has no lock or workflow files')
def test_the_scan_sees_the_files_that_matter():
    seen = {name for name, _ in files()}
    assert {'backend/main.py', 'backend/requirements.txt', 'requirements-linux.lock', 'requirements-release.lock',
            'frontend/app.py', 'docker-compose.yml', '.env.example', 'deploy/fly/backend.fly.toml', 'deploy.ps1',
            'backend/Dockerfile', 'Dockerfile.verify', '.github/workflows/ci.yml'} <= seen


@pytest.mark.parametrize('line', [
    'google-genai==2.8.0 \\', 'google_generativeai==0.8.3', 'import google.generativeai as genai', 'from google import genai',
    'url = "https://generativelanguage.googleapis.com/v1beta"', 'GEMINI_API_KEY_HEAVY: ${{ secrets.X }}',
    'key = os.environ["GOOGLE_API_KEY"]', 'OPENAI_API_KEY=', 'importlib.import_module("google.genai")',
    'litellm.completion(model="gemini/x", api_key=key)', 'post("https://openrouter.ai/api/v1", json={"model": "google/x"})',
    'post("https://api.openai.com/v1/responses")', 'model = "gemini-9"'])
def test_the_scan_finds_each_way_back_in(line):
    assert way_in(line)


@pytest.mark.parametrize('source', ['import openai', 'from openai import OpenAI', 'import google.genai as g',
                                    'def f():\n    from litellm import completion'])
def test_the_import_check_finds_each_model_package(source):
    assert MODEL_PACKAGES & set(imported(source))
