"""The CAD grader has its own workspace entry."""
from pathlib import Path

from streamlit.testing.v1 import AppTest


def test_evaluation_workspace_is_separate_from_generation(monkeypatch):
    import requests

    class Ready:
        def raise_for_status(self):
            pass

        def json(self):
            return {"suite": "mirum-mechanical-v1", "suite_sha256": "a" * 64, "cases": [{
                "id": "plate-01-design", "title": "Mounting plate 01 · Design",
                "track": "design", "requirements": ["Use a STEP file in millimeters."],
                "mounts_mm": [[0, 0]], "bore_diameter_mm": 6, "starter_available": False,
            }]}

    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: Ready())
    app = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=15)
    app.session_state["workflow"] = "CAD Evaluations"
    app.run()
    assert not app.exception
    assert app.sidebar.radio(key="workflow").value == "CAD Evaluations"
    assert app.selectbox(key="cad_eval_case").value == "plate-01-design"
    assert not any(button.key == "generate_model" for button in app.button)
