"""The one way Mirum reaches a language model: the signed-in person's own ChatGPT account.

Mirum holds no model key of its own. A request names the ChatGPT model and the session its sign-in belongs
to, and every model call in that request goes through the private connection service with exactly those two.
Without them there is no call: the caller gets ``sign_in_required``.
"""

import base64
import json
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TypeVar

from pydantic import BaseModel, ValidationError

_MESSAGES = {
    "session_expired": "Your ChatGPT session expired. Reconnect your ChatGPT account.",
    "sign_in_required": "Reconnect your ChatGPT account to continue.",
    "plan_disabled": "Enable ChatGPT plan usage to continue.",
    "plan_restricted": "ChatGPT plan usage is unavailable for this account or workspace.",
    "model_unavailable": "The selected ChatGPT model is unavailable. Refresh the model list and select a model.",
    "usage_limit": "Your ChatGPT plan reached its usage limit. Check your ChatGPT usage before retrying.",
    "usage_unavailable": "ChatGPT could not check your plan usage. Try again later.",
    "stream_incomplete": "ChatGPT ended the stream before completing the response. Retry the request.",
    "stream_interrupted": "The ChatGPT stream was interrupted. Retry the request.",
    "stream_timeout": "ChatGPT did not complete the response in time. Retry the request.",
    "stream_format": "ChatGPT returned an unexpected stream format. Retry the request.",
    "stream_failed": "ChatGPT failed while streaming its response. Retry the request.",
    "response_refused": "ChatGPT declined the request. Revise the design brief and retry.",
    "invalid_output": "ChatGPT returned output Mirum could not validate. Retry or revise the design brief.",
    "access_denied": "The ChatGPT connection service rejected Mirum's access token. Check the local configuration.",
    "connection_unavailable": "The local ChatGPT connection service is unavailable. Check that it is running.",
    "provider_error": "The ChatGPT connection could not complete the request. Try again.",
}


class ChatGPTGenerationError(RuntimeError):
    """A safe diagnostic without upstream request or response data."""

    def __init__(self, code: str):
        self.code = code if code in _MESSAGES else "provider_error"
        super().__init__(_MESSAGES[self.code])


@dataclass(frozen=True)
class ChatGPTSelection:
    model: str
    session: str = field(repr=False)


GenerationSelection = ChatGPTSelection

SESSION_HEADER = "X-Mirum-ChatGPT-Session"
MODEL_HEADER = "X-Mirum-ChatGPT-Model"
_SESSION_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
MODEL_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$"
_MODEL_SLUG = re.compile(MODEL_PATTERN)

# The selection of the request being served, for model calls made below an interface that has no
# selection argument (checked drafts, the dragster and glider translators). Each request runs in its
# own asyncio task with its own context, so one person's sign-in is never seen by another request.
_REQUEST_SELECTION: ContextVar[ChatGPTSelection | None] = ContextVar("mirum_chatgpt_selection", default=None)


def session_token(value: str | None) -> str | None:
    return value if value and _SESSION_TOKEN.fullmatch(value) else None


def connection_configured() -> bool:
    """True when this Mirum runs the ChatGPT connection service. Says nothing about who is signed in."""
    return bool(os.environ.get("MIRUM_CHATGPT_URL") and os.environ.get("MIRUM_ACCESS_TOKEN"))


def selection_from_headers(headers) -> ChatGPTSelection | None:
    """The model and session a page sends with requests whose body has no place for them, or None."""
    session, model = session_token(headers.get(SESSION_HEADER)), headers.get(MODEL_HEADER) or ""
    return ChatGPTSelection(model=model, session=session) if session and _MODEL_SLUG.fullmatch(model) else None


