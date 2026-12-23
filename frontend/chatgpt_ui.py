"""ChatGPT connection controls and account model selection."""

import secrets
from dataclasses import dataclass, field

import requests
import streamlit as st

USAGE_URL = "https://chatgpt.com/settings/usage"
SESSION_KEY = "chatgpt_connection"
MODEL_KEY = "chatgpt_test_model"
SESSION_HEADER = "X-Mirum-ChatGPT-Session"
MODEL_HEADER = "X-Mirum-ChatGPT-Model"

MESSAGES = {
    "revocation_unconfirmed": "Disconnected locally. ChatGPT did not confirm revocation. You can remove Mirum in ChatGPT Settings.",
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


@dataclass(frozen=True)
class ConnectedAccount:
    handle: str = field(repr=False)
    binding: str = field(repr=False)
    model: str | None
    model_name: str | None


def account_headers(account: ConnectedAccount | None) -> dict:
    """The signed-in session and its selected model, or nothing until both exist."""
    if account is None or account.model is None:
        return {}
    return {SESSION_HEADER: account.handle, MODEL_HEADER: account.model}


def render_chatgpt_connection(url, auth_headers) -> ConnectedAccount | None:
    state = st.session_state.setdefault(SESSION_KEY, {})

    def call(method, path, *, timeout=40, **kwargs):
        headers = auth_headers()
        if state.get("handle"):
            headers[SESSION_HEADER] = state["handle"]
        try:
            with requests.Session() as client:
                client.trust_env = False
                response = client.request(
                    method, f"{url}{path}", headers=headers, timeout=(5, timeout),
                    allow_redirects=False, **kwargs,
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

    def reset():
        state.clear()
        st.session_state.pop(MODEL_KEY, None)

    def start(label, *, reconnect=False, registration=None):
        key = "chatgpt_reconnect" if label == "Reconnect" else "chatgpt_sign_in"
        if st.button(label, key=key):
            if reconnect:
                data, error = call("POST", "/reconnect", json={"registration": registration})
            else:
                data, error = call("POST", "/sign-in")
            if error:
                show_error(error)
            else:
                reset()
                state.update(data)
                st.rerun()

    def disconnected():
        st.caption("Disconnected")
        accounts, error = call("GET", "/registrations")
        show_error(error)
        if accounts and accounts["accounts"]:
            labels = {account["id"]: account["label"] for account in accounts["accounts"]}
            selected = st.selectbox(
                "Saved ChatGPT account", options=list(labels), format_func=labels.__getitem__,
                key="chatgpt_saved_account",
            )
            start("Reconnect", reconnect=True, registration=selected)
        start("Sign in with ChatGPT")

    with st.expander("ChatGPT connection", expanded=True):
        show_error(state.pop("notice", None))
        if not state.get("handle"):
            disconnected()
            return

        connection, error = call("GET", "/status")
        if error == "session_expired":
            reset()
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
            disconnected()
            return
        if status == "disconnecting":
            st.info("Disconnecting from ChatGPT…")
            return

        if connection.get("account"):
            st.caption(connection["account"])
        if st.button("Disconnect", key="chatgpt_disconnect"):
            data, error = call("POST", "/disconnect")
            if error:
                show_error(error)
                return
            reset()
            if not data["revoked"]:
                state["notice"] = "revocation_unconfirmed"
            st.rerun()

        if status == "plan_disabled":
            show_error("plan_disabled")
            start("Enable plan usage", reconnect=True)
            return
        if status == "sign_in_required":
            show_error(status)
            start("Reconnect", reconnect=True)
            return

        st.caption(f"Connected · Using ChatGPT plan · [Manage usage]({USAGE_URL})")
        start("Reconnect", reconnect=True)

        if "models" not in state or st.button("Refresh models", key="chatgpt_refresh_models"):
            data, state["models_error"] = call("GET", "/models")
            state["models"] = {
                item["slug"]: item["display_name"] for item in (data["models"] if data else [])
            }
        show_error(state["models_error"])
        models = state["models"]
        if state["models_error"] in ("sign_in_required", "plan_disabled"):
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
                if part is not None:
                    st.markdown("**Part description**")
                    st.json(part, expanded=True)

        if "binding" not in state:
            state["binding"] = secrets.token_urlsafe(32)
        return ConnectedAccount(state["handle"], state["binding"], model, models.get(model))
