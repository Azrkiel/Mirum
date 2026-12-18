#!/usr/bin/env python3
"""Deterministic test sharding and completeness check for the native CI gate.

Stdlib only. Subcommands:

  collect --out FILE
      Collect the offline gate's node IDs (same pytest args as Dockerfile.verify's
      CMD) and write them, one per line.
  run --shard N --total M --out DIR
      Collect, pick this shard's test FILES, run them, and write
      DIR/shard-N.json with "shard", "exit_code", "ids", "counts", and "skipped".
      "ids" includes skipped tests, and "skipped" records their IDs and reasons.
  check --all FILE REPORT.json...
      Fail unless every shard exited 0 and the union of executed IDs equals the
      collected set exactly (nothing lost, nothing duplicated, nothing extra).
      Print the skipped test IDs and reasons from the shard reports.
  hints REPORT.json...
      Print a HINTS dict (seconds per test file, from "file_seconds" in the shard
      reports) to paste below, so the next runs balance by measured time.

Sharding is by whole file (so module/class fixtures stay together): files are
sorted by weight and greedily placed on the lightest shard (LPT). A file's weight
is its HINTS entry in seconds; a file with no entry is weighted by its collected
test count times the seconds per test of the hinted files (so a new file still
lands sensibly). The result depends only on the collected set and HINTS.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

# Keep in sync with Dockerfile.verify CMD (the gate's pytest invocation).
BASE_ARGS = ["-q", "-p", "no:cacheprovider", "--tb=short",
             "--ignore-glob=backend/tests/test_regen_*.py"]

# Per-file weights in seconds, measured in CI with `ci_shard.py hints` from the shard
# reports. Refresh when shards drift apart; stale or missing entries only cost balance.
HINTS: dict = {}

_ID_RE = re.compile(r"^\S+\.py::.+$")


def file_of(node_id):
    return node_id.split("::", 1)[0]


def parse_collect(text):
    return [ln.rstrip("\r") for ln in text.splitlines() if _ID_RE.match(ln.rstrip("\r"))]


def assign(ids, total, hints=None):
    """Return `total` lists of node IDs; each file lands wholly in one shard."""
    hints = HINTS if hints is None else hints
    by_file = {}
    for i in ids:
        by_file.setdefault(file_of(i), []).append(i)
    hinted = [f for f in by_file if f in hints]
    hinted_tests = sum(len(by_file[f]) for f in hinted)
    rate = (sum(float(hints[f]) for f in hinted) / hinted_tests) if hinted_tests else 1.0
    rate = rate if rate > 0 else 1.0
    weights = {f: float(hints[f]) if f in hints else len(v) * rate for f, v in by_file.items()}
    shards = [[] for _ in range(total)]
    loads = [0.0] * total
    for f in sorted(by_file, key=lambda f: (-weights[f], f)):
        n = min(range(total), key=lambda k: (loads[k], k))
        shards[n].extend(sorted(by_file[f]))
        loads[n] += weights[f]
    return shards


def shard_files(ids, shard, total, hints=None):
    return sorted({file_of(i) for i in assign(ids, total, hints)[shard]})


def check(all_ids, runs):
    """Return a list of problems (empty means complete and green)."""
    problems = []
    if not all_ids:
        problems.append("collected set is empty")
    seen = {}
    for n, r in enumerate(runs):
        if r is None:
            problems.append(f"shard {n}: no report (shard did not finish)")
            continue
        if r.get("exit_code") != 0:
            problems.append(f"shard {n}: pytest exit code {r.get('exit_code')}")
        for i in r.get("ids", []):
            seen.setdefault(i, []).append(n)
    want = set(all_ids)
    missing = sorted(want - set(seen))
    extra = sorted(set(seen) - want)
    dups = sorted(i for i, s in seen.items() if len(s) > 1)
    if missing:
        problems.append(f"{len(missing)} collected test(s) missing from shards, e.g. {missing[:5]}")
    if extra:
        problems.append(f"{len(extra)} unexpected test(s) ran, e.g. {extra[:5]}")
    if dups:
        problems.append(f"{len(dups)} duplicate test(s) ran in several shards, e.g. {dups[:5]}")
    return problems


def hints_from(runs):
    """Merge "file_seconds" from shard reports into a HINTS dict (seconds, 1 decimal, at least 0.1)."""
    out = {}
    for r in runs:
        for f, t in ((r or {}).get("file_seconds") or {}).items():
            out[f] = out.get(f, 0.0) + float(t)
    return {f: max(0.1, round(t, 1)) for f, t in sorted(out.items())}


def format_hints(hints):
    lines = ["HINTS: dict = {"]
    lines += [f"    {f!r}: {t}," for f, t in hints.items()]
    lines.append("}")
    return "\n".join(lines)


def _collect():
    p = subprocess.run([sys.executable, "-m", "pytest", *BASE_ARGS, "--collect-only"],
                       capture_output=True, text=True)
    ids = parse_collect(p.stdout)
    if p.returncode != 0 or not ids:
        sys.stderr.write(p.stdout[-4000:] + p.stderr[-4000:])
        raise SystemExit(f"collection failed (exit {p.returncode}, {len(ids)} ids)")
    return ids


class _Recorder:
    def __init__(self) -> None:
        self.outcomes = {}
        self.skipped: dict[str, str] = {}
        self.file_seconds: dict[str, float] = {}

    def pytest_runtest_logreport(self, report) -> None:
        f = file_of(report.nodeid)
        self.file_seconds[f] = self.file_seconds.get(f, 0.0) + float(getattr(report, "duration", 0.0) or 0.0)
        if report.outcome == "skipped":
            longrepr = report.longrepr
            if isinstance(longrepr, tuple) and len(longrepr) == 3 and isinstance(longrepr[2], str):
                reason = longrepr[2].removeprefix("Skipped: ")
            else:
                reason = str(longrepr)[:300]
            self.skipped[report.nodeid] = reason

        if report.when == "setup":
            self.outcomes[report.nodeid] = report.outcome  # setup skips may have no call report
        elif report.when == "call":
            self.outcomes[report.nodeid] = report.outcome
        elif report.outcome == "failed":  # teardown error
            self.outcomes[report.nodeid] = "failed"


def _run(shard, total, out):
    import pytest

    ids = _collect()
    files = shard_files(ids, shard, total)
    mine = {i for i in assign(ids, total)[shard]}
    print(f"[ci_shard] shard {shard}/{total}: {len(files)} files, {len(mine)} of {len(ids)} tests",
          flush=True)
    rec = _Recorder()
    code = int(pytest.main([*BASE_ARGS, *files], plugins=[rec]))
    counts = {}
    for o in rec.outcomes.values():
        counts[o] = counts.get(o, 0) + 1
    skipped = [
        {"id": nodeid, "reason": reason}
        for nodeid, reason in sorted(rec.skipped.items())
    ]
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / f"shard-{shard}.json").write_text(
        json.dumps({"shard": shard, "exit_code": code, "ids": sorted(rec.outcomes),
                    "counts": counts, "skipped": skipped,
                    "file_seconds": {f: round(t, 2) for f, t in sorted(rec.file_seconds.items())}}),
        encoding="utf-8")
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--out", required=True)
    r = sub.add_parser("run")
    r.add_argument("--shard", type=int, required=True)
    r.add_argument("--total", type=int, required=True)
    r.add_argument("--out", required=True)
    k = sub.add_parser("check")
    k.add_argument("--all", required=True)
    k.add_argument("reports", nargs="+")
    h = sub.add_parser("hints")
    h.add_argument("reports", nargs="+")
    a = ap.parse_args(argv)

    if a.cmd == "collect":
        Path(a.out).write_text("\n".join(_collect()) + "\n", encoding="utf-8")
        return 0
    if a.cmd == "run":
        return _run(a.shard, a.total, a.out)
    if a.cmd == "hints":
        print(format_hints(hints_from(json.loads(Path(p).read_text(encoding="utf-8")) for p in a.reports)))
        return 0
    all_ids = [ln for ln in Path(a.all).read_text(encoding="utf-8").splitlines() if ln]
    runs = []
    for p in a.reports:
        runs.append(json.loads(Path(p).read_text(encoding="utf-8")) if Path(p).is_file() else None)
    problems = check(all_ids, runs)
    totals = {}
    skipped = []
    for run in runs:
        if run is None:
            continue
        for o, n in (run.get("counts") or {}).items():
            totals[o] = totals.get(o, 0) + n
        skipped.extend(run.get("skipped", []))
    print(f"collected={len(all_ids)} executed_counts={totals}")
    for skip in sorted(skipped, key=lambda skip: skip["id"]):
        reason = " ".join(skip["reason"].splitlines())
        print(f"SKIPPED {skip['id']} :: {reason}")
    print(f"skipped_total={len(skipped)}")
    for p in problems:
        print(f"FAIL: {p}")
    if not problems:
        print("OK: shards cover the collected set exactly")
    return 1 if problems else 0


if __name__ == "__main__":
    # Running as a script puts scripts/ on sys.path[0]; keep it from shadowing test imports.
    here = str(Path(__file__).resolve().parent)
    sys.path[:] = [p for p in sys.path if str(Path(p or ".").resolve()) != here]
    raise SystemExit(main())
