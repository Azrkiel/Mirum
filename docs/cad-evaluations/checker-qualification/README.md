# Mirum engineering checker: local qualification checkpoint

[Source under test](https://github.com/Azrkiel/Mirum/tree/65c62e02fb3d989a387ce0545d8298aa561f8394) · [Section register](register.md) · [Attempt identities and raw reconstruction](raw-reconstruction.json) · [Restart downloads](restart-downloads.json)

**Decision: retain local opt-in. Not a production or physical qualification.** The numerical study covers an ideal clamped 100 × 20 mm prismatic beam, thickness 6–8 mm, synthetic E = 70,000 MPa, ν = 0.30, 50 N uniformly distributed on the tip face in +Z. The decision concerns signed mean tip displacement only, not strength, fatigue, safety, contact or a real material lot.

| Earlier API attempt (mm) | Displacement (mm) | Recorded outcome | Attempt row elapsed (s) | GET STEP after restart |
|---:|---:|---|---:|---:|
| 8 | 0.27649510 | pass, published | 386.89 | 200 |
| 6 | 0.65330605 | fail, withheld | 566.11 | 404 |
| 7.25 | 0.37104130 | pass, current | 322.60 | 200 |
| 6.56162 | 0.49995054 | inconclusive, withheld | 323.44 | 404 |

The last interval crosses 0.500 mm. The program retained 7.25 mm. Four planned study points, four scored, two numerical passes (2/4 planned, 2/4 scored); these were deliberately mixed controls, not a model success-rate benchmark. The historic review API records exist. The human responses are not independently authenticated by this report. The original repair used a local stock addendum. The new canonical catalogue and objective have source-level and staging tests, not a replacement live approval. No fresh candidate was submitted to validate these changes.

The 6 mm attempt exceeded 420 seconds. The durations are SQLite attempt creation-to-update times, not complete profiling. The updated code applies the remaining budget to grading and inspection, and refuses late promotion. No claim that cancellation cleanup always finishes within 420 seconds. Full resource and fault trials remain required. The local API was restarted after a checked SQLite backup. Both published STEP digests still match their respective measurement inputs. The archived revisions were also retired in an isolated database copy using an advanced retention clock, without active bundles. After removing the copy, both delivery packages restored, all four raw audits reproduced, and both published STEP files passed a fresh geometry reread with study admission disabled. This was not a fresh solve.

## Evidence boundaries

The archived reference check uses deck coordinates, quadratic tip weights and nodal outputs rather than scorer weights. The [protocol](raw-review-protocol.md) predates this product extraction. It does not validate the continuum model, qualify a smaller allowance, or prove original preregistration of every historical test. The independent review requested changes twice. The final targeted static review found the three remaining publication/restore/time checks resolved under the single-owner local filesystem assumption. File stamps are not hostile-writer protection. No independent release approval is claimed.

The first broader run at 2784e77 had 439 passes and six failures: three schema drift checks and three equipment-bay cases. The exporter now includes registry v0.8 and the new revision schema. A process trace showed a bay worker timeout; limiting BLAS and OpenMP fanout kept the original 30-second ceiling. The four native equipment-bay tests subsequently passed at 65c62e0. The UI suite passed 66 tests. A separate GET-only workspace and evidence run passed 12 tests after correcting the backend import mount. Do not add overlapping suites. See [test scope](tests.md).

## Reproduction and remaining decisions

Use a clean Linux amd64 Docker host and a second operator. Obtain the controlled offline worker archive separately. Verify SHA-256 `9fbfa33447d3571ccfb08d72dbe7563e1e1fa06854be3cff2d181013c546a34f` before `docker load -i worker-linux-amd64.tar`. Require OCI index digest `sha256:976669ddd8ade41cf3ed1213704470597149684928a50ed52c99a87c49a07171` and config `sha256:4dc819c4ece60a4e51efd3654ff975f16145fcb57c8c952a3c6f634dffacdba2`; inspect the loaded platform and manifest before running. The original host's runtime reported gmsh 4.8.0, scikit-fem 11.0.0, CadQuery 2.6.1, NumPy 2.2.6 and SciPy 1.15.3. Do not replace the image's Python search path.

From the pinned clean product checkout, with this evidence folder mounted at `/audit`, writable dedicated new evidence space at `/out`, checkout `/workspace` read-only and working directory `/workspace`, run `python -m unittest -v tools.wide_beam_fea.test_committed_controls`, then `python /audit/check_controls.py /out/fresh`. This helper compares exact measured fields as a conservative screen: any difference needs explicit investigation against registered tolerances. It saves independent run digests, not equality claims for timestamped receipts. Only the `--audit-existing` mode was exercised here on all five stored native outputs. A second-host run has not been demonstrated.

The lab needs an identified owner/operator, signed accuracy criterion and coverage, calibrated load/readout and qualified fixture, independent held-out articles and a locked plan. The proposed 0.025 mm tolerance is unsigned. The tray needs an actual assembly, interface datum and allowance, joint/load specification, exposure and clearance, transfer and contact limits. The synthetic checks are not evidence for a real tray or thermal model.
