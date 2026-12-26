# J3 repair rates on Codex, and U4's shared store on Oracle's free tier

Date: 2026-12-22. Status: merged (PR #229, `b1cc8a7`) with every gate item passing in CI. J3's live run was made by the owner on
2026-12-23: 71 of 90 repairs compile within two attempts ([J3R.md](checked-engineering-v1/phase-3-framework-language/evidence/mel-roadmap/J3R.md)). The Oracle shared store's live steps are still the owner's choice. A control run (no diagnostics in the prompt) was added on
2026-12-23 at Kevin's request, to show whether the diagnostics help; it waits on the owner's run.
Source: Kevin's answer of 2026-12-22 to the question of which stage comes next: "for 1, can you use my codex
subscription, and for 2, can you use oracle cloud's always free tier". Stage 1 is the MEL roadmap's line under M4,
"Measuring live repair rates is J3 and needs Kevin's yes"; stage 2 is the MEL scale plan's U4 distributed half
(store shared between machines, remote workers, the 256-core and two-machine criteria). Basis: `main` at `158abb2`.

Nothing here makes a live call, signs in anywhere, creates an account or a bucket, or spends money. Both stages are
built so that the live part is one command on the owner's own machine.

## What was found first

- **J3's L1 run is already done.** PR #200 (open, stacked on #197 and #198) ran the 88-prompt eval slice live with
  `gpt-6.2-sol` through the app's own ChatGPT connection: 5 of 88 reach L1. That run used the app's OAuth client,
  and its handoff records that a Codex CLI sign-in cannot feed the app. The open part of J3 for MEL is the repair
  rate, which nothing measured yet.
- **`codex exec` fits a repair harness.** It reuses the saved ChatGPT sign-in, runs in a read-only sandbox by
  default, takes the prompt on stdin and constrains the answer with `--output-schema` (OpenAI's non-interactive
  mode page). The same page says not to use ChatGPT sign-in in CI for public or open-source repositories; this
  repository is public (checked 2026-12-22), so the live run is local only.
- **Oracle's free storage fits; its free compute does not.** Always Free gives 50,000 Object Storage API requests a
  month and 10 GB of Standard storage on a paid account (20 GB in all on a free-only one). The free Ampere A1
  machines are ARM, and the pinned kernel wheel (`cadquery-ocp 7.8.1.1.post1`) has no Linux ARM build (PyPI lists
  Linux x86_64, macOS and Windows only), so they cannot run a build. The free AMD micro machines have 1 GB of memory,
  under the 4 GiB a build worker may use. Oracle charges a paid account for use above the free limits, and its pages
  mention no hard spending cap, so this client carries its own budget.

## Decisions (the lead's, under Kevin's delegation)

- **J3 measures a Codex model, not the app's configuration.** The result says how well a current OpenAI model,
  inside Codex's own agent, repairs MEL from M4's repair facts and patch format. It tests the diagnostics; it is not
  a rate for the app's configured provider (the app's README names Gemini; PR #200 used `gpt-6.2-sol`). The run
  records the Codex version and the model flag.
- **The slice is the M4 negatives, stratified.** At most 6 cases per diagnostic code (proposed), from the failing
  M1 to R3 programs, leaving out MEL-C025 (36 cases), whose repair needs a person (M4 gives it no fix). 90 cases in
  18 codes, frozen with SHA-256 `0be971f1…` before any scored run. At most 2 attempts a case (proposed): the second
  sees its own first answer's diagnostic. So a full run needs at most 180 calls; the run refuses to start without
  `--cap`.
- **Three levels, per attempt.** `applied` (the patch is well formed and applies, so it touched nothing the patch
  rules protect), `compiles` (no diagnostic) and `kept_steps` (compiles and keeps every step the failing program
  named). The patched source is never built or certified.
- **Codex is fenced in.** Read-only sandbox, a new empty working directory, `--ignore-user-config` and
  `--ignore-rules` (so no MCP server or rule of the owner's starts), `--ephemeral`, no API key in its environment,
  prompt on stdin, answer by schema. A usage-limit answer pauses the run without scoring that case; `--out` with the
  same directory resumes, and the ledger keeps counting calls across resumes.
- **The shared store carries content and comparisons, never answers.** Under Kevin's "keep rebuilding parts"
  (2026-12-22), a stored build never stands in for a part. What a shared store can still do: carry sources by hash
  between machines (a lock file's imports compile from them, hash-checked), and let a machine compare each of its
  fresh builds with another machine's entry (U4's two-machine criterion, read as a check). The query memo is not
  shared: an index entry mapping inputs to outputs is a claim, and trusting it would let a store change a result.
- **Packs, so requests stay few.** Blobs travel in packs of up to 64 MiB with an index each, so the 10,000-part
  model's build entries (about 193 MB, measured from a real 40-part slice) cost about 7 requests a machine.
- **A budget on the client.** Every request is reserved in a ledger before it is sent; the default stops at 80% of
  the free tier (40,000 requests a month, 8 GB stored; proposed), and each of two machines gets half. Credentials
  come from `MIRUM_SHARED_STORE_*` settings on the machine, are never written or logged, and the bucket must exist
  already.
- **The 256-core criterion stays open.** It is marked proposed and could be revised, but nothing free can run it,
  so it is left as it is and reported rather than replaced with something smaller.

## Gate items

J3 repair harness (`scripts/mel_j3r_gate.py`, CI job `mel-j3r`):

1. The slice is frozen before any scored run: SHA-256 `0be971f1…`, 90 cases, 18 codes, at most 6 a code, none of
   the person-only codes.
2. The loop runs end to end offline: suggested-fix rehearsal over all 90 cases; recorded answers give the expected
   verdicts, including a second attempt that sees its own diagnostic.
3. to 5. The harness tests (11): Codex started read-only in an empty directory without config, rules or keys; the
   ledger never passes its cap across resumes; a usage limit pauses and a resume carries on; provider errors are
   not retried; live runs refused in CI and without `--cap` and `MIRUM_J3R_LIVE=1`.
6. M4's frozen-output check (617 files) unchanged.

U4 shared store (`scripts/mel_u4_shared.py`, CI jobs `mel-u4-shared` and `mel-u4-shared-builds` in the gate image):

1. Signature Version 4 equals AWS's two published examples (IAM and S3).
2. Round trips through a directory and an S3-compatible stand-in that checks every signature and payload hash are
   byte-identical; requests grow with packs, not blobs; sources fetched by hash compile to the same unit graph.
3. Tampered packs, misaligned and malformed indexes, a wrong secret, and entries under another kernel binary, C
   library or adapter are refused; nothing wrong reaches a local store.
4. The budget never passes its limits in random sequences, refuses before sending, and starts again each month.
5. Two machines build a 40-part slice; every part compares equal with the other's shared entry, nothing is taken,
   and a seeded different certificate is found.
6. Sized from item 5's real entries, the 10,000-part model on two machines fits each machine's half budget.
7. M4's frozen-output check unchanged.

## The owner's steps

J3: install the Codex CLI and sign in with the ChatGPT plan (`codex login`), then from a checkout with the backend's
Python packages: `MIRUM_J3R_LIVE=1 python scripts/mel_j3_repair.py live --cap 180 --out <dir>`. The run stops at
Codex's usage limit and the same command resumes it. The `<dir>/summary.json` is the result.

U4: in Oracle Cloud, in the home region: create a private Standard-tier bucket; create a Customer Secret Key (the
S3 compatibility credentials); note the tenancy's Object Storage namespace. Set `MIRUM_SHARED_STORE_OCI_NAMESPACE`,
`..._REGION`, `..._BUCKET`, `..._ACCESS_KEY` and `..._SECRET_KEY` on each machine (never in chat or in the
repository). A budget alert in Oracle's console is a good second guard. Then, on two Linux x86_64 machines with the
same kernel binary (the gate image in Docker on each is the simplest way): `python scripts/mel_u4_shared.py publish`
on one and `python scripts/mel_u4_shared.py check` on the other.
