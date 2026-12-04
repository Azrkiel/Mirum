"""Own the temporary files and resource-limited native grading process."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile

from process_runner import ProcessRunner

from .cases import Case, MAX_STEP_BYTES
from .geometry import result_record

_WORKER = Path(__file__).with_name("_worker.py").resolve()


class GraderUnavailable(RuntimeError):
    pass


async def run_native_worker(action: str, case_id: str, directory: Path) -> None:
    # Intentionally omit inherited service or provider credentials.
    env = {name: os.environ[name] for name in ("PATH", "LANG", "LC_ALL") if name in os.environ}
    env.update(HOME=str(directory), TMPDIR=str(directory), OPENBLAS_NUM_THREADS="1",
               OMP_NUM_THREADS="1", PYTHONDONTWRITEBYTECODE="1")
    runner = ProcessRunner(timeout=25, output_limit=128 * 1024, memory_mb=1536)
    try:
        run = await runner.run([sys.executable, str(_WORKER), action, case_id],
                               cwd=str(directory), env=env)
    except (OSError, RuntimeError) as exc:
        raise GraderUnavailable("native_worker_failed") from exc
    finally:
        await runner.close()
    if run.get("code") or run.get("returncode") != 0:
        raise GraderUnavailable({
            "TIMEOUT": "grader_timeout", "PROCESS_TREE_UNAVAILABLE": "native_runtime",
            "OUTPUT_LIMIT": "grader_output_limit",
        }.get(run.get("code"), "native_worker_failed"))


async def score_bytes(case: Case, submission: bytes) -> dict:
    if not submission or len(submission) > MAX_STEP_BYTES:
        raise ValueError("Submit a non-empty STEP file up to 8 MiB")
    digest = sha256(submission).hexdigest()
    if not submission.lstrip().startswith(b"ISO-10303-21;"):
        return result_record(case, digest, "invalid", reason="step_header")

    with tempfile.TemporaryDirectory(prefix="mirum-cad-eval-") as temp:
        directory = Path(temp)
        (directory / "candidate.step").write_bytes(submission)
        try:
            await run_native_worker("score", case.id, directory)
            result_path = directory / "result.json"
            if result_path.stat().st_size > 64 * 1024:
                raise ValueError("oversized worker report")
            result = json.loads(result_path.read_text(encoding="utf-8"))
            if (not isinstance(result, dict) or result.get("step_sha256") != digest
                    or result.get("case_id") != case.id):
                raise ValueError("worker report does not bind to submission")
        except GraderUnavailable as exc:
            return result_record(case, digest, "unavailable", reason=str(exc))
        except (OSError, ValueError):
            return result_record(case, digest, "unavailable", reason="grader_report")
    return result


async def fixture_bytes(case: Case, variant: str) -> bytes:
    if variant not in {"reference", "starter", "alternate", "board"}:
        raise ValueError("Unknown fixture type")
    if variant == "starter" and case.starter_variant is None:
        raise ValueError("This design case has no starter")
    if variant == "board" and case.board_insertion is None:
        raise ValueError("This case has no board model")
    with tempfile.TemporaryDirectory(prefix="mirum-cad-fixture-") as temp:
        directory = Path(temp)
        await run_native_worker(variant, case.id, directory)
        try:
            with (directory / "fixture.step").open("rb") as stream:
                data = stream.read(MAX_STEP_BYTES + 1)
        except OSError as exc:
            raise GraderUnavailable("fixture_unavailable") from exc
        if not data or len(data) > MAX_STEP_BYTES:
            raise GraderUnavailable("fixture_unavailable")
    return data
