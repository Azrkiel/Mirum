# Wide-beam offline CAD evaluation

The local contract is [`mirum-cad-wide-beam-v1`](../../backend/cad_evaluations/wide-beam-v1.json), case `wide-cantilever-50n`, with canonical case SHA-256 `8f18af1208e73733b9c3aaf07d4b3ed83d9c959f47e368f32d935b13684e0820`. That digest is the version 1 case used by the receipts below. The linked file now names receipt schema `mirum-cad-wide-beam-score/2`, its only change, and its canonical SHA-256 is `cf3a0dcf5f15e32f9b1e155c68ba41f8e1f76b2f8680e90582e7b1e399ea1806`. Scope, error classes and sign conventions are in [scope and checks](wide-beam-scope-and-checks.md). The [qualification protocol](wide-beam-cli-protocol.md) was committed as `d612dd776cf2c205c736335664a4816f46658cb2` before scouting or changing admission. The CLI implementation is `9de8d97cda12cbd6534b2406f3611691fca2d2c7` on PR #176's merge `d2aae4d655032eb44a731a2b80ab38596a412745`.

## Qualified controls

| Thickness (mm) | Primary +Z (mm) | CalculiX +Z (mm) | Signed margin (mm) | Allowance (mm) | CLI verdict |
| --- | --- | --- | --- | --- | --- |
| 6 | 0.653306050 | 0.653082174 | −0.153306050 | 0.003511592 | fail |
| 6.25 | 0.578234837 | 0.578030270 | −0.078234837 | 0.003076724 | fail |
| 6.56162 | 0.499950538 | 0.499766794 | +0.000049462 | 0.002628206 | inconclusive |
| 7.25 | 0.371041302 | 0.370893963 | +0.128958698 | 0.001903125 | pass |
| 8 | 0.276495102 | 0.276376701 | +0.223504898 | 0.001384814 | pass |

The 6.56162 mm STEP's interval is **[0.497322332, 0.502578744] mm**, which crosses 0.50 mm. The CLI independently reread the submitted export, resolved the clamp and tip, generated all meshes, solved both paths and returned `inconclusive`. Intervals that touch the limit also return `inconclusive`. The finest primary mesh has 2,560 Q2 bricks, and the finest Gmsh reference mesh has 1,920 C3D20 bricks. The receipts include all seven measurements, the CAD and mesh boundary witnesses, force and moment balances, Jacobians and volumes, and the tensile patch result.

| Exact STEP input | STEP SHA-256 | CLI receipt |
| --- | --- | --- |
| [6 mm](wide-beam-evidence/6mm.step) | `b2966983dcdab9cffd174480765133b32fa0970fb03b7614e28ad5d8901fc333` | [weak](wide-beam-cli-evidence/weak.json) |
| [6.25 mm](wide-beam-cli-evidence/lower-interior.step) | `d7f9a8c4731c8f4e082278b0165e24d68c8d5c6f239ca8c27ea38d08120f37eb` | [lower-interior](wide-beam-cli-evidence/lower-interior.json) |
| [6.56162 mm](wide-beam-cli-evidence/borderline.step) | `992f3e3bd8d6f57db31f8d4fd7c3d96a719d46b709658f25ba2c3d3db6183351` | [borderline](wide-beam-cli-evidence/borderline.json) |
| [7.25 mm](wide-beam-cli-evidence/alternate.step) | `772c0ecb9a4801aac749a11041e60b88445429af5f2b41e5a4932f143703e0f8` | [alternate](wide-beam-cli-evidence/alternate.json) |
| [8 mm](wide-beam-evidence/8mm.step) | `bd000c3a7bb6997373b1bb8205f24ee437fe693975cc27e85b6bfeb428c42faa` | [reference](wide-beam-cli-evidence/reference.json) |

The two boundary witnesses bind the full −X clamp and +X tip independently on each mesh. They check outward orientation, complete face coverage and separation of clamp and load DOFs. Across the five controls, maximum normalized force/moment residuals were 3.42e−9/2.51e−9 for the primary and 7.60e−6/9.80e−8 for the reference. Maximum primary free-DOF residual was 3.78e−9. The largest last increments were 0.001077281 mm (primary) and 0.001755796 mm (reference), and the largest finest-solver difference was 0.000223876 mm. The 8 mm tensile patch's relative error was 6.40e−8.

## Qualified domain

Admit one valid, uniform, axis-aligned rectangular solid with nominal 100 × 20 mm length and width, lower corner at the origin, and measured thickness **6 through 8 mm inclusive**. Apply the tolerances and topology in the protocol and contract. The primary tensor and reference transfinite grids use fixed divisions in each direction. Changing the thickness rescales the Z cell extent affinely and keeps cell volumes positive. Over the thickness interval and specified length/width tolerances, the primary edge aspect ratio is at most 3.333334 and the reference ratio is at most 1.666667, both under 3.5. Every sampled thickness passes the mesh, equilibrium, two-path convergence and reference-agreement gates. The samples span both endpoints, the decision boundary and the lower and upper interior.

