# Handoff: J3 repair rates on Codex and U4's shared store (offline parts)

- Branch `mel-j3/repair-rates`; plan `docs/plans/2026-12-22-mel-j3-repair-and-u4-shared.md`.
- Built and tested offline: `scripts/mel_j3_repair.py` (slice frozen `0be971f1…`, 90 cases), `scripts/mel_j3r_gate.py`;
  `backend/engineering/program/remote/shared_store.py`, `scripts/mel_u4_shared.py` (pure, builds, publish, check).
- CI: `mel-j3r` and `mel-u4-shared` (quick), `mel-u4-shared-builds` (gate image, mel-j3/ branches only).
- Never: a live Codex call from CI or this repo's automation; a real bucket request without the owner's settings;
  trusting a shared index entry as an answer; sharing the query memo; editing the frozen slice.
- Next: the owner's steps in the plan's last section (Codex sign-in and one command; an Oracle bucket, a Customer
  Secret Key and settings on two machines). Remote build workers and the 256-core criterion need paid x86 machines.
