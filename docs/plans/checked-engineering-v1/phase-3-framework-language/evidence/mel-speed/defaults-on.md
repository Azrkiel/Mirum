# MEL speed settings on by default: evidence

[PR #208](https://github.com/Azrkiel/Mirum/pull/208), branch `mel-speed/defaults-on` from `main` at `7d750a8`.
Headline numbers of every gate: [defaults-on.json](defaults-on.json).

**Result: every gate passed on the PR head (`836baa6`), CI run 50925393305, gate image
`sha256:112a4157e7d7fd0f443139910baad47f8da0d2e3e633d076f88125ff3f3976e0`.** The run tested GitHub's merge
commit of the PR into `main` (`26e1cf8`). No frozen input, target or expected value changed.

## What changed

- **Security review finding 1 on PR #201 (low).** Every warm worker process now carries a fresh
  `MIRUM_PROCESS_TOKEN` and, when an engineering job owner is set, `MIRUM_ENGINEERING_OWNER`, as a one-shot
  build through `ProcessRunner` does. `recover_process_owner` now reaps a warm worker after a server crash, and
  a kill also reaps any process still carrying the token (a descendant that left the worker's process group).
- **Finding 2 (low).** One process holds at most `MIRUM_OCCT_WARM_WORKER_MAX` warm workers (default 4, clamped
  to 1..64; each may use up to 1,536 MiB and keeps at most 512 cached steps). One more raises
  `WarmWorkerLimitReached`; a `ConstructSession` at the cap builds with a one-shot process (same bytes, no
  cache) and asks again at its next build. `close()`, or garbage collection of a worker nobody closed, kills the
  process and frees the slot.
- **Defaults.** `MIRUM_OCCT_WARM_WORKER`, `MIRUM_OCCT_STEP_CACHE` and `MIRUM_OCCT_VERDICT_CACHE` are on when
  unset (on POSIX) and off for any value but `1`. Off POSIX they stay off unless set to `1`.
  `MIRUM_STEP_REPRODUCIBLE` stays off.

The MEL language, the compiler front end and the construct worker script are unchanged.

## Gates (CI run 50925393305)

| Gate | Result |
|---|---|
| S1 stages | 154/154 cold and warm builds ok, 154/154 identical; warm 3.55 s vs cold 154.48 s (97.7% saved, target 30%) |
| S1 front end | corpus p95 1.46 ms (target 5 ms); largest file p95 159.5 ms (target 200 ms) |
| S1 memory | +2.0% over 100 warm builds (target 10%); killed worker restarted, rebuild identical to cold |
| S2 edits | 105/105 rebuilt exactly their written set and equal a cold build; 12/12 renames rebuilt nothing |
| S2 corpus and damage | 154/154 identical, second build reused every step; 25/25 damaged entries caught and rebuilt |
| S2 item 2 (timing) | last-step edit 73.2 ms, 7.2% of a one-shot cold build (1,016.9 ms; target 25%). The script's own `passed: false` is the stricter comparison with a full warm build (40.9%), which S2 reports and does not score, as decided on 2026-12-20 |
| S3 edits (set v2, `c623dc3b…`) | items 1 to 4 passed: 180/180 recheck exactly their written sets, agree, and equal a cold build; 23/23 mutations fresh; 35 clearance verdicts carried, 40 measured |
| S3 corpus, fresh delivery, delivered untouched | 154/154; passed; passed |
| R5 (rerun in the S3 job) | passed: 409/409 programs agree, 69 of 69 exercised seeded faults caught (87 seeded), level never above the rechecker's, every not-evaluated predicate listed, import test passed |

## Tests

- `backend/tests/test_mel_speed_defaults.py` (new, no OCP: the process tests swap the worker script for a
  stand-in that waits on stdin): the settings rule, with a Hypothesis property over any string value; the cap
  setting's parsing; token and owner in the worker's environment, a new token per restart;
  `recover_process_owner` reaping a warm worker; `close()` reaping a descendant in its own session; the cap,
  slot release on `close()` and on garbage collection; a session at the cap building one-shot.
- `test_default_session_is_warm_with_both_caches_and_equals_cold` (CAD gate): with no setting set, a session
  builds in one warm worker with both caches and every revision equals a cold build.
- Four tests that pinned "off by default" now pin "on by default".
- Regression check on the old code (`7d750a8`, same stand-in): the worker's environment had no
  `MIRUM_PROCESS_TOKEN`, a descendant in its own session survived `close()`, and ten workers started with no cap.
- In the native gate shards all 8,772 collected tests ran (8,751 passed, 21 skipped); none of the skips is a
  MEL speed test except the two shared-runner front-end timing rows that report a miss as an expected failure,
  as since S1.

## Still open

- `ConstructSession` is not reachable from any transport, so no server endpoint changed. When one is added,
  its process should set an engineering job owner (`process_owner`) so crash recovery finds its warm workers.
- A worker whose parent dies mid-build finishes that build before it sees its stdin close; only the owner tag
  covers a build that never ends.
