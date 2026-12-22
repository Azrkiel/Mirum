# MEL scale U4, distributed half: the shared store client (offline)

Plan: [2026-12-22-mel-j3-repair-and-u4-shared.md](../../../../2026-12-22-mel-j3-repair-and-u4-shared.md). Code:
`backend/engineering/program/remote/shared_store.py`, gate `scripts/mel_u4_shared.py`, tests
`backend/tests/test_mel_u4_shared_store.py`.

No request left the machine: the bucket is a directory or an S3-compatible stand-in on 127.0.0.1. The real bucket on
Oracle's Always Free tier is the owner's to create.

## Local runs (`U4-shared-pure-local.json`, `U4-shared-builds-local.json`)

| Item | Result |
| --- | --- |
| 1. Signature Version 4 | passed: equal to AWS's published IAM and S3 examples |
| 2. Round trips | passed: 60 blobs through both stand-ins in packs, byte-identical; a second publish sends nothing; 8 part sources fetched by hash compile to the same unit graph |
| 3. Poisoned store | passed: a tampered pack, a misaligned index, a malformed index, a wrong secret (HTTP 403), and entries under another OCP wheel, C library or adapter refused; nothing wrong reached a local store |
| 4. Budget | passed: 30 random sequences never pass the request or byte limit; the S3 client sends nothing past its budget; requests start again in a new month, stored bytes stay |
| 5. Two machines | passed: 40 parts (4,000 placements) built on each, about 15 s each on 4 cores; A shared 158 blobs (772,726 bytes) in 1 pack with 3 requests; B compared all 40 parts, 40 equal, 3 requests, nothing taken; a seeded different certificate was found |
| 6. Sizing | passed: 19,318 bytes per part entry, so the 10,000-part model needs about 193 MB in 3 packs: about 7 requests to publish and 7 to check, against each machine's half budget of 20,000 requests and 4 GB a month |
| 7. Frozen outputs | passed: 617 of 617 files unchanged |

## What the free tier cannot do

Oracle's free Ampere A1 machines are ARM, and the pinned kernel wheel has no Linux ARM build; the free AMD micro
machines have 1 GB of memory, under a build worker's 4 GiB. So remote build workers and the 256-core cold build
(proposed) need paid machines, and stay open. The two-machine criterion can be met with the owner's own machines
running the gate image.

## CI

Merged as PR #229 (`b1cc8a7`, head `60cfb62`) with every CI job green, in workflow run 51189397171:

- `mel-u4-shared` (Linux) passes items 1 to 4 and 7 ([U4-shared-pure-ci.json](U4-shared-pure-ci.json)).
- `mel-u4-shared-builds` (gate image, reproducible STEP) passes items 5 and 6
  ([U4-shared-builds-ci.json](U4-shared-builds-ci.json)): 40 of 40 parts equal between the two machines (24 s each),
  the seeded certificate found, 19,318 bytes per entry, so about 193 MB and 7 requests a machine for the 10,000-part
  model, the same as locally.
