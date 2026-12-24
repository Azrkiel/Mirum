"""OpenAI OAuth, model catalog, and streamed Responses API."""

import json
import math
import re
import time
from dataclasses import dataclass, replace
from typing import Callable
from urllib.parse import urlencode

import httpx
import jwt

ISSUER = "https://auth.openai.com"
AUTHORIZE_URL = f"{ISSUER}/api/accounts/authorize"
TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
DISCOVERY_URL = f"{ISSUER}/.well-known/openid-configuration"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
RESOURCE = "https://api.openai.com/v1"
REFRESH_WINDOW = 60
REGISTRATION_CLIENT = "dynamic_agent_client"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN_SCOPE}"

TEST_PROMPT = (
    "Describe a rectangular mounting plate, 80 mm long in X, 50 mm wide in Y and 6 mm thick. "
    "It has four 6 mm diameter through-holes with centers at the four combinations of "
    "X = ±30 mm and Y = ±15 mm, measured from the plate center."
)
INSTRUCTIONS = (
    "Return only one JSON object, with no Markdown, using these fields: length_mm, width_mm, "
    "thickness_mm, hole_diameter_mm (numbers), through_holes (boolean), and hole_centers_mm "
    "(an array of [x, y] number pairs measured from the plate center)."
)
DIMENSIONS = {"length_mm": 80, "width_mm": 50, "thickness_mm": 6, "hole_diameter_mm": 6}
CENTERS = {(-30, -15), (-30, 15), (30, -15), (30, 15)}
MAX_DESCRIPTION_TEXT = 16_384
MAX_GENERATION_TEXT = 131_072
ANSWER_S = 105  # for one whole answer; callers with their own limit pass another


