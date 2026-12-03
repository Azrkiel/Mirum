"""Public CAD tasks, fixture downloads and independent STEP evaluation."""
import hashlib
import json

import requests
import streamlit as st

from workspace import section_header

_STATUS_TEXT = {
    "invalid": "The STEP did not contain one valid solid.",
    "unavailable": "The grader could not measure this submission.",
    "pending": "Required evaluation evidence is pending.",
    "not_applicable": "This task does not apply to the submission.",
}


def _load_fixture(route, headers, variant):
    response = requests.get(f"{route}/{variant}", headers=headers(), timeout=35)
    response.raise_for_status()
    return response.content


def _fixture_controls(route, headers, variant, case_id, suite_hash):
    key = (case_id, suite_hash)
    state_key = f"cad_eval_fixture_data_{variant}"
    if st.button(f"Prepare {variant} STEP", key=f"cad_eval_fixture_{variant}"):
        try:
            data = _load_fixture(route, headers, variant)
        except requests.RequestException:
            st.error("The fixture could not be prepared.")
        else:
            st.session_state[state_key] = (key, data)
    prepared = st.session_state.get(state_key)
    if prepared and prepared[0] == key:
        st.download_button(f"Download {variant} STEP", data=prepared[1],
                           file_name=f"{case_id}-{variant}.step", mime="application/step")


def _render_report(report, case_id):
    section_header("Evaluation result")
    if report["status"] == "scored":
        if report["passed"]:
            st.success("All functional checks passed.")
        else:
            st.warning("Some requirements failed.")
        checks = report["checks"]
        st.metric("Checks passed", f"{sum(check['passed'] for check in checks)} / {len(checks)}")
        st.table([{
            "Requirement": check["label"],
            "Result": "Pass" if check["passed"] else "Fail",
            "Error": f"{check['measured']:.4g} {check['unit']}",
            "Limit": f"{check['limit']:.4g} {check['unit']}",
        } for check in checks])
    else:
        st.warning(_STATUS_TEXT.get(report["status"], "An evaluation result is unavailable."))
        if report.get("reason"):
            st.caption(f"Reason: {report['reason'].replace('_', ' ')}")
    st.download_button("Download grading report", data=json.dumps(report, indent=2),
                       file_name=f"{case_id}-evaluation.json", mime="application/json")


def render_cad_evaluations(backend, headers):
    base = f"{backend}/cad-evaluations/v1"
    try:
        response = requests.get(f"{base}/cases", headers=headers(), timeout=5)
        response.raise_for_status()
        suite = response.json()
    except (requests.RequestException, ValueError):
        st.error("CAD evaluation cases are unavailable. Try again when the backend is ready.")
        return
    cases = {case["id"]: case for case in suite["cases"]}
    inputs, output = st.columns([0.43, 0.57], gap="large")

    with inputs:
        section_header("Public cases")
        track = st.radio("Task type", ["Design", "Repair"], horizontal=True)
        case_id = st.selectbox("Case", [key for key, case in cases.items() if case["track"] == track.lower()],
                               format_func=lambda key: cases[key]["title"], key="cad_eval_case")
        if case_id is None:
            return
        case = cases[case_id]
        for requirement in case["requirements"]:
            st.markdown(f"- {requirement}")
        st.markdown("**Mount centers in mm**")
        st.table([{"X": x, "Y": y} for x, y in case["mounts_mm"]])
        st.download_button("Download brief", data=json.dumps(case, indent=2),
                           file_name=f"{case_id}.json", mime="application/json")
        st.caption(f"{suite['suite']} · Public development cases")
        route = f"{base}/cases/{case_id}"
        variant = "starter" if case["starter_available"] else "reference"
        _fixture_controls(route, headers, variant, case_id, suite["suite_sha256"])
        if case.get("board_available"):
            _fixture_controls(route, headers, "board", case_id, suite["suite_sha256"])

    with output:
        section_header("Submit a STEP file")
        upload = st.file_uploader("Candidate STEP", type=["step", "stp"], key=f"cad_eval_upload_{case_id}")
        limit = suite.get("step_limit_bytes", 8 * 1024 * 1024)
        if upload is not None and upload.size > limit:
            st.error("The STEP file exceeds the 8 MiB limit.")
            return
        score_button = st.button("Grade STEP", type="primary", disabled=upload is None, key="cad_eval_grade")
        reference_button = st.button("Grade public reference", key="cad_eval_grade_reference")
        raw = upload.getvalue() if upload is not None else None
        source = "reference" if reference_button else "upload"
        if score_button or reference_button:
            st.session_state.pop("cad_eval_report", None)
            try:
                candidate = _load_fixture(route, headers, "reference") if reference_button else raw
                with st.spinner("Measuring STEP geometry…"):
                    graded = requests.post(f"{route}/score", data=candidate, timeout=45,
                                           headers={**headers(), "Content-Type": "application/step"})
                    graded.raise_for_status()
                    report = graded.json()
            except (requests.RequestException, ValueError):
                st.error("Grading could not start. Check the backend and try again.")
            else:
                st.session_state["cad_eval_report"] = (
                    case_id, suite["suite_sha256"], source, hashlib.sha256(candidate).hexdigest(), report,
                )
        saved = st.session_state.get("cad_eval_report")
        if saved and saved[:2] == (case_id, suite["suite_sha256"]):
            if saved[2] == "reference" or (raw is not None and saved[3] == hashlib.sha256(raw).hexdigest()):
                st.caption("Public reference" if saved[2] == "reference" else "Submitted STEP")
                _render_report(saved[4], case_id)
