"""scripts/ci_docs_only.py decides when CI may skip the CAD gate, so a wrong "true" hides real failures."""
import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "ci_docs_only", Path(__file__).resolve().parents[2] / "scripts" / "ci_docs_only.py")
ci_docs_only = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ci_docs_only)


@pytest.mark.parametrize("path", [
    "README.md", "CLAUDE.md", "AGENTS.md", "TODO-2026-05-15-2221.md",
    "docs/plans/checked-engineering-v1/phase-3-framework-language/STATUS.md",
    "docs/testing/regen-chamber-testers.md",
    ".claude/handoffs/2026-11-09-2203.md", ".claude/settings.json",
    ".github/pull_request_template.md",
])
def test_documentation_paths(path):
    assert ci_docs_only.is_doc(path)
    assert ci_docs_only.docs_only([path])


@pytest.mark.parametrize("path", [
    "RELEASE.md",  # executed by test_run_release_md
    "docs/cad-evaluations/wide-beam-cli-protocol.md",  # read by backend/cad_evaluations
    "docs/testing/cem-coordinate-window-results.json",  # copied into the gate image
    "docs/plans/checked-engineering-v1/phase-3-framework-language/examples/beam.mir",
    "deploy/fly/README.md",  # read by e2e/test_fly_release.py
    "backend/tests/README.md",
    "backend/cad_utils.py", "Dockerfile.verify", ".github/workflows/ci.yml", "pytest.ini",
])
def test_code_paths(path):
    assert not ci_docs_only.is_doc(path)
    assert not ci_docs_only.docs_only(["README.md", path])


def test_empty_change_is_not_docs_only():
    assert not ci_docs_only.docs_only([])
    assert not ci_docs_only.docs_only(["", "  "])


def test_windows_separators_and_whitespace():
    assert ci_docs_only.docs_only(["docs\\plans\\x.md\r", " README.md "])