def selection_from_env() -> ChatGPTSelection | None:
    """For evaluation tools run from a terminal: MIRUM_CHATGPT_SESSION and MIRUM_CHATGPT_MODEL of your own sign-in.

    The API never reads these, so a server can't be given an account that its visitors would share.
    backend/eval_harness/README.md shows how to get them.
    """
    session, model = session_token(os.environ.get("MIRUM_CHATGPT_SESSION")), os.environ.get("MIRUM_CHATGPT_MODEL") or ""
    return ChatGPTSelection(model=model, session=session) if session and _MODEL_SLUG.fullmatch(model) else None


@contextmanager
def use_selection(selection: ChatGPTSelection | None):
    token = _REQUEST_SELECTION.set(selection)
    try:
        yield
    finally:
        _REQUEST_SELECTION.reset(token)


def require_selection(selection: ChatGPTSelection | None = None) -> ChatGPTSelection:
    """The given selection, else the request's. There is no default account and no default model."""
    selection = selection or _REQUEST_SELECTION.get()
    if not isinstance(selection, ChatGPTSelection):
        raise ChatGPTGenerationError("sign_in_required")
    return selection


def picture_parts(pages: list[dict]) -> list[dict]:
    """Inline picture parts beside a text prompt."""
    return [{"mime_type": page["mime"], "data": page["data"]} for page in pages]


def with_pictures(text: str, pages: list[dict] | None) -> str | list:
    """``text`` alone when there are no pictures, so text-only requests are unchanged."""
    return [text, *picture_parts(pages)] if pages else text


@dataclass(frozen=True)
class _CompletedContent:
    text: str


@dataclass(frozen=True)
class _ChatGPTModel:
    selection: ChatGPTSelection
    instructions: str

    async def generate_content_async(self, prompt: str | list, *, generation_config=None) -> _CompletedContent:
        import httpx

        images = []
        if not isinstance(prompt, str):
            images = [{"mime_type": p["mime_type"], "data": base64.b64encode(p["data"]).decode("ascii")}
                      for p in prompt if isinstance(p, dict)]
            prompt = "\n\n".join(p for p in prompt if isinstance(p, str))
        instructions = self.instructions
        schema = (generation_config or {}).get("response_schema")
        if schema is not None:
            # The reply is checked locally after Responses reports a successful completion.
            instructions += "\n\nReturn only a JSON object matching this schema:\n" + json.dumps(schema)

        url = os.environ.get("MIRUM_CHATGPT_URL")
        access_token = os.environ.get("MIRUM_ACCESS_TOKEN")
        if not url or not access_token:
            raise ChatGPTGenerationError("connection_unavailable")
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(150, connect=5), trust_env=False,
            ) as client:
                response = await client.post(
                    f"{url.rstrip('/')}/complete",
                    headers={
                        "X-Mirum-Access-Token": access_token,
                        "X-Mirum-ChatGPT-Session": self.selection.session,
                    },
                    json={"model": self.selection.model, "prompt": prompt, "instructions": instructions,
                          **({"images": images} if images else {})},
                )
            payload = response.json()
        except httpx.TimeoutException:
            raise ChatGPTGenerationError("stream_timeout") from None
        except httpx.HTTPError:
            raise ChatGPTGenerationError("connection_unavailable") from None
        except ValueError:
            raise ChatGPTGenerationError("provider_error") from None

        if not isinstance(payload, dict):
            raise ChatGPTGenerationError("provider_error")
        if not response.is_success:
            code = payload.get("error")
            raise ChatGPTGenerationError(code if isinstance(code, str) else "provider_error")
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ChatGPTGenerationError("invalid_output")
        return _CompletedContent(text)


def generation_model(selection: GenerationSelection | None, *, system_instruction: str) -> _ChatGPTModel:
    """Bind an agent's prompt to the signed-in person's model. The only model factory in Mirum."""
    return _ChatGPTModel(require_selection(selection), system_instruction)


StructuredReply = TypeVar("StructuredReply", bound=BaseModel)


def validate_chatgpt_json(schema: type[StructuredReply], text: str) -> StructuredReply:
    try:
        return schema.model_validate_json(text)
    except ValidationError:
        raise ChatGPTGenerationError("invalid_output") from None
