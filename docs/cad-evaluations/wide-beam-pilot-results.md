# Wide cantilever solid-FEA pilot

[Qualification protocol](wide-beam-qualification.md) frozen in `9606ffe0e9c6ba99b854d935416391bd682fd811`. Replay implementation `7b4bc136fcd70027c16d17d041922508daf13fef`. Both descend from `origin/main` at `2cde714c9fd7cd7f9ca0f642ca54a288305a68b5`, the PR #175 merge.

## Decision

The evidence qualifies a separately versioned local wide-beam case for the two admitted 100 × 20 mm prism controls under the specified linear-elastic clamp and load. The 8 mm control passes and the 6 mm control fails. A broader geometry or dimensional domain requires its own qualification. Publication remains with the owner.

| Thickness | Primary mean tip +Z (mm) | CalculiX (mm) | Euler–Bernoulli (mm) | Signed margin (mm) | Numerical allowance (mm) | Verdict |
| ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 8 mm | 0.276495102 | 0.276376701 | 0.279017857 | +0.223504898 | 0.001384814 | Pass |
| 6 mm | 0.653306050 | 0.653082174 | 0.661375661 | −0.153306050 | 0.003511592 | Fail |

The 0.50 mm limit is above the 8 mm interval [0.275110288, 0.277879916] and below the 6 mm interval [0.649794458, 0.656817641]. Twice the last CalculiX refinement change sets the allowance in both cases. The finest solver pairs differ by 0.000118401 mm and 0.000223876 mm, respectively.

| Input | Exact STEP SHA-256 | Summary receipt |
| --- | --- | --- |
| [8 mm STEP](wide-beam-evidence/8mm.step) | `bd000c3a7bb6997373b1bb8205f24ee437fe693975cc27e85b6bfeb428c42faa` | [8 mm JSON](wide-beam-evidence/8mm.json) |
| [6 mm STEP](wide-beam-evidence/6mm.step) | `b2966983dcdab9cffd174480765133b32fa0970fb03b7614e28ad5d8901fc333` | [6 mm JSON](wide-beam-evidence/6mm.json) |

The local `wide-beam-replay-artifacts.zip` has SHA-256 `21350648db344d421af041b2cf1b7abf466e7e1c7869e6181ac1ae1b9f58639d`. It contains the STEP snapshots, primary mesh and solution arrays, CalculiX decks and nodal output, complete receipts, verification results and test logs. Both committed runs reproduced the preliminary measurements and finest primary mesh/solution file hashes exactly.

## Boundary and model checks

Both readers resolved the clamp at X = 0 and the tip at X = 100 mm. The 8 mm control has 160 mm² end faces centered at Y = 10 mm and Z = 4 mm. The 6 mm control has 120 mm² end faces centered at Y = 10 mm and Z = 3 mm. Every level binds the full end faces to the quadratic mesh facets. The respective uniform tip tractions are 0.3125 and 0.4166667 MPa in +Z. Each integrates to (0, 0, +50) N with zero couple about the tip centroid. About the clamp centroid, the applied moment is (0, −5,000, 0) N·mm, so the clamp should supply (0, 0, −50) N and (0, +5,000, 0) N·mm.

Euler–Bernoulli assumes bending kinematics with rigid cross-sections and omits transverse shear. The 3D solids allow shear and cross-sectional deformation away from the root. The full-face clamp constrains axial and transverse motion across the entire section and suppresses Poisson deformation and warping nearby. The end traction and surface-mean readout also admit local end-face deformation. A rectangular-section shear estimate `FL/(κGA)` with `κ = 5/6` gives +0.000696 mm and +0.000929 mm for the 8 and 6 mm controls. The measured net shifts are −0.002523 mm (−0.90%) and −0.008070 mm (−1.22%). They are consistent with stiffening from the full-face restraint and local end effects outweighing the shear contribution. The replay measures the combined effect of these boundary conditions. The qualified comparison uses the independent 3D solution under the same conditions.

| Path | Brick grid X × Y × Z | Bricks | 8 mm mean tip +Z (mm) | 6 mm mean tip +Z (mm) |
| --- | --- | ---: | ---: | ---: |
| scikit-fem / SuperLU | 5 × 1 × 1 | 5 | 0.271669409 | 0.640908744 |
| scikit-fem / SuperLU | 10 × 2 × 2 | 40 | 0.274930488 | 0.649224330 |
| scikit-fem / SuperLU | 20 × 4 × 4 | 320 | 0.276085943 | 0.652228769 |
| scikit-fem / SuperLU | 40 × 8 × 8 | 2,560 | 0.276495102 | 0.653306050 |
| Gmsh / CalculiX | 10 × 3 × 1 | 30 | 0.272785022 | 0.644091056 |
| Gmsh / CalculiX | 20 × 6 × 2 | 240 | 0.275684294 | 0.651326378 |
| Gmsh / CalculiX | 40 × 12 × 4 | 1,920 | 0.276376701 | 0.653082174 |

Across the bending meshes, the largest relative force and moment residuals were `3.42e−9` and `2.52e−9` for scikit-fem, and `2.80e−6` and `9.60e−8` for CalculiX. The finest primary clamp reactions were −49.999999987 N and +4,999.999998937 N·mm for 8 mm, and −50.000000170 N and +5,000.000012558 N·mm for 6 mm in Z and about Y respectively. The receipts record all three components and each mesh's CAD coverage, volume, Jacobian and aspect ratio.

The CalculiX tensile patch measured 0.000446428600 mm against the closed-form 0.000446428571 mm, a `6.40e−8` relative error. Its solver and mesh use a separate STEP import, brick interpolation, stiffness assembly and solve from the primary path. Both imports use OCCT and the analytic tensile check provides an independent check on the reference load and readout scale.

## Rejection controls

