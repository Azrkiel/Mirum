"""Session-bound sign-in and owner-only OAuth storage."""

import base64
import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .provider import (
    PLAN_SCOPE, REGISTRATION_CLIENT, ConnectionError, Credentials, OpenAIProvider, authorize_url,
)

SIGN_IN_TTL = 600
SESSION_TTL = 8 * 3600


class CredentialStore:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.chmod(0o700)
        path = directory / "host-id"
        if not path.exists():
            self._write(path, uuid.uuid4().urn)
        path.chmod(0o600)
        self.host_id = uuid.UUID(path.read_text(encoding="utf-8")).urn

    def save(self, credentials: Credentials) -> None:
        key = json.dumps([credentials.issuer, credentials.subject, credentials.client_id])
        name = hashlib.sha256(key.encode()).hexdigest()
        self._write(self.directory / f"{name}.json", json.dumps({
            **asdict(credentials), "ext_agent_host_id": self.host_id,
        }))

    def _write(self, path: Path, value: str) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(value)
                file.flush()
                os.fsync(file.fileno())
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)


@dataclass(frozen=True)
class SignIn:
    state: str
    nonce: str
    verifier: str
    client_id: str
    subject: str | None
    expires: float


@dataclass
class Session:
    expires: float
    pending: SignIn | None = None
    credentials: Credentials | None = None
    retry_client_id: str | None = None
    error: str | None = None
    models: dict[str, str] = field(default_factory=dict)
    inference_lock: threading.Lock = field(default_factory=threading.Lock)


class ChatGPTConnection:
    def __init__(self, store: CredentialStore, provider: OpenAIProvider, redirect_uri: str):
        self.store = store
        self.provider = provider
        self.redirect_uri = redirect_uri
        self.lock = threading.Lock()
        self.sessions: dict[str, Session] = {}
        self.attempts: dict[str, str] = {}

    def _prune(self, now: float) -> None:
        for handle, session in list(self.sessions.items()):
            if session.pending and session.pending.expires <= now:
                self.attempts.pop(session.pending.state, None)
                session.pending = None
                session.error = "sign_in_expired"
            if session.expires <= now:
                del self.sessions[handle]

    def _session(self, handle: str | None) -> Session:
        # Call under self.lock.
        now = time.monotonic()
        self._prune(now)
        if handle not in self.sessions:
            raise ConnectionError("session_expired")
        session = self.sessions[handle]
        session.expires = now + SESSION_TTL
        return session

    def start(self, handle: str | None) -> dict:
        with self.lock:
            if handle is None:
                self._prune(time.monotonic())
                handle = secrets.token_urlsafe(32)
                self.sessions[handle] = Session(time.monotonic() + SESSION_TTL)
            session = self._session(handle)
            if session.pending:
                self.attempts.pop(session.pending.state, None)
            credentials = session.credentials
            attempt = SignIn(
                state=secrets.token_urlsafe(32),
                nonce=secrets.token_urlsafe(32),
                verifier=secrets.token_urlsafe(48),
                client_id=credentials.client_id if credentials else (
                    session.retry_client_id or REGISTRATION_CLIENT
                ),
                subject=credentials.subject if credentials else None,
                expires=time.monotonic() + SIGN_IN_TTL,
            )
            session.pending = attempt
            session.error = None
            self.attempts[attempt.state] = handle
            challenge = base64.urlsafe_b64encode(hashlib.sha256(attempt.verifier.encode()).digest())
            return {"handle": handle, "authorization_url": authorize_url(
                host_id=self.store.host_id, client_id=attempt.client_id,
                redirect_uri=self.redirect_uri, state=attempt.state, nonce=attempt.nonce,
                challenge=challenge.decode().rstrip("="),
                enable_plan=bool(credentials and PLAN_SCOPE not in credentials.scopes),
            )}

    def callback(self, query) -> bool:
        for field in ("state", "code", "error", "client_id"):
            if len(query.getlist(field)) > 1:
                return False
        with self.lock:
            self._prune(time.monotonic())
            handle = self.attempts.pop(query.get("state"), None)
            if handle is None:
                return False
            session = self.sessions[handle]
            attempt = session.pending

        issued = query.get("client_id")
        client_id = issued if attempt.client_id == REGISTRATION_CLIENT else attempt.client_id
        credentials = None
        error = None
        try:
            if query.get("error") == "access_denied":
                raise ConnectionError("consent_denied")
            code = query.get("code")
            if (query.get("error") or not code or not client_id
                    or client_id == REGISTRATION_CLIENT
                    or not re.fullmatch(r"[a-zA-Z0-9_-]{1,200}", client_id)
                    or (issued is not None and client_id != issued)):
                raise ConnectionError("sign_in_failed")
            credentials = self.provider.exchange(
                code=code, client_id=client_id, verifier=attempt.verifier, nonce=attempt.nonce,
                redirect_uri=self.redirect_uri,
            )
            if attempt.subject and credentials.subject != attempt.subject:
                raise ConnectionError("sign_in_failed")
        except ConnectionError as exc:
            credentials = None
            error = exc.code

        with self.lock:
            # An explicit new attempt can supersede a callback during its exchange.
            self._prune(time.monotonic())
            if session.pending is not attempt:
                return False
            if credentials:
                try:
                    self.store.save(credentials)
                except OSError:
                    error = "sign_in_failed"
                else:
                    session.credentials = credentials
                    session.models = {}
                    session.retry_client_id = None
            if error == "invalid_grant":
                session.retry_client_id = client_id
                error = "sign_in_failed"
            session.error = error
            session.pending = None
        return True

    def status(self, handle: str | None) -> dict:
        with self.lock:
            session = self._session(handle)
            credentials = session.credentials
            if session.pending:
                status = "pending"
            elif credentials is None:
                status = "disconnected"
            elif PLAN_SCOPE not in credentials.scopes:
                status = "plan_disabled"
            elif credentials.expires_at <= time.time():
                status = "sign_in_required"
            else:
                status = "connected"
            return {"status": status, "error": session.error}

    def _authorized(self, session: Session) -> Credentials:
        credentials = session.credentials
        if session.pending or credentials is None or credentials.expires_at <= time.time():
            raise ConnectionError("sign_in_required")
        if PLAN_SCOPE not in credentials.scopes:
            raise ConnectionError("plan_disabled")
        return credentials

    def models(self, handle: str | None) -> list[dict]:
        with self.lock:
            session = self._session(handle)
            credentials = self._authorized(session)
        models = self.provider.models(credentials.access_token)
        with self.lock:
            if session.credentials is not credentials or session.pending:
                raise ConnectionError("sign_in_required")
            session.models = models
        return [{"slug": slug, "display_name": name} for slug, name in models.items()]

    def describe(self, handle: str | None, model: str) -> dict:
        with self.lock:
            session = self._session(handle)
            credentials = self._authorized(session)
            if model not in session.models:
                raise ConnectionError("model_unavailable")
            if not session.inference_lock.acquire(blocking=False):
                raise ConnectionError("inference_in_progress")
        try:
            return self.provider.describe(credentials.access_token, model)
        finally:
            session.inference_lock.release()
