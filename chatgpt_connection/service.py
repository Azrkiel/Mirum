"""Session-bound sign-in and owner-only OAuth storage."""

import base64
import fcntl
import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Callable, TypeVar

from .provider import (
    ISSUER, PLAN_SCOPE, REFRESH_WINDOW, REGISTRATION_CLIENT, ConnectionError, Credentials, OpenAIProvider, authorize_url,
)

SIGN_IN_TTL = 600
SESSION_TTL = 8 * 3600
Reply = TypeVar("Reply")


class CredentialStore:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.chmod(0o700)
        path = directory / "host-id"
        with self.serialize("host-id"):
            if not path.exists():
                self._write(path, uuid.uuid4().urn)
            path.chmod(0o600)
            self.host_id = uuid.UUID(path.read_text(encoding="utf-8")).urn

    @staticmethod
    def key(credentials: Credentials) -> str:
        identity = json.dumps([credentials.issuer, credentials.subject, credentials.client_id])
        return hashlib.sha256(identity.encode()).hexdigest()

    def load(self, key: str) -> Credentials | None:
        if not re.fullmatch(r"[a-f0-9]{64}", key):
            return None
        try:
            data = json.loads((self.directory / f"{key}.json").read_text(encoding="utf-8"))
            if data.pop("ext_agent_host_id") != self.host_id:
                return None
            data["scopes"] = tuple(data["scopes"])
            credentials = Credentials(**data)
            if credentials.issuer == ISSUER and self.key(credentials) == key:
                return credentials
        except (FileNotFoundError, ValueError, TypeError, KeyError):
            pass
        return None

    def registrations(self) -> list[dict]:
        accounts = []
        for path in sorted(self.directory.glob("*.json")):
            credentials = self.load(path.stem)
            if credentials:
                accounts.append({"id": path.stem, "label": f"ChatGPT account · {path.stem[:8]}"})
        return accounts

    def label(self, credentials: Credentials) -> str:
        suffix = self.key(credentials)[:8]
        return f"{credentials.email or 'ChatGPT account'} · {suffix}"

    @contextmanager
    def serialize(self, key: str):
        # Keep the lock inode stable across atomic credential replacements.
        fd = os.open(self.directory / f"{key}.lock", os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, "rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def save(self, credentials: Credentials) -> None:
        self._write(self.directory / f"{self.key(credentials)}.json", json.dumps({
            **asdict(credentials), "ext_agent_host_id": self.host_id,
        }))

    def clear(self, credentials: Credentials) -> None:
        self.save(replace(credentials, access_token="", id_token="", refresh_token=None,
                          scopes=(), expires_at=0, reauth_required=True, refresh_at=None))

    def _write(self, path: Path, value: str) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(value)
                file.flush()
                os.fsync(file.fileno())
            os.replace(tmp, path)
            fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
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
    registration: str | None
    enable_plan: bool


@dataclass
class Session:
    expires: float
    pending: SignIn | None = None
    registration: str | None = None
    previously_bound: bool = False
    retry_client_id: str | None = None
    disconnecting: bool = False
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
                if session.pending:
                    self.attempts.pop(session.pending.state, None)
                    session.pending = None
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

    def start(self, handle: str | None, registration: str | None = None) -> dict:
        with self.lock:
            session = None
            if handle is None:
                self._prune(time.monotonic())
            else:
                session = self._session(handle)
                if session.disconnecting:
                    raise ConnectionError("sign_in_required")
                if registration is None:
                    registration = session.pending.registration if session.pending else session.registration
            credentials = self.store.load(registration) if registration else None
            if registration and credentials is None:
                raise ConnectionError("sign_in_failed")

            # An approved preview is tied to this handle. Never reuse it for a
            # different account, or after the prior account was disconnected.
            if session is not None and session.previously_bound and (
                session.registration is None or registration != session.registration
            ):
                if session.pending:
                    self.attempts.pop(session.pending.state, None)
                session.pending = None
                session.registration = None
                session.models = {}
                del self.sessions[handle]
                session = None
            if session is None:
                handle = secrets.token_urlsafe(32)
                session = self.sessions[handle] = Session(time.monotonic() + SESSION_TTL)

            if session.pending:
                self.attempts.pop(session.pending.state, None)
            attempt = SignIn(
                state=secrets.token_urlsafe(32),
                nonce=secrets.token_urlsafe(32),
                verifier=secrets.token_urlsafe(48),
                client_id=credentials.client_id if credentials else (
                    session.retry_client_id or REGISTRATION_CLIENT
                ),
                subject=credentials.subject if credentials else None,
                expires=time.monotonic() + SIGN_IN_TTL,
                registration=registration,
                enable_plan=bool(credentials and not credentials.reauth_required
                                 and PLAN_SCOPE not in credentials.scopes),
            )
            session.pending = attempt
            session.error = None
            self.attempts[attempt.state] = handle
            if credentials and (credentials.id_token or credentials.email):
                origin = self.redirect_uri.removesuffix("/auth/callback")
                url = f"{origin}/auth/continue/{attempt.state}"
            else:
                url = self._authorize(attempt)
            return {"handle": handle, "authorization_url": url}

    def _authorize(self, attempt: SignIn, credentials: Credentials | None = None) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(attempt.verifier.encode()).digest())
        return authorize_url(
            host_id=self.store.host_id, client_id=attempt.client_id, redirect_uri=self.redirect_uri,
            state=attempt.state, nonce=attempt.nonce, challenge=challenge.decode().rstrip("="),
            enable_plan=attempt.enable_plan, id_token=credentials.id_token if credentials else "",
            email=credentials.email if credentials else None,
        )

    def continue_sign_in(self, state: str) -> str | None:
        with self.lock:
            self._prune(time.monotonic())
            handle = self.attempts.get(state)
            if handle is None:
                return None
            attempt = self.sessions[handle].pending
            credentials = self.store.load(attempt.registration) if attempt.registration else None
            return self._authorize(attempt, credentials)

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

        if credentials:
            key = self.store.key(credentials)
            with self.store.serialize(key), self.lock:
                self._prune(time.monotonic())
                if session.pending is not attempt:
                    return False
                try:
                    self.store.save(credentials)
                except OSError:
                    error = "sign_in_failed"
                else:
                    session.registration = key
                    session.previously_bound = True
                    session.models = {}
                    session.retry_client_id = None
                session.pending = None
                session.error = error
            return True

        with self.lock:
            self._prune(time.monotonic())
            if session.pending is not attempt:
                return False
            if error == "invalid_grant":
                session.retry_client_id = client_id
                error = "sign_in_failed"
            session.error = error
            session.pending = None
        return True

    def status(self, handle: str | None) -> dict:
        with self.lock:
            if handle is None:
                return {"status": "disconnected", "error": None}
            session = self._session(handle)
            credentials = self.store.load(session.registration) if session.registration else None
            if session.disconnecting:
                status = "disconnecting"
            elif session.pending:
                status = "pending"
            elif credentials is None:
                status = "disconnected"
            elif credentials.reauth_required:
                status = "sign_in_required"
            elif PLAN_SCOPE not in credentials.scopes:
                status = "plan_disabled"
            elif not credentials.refresh_token and credentials.expires_at <= time.time():
                status = "sign_in_required"
            else:
                status = "connected"
            result = {"status": status, "error": session.error}
            if credentials:
                result["account"] = self.store.label(credentials)
            return result

    def disconnect(self, handle: str | None) -> dict:
        with self.lock:
            session = self._session(handle)
            key = session.registration
            if key is None or session.disconnecting:
                raise ConnectionError("sign_in_required")
            session.disconnecting = True
        try:
            with self.store.serialize(key):
                with self.lock:
                    for bound in self.sessions.values():
                        if bound.pending and bound.pending.registration == key:
                            self.attempts.pop(bound.pending.state, None)
                            bound.pending = None
                        if bound.registration == key:
                            bound.registration = None
                            bound.models = {}
                            bound.error = None
                credentials = self.store.load(key)
                revoked = True
                if credentials:
                    try:
                        revoked = self.provider.revoke(credentials)
                    finally:
                        self.store.clear(credentials)
        finally:
            with self.lock:
                session.disconnecting = False
        return {"revoked": revoked}

    def _authorized(self, session: Session, key: str) -> Credentials:
        # The caller holds the registration lock across read, refresh and save.
        with self.lock:
            if session.pending or session.disconnecting or session.registration != key:
                raise ConnectionError("sign_in_required")
        credentials = self.store.load(key)
        if credentials is None or credentials.reauth_required:
            raise ConnectionError("sign_in_required")
        if PLAN_SCOPE not in credentials.scopes:
            raise ConnectionError("plan_disabled")
        now = time.time()
        refresh_at = credentials.refresh_at
        if refresh_at is None:
            refresh_at = credentials.expires_at - REFRESH_WINDOW
        if now >= refresh_at and credentials.refresh_token:
            try:
                credentials = self.provider.refresh(credentials)
            except ConnectionError as exc:
                if exc.code == "sign_in_required":
                    self.store.clear(credentials)
                raise
            self.store.save(credentials)
        elif credentials.expires_at <= now:
            raise ConnectionError("sign_in_required")
        if PLAN_SCOPE not in credentials.scopes:
            raise ConnectionError("plan_disabled")
        return credentials

    def _bound(self, handle: str | None) -> tuple[Session, str]:
        session = self._session(handle)
        if session.pending or session.disconnecting or session.registration is None:
            raise ConnectionError("sign_in_required")
        return session, session.registration

    def _record_access_error(self, key: str, credentials: Credentials, error: ConnectionError) -> None:
        if error.code not in ("sign_in_required", "plan_disabled"):
            return
        with self.store.serialize(key):
            if self.store.load(key) == credentials:
                if error.code == "sign_in_required":
                    self.store.save(replace(credentials, reauth_required=True))
                else:
                    self.store.save(replace(credentials, scopes=tuple(
                        scope for scope in credentials.scopes if scope != PLAN_SCOPE
                    )))

    def models(self, handle: str | None) -> list[dict]:
        with self.lock:
            session, key = self._bound(handle)
        with self.store.serialize(key):
            credentials = self._authorized(session, key)
        try:
            models = self.provider.models(credentials.access_token)
        except ConnectionError as exc:
            self._record_access_error(key, credentials, exc)
            raise
        with self.lock:
            if session.registration != key or session.pending or session.disconnecting:
                raise ConnectionError("sign_in_required")
            session.models = models
        return [{"slug": slug, "display_name": name} for slug, name in models.items()]

    def describe(self, handle: str | None, model: str) -> dict:
        with self.lock:
            session, key = self._bound(handle)
            if not session.inference_lock.acquire(blocking=False):
                raise ConnectionError("inference_in_progress")
        try:
            return self._infer(session, key, model, self.provider.describe)
        finally:
            session.inference_lock.release()

    def complete(
        self, handle: str | None, model: str, *, prompt: str, instructions: str, images: tuple[str, ...] = (),
    ) -> str:
        with self.lock:
            session, key = self._bound(handle)
        # Serialize authorization/refresh, then allow independent part streams
        # to run concurrently. Describe keeps its separate single-click guard.
        return self._infer(
            session, key, model,
            partial(self.provider.complete, prompt=prompt, instructions=instructions,
                    **({"images": images} if images else {})),
        )

    def _infer(
        self, session: Session, key: str, model: str, call: Callable[[str, str], Reply],
    ) -> Reply:
        with self.store.serialize(key):
            credentials = self._authorized(session, key)
            with self.lock:
                if model not in session.models:
                    raise ConnectionError("model_unavailable")
        try:
            reply = call(credentials.access_token, model)
        except ConnectionError as exc:
            self._record_access_error(key, credentials, exc)
            raise
        with self.lock:
            if session.registration != key or session.pending or session.disconnecting:
                raise ConnectionError("sign_in_required")
        return reply