The pinned FEA image passed 14 pilot tests.

- A missing STEP returns `missing`. Independently reread rotated-clamp and split-tip solids return `boundary_missing` and `boundary_ambiguous`.
- A STEP changed by one newline invalidates its older receipt. Rehashing the outer receipt with the new STEP digest still fails because the underlying mesh evidence identifies the original STEP. Changing the verdict or a raw mesh artifact also fails verification.
- A forced singular-factorization warning yields `grader_failure` with no measurement. The uncertainty test exercises a crossing interval, exact contact from both sides, and clear pass and fail intervals. These classifier tests use controlled displacement and allowance inputs.

## Reproduce on the Windows Docker host

Run from the worktree root. The measured replay used the local Linux image `sha256:976669ddd8ade41cf3ed1213704470597149684928a50ed52c99a87c49a07171`. Set `$image` to that ID to reuse it. The finest primary stage took about 3.5 minutes for 8 mm and 6 minutes for 6 mm on the Docker host. To rebuild, the Dockerfile installs the SHA-256-checked scikit-fem wheel and the exact 79 Debian additions against the required base image. A rebuild requires access to those package versions. The replay checks the complete installed Debian package manifest and solver binary fingerprints are included in each receipt.

```powershell
$base = 'sha256:8a96855e797cee9a0e6678443250d170a408e83f36b3607f3f365163c8776f77'
$baseTag = 'mirum-stage4-regressions:local'
$scratch = Join-Path (Split-Path $PWD.Path -Parent) 'Mirum-wide-fea-reproduction'
$build = Join-Path $scratch 'image-inputs'
New-Item -Type Directory -Force $scratch,$build | Out-Null

if ((docker image inspect --format '{{.Id}}' $baseTag) -ne $base) { throw 'Mirum base image mismatch' }
$wheel = 'scikit_fem-11.0.0-py3-none-any.whl'
$release = Invoke-RestMethod 'https://pypi.org/pypi/scikit-fem/11.0.0/json'
$url = ($release.urls | Where-Object filename -eq $wheel).url
Invoke-WebRequest -UseBasicParsing $url -OutFile (Join-Path $build $wheel)
Copy-Item -LiteralPath tools/wide_beam_fea/debian-additions.lock -Destination $build
docker build --pull=false -t mirum-wide-fea:reproduction -f tools/wide_beam_fea/Dockerfile $build
$image = docker image inspect --format '{{.Id}}' mirum-wide-fea:reproduction
```

Use a fresh results directory or change the output directory names on repeated runs. The checkout is mounted read-only. Fixture regeneration uses `python -m tools.wide_beam_fea.replay fixture 8 /results/8mm.step` and the corresponding command for 6 mm. The replay below uses the archived bytes directly.

```powershell
$common = @('--rm', '--network', 'none', '--memory', '8g', '-w', '/workspace',
            '--mount', "type=bind,source=$($PWD.Path),target=/workspace,readonly",
            '--mount', "type=bind,source=$scratch,target=/results")
$inputs = '/workspace/docs/cad-evaluations/wide-beam-evidence'

docker run @common $image python -m tools.wide_beam_fea.replay replay "$inputs/8mm.step" /results/qualified-8
docker run @common $image python -m tools.wide_beam_fea.replay replay "$inputs/6mm.step" /results/qualified-6 --patch-step "$inputs/8mm.step"
foreach ($depth in 8,6) {
    $dir = "/results/qualified-$depth"
    docker run @common $image python -m tools.wide_beam_fea.replay verify "$inputs/${depth}mm.step" "$dir/receipt.json" --artifacts $dir
}
docker run @common $image python -m pytest -q --tb=short -p no:cacheprovider tools/wide_beam_fea/test_replay.py
```

Receipts include raw solver log hashes. CalculiX records elapsed time in the log, so a fresh run generates a fresh receipt even when the physical measurements match. `verify` checks a locally trusted receipt against the STEP, sources, runtime, measurement and optional raw artifact hashes. The replay always computes its own measurements from the STEP bytes.

### Frozen regressions

The [frozen control receipt](wide-beam-evidence/frozen-controls.json) records 16 mechanical references at 1.0 and eight repair starters with their expected failing checks. The frozen mechanical contract digest is `eaacde2bd78072d6d347ec2b854b50c15fd897217156598b43919e9b5a2b2850`. The frozen stiffness contract digest is `c8ae4a6cd1a9f8659ad3c663a7ba07f20470108dd43f3e7e27b3acd41fcc3870`. Its published reference, weak and borderline controls returned pass, fail and inconclusive at 0.279017857, 0.661375661 and 0.500076885 mm. The vendored 1D solver returned `Unsupported non-slender beam` for each 20 mm-wide control because its permitted section width is at most 10 mm at this span. All 102 focused regressions passed in the original image.

Run these in the original Mirum image identified by `$base`.

```powershell
$envArgs = @('-e', 'PYTHONPATH=/workspace:/workspace/backend', '-e', 'OPENBLAS_NUM_THREADS=1',
             '-e', 'OMP_NUM_THREADS=1', '-e', 'PYTHONDONTWRITEBYTECODE=1')
docker run @common @envArgs $base sh -ec 'python -m tools.wide_beam_fea.frozen_controls > /results/frozen-controls.json'
docker run @common @envArgs $base python -m pytest -q --tb=short -p no:cacheprovider `
  backend/tests/test_cad_evaluation_stiffness.py backend/tests/test_cad_evaluations.py `
  backend/tests/test_cad_evaluation_entrypoints.py frontend/test_cad_evaluation_ui.py `
  backend/tests/test_program_structural_native.py backend/tests/test_engineering_beam_golden.py `
  backend/tests/test_structural_acceptance_routes.py backend/tests/test_solid_set_acceptance.py
```
