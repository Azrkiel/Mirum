"""Request-scoped model selection for Mirum's free-form generation agents."""

import json
import os
from dataclasses import dataclass, field
from typing import Literal, TypeVar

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


# Explicit Gemini uses the existing per-agent model registry and retry policy.
GenerationSelection = ChatGPTSelection | Literal["gemini"]


@dataclass(frozen=True)
class _CompletedContent:
    text: str


@dataclass(frozen=True)
class _ChatGPTModel:
    selection: ChatGPTSelection
    instructions: str

    async def generate_content_async(self, prompt: str, *, generation_config=None) -> _CompletedContent:
        import httpx

        instructions = self.instructions
        schema = (generation_config or {}).get("response_schema")
        if schema is not None:
            # Use the same JSON contract as the Gemini path and verify it
            # locally after Responses reports a successful completion.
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
                    json={"model": self.selection.model, "prompt": prompt, "instructions": instructions},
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


def generation_model(
    selection: GenerationSelection | None, gemini_factory, *, model_name: str, system_instruction: str,
):
    """Bind the agent's prompt to the selected provider without changing Gemini callers."""
    if isinstance(selection, ChatGPTSelection):
        return _ChatGPTModel(selection, system_instruction)
    if selection is None or selection == "gemini":
        return gemini_factory(model_name=model_name, system_instruction=system_instruction)
    raise ValueError("Unsupported generation provider selection")


StructuredReply = TypeVar("StructuredReply", bound=BaseModel)


def validate_chatgpt_json(schema: type[StructuredReply], text: str) -> StructuredReply:
    try:
        return schema.model_validate_json(text)
    except ValidationError:
        raise ChatGPTGenerationError("invalid_output") from None
