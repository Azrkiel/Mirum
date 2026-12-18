"""scripts/ci_diff_coverage.py turns the gate's coverage into a changed-line report."""
import importlib.util
import io
import json
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "ci_diff_coverage", Path(__file__).resolve().parents[2] / "scripts" / "ci_diff_coverage.py")
dc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dc)

DIFF = """diff --git a/backend/a.py b/backend/a.py
index 1..2 100644
--- a/backend/a.py
+++ b/backend/a.py
@@ -10,0 +11,3 @@ def f():
+x
+y
+z
@@ -20 +23 @@ def g():
-old
+new
@@ -30,2 +32,0 @@
-gone
-gone
diff --git a/backend/new.py b/backend/new.py
new file mode 100644
--- /dev/null
+++ b/backend/new.py
@@ -0,0 +1,2 @@
+a
+b
diff --git a/backend/dead.py b/backend/dead.py
deleted file mode 100644
--- a/backend/dead.py
+++ /dev/null
@@ -1 +0,0 @@
-x
"""


def test_added_lines_reads_unified_zero_context_hunks():
    assert dc.added_lines(DIFF) == {"backend/a.py": {11, 12, 13, 23}, "backend/new.py": {1, 2}}


def test_ranges():
    assert dc.ranges([9, 3, 4, 5]) == "3-5, 9"
    assert dc.ranges([1]) == "1" and dc.ranges([]) == ""


def test_analyse_counts_only_lines_coverage_can_run():
    cov = {"files": {
        "backend/a.py": {"executed_lines": [11, 23], "missing_lines": [13, 40]},  # 12 is a comment
        "backend/new.py": {"executed_lines": [], "missing_lines": [1, 2]},
    }}
    rows = dc.analyse(dc.added_lines(DIFF), cov)
    assert rows == [("backend/a.py", 2, [13]), ("backend/new.py", 0, [1, 2])]
    text = dc.render(rows)
    assert "**2 of 5** changed lines ran (40%)" in text
    assert "| `backend/a.py` | 2 of 3 | 13 |" in text and "| `backend/new.py` | 0 of 2 | 1-2 |" in text


def test_files_coverage_does_not_measure_are_left_out():
    rows = dc.analyse({"backend/tests/test_x.py": {1}, "README.md": {1}}, {"files": {}})
    assert rows == []
    assert "No changed Python lines" in dc.render(rows)


def test_main_never_fails(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(DIFF))
    assert dc.main([str(tmp_path / "missing.json")]) == 0
    assert "No report: FileNotFoundError" in capsys.readouterr().out

    p = tmp_path / "coverage.json"
    p.write_text(json.dumps({"files": {"backend/new.py": {"executed_lines": [1, 2], "missing_lines": []}}}))
    monkeypatch.setattr("sys.stdin", io.StringIO(DIFF))
    assert dc.main([str(p)]) == 0
    assert "**2 of 2** changed lines ran (100%)" in capsys.readouterr().out
