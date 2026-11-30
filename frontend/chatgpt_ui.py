"""Opt-in description of one test part with the signed-in ChatGPT plan."""

import requests
import streamlit as st

USAGE_URL = "https://chatgpt.com/settings/usage"
SESSION_KEY = "chatgpt_connection"
MODEL_KEY = "chatgpt_test_model"

MESSAGES = {
    "consent_denied": "ChatGPT sign-in or plan consent was declined.",
    "sign_in_expired": "The ChatGPT sign-in attempt expired. Start again.",
    "sign_in_failed": "Mirum could not verify the ChatGPT sign-in. Start again.",
    "sign_in_required": "Sign in again to reconnect your ChatGPT plan.",
    "plan_disabled": "Enable ChatGPT plan usage to load models and describe the test part.",
    "plan_restricted": "ChatGPT plan usage is unavailable for this account or workspace.",
    "model_unavailable": "This model is no longer available. Refresh the model list.",
    "usage_limit": "A ChatGPT plan usage limit was reached.",
    "usage_unavailable": "ChatGPT could not check your plan usage. Try again later.",
    "stream_incomplete": "The ChatGPT stream ended without a completed response.",
    "stream_format": "ChatGPT returned an unexpected response format.",
    "stream_interrupted": "The connection to ChatGPT was interrupted.",
    "stream_timeout": "ChatGPT took too long to send a completed response.",
    "stream_failed": "ChatGPT returned an error while describing the part.",
    "invalid_description": "The completed response did not match the test part.",
    "inference_in_progress": "A test-part request is already running in this session.",
    "access_denied": "Unlock Mirum with the access token to use the connection.",
    "provider_error": "The ChatGPT connection could not complete the request. Try again.",
}


def render_chatgpt_connection(url, auth_headers) -> None:
    state = st.session_state.setdefault(SESSION_KEY, {})

    def call(method, path, *, timeout=40, **kwargs):
        headers = auth_headers()
        if state.get("handle"):
            headers["X-Mirum-ChatGPT-Session"] = state["handle"]
        try:
            with requests.Session() as client:
                client.trust_env = False
                response = client.request(
                    method, f"{url}{path}", headers=headers, timeout=(5, timeout), **kwargs,
                )
            data = response.json()
            if not response.ok:
                return None, data.get("error", "provider_error")
            return data, None
        except (requests.RequestException, ValueError):
            return None, "provider_error"

    def show_error(code):
        if code:
            st.warning(MESSAGES.get(code, MESSAGES["provider_error"]))
            if code == "usage_limit":
                st.link_button("Manage usage", USAGE_URL)

    def start(label):
        if st.button(label, key="chatgpt_sign_in"):
            data, error = call("POST", "/sign-in")
            if error:
                show_error(error)
            else:
                state.clear()
                state.update(data)
                st.session_state.pop(MODEL_KEY, None)
                st.rerun()

    with st.expander("ChatGPT connection", expanded=True):
        if not state.get("handle"):
            start("Sign in with ChatGPT")
            return

        connection, error = call("GET", "/status")
        if error == "session_expired":
            state.clear()
            st.session_state.pop(MODEL_KEY, None)
            st.rerun()
        if error:
            show_error(error)
            return

        status = connection["status"]
        if status == "pending":
            st.info("Complete sign-in and review plan usage in the browser. Then check sign-in here.")
            st.link_button("Continue to ChatGPT", state["authorization_url"])
            st.button("Check sign-in", key="chatgpt_check_sign_in")
            start("Restart sign-in")
            return

        state.pop("authorization_url", None)
        show_error(connection["error"])
        if status == "disconnected":
            start("Sign in with ChatGPT")
            return
        if status == "plan_disabled":
            show_error("plan_disabled")
            start("Enable plan usage")
            return
        if status == "sign_in_required":
            show_error(status)
            start("Sign in again")
            return

        st.caption(f"Using ChatGPT plan · [Manage usage]({USAGE_URL})")

        if "models" not in state or st.button("Refresh models", key="chatgpt_refresh_models"):
            data, state["models_error"] = call("GET", "/models")
            state["models"] = {
                item["slug"]: item["display_name"] for item in (data["models"] if data else [])
            }
        show_error(state["models_error"])
        models = state["models"]
        if state["models_error"] in ("sign_in_required", "plan_disabled"):
            start("Sign in again")
            return
        if not models:
            if not state["models_error"]:
                st.info("There are no models available to this ChatGPT account.")
            return

        model = st.selectbox(
            "Model", options=list(models), format_func=models.__getitem__, index=None, key=MODEL_KEY,
        )
        if st.button("Describe test part", key="chatgpt_describe", disabled=model is None):
            with st.spinner("Describing the test part…"):
                data, error = call("POST", "/describe", timeout=140, json={"model": model})
            state["description"] = (model, data["part"] if data else None, error)

        if state.get("description"):
            described_model, part, error = state["description"]
            if described_model == model:
                show_error(error)
                if error in ("sign_in_required", "plan_disabled"):
                    start("Sign in again")
                if part is not None:
                    st.markdown("**Part description**")
                    st.json(part, expanded=True)
