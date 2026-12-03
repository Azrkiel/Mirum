"""HTTP interface for the dedicated CAD Evaluations workflow."""
import asyncio
from threading import Lock

from fastapi import APIRouter, HTTPException, Request, Response

from .cases import MAX_STEP_BYTES, SUITE_ID, all_cases, case_by_id, suite_digest
from .service import GraderUnavailable, fixture_bytes, score_bytes

router = APIRouter(prefix="/cad-evaluations/v1", tags=["CAD evaluations"])
_NATIVE_SLOT = Lock()
_NO_STORE = {"Cache-Control": "no-store"}


def _case(case_id: str):
    try:
        return case_by_id(case_id)
    except KeyError:
        raise HTTPException(404, "Unknown benchmark case") from None


def _claim_slot():
    if not _NATIVE_SLOT.acquire(blocking=False):
        raise HTTPException(503, "The CAD grader is busy. Try again shortly.",
                            headers={"Retry-After": "5"})


@router.get("/cases")
def cases():
    return {
        "suite": SUITE_ID, "suite_sha256": suite_digest(), "step_limit_bytes": MAX_STEP_BYTES,
        "cases": [case.brief() for case in all_cases()],
    }


async def _bounded_body(request: Request):
    contents = bytearray()
    async for chunk in request.stream():
        if len(contents) + len(chunk) > MAX_STEP_BYTES:
            raise HTTPException(413, "STEP file exceeds 8 MiB")
        contents.extend(chunk)
    if not contents:
        raise HTTPException(422, "An empty STEP file cannot be graded")
    return bytes(contents)


@router.post("/cases/{case_id}/score")
async def score(case_id: str, request: Request, response: Response):
    case = _case(case_id)
    announced = request.headers.get("content-length")
    if announced and announced.isascii() and announced.isdecimal():
        digits = announced.lstrip("0") or "0"
        if len(digits) > 7 or int(digits) > MAX_STEP_BYTES:
            raise HTTPException(413, "STEP file exceeds 8 MiB")
    _claim_slot()
    try:
        try:
            submission = await asyncio.wait_for(_bounded_body(request), timeout=15)
        except asyncio.TimeoutError:
            raise HTTPException(408, "STEP upload timed out") from None
        result = await score_bytes(case, submission)
    finally:
        _NATIVE_SLOT.release()
    response.headers.update(_NO_STORE)
    return result


@router.get("/cases/{case_id}/{variant}")
async def artifact(case_id: str, variant: str):
    case = _case(case_id)
    if (variant not in {"starter", "reference", "board"}
            or (variant == "starter" and not case.starter_variant)
            or (variant == "board" and case.board_insertion is None)):
        raise HTTPException(404, "No such fixture for this case")
    _claim_slot()
    try:
        try:
            data = await fixture_bytes(case, variant)
        except GraderUnavailable:
            raise HTTPException(503, "The STEP fixture is unavailable") from None
    finally:
        _NATIVE_SLOT.release()
    return Response(data, media_type="application/step", headers={
        **_NO_STORE, "Content-Disposition": f'attachment; filename="{case.id}-{variant}.step"',
    })
