#!/usr/bin/env python3
"""Decide whether a change touches only documentation, so CI can skip the CAD gate.

Stdlib only. Usage:

  git diff --name-only BASE...HEAD | python scripts/ci_docs_only.py

Prints "true" when every path is documentation and "false" otherwise (an empty list
is "false", so a run with nothing to compare never skips). Documentation means:

  - Markdown at the repository root, except RELEASE.md (test_run_release_md runs it)
  - Markdown under docs/, except docs/cad-evaluations/ (code reads those protocols)
  - anything under .claude/
  - .github/pull_request_template.md

Everything else, including Markdown inside code directories and every non-Markdown
file under docs/ (tests read docs/testing/*.json and docs/plans/**/*.mir), counts as code.
"""
import sys

_NOT_DOCS = {"RELEASE.md"}
_CODE_DOC_DIRS = ("docs/cad-evaluations/",)
_DOC_FILES = {".github/pull_request_template.md"}


def is_doc(path: str) -> bool:
    p = path.strip().replace("\\", "/")
    if p in _DOC_FILES or p.startswith(".claude/"):
        return True
    if not p.endswith(".md"):
        return False
    if "/" not in p:
        return p not in _NOT_DOCS
    return p.startswith("docs/") and not p.startswith(_CODE_DOC_DIRS)


def docs_only(paths) -> bool:
    paths = [p for p in (x.strip() for x in paths) if p]
    return bool(paths) and all(is_doc(p) for p in paths)


if __name__ == "__main__":
    print("true" if docs_only(sys.stdin.read().splitlines()) else "false")