class ConnectionError(Exception):
    """An error code safe to return to Mirum, with optional provider diagnostics."""

    def __init__(self, code: str, *, status: int | None = None, request_id: str | None = None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.request_id = request_id


@dataclass(frozen=True)
class Credentials:
    client_id: str
    issuer: str
    subject: str
    id_token: str
    access_token: str
    refresh_token: str | None
    scopes: tuple[str, ...]
    expires_at: float
    email: str | None = None
    reauth_required: bool = False
    refresh_at: float | None = None


def authorize_url(
    *, host_id: str, client_id: str, redirect_uri: str, state: str, nonce: str,
    challenge: str, enable_plan: bool, id_token: str = "", email: str | None = None,
) -> str:
    params = {
        "client_id": client_id,
        "ext_agent_host_id": host_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": SCOPES,
        "resource": RESOURCE,
        "state": state,
        "nonce": nonce,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
    }
    if client_id == REGISTRATION_CLIENT:
        params["agent_name_hint"] = "Mirum"
    elif enable_plan:
        params["prompt"] = "consent"
    if id_token:
        params["id_token_hint"] = id_token
    if email:
        params["login_hint"] = email
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


def _object(value) -> dict:
    if not isinstance(value, dict):
        raise ValueError("Expected an object")
    return value


def _error_code(body) -> str | None:
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    if isinstance(error, dict):
        return error.get("code")
    if isinstance(error, str):
        return error
    return body.get("code")


def _request_id(response: httpx.Response) -> str | None:
    value = response.headers.get("x-request-id", "")
    return value if re.fullmatch(r"req_[a-zA-Z0-9_-]{1,100}", value) else None


def _provider_failure(response: httpx.Response, code=None, *, default="provider_error") -> ConnectionError:
    status = response.status_code
    if code in ("subscription_sharing_usage_limit_exceeded", "rate_limit_exceeded") or status == 429:
        outcome = "usage_limit"
    elif code == "subscription_sharing_usage_unavailable":
        outcome = "usage_unavailable"
    elif code in ("model_not_found", "model_not_available") or status == 404:
        outcome = "model_unavailable"
    elif code in ("chatpass_v2_scope_not_authorized", "chatpass_v2_invalid_authorization_context"):
        outcome = "plan_disabled"
    elif code == "subscription_sharing_user_not_eligible" or status == 403:
        outcome = "plan_restricted"
    elif status == 401 or code == "subscription_sharing_invalid_user":
        outcome = "sign_in_required"
    else:
        outcome = default
    return ConnectionError(
        outcome,
        status=status,
        request_id=_request_id(response),
    )


def _error_body(response: httpx.Response):
    try:
        return response.json()
    except ValueError:
        return None


class OpenAIProvider:
    def __init__(self, http: httpx.Client):
        self.http = http

    def exchange(self, *, client_id: str, code: str, verifier: str, nonce: str,
                 redirect_uri: str) -> Credentials:
        try:
            response = self.http.post(TOKEN_URL, data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect_uri,
                "resource": RESOURCE,
            })
            if not response.is_success:
                if _error_code(_error_body(response)) == "invalid_grant":
                    raise ConnectionError("invalid_grant")
                raise ConnectionError("sign_in_failed")
            token = _object(response.json())
            id_token = token["id_token"]
            if not isinstance(id_token, str):
                raise ValueError("Invalid ID token")
            keys = self.http.get(JWKS_URL)
            keys.raise_for_status()
            kid = jwt.get_unverified_header(id_token)["kid"]
            signing_key = jwt.PyJWKSet.from_dict(_object(keys.json()))
            claims = jwt.decode(
                id_token, signing_key[kid].key, algorithms=["RS256"], issuer=ISSUER,
                audience=client_id, options={"require": ["iss", "aud", "exp", "sub", "nonce"]},
            )
            # OpenID Connect requires the authorized party to match a public client when present.
            audience = claims["aud"]
            if (claims["nonce"] != nonce or not isinstance(claims["sub"], str) or not claims["sub"]
                    or claims.get("azp", client_id) != client_id
                    or (isinstance(audience, list) and len(audience) > 1 and "azp" not in claims)):
                raise ValueError("Unexpected ID token claims")
            scopes = tuple((token.get("scope") or "").split())
            access_token = token.get("access_token", "")
            refresh_token = token.get("refresh_token")
            if not isinstance(access_token, str) or (refresh_token is not None and
                                                      not isinstance(refresh_token, str)):
                raise ValueError("Invalid OAuth credentials")
            expires_at = float(claims["exp"])
            if PLAN_SCOPE in scopes:
                if not access_token or token.get("token_type", "").lower() != "bearer":
                    raise ValueError("Missing bearer access token")
                expires_in = token["expires_in"]
                if not _finite_number(expires_in) or expires_in <= 0:
                    raise ValueError("Invalid token lifetime")
                expires_at = time.time() + expires_in
                if not math.isfinite(expires_at):
                    raise ValueError("Invalid token lifetime")
            return Credentials(client_id, ISSUER, claims["sub"], id_token, access_token,
                               refresh_token, scopes, expires_at,
                               claims["email"] if claims.get("email_verified") is True
                               and isinstance(claims.get("email"), str) else None)
        except (httpx.HTTPError, jwt.PyJWTError, ValueError, KeyError, TypeError,
                AttributeError, OverflowError):
            raise ConnectionError("sign_in_failed") from None

    def refresh(self, credentials: Credentials) -> Credentials:
        try:
            response = self.http.post(TOKEN_URL, data={
                "grant_type": "refresh_token",
                "client_id": credentials.client_id,
                "refresh_token": credentials.refresh_token,
                "resource": RESOURCE,
            })
            if not response.is_success:
                if _error_code(_error_body(response)) in ("invalid_grant", "invalid_client"):
                    raise ConnectionError("sign_in_required")
                raise ConnectionError("provider_error")
            token = _object(response.json())
            access_token = token["access_token"]
            refresh_token = token.get("refresh_token", credentials.refresh_token)
            expires_in = token["expires_in"]
            if (not isinstance(access_token, str) or not access_token
                    or not isinstance(refresh_token, str) or not refresh_token
                    or token.get("token_type", "").lower() != "bearer"
                    or not _finite_number(expires_in) or expires_in <= 0):
                raise ValueError("Invalid refresh response")
            expires_at = time.time() + expires_in
            if not math.isfinite(expires_at):
                raise ValueError("Invalid token lifetime")
            scopes = tuple(token["scope"].split()) if "scope" in token else credentials.scopes
            # Keep the validated sign-in ID token as the account hint.
            return replace(credentials, access_token=access_token, refresh_token=refresh_token,
                           expires_at=expires_at, scopes=scopes,
                           refresh_at=expires_at - min(REFRESH_WINDOW, expires_in / 2))
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            raise ConnectionError("provider_error") from None

    def revoke(self, credentials: Credentials) -> bool:
        if not credentials.refresh_token:
            return True
        for delay in (0, 0.25, 0.5):
            time.sleep(delay)
            try:
                discovery = self.http.get(DISCOVERY_URL, timeout=5)
                discovery.raise_for_status()
                endpoint = _object(discovery.json())["revocation_endpoint"]
                if not isinstance(endpoint, str) or not endpoint.startswith(f"{ISSUER}/"):
                    return False
                response = self.http.post(endpoint, timeout=5, data={
                    "token": credentials.refresh_token,
                    "token_type_hint": "refresh_token",
                    "client_id": credentials.client_id,
                })
                if response.status_code == 200:
                    return True
                if response.status_code < 500:
                    return False
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code < 500:
                    return False
            except httpx.RequestError:
                continue
            except (ValueError, KeyError):
                return False
        return False

    def models(self, access_token: str) -> dict[str, str]:
        try:
            response = self.http.get(f"{RESOURCE}/models", headers=_bearer(access_token))
            if not response.is_success:
                raise _provider_failure(response, _error_code(_error_body(response)))
            catalog = _object(response.json())["models"]
            if not isinstance(catalog, list):
                raise ValueError("Invalid model catalog")
            return {
                model["slug"]: model["display_name"] for model in catalog
                if isinstance(model, dict) and model.get("visibility") == "list"
                and isinstance(model.get("slug"), str) and model["slug"]
                and isinstance(model.get("display_name"), str) and model["display_name"]
            }
        except (httpx.HTTPError, ValueError, KeyError):
            raise ConnectionError("provider_error") from None

    def describe(self, access_token: str, model: str) -> dict:
        return self._complete(
            access_token, model, TEST_PROMPT, INSTRUCTIONS,
            max_text=MAX_DESCRIPTION_TEXT, invalid_output="invalid_description",
            validate=validate_description,
        )

    def complete(
        self, access_token: str, model: str, *, prompt: str, instructions: str, images: tuple[str, ...] = (),
        time_limit: float = ANSWER_S,
    ) -> str:
        # Without pictures the content stays a plain string, so text requests are unchanged.
        content = prompt if not images else [
            {"type": "input_text", "text": prompt},
            *({"type": "input_image", "image_url": url, "detail": "high"} for url in images),
        ]
        return self._complete(
            access_token, model, content, instructions,
            max_text=MAX_GENERATION_TEXT, invalid_output="invalid_output", time_limit=time_limit,
        )

    def _complete(
        self, access_token: str, model: str, prompt: str | list, instructions: str,
        *, max_text: int, invalid_output: str, validate: Callable[[str], dict] | None = None, time_limit: float = ANSWER_S,
    ):
        deadline = time.monotonic() + time_limit
        headers = {**_bearer(access_token), "Accept": "text/event-stream"}
        response = None
        try:
            with self.http.stream("POST", f"{RESOURCE}/responses", headers=headers, json={
                "model": model,
                "input": [{"role": "user", "content": prompt}],
                "instructions": instructions,
                "store": False,
                "stream": True,
            }) as response:
                if not response.is_success:
                    response.read()
                    raise _provider_failure(response, _error_code(_error_body(response)))
                media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                if "content-type" in response.headers and media_type != "text/event-stream":
                    # Some admission failures have an error object instead of an SSE stream.
                    if media_type == "application/json":
                        response.read()
                        code = _error_code(_error_body(response))
                        if code:
                            raise _provider_failure(response, code, default="stream_format")
                    raise ConnectionError("stream_format")
                text = _read_completed_text(
                    response, deadline, max_text, invalid_output, require_status=validate is None,
                )
                return validate(text) if validate else text
        except httpx.TimeoutException:
            raise _stream_error("stream_timeout", response) from None
        except httpx.HTTPError:
            raise _stream_error("stream_interrupted", response) from None
        except ConnectionError as exc:
            if exc.status is None:
                raise _stream_error(exc.code, response) from None
            raise


