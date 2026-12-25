# Product study: public plate pilot

The question is whether a product route delivers a STEP that passes the existing mechanical grader. This is not the kernel gate, a held-out benchmark, or a structural qualification. Keep three experiments separate: public fixture calibration, freeform generation, and checked editable-plate form. Do not compare them as interchangeable model attempts.

Run from `backend/` in Mirum's Linux CAD environment. Use a trusted, single-owner directory, outside the authoring system's workspace. The author never needs access to the ledger, reference geometry, grader, or repair solution. Do not enable retrieval or learning from evaluation inputs in a held-out study. This public smoke protocol does not enforce or certify model-side isolation.

```bash
study() { python -m cad_evaluations.study "$@"; }
# Keep the printed pin outside the run directory before creating any submissions.
pin=$(study freeze /tmp/calibration --case plate-01-repair --repeats 3 \
  --mode calibration --system known-controls --model none)
study control /tmp/calibration "$pin" plate-01-repair-r1 reference
study control /tmp/calibration "$pin" plate-01-repair-r2 starter
study report /tmp/calibration "$pin" > calibration-report.json
```

Expected: three planned, two submitted, two scored, one passed. The shifted bore fails the first clearance and seat predicates. The absent slot stays `missing`. The report includes exact STEP digests, measurements, and the grader's version information; the candidate bytes remain in the slot directory. A mismatched manifest, altered STEP, duplicate slot, or changed case/grader identity is not a new score.

```bash
# Use a suitably isolated Mirum server at 127.0.0.1:8000, reachable from this runtime.
# --model records an operator-declared label. It does not select or attest the server's model.
pin=$(study freeze /tmp/product --mode product --system mirum-generate \
  --model server-configured-unverified --repeats 1 --timeout-s 120)
study run /tmp/product "$pin"
study report /tmp/product "$pin" > product-report.json
```

`mirum-generate` sends the published design brief to `/generate`, reads the completion event, and downloads the STEP from the same loopback origin. The report independently grades the submitted bytes. A repair needs its defective starter; the freeform route does not accept STEP input and is marked `unsupported` without making a generation request. There is no silent conversion to a design task. The client does not pass credentials, contact a remote deployment, or execute model-generated code. Do not expose an unauthenticated server externally. Client timeout bounds client work, not server-side compute or provider spend.

`--system editable-plate-form --model none` measures a different deterministic product route. It maps only exactly expressible requirements to the checked engineering form and acknowledges the draft as a study operator, not a human. The public design requires centers at X ±28 and Y ±17 mm; this product form at 80 mm width offers X ±30 and Y ±15 mm. It must return `unsupported`, **not** move the holes. Neither form nor freeform adapter supports starter-file ingestion here.

**Reading the result:** `pass_rate_planned` measures delivery over all scheduled slots, including infrastructure and unsupported outcomes. `pass_rate_scored` measures functional success only among scored STEP files; it is null when none were scored. Preserve the rows: a service failure, a missed submission, an inadmissible STEP, and a measured geometric failure are not equivalent. A successful CLI invocation means the experiment was recorded, not that the product passed. If a process stops between attempts, run `report`; do not relaunch or overwrite attempts. Use a new manifest/directory for a new run. The report re-grades from disk each time; archive the first report to preserve observations. Pins are content identities, not signatures. Record product revision, deployed image digest, actual model settings and cost separately before making model-comparison claims.

No change to the kernel pin or frozen T/S cases is needed. A later adapter gets its own frozen system identity and product-level cases, only after the capability is actually exposed.
