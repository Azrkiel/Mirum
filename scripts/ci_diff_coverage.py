#!/usr/bin/env python3
"""Report which changed Python lines the CI gate ran. Report only: always exits 0.

Stdlib only. Usage:

  git diff -U0 --no-color BASE HEAD -- '*.py' | \\
      python scripts/ci_diff_coverage.py coverage.json >> "$GITHUB_STEP_SUMMARY"

coverage.json is `coverage json` output from the combined shard data. HEAD must be the
commit the gate measured, so the diff's line numbers match the measured files. A changed
file that coverage doesn't know about (tests, or files outside the measured source) is left
out. Lines coverage can't run (blank lines, comments, docstrings) don't count.
"""
import json
import re
import sys

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
MAX_ROWS = 30


def added_lines(diff_text):
    """{path: set of line numbers added or changed on the new side} from a -U0 diff."""
    out, path = {}, None
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            path = None if target == "/dev/null" else re.sub(r"^b/", "", target)
            continue
        m = _HUNK.match(line)
        if m and path:
            start, count = int(m.group(1)), int(m.group(2) or 1)
            if count:
                out.setdefault(path, set()).update(range(start, start + count))
    return out


def ranges(numbers):
    """[3, 4, 5, 9] -> '3-5, 9'"""
    nums, parts, i = sorted(numbers), [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        parts.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ", ".join(parts)


def analyse(changed, coverage):
    """Rows of (path, covered, missed_line_numbers) for changed files coverage measured."""
    files = coverage.get("files", {})
    rows = []
    for path in sorted(changed):
        info = files.get(path)
        if info is None:
            continue
        executed, missing = set(info.get("executed_lines", ())), set(info.get("missing_lines", ()))
        lines = changed[path]
        hit, miss = lines & executed, lines & missing
        if hit or miss:
            rows.append((path, len(hit), sorted(miss)))
    return rows


def render(rows):
    covered = sum(r[1] for r in rows)
    missed = sum(len(r[2]) for r in rows)
    total = covered + missed
    out = ["### Changed lines the CAD gate ran", ""]
    if not total:
        out.append("No changed Python lines that coverage measures (tests and docs aren't counted).")
        return "\n".join(out) + "\n"
    out.append(f"**{covered} of {total}** changed lines ran ({100 * covered / total:.0f}%). "
               "This is a report, not a merge rule.")
    gaps = [r for r in rows if r[2]]
    if gaps:
        out += ["", "| File | Ran | Changed lines no test ran |", "| --- | --- | --- |"]
        for path, hit, miss in gaps[:MAX_ROWS]:
            out.append(f"| `{path}` | {hit} of {hit + len(miss)} | {ranges(miss)} |")
        if len(gaps) > MAX_ROWS:
            out.append(f"| and {len(gaps) - MAX_ROWS} more files | | |")
    return "\n".join(out) + "\n"


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        with open(argv[0], encoding="utf-8") as f:
            coverage = json.load(f)
        report = render(analyse(added_lines(sys.stdin.read()), coverage))
    except Exception as exc:  # a broken report must never fail the gate
        report = f"### Changed lines the CAD gate ran\n\nNo report: {type(exc).__name__}: {exc}\n"
    sys.stdout.write(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
