"""Serve separate Docker listeners for the private API and browser loopback callback."""

import hmac
import logging
import os
import socket
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, model_validator

from .provider import ConnectionError, OpenAIProvider
from .service import ChatGPTConnection, CredentialStore

API_PORT = 8765
CALLBACK_PORT = 1455
REDACTED_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
CALLBACK_HEADERS = {**REDACTED_HEADERS, "Content-Security-Policy": "default-src 'none'"}
SESSION_HEADER = "X-Mirum-ChatGPT-Session"
MAX_IMAGE_TEXT = 20 * 1024 * 1024  # base64 characters, for all pictures of one request


class ReconnectRequest(BaseModel):
    registration: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class DescriptionRequest(BaseModel):
    model: str = Field(min_length=1, max_length=200)


class CompletionImage(BaseModel):
    """One picture Mirum's reader already decoded and encoded again; never a web address."""
    mime_type: Literal["image/png", "image/jpeg"]
    data: str = Field(min_length=1, max_length=MAX_IMAGE_TEXT, pattern=r"^[A-Za-z0-9+/]+={0,2}$")

    def url(self) -> str:
        return f"data:{self.mime_type};base64,{self.data}"


class CompletionRequest(DescriptionRequest):
    prompt: str = Field(min_length=1, max_length=131_072)
    instructions: str = Field(min_length=1, max_length=65_536)
    images: list[CompletionImage] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def bounded(self):
        if sum(len(image.data) for image in self.images) > MAX_IMAGE_TEXT:
            raise ValueError("The pictures are too large together")
        return self


def private_api(connection: ChatGPTConnection, access_token: str) -> FastAPI:
    if not access_token:
        raise ValueError("MIRUM_ACCESS_TOKEN is required")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def access_gate(request: Request, call_next):
        supplied = request.headers.get("X-Mirum-Access-Token", "")
        if not hmac.compare_digest(supplied.encode(), access_token.encode()):
            return JSONResponse({"error": "access_denied"}, status_code=401, headers=REDACTED_HEADERS)
        result = await call_next(request)
        result.headers.update(REDACTED_HEADERS)
        return result

    @app.exception_handler(ConnectionError)
    async def connection_error(_request: Request, exc: ConnectionError):
        payload = {"error": exc.code}
        if exc.status is not None:
            payload["provider_status"] = exc.status
        if exc.request_id:
            payload["request_id"] = exc.request_id
        status = 404 if exc.code == "session_expired" else 409
        return JSONResponse(payload, status_code=status)

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/sign-in")
    def sign_in(request: Request):
        return connection.start(request.headers.get(SESSION_HEADER))

    @app.get("/registrations")
    def registrations():
        return {"accounts": connection.store.registrations()}

    @app.post("/reconnect")
    def reconnect(request: Request, body: ReconnectRequest):
        return connection.start(request.headers.get(SESSION_HEADER), body.registration)

    @app.post("/disconnect")
    def disconnect(request: Request):
        return connection.disconnect(request.headers.get(SESSION_HEADER))

    @app.get("/status")
    def status(request: Request):
        return connection.status(request.headers.get(SESSION_HEADER))

    @app.get("/models")
    def models(request: Request):
        return {"models": connection.models(request.headers.get(SESSION_HEADER))}

    @app.post("/describe")
    def describe(request: Request, body: DescriptionRequest):
        try:
            return {"part": connection.describe(request.headers.get(SESSION_HEADER), body.model)}
        except ConnectionError as exc:
            logging.getLogger(__name__).warning(
                "ChatGPT describe failed: %s, HTTP status %s, request ID %s",
                exc.code, exc.status, exc.request_id,
            )
            raise

    @app.post("/complete")
    def complete(request: Request, body: CompletionRequest):
        return {"text": connection.complete(
            request.headers.get(SESSION_HEADER), body.model,
            prompt=body.prompt, instructions=body.instructions,
            **({"images": tuple(image.url() for image in body.images)} if body.images else {}),
        )}

    return app


def loopback_callback(connection: ChatGPTConnection) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.router.redirect_slashes = False
    callback_host = urlsplit(connection.redirect_uri).netloc

    @app.get("/auth/continue/{state}")
    def continue_sign_in(request: Request, state: str):
        if request.headers.get("host") != callback_host:
            return HTMLResponse("Invalid callback host.", status_code=400, headers=CALLBACK_HEADERS)
        url = connection.continue_sign_in(state)
        if url is None:
            return RedirectResponse("/auth/failed", status_code=303, headers=CALLBACK_HEADERS)
        return RedirectResponse(url, status_code=303, headers=CALLBACK_HEADERS)

    @app.get("/auth/callback")
    def callback(request: Request):
        if request.headers.get("host") != callback_host:
            return HTMLResponse("Invalid callback host.", status_code=400, headers=CALLBACK_HEADERS)
        outcome = "complete" if connection.callback(request.query_params) else "failed"
        return RedirectResponse(f"/auth/{outcome}", status_code=303, headers=CALLBACK_HEADERS)

    @app.get("/auth/complete")
    def complete():
        return HTMLResponse("Return to Mirum and select Check sign-in.", headers=CALLBACK_HEADERS)

    @app.get("/auth/failed")
    def failed():
        return HTMLResponse("This sign-in could not be completed. Return to Mirum to start again.",
                            status_code=400, headers=CALLBACK_HEADERS)

    return app


def dispatch(connection: ChatGPTConnection, access_token: str):
    private = private_api(connection, access_token)
    callback = loopback_callback(connection)

    async def app(scope, receive, send):
        # Uvicorn supplies the server socket address independently of the Host header.
        if scope["type"] == "lifespan":
            await private(scope, receive, send)
        elif scope["server"][1] == CALLBACK_PORT:
            await callback(scope, receive, send)
        else:
            await private(scope, receive, send)

    return app


def main():
    external_port = int(os.environ.get("MIRUM_CHATGPT_CALLBACK_PORT", str(CALLBACK_PORT)))
    if not 0 < external_port < 65536:
        raise ValueError("Invalid ChatGPT callback port")
    redirect_uri = f"http://127.0.0.1:{external_port}/auth/callback"
    store = CredentialStore(Path("/var/lib/mirum-chatgpt"))
    with (
        httpx.Client(timeout=httpx.Timeout(30, connect=10)) as http,
        socket.socket() as api_socket,
        socket.socket() as callback_socket,
    ):
        connection = ChatGPTConnection(store, OpenAIProvider(http), redirect_uri)
        config = uvicorn.Config(dispatch(connection, os.environ["MIRUM_ACCESS_TOKEN"]),
                                access_log=False, proxy_headers=False)
        for listener, port in [(api_socket, API_PORT), (callback_socket, CALLBACK_PORT)]:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("0.0.0.0", port))
        uvicorn.Server(config).run(sockets=[api_socket, callback_socket])


if __name__ == "__main__":
    main()
