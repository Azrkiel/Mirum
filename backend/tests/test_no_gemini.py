"""Mirum makes no Gemini request: its library, address and key are nowhere in the code, packages or settings.

Owner instruction, 2026-12-22: "gemini requests are completely removed, no gemini requests, only option is sign
in with chat gpt account". This file fails when any of them comes back. It reads files only, so CI's schema job
runs it on a full checkout; the native gate image has fewer files and checks those it has. What a request does
at run time is in test_chatgpt_only.py.
"""
import ast
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TREES = ('backend', 'frontend', 'chatgpt_connection', 'analysis', 'scripts', 'e2e', 'training', 'data_pipeline',
         'inference', 'deploy', 'picogk-builder', 'codex-cloud', '.github')
SUFFIXES = {'.py', '.yml', '.yaml', '.toml', '.txt', '.in', '.lock', '.sh', '.ini', '.cfg', '.env', '.json', '.js', '.ts'}
SKIPPED_PARTS = {'__pycache__', 'node_modules', 'dist', '.venv'}

# The library, the address and the keys of Google's model APIs, and the keys of any other model API. Mirum's only
# model access is the person's own ChatGPT sign-in, which has no key.
WAYS_IN = re.compile(
    r'google[._-]generativeai|google[._-]genai|google-ai-generativelanguage|generativelanguage|vertexai|aiplatform'
    r'|from\s+google\s+import|GEMINI_[A-Z_]*KEY|GOOGLE_API_KEY|AIzaSy'
    r'|OPENAI_API_KEY|ANTHROPIC_API_KEY|OPENROUTER_API_KEY', re.I)
# Every other mention of the name in code that runs, and why it is there.
MENTIONS = {
    'backend/cost_analysis.py': 'names the model whose prices old telemetry records used',
    'backend/engineering/program/__init__.py': 'promises never to import it',
    'backend/process_runner.py': 'strips GEMINI_* variables from child processes',
    'backend/engineering/proposer.py': "reads audit records written before the removal, provider 'gemini'",
}


def files():
    found = [p for p in ROOT.iterdir() if p.is_file()]
    for tree in TREES:
        found += [p for p in (ROOT / tree).rglob('*') if p.is_file() and not SKIPPED_PARTS & set(p.parts)]
    for path in found:
        if path.suffix in SUFFIXES or path.name.startswith(('Dockerfile', '.env')):
            yield path.relative_to(ROOT).as_posix(), path.read_text(encoding='utf-8', errors='replace')


def is_test(name):
    return '/tests/' in name or '/fixtures/' in name or Path(name).name.startswith('test_') or name.startswith('e2e/')


def ways_in(text):
    return sorted({match.group(0) for match in WAYS_IN.finditer(text)})


def test_no_gemini_library_address_or_model_key_outside_tests():
    # Tests may name them, to prove that a child process or a pure module doesn't get them.
    found = {name: ways_in(text) for name, text in files() if not is_test(name) and ways_in(text)}
    # That module's docstring promises never to import it.
    assert found == {'backend/engineering/program/__init__.py': ['google.genai']}


def test_no_module_imports_a_google_package():
    found = []
    for name, text in files():
        if not name.endswith('.py'):
            continue
        for node in ast.walk(ast.parse(text)):
            modules = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                       else [node.module or ''] if isinstance(node, ast.ImportFrom) else [])
            found += [(name, module) for module in modules if module.split('.')[0] == 'google']
    assert found == []


def test_code_that_runs_names_gemini_only_where_listed():
    found = {name for name, text in files() if re.search('gemini', text, re.I) and not is_test(name)
             and name.endswith(('.py', '.toml', '.yml', '.yaml', '.lock', '.txt')) and name.startswith(('backend/', 'frontend/',
             'chatgpt_connection/', 'deploy/', 'docker-compose', 'compose', 'requirements'))}
    assert found <= set(MENTIONS), found - set(MENTIONS)


@pytest.mark.skipif(os.environ.get('MIRUM_NATIVE_GATE_IMAGE') == '1', reason='the gate image has no lock or workflow files')
def test_the_scan_sees_the_files_that_matter():
    seen = {name for name, _ in files()}
    assert {'backend/main.py', 'backend/requirements.txt', 'requirements-linux.lock', 'requirements-release.lock',
            'frontend/app.py', 'docker-compose.yml', '.env.example', 'deploy/fly/backend.fly.toml',
            'backend/Dockerfile', '.github/workflows/ci.yml'} <= seen


@pytest.mark.parametrize('line', [
    'google-genai==2.8.0 \\', 'google_generativeai==0.8.3', 'import google.generativeai as genai', 'from google import genai',
    'url = "https://generativelanguage.googleapis.com/v1beta"', 'GEMINI_API_KEY_HEAVY: ${{ secrets.X }}',
    'key = os.environ["GOOGLE_API_KEY"]', 'OPENAI_API_KEY=', 'importlib.import_module("google.genai")'])
def test_the_scan_finds_each_way_back_in(line):
    assert ways_in(line)
