"""Connect verified review, existing revision transaction and the bounded native grader."""
import asyncio
import threading
import json
import shutil
from pathlib import Path

from .adapters import wide_beam as native


class ProductGrader:
    """One native grade per order. The lifecycle performs its own raw audit before sealing."""
    def __init__(self):
        self._lock = threading.Lock()
        self._owned = {}
        self._cancelled = set()

    def case_sha256(self):
        return native.case_sha256(native.load_reviewed_case())

    async def probe_settings(self):
        """Effective solver settings versus the reviewed case, before any native job is admitted."""
        return await native.probe_wide_beam_settings(native.load_reviewed_case())

    def reviewed_settings(self):
        """Reviewed value of every settings row, from the reviewed case."""
        return native.reviewed_settings(native.load_reviewed_case())

    def score(self, order, step, out):
        async def work():
            loop = asyncio.get_running_loop()
            task = asyncio.current_task()
            with self._lock:
                if order.attempt_id in self._cancelled:
                    raise RuntimeError('cancelled before dispatch')
                self._owned[order.attempt_id] = (loop, task)
            try:
                result = await native.grade_wide_beam(selected_thickness=order.selected_mm,
                    reviewed_case=native.load_reviewed_case(), workspace=out.parent,
                    attempt_id=order.attempt_id, step=step.read_bytes())
            except asyncio.CancelledError:
                raise RuntimeError('cancelled during native grade') from None
            finally:
                with self._lock:
                    self._owned.pop(order.attempt_id, None)
            if result.step_sha256 != order.step_sha256 or result.reviewed_case_sha256 != order.case_sha256:
                raise ValueError('native result does not bind to order')
            if result.attempt_id != order.attempt_id:
                raise ValueError('native result belongs to another attempt')
            if not result.scientific:
                from .wide_beam_attempts import Grade
                # Inspection can refuse before a score directory or receipt exists.
                # Retain the actual evidence, never synthesize a scientific receipt.
                if result.artifacts_dir is None:
                    out.mkdir()
                else:
                    shutil.move(result.artifacts_dir, out)
                shutil.copyfile(step, out / 'sealed-input.step')
                (out / 'native-outcome.json').write_text(json.dumps(result.as_record(), sort_keys=True), encoding='utf-8')
                if result.outcome not in ('delivery_mismatch', 'invalid', 'missing'):
                    return Grade.failure(f'{result.outcome}: {result.reason}')  # operational: no measured outcome
                return Grade(status=result.outcome, reason=None if result.reason is None else str(result.reason)[:240],
                             step_sha256=result.step_sha256, case_sha256=result.reviewed_case_sha256,
                             measured_mm=result.measured_thickness_mm, receipt_sha256=result.receipt_sha256,
                             boundary=result.boundary)
            shutil.move(result.artifacts_dir, out)
            shutil.copyfile(step, out/'sealed-input.step')
            (out/'native-outcome.json').write_text(json.dumps(result.as_record(), sort_keys=True),encoding='utf-8')
            return json.loads((out/'receipt.json').read_bytes())
        return asyncio.run(work())

    def auditor_identity(self):
        return native.auditor_identity()

    def verify(self, step, receipt, artifacts):
        from tempfile import TemporaryDirectory
        native.check_auditor()
        attempt_id = Path(artifacts).parents[1].name

        async def audit():
            with self._lock:
                if attempt_id in self._cancelled:
                    raise RuntimeError('cancelled before audit')
                self._owned[attempt_id] = (asyncio.get_running_loop(), asyncio.current_task())
            try:
                with TemporaryDirectory(dir=Path(artifacts).parent) as scratch:  # counted by the work limit
                    ctx = native._context(None, Path(scratch))
                    result = await native._stage(ctx, 'verify', (step, receipt, '--artifacts', artifacts),
                                                 seconds=ctx.profile.verify_seconds)
                native.check_auditor()  # not replaced between the first check and its import
                problem = native._process_problem(result, 'verify')
                if problem or result.get('returncode') != 0:
                    raise ValueError(problem[1] if problem else 'raw audit refused')
                return native._loads(result['stdout'], ctx.profile.output_limit)
            except asyncio.CancelledError:
                raise RuntimeError('cancelled during raw audit') from None
            finally:
                with self._lock:
                    self._owned.pop(attempt_id, None)
        return asyncio.run(audit())

    def cancel(self, attempt_id):
        with self._lock:
            self._cancelled.add(attempt_id)
            current = self._owned.get(attempt_id)
            if current:
                current[0].call_soon_threadsafe(current[1].cancel)

    def release(self, attempt_id):
        with self._lock:
            self._cancelled.discard(attempt_id)


def open_attempts(store):
    from .wide_beam_attempts import WideBeamAttempts, DirectoryArchive, study_root
    root = study_root(store.root)
    return WideBeamAttempts(store, grader=ProductGrader(), archive=DirectoryArchive(
                                root/'archive', reservation_bytes=32 * 1024 * 1024),
                            work_root=root/'work', work_limit_bytes=32 * 1024 * 1024)
