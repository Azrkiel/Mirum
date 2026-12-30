# MQ13 native HTTP qualification

MQ13 is the native HTTP trace for the handbook's Appendix A and §§14, 16 and 17. It is designed to exercise the product's `/engineering/v1` routes with FastAPI's in-process client, a fresh SQLite database, the OCCT builder, the STEP reader, the two-solver grader, the raw-artifact audit and the settlement transaction. AI drafts are disabled. Every review is an explicitly named synthetic fixture review.

## Expected sequence

| Slot | Candidate | Expected grade | Expected accepted STEP after settlement |
|---|---:|---|---:|
| 01 | 8 mm | Pass | 8 mm |
| 02 | 6 mm | Fail | 8 mm |
| 03 | 0.725 cm | Pass | 7.25 mm |
| 04 | 6.56162 mm | Inconclusive | 7.25 mm |
| 05 | 6.25 mm | Fail | 7.25 mm |
| 06 | Reviewed 8 mm draft at disabled restart | Admission refused | 7.25 mm |

The baseline rejects a review that omits clamp acknowledgement and refuses to run the resulting unreviewed revision. The repair uses the reviewed 7.25 and 8 mm stock catalogue and the minimum nominal volume objective. It exercises the expected-parent and fixed-requirements headers, refuses a wrong guard, and reviews the 7.25 mm selection before dispatch. Each refusal is bracketed by a snapshot of durable state: the SQLite schema, every row of every table, and every file, directory and symlink on the volume, including the archive, work, bundle and blob trees. Only the SQLite database files and `owner.lock` are excluded, because their bytes change on checkpoints, and their content is compared row by row. The stock ranking uses a preview estimate. The published outcome requires fresh numerical evidence on the generated STEP.

The first five slots check the scientific verdict, interval, signed margin, selected and measured thickness, revision and parent bindings, and sealed receipt and archive identities. The receipt digest is recomputed from the canonical receipt body as in Appendix B: `receipt_sha256` removed, sorted keys, compact separators, `allow_nan=False`. The recorded allowance and interval must reproduce within 1e-11 mm and the signed margin within 1e-10 mm, the Appendix B tolerances. The sealed STEP and receipt digests must also match the durable attempt and grade. The receipt's canonical case digest must match the case JSON shipped with the evidence. The receipt's solver and runtime identity must be this container's: platform, Python, Python packages, thread pins, and SHA-256 of the solver binaries read from disk. It must be identical in all five slots. Each slot parses its downloaded execution lock with the product loader. The lock must hash to the revision's `lock_sha256`, name the `wide_beam` capability and carry a native backend identity, and every slot's lock must be identical. Each slot downloads the current head and compares the actual bytes, digest and length with the accepted evidence. Each slot also checks every previously accepted revision. After slot 03 this includes the 8 mm revision from slot 01: it must still be in history as published, not current, with artifacts available, and its downloaded STEP must be byte-identical to the accepted bytes. Each withheld candidate's STEP route returns 404. Review only finalizes the brief (`ProgramInterface.review` in `backend/engineering/program/facade.py`), so the reviewed revision must equal the staged one.

After slot 05, the test stages and reviews an additional candidate, closes the app, and opens the same volume with `MIRUM_WIDE_BEAM_STUDY=0`. The staged candidate's run must return HTTP 503 with `runtime_missing`. The durable state snapshot must match across the restart and across the refused run. The only exception across the restart is the `metadata` rows `process_owner` and `unverified_owner:*`, which every job controller startup rewrites. The current and retained accepted STEPs must remain byte-identical, and the full retained evidence response, including the `wide_beam` verdict, interval and margin, must be unchanged. The harness revalidates the original sealed scientific archives directly.

The harness builds its own FastAPI app from `attach_program_routes` and `attach_v1_routes` instead of the M3 `parity_app`. `parity_app` imports `main`, which caches the work root and reads token and provider configuration at import. MQ13 must restart the same volume with the study disabled. A regression test pins the MQ13 stage headers and review body to the M3 `stage` and `review` helpers in `backend/tests/test_program_equipment_bay_native.py`. It runs where CadQuery is installed. MQ13 adds only the MEL media type, the source ID header and the named reviewer.

## Operator run

