"""Shared visual shell for the engineering design workflows."""
from html import escape
from pathlib import Path

import streamlit as st


# Keyed by the workflow label so the radio value, the U7b ``route`` event
# (which sets st.session_state['workflow'] to a label) and checks agree.
WORKFLOWS = {
    "Text to CAD": ("GENERATIVE DESIGN", "Describe a part. Generate and inspect its geometry."),
    "CO2 dragster": ("PARAMETRIC DESIGN", "Wedge body geometry, dimensions and STEP checks."),
    "Passive glider distance search": ("DESIGN EXPLORATION", "Search configurations or explore a single glider."),
    "Physics-based glider CEM": ("MISSION DESIGN", "Define a mission. Compare processes and inspect the physics."),
    "Deterministic rocket nozzle": ("PARAMETRIC GEOMETRY", "Regenerative cooling rocket nozzle. Set chamber and cooling-channel dimensions, then inspect the mesh."),
    "Checked design": ("CHECKED DESIGN", "Review, run and download checked beam, dragster, nozzle and glider designs with recorded acceptance evidence."),
    "CAD Evaluations": ("BENCHMARK", "Evaluate STEP files against published design and repair requirements."),
}
DEFAULT_WORKFLOW = "Text to CAD"
WORKFLOW_KEY = "workflow"

def apply_workspace() -> None:
    """Load local, static styles; no user content is interpolated into CSS."""
    css = Path(__file__).with_name("workspace.css").read_text(encoding="utf-8")
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def render_navigation() -> str:
    """Keep a stable workflow selection across ordinary control reruns."""
    state = st.session_state
    if state.get(WORKFLOW_KEY) not in WORKFLOWS:
        checked = st.query_params.get("checked_workflow") == "1"
        state[WORKFLOW_KEY] = "Checked design" if checked else DEFAULT_WORKFLOW
    with st.sidebar:
        st.markdown('<div class="nav-label">Workflows</div>', unsafe_allow_html=True)
        selected = st.radio("Design workflow", list(WORKFLOWS), key=WORKFLOW_KEY,
                            label_visibility="collapsed")
        st.markdown('<div class="sidebar-note">Geometry and engineering research workspace</div>',
                    unsafe_allow_html=True)
    return selected


def page_header(workflow: str) -> None:
    category, detail = WORKFLOWS[workflow]
    st.markdown(f'<header class="workspace-heading"><div class="eyebrow">{escape(category)}</div>'
                f'<h1>{escape(workflow)}</h1><p>{escape(detail)}</p></header>', unsafe_allow_html=True)


def section_header(title: str, description: str | None = None) -> None:
    detail = f'<p>{escape(description)}</p>' if description else ""
    st.markdown(f'<div class="section-heading"><h3>{escape(title)}</h3>{detail}</div>',
                unsafe_allow_html=True)


def empty_state(title: str, detail: str) -> None:
    st.markdown('''<div class="model-empty">
<svg width="96" height="96" viewBox="0 0 140 140" fill="none" aria-hidden="true">
<path d="M70 20 116 46 116 98 70 124 24 98 24 46Z" stroke="#3a4658" stroke-width="2"/>
<path d="m24 46 46 26 46-26M70 72v52M24 98l46-26 46 26" stroke="#3a4658" stroke-width="2"/>
<path d="M70 20 116 46 70 72 24 46Z" fill="#3a63e8" fill-opacity=".12" stroke="#7a9cff" stroke-width="2"/>
<circle cx="70" cy="72" r="4" fill="#7a9cff"/>
</svg>'''
                f'<h3>{escape(title)}</h3><p>{escape(detail)}</p></div>', unsafe_allow_html=True)