Every submission repeats the CAD checks and both complete refinement sequences. Each verdict uses the allowance computed for that submission. The interval quantifies empirical numerical variation under this model. Uniform error over the continuum, manufacturing variability and physical-model error remain unquantified.

## Scouting and scoring cost

The [scouting record](wide-beam-cli-evidence/scouting.json) uses only the 20 × 4 × 4 primary grid. At 6.6 mm it measured 0.490527553 mm. Updating thickness with the inverse-cube estimate gave 6.56162 mm and a scouting displacement of 0.499153261 mm. The first full-path benchmark reread the scouted STEP at SHA-256 `0afe2fb1e97464f2936961e9beeb68039788d72eb27a213081e4d3202a40cbbe` and returned 0.499950538 mm with a ±0.002628206 mm allowance. The CLI fixture is a fresh export at the same thickness. The two STEP exports differ only in OCCT's automatic product label and each score is bound to its own bytes.

The [preselection benchmark](wide-beam-cli-evidence/preselection-benchmark.json) took 310.34 s wall, 304.86 s aggregate CPU, and 2.89 GiB peak process RSS. This met the protocol's 900 s wall and CPU limits and 6 GiB peak process RSS limit. The CLI uses the full two-path score and calibrates the reference path on every grade. The measurements cover score entry through STEP snapshotting, all solves and solver artifact output, before final receipt serialization. They were collected on an Intel Core i7-11800H Windows Docker host. CPU is user plus system time for the CLI and its reaped descendants. Linux process RSS reports the maximum across those processes, and container peak is the cgroup's memory high-water mark. The container cap is 8 GiB.

| Thickness (mm) | Wall (s) | CPU user (s) | CPU system (s) | CPU total (s) | Peak process RSS (GiB) | Container peak (GiB) |
| --- | --- | --- | --- | --- | --- | --- |
| 6 | 354.76 | 341.81 | 7.38 | 349.19 | 3.72 | 3.69 |
| 6.25 | 236.53 | 229.71 | 5.08 | 234.80 | 3.69 | 3.43 |
| 6.56162 | 244.52 | 236.18 | 6.66 | 242.84 | 3.61 | 3.36 |
| 7.25 | 149.23 | 142.79 | 4.16 | 146.95 | 3.58 | 3.55 |
| 8 | 214.83 | 201.37 | 7.09 | 208.46 | 3.16 | 3.14 |

All five CLI controls fit the predeclared wall, CPU and peak process RSS budgets.

## Receipts and checks

`score` creates a new evidence directory, snapshots the submitted STEP before import, and always computes fresh evidence. For admitted sizes, `binding.step_sha256` identifies the exact bytes used by the solver paths. `receipt.json` uses schema `mirum-cad-wide-beam-score/1` and a SHA-256 over canonical JSON with `receipt_sha256` omitted. Its binding includes the case SHA-256, protocol and source hashes, solver settings and, for solved inputs, the runtime manifest and binaries. All graded reports carry the CAD witness, per-grid results linked to the exact STEP, hashed raw artifacts, a tensile patch record, runtime measurements and the displacement interval.

`score` prints a JSON status and uses exit 0 for `pass`, `fail`, `inconclusive`, `missing` and `invalid`. An unreadable input, numerical error, worker timeout, resource budget failure or evidence-output error yields `grader_failure` and exit 1. Empty or absent STEP is `missing`. The geometry, boundary, file-type and byte-size gates can return `invalid`. Missing and oversized inputs have no complete STEP digest. `verify` audits a locally trusted receipt against the present bytes and grader. With `--artifacts`, it also checks all linked raw files. A failed audit exits 2. Scoring takes no receipt input.

- The five real grades passed receipt and raw-artifact audits. A newline added to the real borderline STEP triggered `stale_step`. Rehashing the outer binding triggered `stale_mesh_evidence` because the meshes identify the original bytes.
- The CLI suite passed 14 tests. It covered empty and absent input, missing and ambiguous end faces, thickness outside the interval at both ends, malformed and oversized STEP, non-file input, a forced singular-factorization warning and an existing evidence directory. All five named fixtures regenerated their exact qualified STEP bytes.
- The pinned FEA image passed 14 original pilot tests. Both original receipts verified against their historical raw artifacts, and both full replays matched their archived measurements and finest primary mesh/solution artifact hashes exactly.
- The pinned base image passed 102 frozen regression tests. All 16 mechanical references scored 1.0, all eight repair starters failed their expected checks, and the three stiffness controls returned pass, fail and inconclusive with identical measurements. Regenerated v1 STEP and dependent evidence hashes reflect the new exports. Both implementations and the frozen contract digests matched the baseline. The digest for `mirum-mechanical-v1` is `eaacde2bd78072d6d347ec2b854b50c15fd897217156598b43919e9b5a2b2850` and for `mirum-cad-stiffness-v1` is `c8ae4a6cd1a9f8659ad3c663a7ba07f20470108dd43f3e7e27b3acd41fcc3870`.
- The [audit summary](wide-beam-cli-evidence/verification.json) binds the five fresh CLI grades and the pilot replays. The fresh frozen-control JSON has SHA-256 `1bb51a7bb16b9fb00ec1189270070aa7da71ef8b5d1be6972d236141fbcac452`.

