# Wide-beam integration report

**Handback · 10 December 2026.** The offline checker implemented in [PR #177](https://github.com/Azrkiel/Mirum/pull/177) has native solver evidence for five delivered STEP controls. On the pinned baseline, this handback independently reread all five solids, checked their receipt and source bindings, and reproduced all five dispositions from the saved refinement results. The reviewed product workflow described in handbook Section 21 remains open. No wide-beam product job ID, reviewed revision, promoted STEP download, cancellation trace or laboratory measurement was produced by this replay.

## Revisions and files

| Role | Mirum commit |
|---|---|
| Predeclared qualification gates | [`d612dd776cf2c205c736335664a4816f46658cb2`](https://github.com/Azrkiel/Mirum/commit/d612dd776cf2c205c736335664a4816f46658cb2) |
| Offline CLI implementation | [`9de8d97cda12cbd6534b2406f3611691fca2d2c7`](https://github.com/Azrkiel/Mirum/commit/9de8d97cda12cbd6534b2406f3611691fca2d2c7) |
| PR #177 head containing fixtures, receipts and results | [`b7eba2e985bd67ce8f3e488c707ee99cee396e1c`](https://github.com/Azrkiel/Mirum/commit/b7eba2e985bd67ce8f3e488c707ee99cee396e1c) |
| PR #177 merge | [`46bb7b34bfcb1b864f4e4c94f5265ba7a01ef224`](https://github.com/Azrkiel/Mirum/commit/46bb7b34bfcb1b864f4e4c94f5265ba7a01ef224) |
| Checkout used for the independent STEP and receipt replay below | [`2d64f4d3338f44287b6e5b9c3e68f06c589fadfa`](https://github.com/Azrkiel/Mirum/commit/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa) |

PR #177 added the case and CLI in `backend/cad_evaluations/`, the CLI tests in `tools/wide_beam_fea/test_wide_beam_cli.py`, and qualification records under `docs/cad-evaluations/`. This report is a documentation-only handback. The original pilot had already supplied the primary and reference solvers. [Implementation diff](https://github.com/Azrkiel/Mirum/pull/177/files) · [Registered protocol](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-cli-protocol.md) · [Original benchmark](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-cli-results.md)

## Requirement and attempt evidence

Case `wide-cantilever-50n`, contract `mirum-cad-wide-beam-v1`, canonical case SHA-256 `8f18af1208e73733b9c3aaf07d4b3ed83d9c959f47e368f32d935b13684e0820`. A 100 × 20 mm uniform rectangular prism is fixed on its entire root face. Uniform traction on the opposite face carries a 50 N resultant in +Z. The material is linear elastic with E = 70,000 MPa and ν = 0.30. Compare the area-weighted mean +Z displacement with 0.500 mm. A pass requires the entire numerical interval below the limit, a fail requires the entire interval above it, and contact gives an inconclusive result.

| Offline attempt and receipt | STEP input (thickness) | Primary mean (mm) | Numerical interval (mm) | Verdict | Native scoring wall (s) | Peak process RSS (GiB) |
|---|---|---:|---:|---|---:|---:|
| [weak](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-cli-evidence/weak.json) | [6 mm](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-evidence/6mm.step) | 0.653306050 | 0.649794458–0.656817641 | fail | 354.76 | 3.72 |
| [lower-interior](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-cli-evidence/lower-interior.json) | [6.25 mm](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-cli-evidence/lower-interior.step) | 0.578234837 | 0.575158114–0.581311561 | fail | 236.53 | 3.69 |
| [borderline](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-cli-evidence/borderline.json) | [6.56162 mm](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-cli-evidence/borderline.step) | 0.499950538 | 0.497322332–0.502578744 | inconclusive | 244.52 | 3.61 |
| [alternate](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-cli-evidence/alternate.json) | [7.25 mm](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-cli-evidence/alternate.step) | 0.371041302 | 0.369138177–0.372944427 | pass | 149.23 | 3.58 |
| [reference](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-cli-evidence/reference.json) | [8 mm](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-evidence/8mm.step) | 0.276495102 | 0.275110288–0.277879916 | pass | 214.83 | 3.16 |

Each linked receipt records the exact STEP digest, canonical receipt digest, mesh identities, boundary witnesses and runtime. The borderline STEP has SHA-256 `992f3e3bd8d6f57db31f8d4fd7c3d96a719d46b709658f25ba2c3d3db6183351`. Its nominal margin is +0.000049462 mm. Its allowance is 0.002628206 mm, so rounding the point estimate before evaluation would lose the evidence that drives the decision. [Digest manifest](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-cli-evidence/verification.json)

## Which checks ran with a solver

| Activity | Execution and scope |
|---|---|
| Archived native qualification in PR #177 | Real scikit-fem/SciPy solutions at four refinements and real Gmsh/CalculiX solutions at three refinements per candidate, plus a reference tensile patch. The PR records successful raw-artifact audits for all five controls, 28 CLI/pilot tests in the FEA image and 102 regression tests in the base image. Suite totals include other kinds of tests. |
| Independent replay for this report | Real OpenCASCADE STEP import via CadQuery, SHA-256 and full-precision arithmetic on the committed results. All five checks passed. The host had no pinned FEA image installed. The replay used no native FEA solves and did not regenerate the archived mesh, deck or nodal files. |
| Separate numerical review | A 3D polynomial Ritz solve on the ideal 6.56162 mm prism reached 0.500140 mm and 0.500227 mm at its two highest orders. Both fall inside the recorded interval. This review calculation used the declared geometry and material independently of the CLI. It supplies no product receipt. |
| Reviewed delivery and physical validation | Pending. A simulator receipt alone cannot establish review, settlement, recovery or measured physical behavior. |

## Reproduce the handback

In a clean checkout, run the following using Python with CadQuery and its OpenCASCADE bindings. The handback used CadQuery 2.7.0 for this independent reader. The commands exercise the same five controls as the native benchmark. They use the full recorded precision before printing.

```bash
git clone https://github.com/Azrkiel/Mirum.git mirum-report-replay
cd mirum-report-replay
git checkout --detach 2d64f4d3338f44287b6e5b9c3e68f06c589fadfa
python - <<'PYTHON'
from hashlib import sha256
from math import isclose, log2
from pathlib import Path
import json
import cadquery as cq
from OCP.STEPControl import STEPControl_Reader
from OCP.IFSelect import IFSelect_RetDone


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def canon(obj):
    return sha256(json.dumps(obj, allow_nan=False, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


root = Path.cwd()
base = root / "docs/cad-evaluations"
evidence = base / "wide-beam-cli-evidence"
pilot = base / "wide-beam-evidence"
controls = [("weak", pilot / "6mm.step", 6, "fail"),
            ("lower-interior", evidence / "lower-interior.step", 6.25, "fail"),
            ("borderline", evidence / "borderline.step", 6.56162, "inconclusive"),
            ("alternate", evidence / "alternate.step", 7.25, "pass"),
            ("reference", pilot / "8mm.step", 8, "pass")]
case = json.loads((root / "backend/cad_evaluations/wide-beam-v1.json").read_bytes())
verify = json.loads((evidence / "verification.json").read_bytes())
for name, step, depth, decision in controls:
    rec = json.loads((evidence / (name + ".json")).read_bytes())
    identity = rec.pop("receipt_sha256")
    assert identity == canon(rec) == verify["samples"][name]["receipt_sha256"]
    binding = rec["binding"]
    assert binding["step_sha256"] == file_hash(step) and binding["case_sha256"] == canon(case)
    assert all(file_hash(root / k) == v for k, v in binding["sources_sha256"].items())
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(step)) == IFSelect_RetDone
    assert reader.NbRootsForTransfer() == reader.TransferRoots() == 1
    shape = cq.Shape.cast(reader.OneShape())
    assert shape.isValid() and len(shape.Solids()) == 1
    faces, box = shape.Faces(), shape.BoundingBox()
    assert len(faces) == 6 and all(f.geomType() == "PLANE" for f in faces)
    assert len(shape.Edges()) == 12 and len(shape.Vertices()) == 8
    dims = (box.xlen, box.ylen, box.zlen)
    assert all(abs(a - b) < 1e-6 for a,b in zip(dims,(100,20,depth)))
    assert isclose(shape.Volume(), 100*20*depth, rel_tol=1e-9)
    for x, n in [(0,-1),(100,1)]:
        end, = [f for f in faces if abs(f.Center().x-x) < 1e-7]
        assert isclose(end.Area(), 20*depth, rel_tol=1e-9) and isclose(end.normalAt().x,n)
    p, r = [[row["mean_tip_displacement_mm"] for row in rec[k]] for k in ("primary","reference")]
    assert len(p)==4 and len(r)==3
    assert all(m["step_sha256"] == file_hash(step) for k in ("primary","reference") for m in rec[k])
    dp, dr, cross = p[-1]-p[-2], r[-1]-r[-2], abs(p[-1]-r[-1])
    U = max(0.001,2*abs(dp),2*abs(dr),cross)
    d = p[-1]
    lo, hi = d-U, d+U
    status = "pass" if hi < 0.5 else "fail" if lo > 0.5 else "inconclusive"
    v = rec["measurement"]
    assert status == v["status"] == rec["status"] == decision
    assert (lo,hi) == tuple(v["displacement_interval_mm"])
    assert d == v["displacement_mm"] and U == v["numerical_uncertainty_mm"]
    assert 0.5-d == v["signed_margin_mm"]
    hand = 4*50*100**3/(70000*20*depth**3)
    assert abs(hand-v["euler_bernoulli_mm"])<1e-10
    print(f"{name}: {dims} EB={hand:.9f} d={d:.9f}, U={U:.9f}, d±U=[{lo:.9f},{hi:.9f}], {status}; U/cross={U/cross:.2f}; order(p,r)={log2((p[-2]-p[-3])/dp):.3f},{log2((r[-2]-r[-3])/dr):.3f}",flush=True)
PYTHON
```

## Replay the native score and artifact audit

From the pinned checkout on a Docker host with the registered Linux/amd64 image already available, run this Bash block. It creates a fresh results directory and uses a separate container for each score and audit. The results mount must be writable by the image user. The image ID, resource limits and pinned rebuild inputs are documented in the [pilot setup](https://github.com/Azrkiel/Mirum/blob/2d64f4d3338f44287b6e5b9c3e68f06c589fadfa/docs/cad-evaluations/wide-beam-pilot-results.md). This block is the native reproduction procedure. The results in the table are the archived benchmark measurements.

```bash
set -euo pipefail
image=sha256:976669ddd8ade41cf3ed1213704470597149684928a50ed52c99a87c49a07171
results=$(mktemp -d)
# The pinned image runs as UID/GID 10001. Grant it access to this fresh output directory.
sudo chown 10001:10001 "$results"
run=(docker run --rm --network none --memory 8g --platform linux/amd64
     -w /workspace --mount "type=bind,source=$PWD,target=/workspace,readonly"
     --mount "type=bind,source=$results,target=/results" "$image")
cli=(python -m cad_evaluations.wide_beam)
base=docs/cad-evaluations
for item in weak:wide-beam-evidence/6mm.step:fail \
            lower-interior:wide-beam-cli-evidence/lower-interior.step:fail \
            borderline:wide-beam-cli-evidence/borderline.step:inconclusive \
            alternate:wide-beam-cli-evidence/alternate.step:pass \
            reference:wide-beam-evidence/8mm.step:pass
do
  IFS=: read -r name step expected <<< "$item"
  "${run[@]}" "${cli[@]}" score "$base/$step" "/results/$name"
  "${run[@]}" "${cli[@]}" verify "$base/$step" "/results/$name/receipt.json" --artifacts "/results/$name"
  "${run[@]}" python -c 'import json,sys
with open(sys.argv[1]) as f: observed=json.load(f)["status"]
if observed != sys.argv[2]: raise SystemExit(f"unexpected verdict: {observed}")' "/results/$name/receipt.json" "$expected"
done
"${run[@]}" python -m pytest -q -p no:cacheprovider \
  tools/wide_beam_fea/test_wide_beam_cli.py tools/wide_beam_fea/test_replay.py
```

## Section 21 completion record

**Digital baseline.** All five saved results passed the independent file-level replay. PR #177 records five fresh original native scores and their artifact audits. A new five-control native replay on the integration host remains outstanding. Record the image identity, host limits, peak scratch, aggregate CPU and full workflow latency on that run. The benchmark times above cover scoring only.

**Product handback still required.** Through a normal local, opt-in product session, publish an 8 mm baseline, review a 6 mm edit and retain the baseline after the failed check. Approve a permitted 7.25 mm repair, compare the measured STEP thickness to the reviewed selection, then score and audit its exact download. Submit the 6.56162 mm control and preserve the last accepted head after its inconclusive result. Record program, job, parent, candidate and published revision IDs, fixed requirements, source and worker commits, receipt and archive identities, and downloaded STEP hashes. Exercise cancellation, stale completion, resource exhaustion and recovery on that same publication path. Link those traces from the product implementation PR when available.

**Physical scope.** The engineering owner sets the intended use and acceptable prediction error before bench validation. A held-out comparison with calibrated force, fixture motion, measured span and article dimensions is still required for an as-built accuracy claim.

## Fresh native replay — 10 December 2026

Source `87e05d9d0637a76a99c78ade953bc7c7705f2e55`, Linux/amd64 image `sha256:976669ddd8ade41cf3ed1213704470597149684928a50ed52c99a87c49a07171`. Used the score and `verify --artifacts` commands above, separately per control, with a read-only checkout, fresh writable results, no network, one numerical thread and `--memory 8g`. Each audited STEP hash was independently matched to `git show <source>:<input>`, and each canonical receipt digest recomputed. [Hash and resource ledger](wide-beam-replay-20261210/native-summary.json); sibling directories contain fresh receipts and audit output. Wall/CPU describe scoring, not product latency. Final bytes are score directory bytes, not peak scratch. Raw solver directories retained on the original host, not in Git.

|Control|Scientific result|Interval (mm)|Wall (s)|CPU (s)|Peak process RSS (KiB)|Container peak (bytes)|
|---|---|---|---:|---:|---:|---:|
|weak|fail|0.649794458–0.656817641|401.41|398.40|4422356|4557598720|
|lower-interior|fail|0.575158114–0.581311561|230.07|227.60|3779044|3830439936|
|borderline|inconclusive|0.497322332–0.502578744|223.34|221.17|3796468|3708882944|
|alternate|pass|0.369138177–0.372944427|190.04|188.40|3750100|3599011840|
|reference|pass|0.275110288–0.277879916|200.02|198.70|3808336|3593474048|

The extracted Appendix B archived checks independently returned the five expected dispositions. `python -m pytest -q -p no:cacheprovider backend/tests/test_program_structural_native.py` in the FEA image: 4 passed, 3 warnings; diagnostic M3 regression, not product-image qualification. No wide-beam reviewed job, candidate revision, accepted head, browser download or physical measurement was produced. D1–D7/R1–R7 product qualification remains open. Starter patch, pre-edit test and original plan were not present at the source commit. No change to production behavior.

## 11 December intake — local evidence addendum

Lead re-ran `python summarize.py` from evidence root: five offline STEP/canonical receipts matched, not new scores. GitHub contents API verified report and summary at 9bdac6ee (blobs 1ac5f72f8f58d121487fad90c4e7e227a759e7b2 and e81baa0c3690e885142e9d347976753f543161cf). From baseline read-only /workspace, no network, memory 8g: `python -m pytest -q --tb=short -p no:cacheprovider backend/tests/test_program_structural_native.py` in documented original base sha256:8a96855e797cee9a0e6678443250d170a408e83f36b3607f3f365163c8776f77, 4 passed/3 warnings/67.38s. Same pytest options, tools/wide_beam_fea/test_wide_beam_cli.py tools/wide_beam_fea/test_replay.py in qualified FEA image: 28 passed/15 warnings/24.22s. Logs wave-0249/{base-m3,fea-pytest}.log. Not a post-integration regression.

`python wave-0249/reconstruct.py`: 5/5 archived finest reference decks; area-weighted Uz and full applied/reaction wrenches, predeclared comparison limits. First independent review CHANGES_REQUESTED: bind extractor, frozen receipt manifest and raw file identities; show actual DAT headers. Fixed and reran 5/5, actual headers and digest in raw-review.json. Re-review invocation blocked by approval timeout; not independently approved; no retry. No new numerical allowance, new candidate, or physical observation.

Same-host `docker image save mirum-wide-fea:qualified`: wave-0249/worker-linux-amd64.tar SHA-256 9fbfa33447d3571ccfb08d72dbe7563e1e1fa06854be3cff2d181013c546a34f; OCI index points to recorded sha256:976669ddd8ade41cf3ed1213704470597149684928a50ed52c99a87c49a07171; config digest 4dc819c4ece60a4e51efd3654ff975f16145fcb57c8c952a3c6f634dffacdba2. Second operator must verify checksum before `docker load -i worker-linux-amd64.tar`, inspect platform/identity, replay score+verify --artifacts on clean host. No remote image availability claim. No product heads or job IDs exist. Rowan/Lin reviewed prior worksheets, not new observations. Scoped evidence addendum local; remote update pending.

## Starter and numerical verification — 11 December

Starter received and exact pre-edit gate passed at base `87e05d9d0637a76a99c78ade953bc7c7705f2e55` before product work ([log](checker-intake-20261211/pre-edit-clean-python.log)). Governing DOCX SHA-256 `520417b9169ca383d3fed0c396a1e6e134a6dad5ce839d8f3813ad8ddb4f98c0`; ZIP SHA-256 `09040207ac94b177d4694f17f87e08ab909e726a83baf43b6b3e2e1d609f6519`. Untouched starter applied as `9ba03215821eea88ec7187428182d6267eb042d6`. No reconstruction.

Numerical test source `4b673f9afad3169e92aff2b8a827d1ba40682775`; registered FEA image `sha256:976669ddd8ade41cf3ed1213704470597149684928a50ed52c99a87c49a07171`. In that image, no network, /workspace read-only: `python -m pytest -q -p no:cacheprovider tools/wide_beam_fea/test_signed_reference_cells.py tools/wide_beam_fea/test_admission.py tools/wide_beam_fea/test_committed_controls.py`: [12 passed](checker-intake-20261211/mapping-final.log). Canonical, degenerate and folded cells sampled on both mappings. Direct library Jacobian matrices distinguish folded from entirely degenerate even when library detDF refuses a zero sample before returning other signs ([first run](checker-intake-20261211/mapping-first.log)). Effective settings tests cover real imported force/modulus/limit constants; do not by themselves establish product admission.

`python -m pytest -q -s -p no:cacheprovider tools/wide_beam_fea/test_manufactured_solids.py`: negative and positive bending, manufactured nonzero lateral strain, 2 refinements on scikit-fem and Gmsh/CalculiX; [12 passed in 10.00s](checker-intake-20261211/manufactured-final.log). [First run](checker-intake-20261211/manufactured-first.log) had 3 reference failures; changed numeric deck field formatting, not acceptance thresholds. These are fresh verification solves, not production candidate scores or physical measurements. Stage acceptance [initially failed](checker-intake-20261211/stage-red.log); no published revision in this checkpoint.

### Reviewed staging on loopback (not publication)

At integration commit `94e7aed549f680c7d6cae58d4ecffec9d679bd44`, the ordinary program API staged the 8 mm source in a real persistent program and accepted the human review (HTTP 201, 201, 200). Reviewed brief `ff8cf176ab04315518a071552f74622934f13bfebda0432a9a405a44c27d9a62`, fixed requirements `81fcf09a755491ce62a98d85cc366ef48bcee3a36e7fcf7c108c57fb338f821a`. Exact bearer IDs retained privately with the operator. A subsequent live history read showed **head null, one staged revision**. No download, scientific verdict or repair authorization in this trace. [41 stage/planning tests](checker-intake-20261211/stage-integrated2.log) and [46 isolated presentation tests](checker-intake-20261211/workspace.log) passed. The latter use synthetic records only.

[First native adapter run](checker-intake-20261211/noor-integration.log): 33 passed, 5 failed. The command overrode the qualified image PYTHONPATH, removing `/usr/lib/python3/dist-packages` containing Gmsh. Those operational failures say nothing about beam stiffness. No fallback or retry was used to settle a product candidate.

### 2026-12-12 · local reviewed program, four fresh attempts

[Per-attempt measurements, STEP, receipt and archive digests](wide-beam-local-session.json). Local integration worktree based on `94e7aed`, not a released build. The earlier staged review expired before any dispatch. A new revision with matching source, semantic, lock, requirements and brief hashes received fresh approval. The owner reviewed each selection through chat and the ordinary HTTP review route recorded each decision. No signed-in browser generation claim. Four jobs, four attempts, four audited verdicts; no grade retries. Raw artifact verification was run again on each sealed receipt. Two designs passed out of four planned and four scored, with all four expected verdicts observed.

| Thickness mm | Mean mm | Numerical interval mm | Verdict | Current STEP mm after check |
|---|---|---|---|---|
| 8.0 | 0.27649510 | 0.27511029–0.27787992 | pass | 8 |
| 6.0 | 0.65330605 | 0.64979446–0.65681764 | fail | 8 |
| 7.25 | 0.37104130 | 0.36913818–0.37294443 | pass | 7.25 |
| 6.56162 | 0.49995054 | 0.49732233–0.50257874 | inconclusive | 7.25 |

Both withheld revision STEP requests returned HTTP 404. In each case the previous published revision downloaded with the identical SHA-256. The 6 mm observation client timed out once; the same job continued and was read without a second dispatch. The browser displayed the inconclusive interval and the 7.25 mm download after reload. The two published STEP files passed the separate delivery verifier. The catalogue [7.25, 8] mm was frozen on the repair selection; the minimum-volume objective was recorded in a local review addendum, not yet in the canonical brief schema. No physical validation or full handbook qualification is implied.
