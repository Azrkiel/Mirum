# Mirum R21 — HOLD research snapshot

Not a production deployment, operator sign-off, or engineering release. The only public implementation tested here is `f828d27cb4aa9310510fb2102c3fb47de611fe1f`, tree `79d66cea954186b4b442bdc64581153565451c60`. No old bench GREEN or R20 native result is counted as R21 evidence.

## Verify offline

Check the **outer ZIP SHA-256** against the value supplied separately before extraction. Extract into a fresh private directory with no concurrent writers. From its root use Python 3.11:

```
python -I -B records/verify_public.py
```

Use the original archive, not an editor or a checkout that converts line endings. For Git-based verification, export the exact source commit to `source/` and the exact independent evidence commit to sibling `records/`, without `.git` directories. Use the externally pinned commits; do not trust a verifier from an unverified download. A nonzero exit is a refusal. No network, service, Git executable or third-party modules are needed for the consistency checks. Optional mutation tests with pytest installed in a separate environment (Bash):

```
cd records
R20_EVIDENCE=evidence PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -B -m pytest -q -p no:cacheprovider test_verify_public.py test_verify_r20.py
```

## Evidence boundaries

- `public-regression.json`: 76 study and 815 integrated passes. The opt-in native trace is separate. These are normalized JUnit identities, not raw logs. No live provider request or genuine operator review is represented.
- `native/`: R21 trace from the immutable source snapshot in the runtime identified by `native.json`. Five candidate geometries, receipts, sealed archive indices, accepted and retained downloads, and one restart refusal. Acceptance checks used synthetic reviews. A withheld geometry is a successful test if that was its expected outcome. The digest and measurement checks do not reconstruct FE fields, measure STEP geometry again or replace solver execution. Full private archives, execution logs and service database are excluded. See `source/docs/cad-evaluations/mq13-trace.md` for the native procedure. A new solve requires the pinned Linux image and an independently recorded run ID.
- `evidence/`: historical R20 comparison only (`2247025ecaad5ee5828ddba7ffed638d8b17a88e`). The public source matches 1,648 of 1,661 R20 files. The private handbook audit directory is omitted; no public rerun of the original text audit is claimed. R20 audit tests, 44 archived controls and 2,012 clause IDs are not new execution or acceptance. `clause-addendum.json` links 30 potentially stale implementation gaps and 13 missing normative citations to relevant code or policy. It supersedes no grade. Links and test identities are checked, not the meaning of every clause. B64.09 remains an explicit curved-mesh qualification gap.
- `public-review-open.json` and `candidate-review.json` preserve the original concerns and scoped follow-up. Publication conditions apply. `verifier-review.json` is the earlier offline checker review, not source approval. Review records are static assessments, not attestations of independent custody. The outer ZIP protects all packaged records against accidental change when compared to an independently obtained digest. A digest is not a signature.

## Operational findings and release gates

The pinned SQLite 3.40.1 probe read the encoded JSON grade. The production grader has a settings probe. GenerationPlans.lookup rejects mismatched session/provider/model/prompt bindings. All six frozen prompts returned no competing route in the pinned offline probe. This does not establish live success. Adding synthetic JSON under backend/telemetry_logs changed the product digest: keep mutable volumes outside the hashed source and qualify production layout before spending live slots. The first routing probe failed to import main before the copied source was on sys.path; the corrected probe asserted the module path. No signed-in slot was consumed.

Tagged process cleanup does not guarantee recovery of untagged descendants. Explicit child environments must not contain secrets. Require single-operator gated study builds, immutable source, independently verified worker isolation, runtime compatibility, resource headroom and security review before deployment. Compatibility changes include tray beam schema /2, the InspectedBayFit design argument, wide-beam job key and PROCESS_TREE_UNAVAILABLE. Do not promote the native kernel or replace the protected product branch.

Software: selected regression and trace only. Numerical: HOLD pending independently preregistered held-out cases, raw field custody, disagreement and allowance review. Physical: HOLD pending measured bench and installed tray evidence. Product: HOLD pending real human decisions, live study, browser attribution and operational review. Handbook: HOLD pending substantive review against the private original and uncovered implementations. Overall: HOLD.