The qualification run's local raw evidence archive is `wide-beam-cli-artifacts.zip`, SHA-256 `df8778c047ed5dddf99cda378eda45500fa9a03d8da5a0dcb957f6a3c6dc57de`. It contains solver arrays, meshes, decks, nodal output, log files, exact snapshots, verified receipts and the scripts used for scouting and the preselection benchmark. The committed JSON receipts include artifact filenames and SHA-256 values. The offline commands below regenerate the five qualification runs.

## Reproduce offline

From the worktree root on the Docker host, use the pinned FEA image. The [pilot results](wide-beam-pilot-results.md#reproduce-on-the-windows-docker-host) give the rebuild instructions and exact dependencies.

```powershell
$image = 'sha256:976669ddd8ade41cf3ed1213704470597149684928a50ed52c99a87c49a07171'
$base = 'sha256:8a96855e797cee9a0e6678443250d170a408e83f36b3607f3f365163c8776f77'
$out = Join-Path (Split-Path $PWD.Path -Parent) 'Mirum-wide-cli-reproduction'
New-Item -ItemType Directory -Force $out | Out-Null
$common = @('--rm', '--network', 'none', '--memory', '8g', '-w', '/workspace',
            '--mount', "type=bind,source=$($PWD.Path),target=/workspace,readonly",
            '--mount', "type=bind,source=$out,target=/results")
$cli = @('python', '-m', 'cad_evaluations.wide_beam')
$pilot = '/workspace/docs/cad-evaluations/wide-beam-evidence'
$evidence = '/workspace/docs/cad-evaluations/wide-beam-cli-evidence'

docker run @common $image @cli brief
docker run @common $image @cli fixture borderline /results/borderline.step

$samples = [ordered]@{
    weak = "$pilot/6mm.step"
    'lower-interior' = "$evidence/lower-interior.step"
    borderline = "$evidence/borderline.step"
    alternate = "$evidence/alternate.step"
    reference = "$pilot/8mm.step"
}
foreach ($name in $samples.Keys) {
    $step = $samples[$name]
    $run = "/results/cli-$name"
    docker run @common $image @cli score $step $run
    if ($LASTEXITCODE -ne 0) { throw "CLI score failed for $name" }
    docker run @common $image @cli verify $step "$run/receipt.json" --artifacts $run
    if ($LASTEXITCODE -ne 0) { throw "CLI audit failed for $name" }
}

docker run @common $image python -m pytest -q --tb=short -p no:cacheprovider `
    tools/wide_beam_fea/test_wide_beam_cli.py tools/wide_beam_fea/test_replay.py
```

To audit the committed original pilot receipts with raw artifacts, extract `wide-beam-replay-artifacts.zip` to `$out/archived-pilot`. You can also rerun that original pilot directly. Use a fresh results location for each set of replays.

```powershell
$replay = @('python', '-m', 'tools.wide_beam_fea.replay')
foreach ($depth in 6,8) {
    $inputStep = "$pilot/${depth}mm.step"
    docker run @common $image @replay verify $inputStep "$pilot/${depth}mm.json" `
        --artifacts "/results/archived-pilot/${depth}mm"
    $run = "/results/pilot-rerun-$depth"
    docker run @common $image @replay replay $inputStep $run --patch-step "$pilot/8mm.step"
    docker run @common $image @replay verify $inputStep "$run/receipt.json" --artifacts $run
}
```

Run the frozen cases in the original image.

```powershell
$baseEnv = @('-e', 'PYTHONPATH=/workspace:/workspace/backend', '-e', 'OPENBLAS_NUM_THREADS=1',
             '-e', 'OMP_NUM_THREADS=1', '-e', 'PYTHONDONTWRITEBYTECODE=1')
docker run @common @baseEnv $base sh -ec 'python -m tools.wide_beam_fea.frozen_controls > /results/frozen-controls.json'
docker run @common @baseEnv $base python -m pytest -q --tb=short -p no:cacheprovider `
    backend/tests/test_cad_evaluation_stiffness.py backend/tests/test_cad_evaluations.py `
    backend/tests/test_cad_evaluation_entrypoints.py frontend/test_cad_evaluation_ui.py `
    backend/tests/test_program_structural_native.py backend/tests/test_engineering_beam_golden.py `
    backend/tests/test_structural_acceptance_routes.py backend/tests/test_solid_set_acceptance.py
```

To reproduce scouting and the preselection benchmark, copy `scout.py` and `benchmark.py` from the raw CLI archive into a fresh writable results mount and use the commands below.

```powershell
docker run @common $image python /results/scout.py
docker run @common $image python /results/benchmark.py /results/scout/6.56162mm.step `
    /results/benchmark-near "$pilot/8mm.step"
```
