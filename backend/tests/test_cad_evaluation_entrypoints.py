"""Exercise real grading entry points and report aggregation."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cad_evaluations.api import router
from cad_evaluations.cases import all_cases
from cad_evaluations.experiment import summarize_attempts


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_case_listing_and_step_round_trip(client):
    public = client.get("/cad-evaluations/v1/cases")
    assert public.status_code == 200
    assert len(public.json()["cases"]) == len(all_cases())
    assert len(public.json()["suite_sha256"]) == 64
    route = "/cad-evaluations/v1/cases/plate-01-repair"
    starter = client.get(f"{route}/starter")
    reference = client.get(f"{route}/reference")
    assert starter.status_code == reference.status_code == 200
    assert starter.content != reference.content
    for step, passed in ((reference.content, True), (starter.content, False)):
        result = client.post(f"{route}/score", headers={"Content-Type": "application/step"}, content=step)
        assert result.status_code == 200
        assert result.json()["passed"] is passed


def test_request_bounds_and_unknown_case(client):
    base = "/cad-evaluations/v1/cases"
    assert client.get(f"{base}/bad/reference").status_code == 404
    assert client.get(f"{base}/plate-01-design/starter").status_code == 404
    assert client.post(f"{base}/plate-01-design/score", content=b"").status_code == 422
    assert client.post(f"{base}/plate-01-design/score", content=b"x" * (8 * 1024 * 1024 + 1)).status_code == 413


def test_repeats_keep_unavailable_distinct_from_scored_zero():
    common = {"system": "control", "case_id": "plate-01-design"}
    rows = [
        {**common, "repeat": 1, "status": "scored", "score": 0.0, "passed": False,
         "elapsed_s": 3, "output_tokens": 40, "cost_usd": 0.01},
        {**common, "repeat": 2, "status": "scored", "score": 1.0, "passed": True,
         "elapsed_s": 4, "output_tokens": 50, "cost_usd": None},
        {**common, "repeat": 3, "status": "unavailable", "score": None, "passed": None,
         "elapsed_s": 5, "output_tokens": None, "cost_usd": None},
    ]
    result = summarize_attempts(rows)[0]
    assert result["scored"] == 2
    assert result["passes"] == 1
    assert result["mean_score"] == 0.5
    assert result["always_passed"] is False
    assert result["status_counts"] == {"scored": 2, "unavailable": 1}
    assert result["cost_usd"]["reported_attempts"] == 1
    assert result["cost_usd"]["known_total"] == 0.01
    with pytest.raises(ValueError, match="Duplicate"):
        summarize_attempts([rows[0], rows[0]])


def test_enclosure_board_can_be_downloaded(client):
    base = "/cad-evaluations/v1/cases"
    hardware = client.get(f"{base}/enclosure-01-repair/board")
    assert hardware.status_code == 200
    assert hardware.content.startswith(b"ISO-10303-21;")
    assert client.get(f"{base}/plate-01-design/board").status_code == 404