Run the following in Bash from the checkout root on a local, rootful Linux Docker host. The pinned Linux/amd64 FEA image must be available locally. The command snapshots tracked files from the working tree, including edits and staged additions. Use a checkout containing only distributable source and fixtures, keep the files stable during copying, and leave the snapshot untouched through the run. The run stores its disposable SQLite volume and solver scratch under a private directory on the container's `/tmp` tmpfs. Allow room for the source snapshot, the five exported archives and the container's temporary data. Each slot runs serially under the existing 420-second product budget. [Wide-beam pilot setup](wide-beam-pilot-results.md)

```bash
set -euo pipefail
image=sha256:976669ddd8ade41cf3ed1213704470597149684928a50ed52c99a87c49a07171
test "$(docker image inspect --format '{{.Id}}' "$image")" = "$image"
checkout_commit=$(git rev-parse HEAD)
work=$(mktemp -d)
snapshot=$work/source
provenance=$work/provenance
out=$work/results
owner="$(id -u):$(id -g)"
mkdir "$snapshot" "$provenance" "$out"
git ls-files --cached -z | sort -zu | tar -c --no-recursion --null -T - \
  | tar -x --no-same-owner -C "$snapshot"
chmod -R a+rX "$snapshot"
git cat-file commit "$checkout_commit" > "$provenance/base.commit"

container=$(docker create --pull never --network none --read-only --memory 8g \
  --platform linux/amd64 --userns=host --user 10001:10001 \
  --cap-drop ALL --security-opt no-new-privileges --pids-limit 512 \
  --tmpfs /tmp:rw,nosuid,nodev,mode=1777,size=4g \
  -w /workspace \
  --mount "type=bind,source=$snapshot,target=/workspace,readonly" \
  --mount "type=bind,source=$provenance,target=/provenance,readonly" \
  --mount "type=bind,source=$out,target=/results" \
  -e MIRUM_MQ13_NATIVE=1 -e MIRUM_MQ13_OUTPUT=/results \
  -e HOME=/tmp -e TMPDIR=/tmp -e PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
  -e OPENBLAS_NUM_THREADS=1 -e OMP_NUM_THREADS=1 \
  -e CCX_NPROC_EQUATION_SOLVER=1 -e CCX_NPROC_STIFFNESS=1 -e CCX_NPROC_RESULTS=1 \
  --entrypoint python "$image" -B -m pytest -q -s -p no:cacheprovider \
  -p pytest_asyncio.plugin backend/tests/test_mq13_trace.py::test_mq13_native_http_trace)
trap 'sudo chown -R -P -- "$owner" "$out"; docker container rm "$container" >/dev/null' EXIT
docker container inspect --format \
  '{"container_id":{{json .Id}},"image_id":{{json .Image}},"entrypoint":{{json .Config.Entrypoint}},"cmd":{{json .Config.Cmd}},"checkout_base_commit":"'"$checkout_commit"'"}' \
  "$container" > "$provenance/launch.json"
chmod a+rx "$provenance"
chmod a+r "$provenance/base.commit" "$provenance/launch.json"
sudo chown 10001:10001 "$out"
sudo chmod 0700 "$out"
printf 'MQ13 evidence and host log directory %s\n' "$work"

set +e
docker start --attach "$container" 2>&1 | tee "$work/pytest.txt"
status=$?
set -e
docker container inspect --format '{{json .State}}' "$container" > "$work/container-state.json"
exit "$status"
```

The command uses `--userns=host` with rootful Docker so container UID and GID 10001 map to those same host IDs. The exit trap restores ownership of `results/` to the invoking user so they can read the private output. If adapting the command to a rootless or remapped user namespace, determine which host UID and GID map to container ID 10001. Give those mapped IDs ownership of the output directory and restore ownership to the invoking user afterward.