def _stream_error(code: str, response: httpx.Response | None) -> ConnectionError:
    return ConnectionError(
        code, status=response.status_code if response is not None else None,
        request_id=_request_id(response) if response is not None else None,
    )


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _events(response: httpx.Response, deadline: float):
    check_stream_prefix = "content-type" not in response.headers
    data = []
    event_name = ""
    size = 0
    for line in response.iter_lines():
        if time.monotonic() > deadline:
            raise ConnectionError("stream_timeout")
        if not line:
            if data:
                yield event_name, "\n".join(data)
            data, event_name, size = [], "", 0
            continue
        field, separator, value = line.partition(":")
        if check_stream_prefix:
            if not separator or field not in ("", "event", "data", "id", "retry"):
                raise ConnectionError("stream_format")
            check_stream_prefix = False
        if field == "event":
            event_name = value.removeprefix(" ")
        elif field == "data":
            size += len(value)
            if size > 1_048_576:
                raise ConnectionError("stream_format")
            data.append(value.removeprefix(" "))
    if check_stream_prefix:
        raise ConnectionError("stream_format")


def _read_completed_text(
    response: httpx.Response, deadline: float, max_text: int, invalid_output: str,
    *, require_status: bool,
) -> str:
    chunks = []
    size = 0
    refused = False
    for event_name, data in _events(response, deadline):
        if data == "[DONE]":
            break
        try:
            event = _object(json.loads(data))
            kind = event.get("type", event_name)
            if kind == "response.output_text.delta":
                delta = event["delta"]
                if not isinstance(delta, str):
                    raise ValueError("Invalid delta")
                size += len(delta)
                if size > max_text:
                    raise ConnectionError(invalid_output)
                chunks.append(delta)
            elif kind in ("response.refusal.delta", "response.refusal.done"):
                refused = True
            elif kind == "response.completed":
                terminal = _object(event.get("response", {}))
                status = terminal.get("status")
                # The original Describe flow also accepts status-less completions.
                if status != "completed" and (require_status or status is not None):
                    raise ConnectionError("stream_incomplete")
                if refused:
                    raise ConnectionError("response_refused")
                # The final message, when present, is authoritative. A stream
                # may also supply a completed event with only accumulated deltas.
                text = _completed_text(terminal) if "output" in terminal else "".join(chunks)
                if not text.strip() or len(text) > max_text:
                    raise ConnectionError(invalid_output)
                return text
            elif kind == "response.incomplete":
                terminal = _object(event.get("response", {}))
                details = terminal.get("incomplete_details") or {}
                raise _provider_failure(
                    response, _error_code(terminal) or _object(details).get("reason"),
                    default="stream_incomplete",
                )
            elif kind in ("error", "response.failed"):
                raise _provider_failure(
                    response, _error_code(event.get("response", event)), default="stream_failed",
                )
        except (KeyError, TypeError, ValueError, RecursionError):
            raise ConnectionError("stream_format") from None
    raise ConnectionError("stream_incomplete")


