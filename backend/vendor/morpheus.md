# Morpheus in Mirum

Morpheus is Mirum's own CAD kernel, called the Mirum kernel until 24 December
2026. You dream up a part in Reverie, Morpheus gives it shape, and Mirum is the
wonder that comes out. It reaches Mirum in two ways: the Python snapshots in
this folder, and the pinned native binary (`adapters/native_pin.py`,
`native-kernel/`, `Dockerfile.verify`).

A design file chooses the native kernel with `backend = "morpheus";`. The older
`backend = "mirum-native";` means the same.

## What keeps the old name, and when it changes

| Kept | Why | Changes |
|---|---|---|
| Backend ID `mirum-native`, records `mirum_kernel_v0_1` and `v0_2`, reports `mirum_native_*`, version labels `mirum-native-commit` and `-sha256` | Saved programs, locks and registries hold them, and most are hashed there. | Never by a rename. |
| `vendor/mirum_kernel/` and `vendor/mirum_editable_plate.py` | Unmodified snapshots of commits from before the rename. The delivered verifier and the beam verifier read them by path, and saved evidence is bound to the file hashes of those verifiers, so even a changed import would mark finished results stale. | With the next snapshot, which changes those hashes anyway. It becomes `vendor/morpheus/`. |
| `native_pin.py`, the image address, `/opt/mirum-native/bin/mirum-native`, `native-kernel/mirum-native.sha256` | They describe the pinned binary, which was built before the rename and calls itself `mirum-native`. | With the next pin: set `name='morpheus'` for the new pin only, and take the new path `/opt/morpheus/bin/morpheus`. Older pins keep their name. |
| `MIRUM_NATIVE_KERNEL`, `MIRUM_NATIVE_BIN` and the test switches | They are Mirum's settings. Someone may have them set. | No plan. |
| `Azrkiel/mirum-kernel` | The repository's address. | If the owner renames the repository. |
| Dated plans, evidence and handoffs | They record work done under the old name. | Never. |

## Snapshots

The equipment-bay worker vendors the Python kernel from Azrkiel/mirum-kernel at
`25c232fdfc7114dd371a2c964f417eb98e8d4a71`. The adjacent Python package is an
unmodified snapshot. The two upstream JSON fixtures live under
`engineering/fixtures/equipment_bay`. Updating these files requires updating
`KERNEL_REVISION` and replaying the equipment-bay tests. Mirum owns review,
publication and promotion.

The editable plate worker vendors only `mirum_kernel/editable_plate.py` as
`mirum_editable_plate.py` from kernel commit
`6a68e99c67b99375f2a49a794f5d44464c6307e3`. The product's Reverie fixtures and
native acceptance tests bind it to the editable plate capability and its
reviewed width edits. [M1 acceptance](../../docs/plans/checked-engineering-v1/phase-3-framework-language/handoffs/editable-plate.md)

The M3 structural slice vendors `beam_fea.py` and `structural.py` from
Azrkiel/mirum-kernel at `79f3517f3d447fceb27927427955390bfdd1a813`.
The package initializer also comes from that revision and loads bay CAD
dependencies only when the exchange or inspection API is called. Mirum’s
reference beam entry point calls this same solver. [M3 verification](../../docs/plans/checked-engineering-v1/phase-3-framework-language/handoffs/structural-cantilever.md)

The M3 thermal bar vendors the unmodified module
`mirum_kernel/thermal.py` from kernel commit
`35b158ff7a6d97231f87d1a25f404f19d31bd9bb`. It uses the existing
`structural.py` canonical digest helper. Mirum normalizes the reviewed
quantities, witnesses the as-built STEP, and recomputes the thermal evidence
before promotion. [Thermal verification](../../docs/plans/checked-engineering-v1/phase-3-framework-language/handoffs/thermal-bar.md)