The preflight checks the effective mount table. The five required mounts must have their modes, `/tmp` must be tmpfs, and any other mount must be one of Docker's defaults: under `/proc`, `/sys` or `/dev`, or `/etc/hostname`, `/etc/hosts` or `/etc/resolv.conf`. A host bind such as `/host` or a mounted `docker.sock` fails the run. The preflight also requires loopback-only interfaces. From `/proc/self/status` it requires empty inheritable, permitted, effective, bounding and ambient capability sets, and `NoNewPrivs: 1`. The PID limit is set by the command but not checked from inside the container. When the application starts, the harness verifies the store's actual SQLite path, the study archive and work roots, and the scratch root the product holds. That root is `compiler._WORK_DIR`, cached when `compiler` is first imported and used by the OCCT, native and plate adapters for their work directories. `MIRUM_WORK_DIR` and `tempfile.gettempdir()` are checked as well. `launch.json` carries the Docker daemon's inspected image and container IDs and the container's entrypoint and command. The harness compares them with the pin, the runtime hostname and this process's `sys.orig_argv`, and checks the hash of the supplied Git commit object. The commit identifies the base. It is checked only against its own hash and is not tied to the snapshot tree. The source manifest hashes the tracked snapshot actually mounted into the container, including working-tree edits. This procedure relies on the local operator and Docker daemon for the provenance they supply. It is not independent attestation.

Keep the exact command, host provenance, container state, console log and timestamped `results/mq13-…Z/` directory together. `run.json` records the checkout base commit, inspected image and container IDs, the in-container command, digests, the execution lock and per-slot lock digests, the solver runtime identity, resources, slot statuses and archive results. The host-side `docker create` command remains in the operator's host log. It requires one valid resource report per completed attempt to pass. Malformed or missing reports fail qualification, while finalization still attempts every archive export and preserves any original trace failure. Slot JSON includes HTTP responses and durable state checks. Subsequent slots stay `planned` if an earlier assertion stops the trace.

The evidence includes MEL, IR, execution locks, accepted STEP downloads, the case and protocol, and `sealed-archives/`. A validated archive includes its manifest, candidate bytes, receipt and raw solver files when scoring completed. `archive_exports` lists each attempt to copy, the validation basis, the outcome and any retained path. A copy recovered before the harness captured its durable identity is validated against the source manifest. A location that is not 32 lowercase hexadecimal characters is recorded as invalid before any path is joined. Invalid and incomplete copies may remain under `sealed-archives/.partial/`. A hard kill or storage failure can interrupt finalization.

## Lightweight verification

With the native opt-in unset, the command below runs the lightweight MQ13 regressions.

```bash
python -m pytest -q -p no:cacheprovider backend/tests/test_mq13_trace.py
```

The native trace is skipped by default. The lightweight suite exercises the harness with synthetic inputs. Fresh scientific or settlement results require a completed operator run. Cancellation, forced solver faults, stale parents, resource exhaustion, archive restore after expiry, browser behavior and physical validation require separate evidence.

Each negative regression pins the exact assertion message it expects: receipt and case binding, solver runtime, slot handoff identity, rollback retention, mounts, capabilities and provenance. An unrelated earlier assertion cannot satisfy it. After this change the focused suite was run through the local test runner and reported the following. It matches the earlier lightweight result of 70 passed and 1 skipped. The runner does not print the underlying pytest command line, so this result supports only the focused counts.

```text
70 passed, 1 skipped in 11.85s
```

The skipped test was the opt-in native trace.

### Native operator run

A native trace, `mq13-20261218T050309276415Z`, was run earlier on the combined source snapshot. It matched all five execution locks and passed all six scenarios in 1211.92 seconds. The current change edits only this test file and this document, and only the negative regressions and assertion messages. The lock and scratch checks are unchanged. No native run has been made since this change, so the native result is evidence for the snapshot it ran on, not for these edits.

### Earlier Windows verification

This focused run predates the regressions above and used a fresh pytest base directory and the existing local Python environment.

```powershell
Remove-Item Env:MIRUM_MQ13_NATIVE -ErrorAction SilentlyContinue
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$testBase = Join-Path $env:TEMP ('mq13-focused-' + [guid]::NewGuid())
& "$env:TEMP/mirum-delivery-venv/Scripts/python.exe" -B -m pytest -p pytest_asyncio.plugin -q -p no:cacheprovider --basetemp $testBase backend/tests/test_mq13_trace.py
```

```text
29 passed, 1 skipped in 5.00s
```

The skipped test was the opt-in native trace.

The related wide-beam, program interface parity and acceptance-evidence suites were reported as run separately on Windows, before the current regressions. Their pytest summaries follow in that order. No commands or output were kept for them, and they were not rerun for this change, so they are not evidence for the current file. The wide-beam count included the focused MQ13 tests at the time.

```text
269 passed, 32 skipped, 7 deselected in 54.19s
210 passed, 16 skipped, 2 deselected in 22.64s
10 passed in 4.00s
```