def _completed_text(terminal: dict) -> str:
    # A completed response can carry its text in the final output even without deltas.
    chunks = []
    for item in terminal.get("output", []):
        if _object(item).get("type") != "message" or item.get("role") != "assistant":
            continue
        for content in item.get("content", []):
            content_type = _object(content).get("type")
            if content_type == "refusal":
                raise ConnectionError("response_refused")
            if content_type == "output_text":
                chunks.append(content["text"])
    return "".join(chunks)


def _unique_keys(pairs) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return result


def _finite_number(value) -> bool:
    return type(value) in (int, float) and (isinstance(value, int) or math.isfinite(value))


def validate_description(text: str) -> dict:
    try:
        part = _object(json.loads(text, object_pairs_hook=_unique_keys))
        if part.keys() != DIMENSIONS.keys() | {"through_holes", "hole_centers_mm"}:
            raise ValueError("Unexpected part fields")
        if any(not _finite_number(part[key]) or part[key] != value for key, value in DIMENSIONS.items()):
            raise ValueError("Unexpected dimensions")
        if part["through_holes"] is not True:
            raise ValueError("Expected through-holes")
        centers = part["hole_centers_mm"]
        if not isinstance(centers, list) or len(centers) != 4 or any(
            not isinstance(pair, list) or len(pair) != 2 or not all(map(_finite_number, pair))
            for pair in centers
        ):
            raise ValueError("Expected four XY pairs")
        if set(map(tuple, centers)) != CENTERS:
            raise ValueError("Unexpected hole centers")
        return part
    except (ValueError, RecursionError):
        raise ConnectionError("invalid_description") from None
