"""Sign in with ChatGPT from the terminal, and use that account's own plan.

OpenAI's flow for apps on the user's own computer: the system browser opens, OpenAI redirects to a listener on
127.0.0.1, and the tokens stay in one owner-only file on this computer. The protocol itself (token checks, refresh,
streaming) is ``chatgpt_connection.provider``, shared with the Docker version. Nothing here asks for a password.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
import time
import uuid
import webbrowser
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import use_backend

CALLBACK_PORT = 1455
WAIT_S = 600
PICTURES_WAIT_S = 300  # for an answer about pictures, which take longer to look at than text
USAGE_URL = 'https://chatgpt.com/settings/usage'
NOTICE = (
    'Before you sign in:\n'
    '  - What you type after "describe" goes to OpenAI and uses your own ChatGPT plan. Mirum charges nothing.\n'
    '  - If you add a file there, pictures and sizes made from it go too. The file itself and its name do not.\n'
    '  - Mirum has no server. Your sign-in and your parts stay on this computer.\n'
    '  - Mirum reads your account email so it can show which account is signed in.\n'
    f'  - See or limit what Mirum uses at {USAGE_URL}. "mirum logout" signs you out.')

MESSAGES = {
    'consent_denied': 'You declined the sign-in or the plan permission. Run "mirum login" to try again.',
    'sign_in_failed': ('The sign-in could not be verified. Run "mirum login" to try again, or '
                       '"mirum login --other-account" if you picked a different ChatGPT account.'),
    'sign_in_expired': 'The sign-in was not finished in 10 minutes. Run "mirum login" to try again.',
    'sign_in_required': 'Sign in with your ChatGPT account first: run "mirum login".',
    'plan_disabled': 'This sign-in does not include ChatGPT plan use. Run "mirum login" and allow it.',
    'plan_restricted': 'ChatGPT plan use is not available for this account or workspace.',
    'model_unavailable': 'That model is not available to your account. Run "mirum models" to see the list.',
    'usage_limit': f'You reached a ChatGPT limit, for your plan or for Mirum. Manage usage: {USAGE_URL}',
    'usage_unavailable': 'ChatGPT could not check your plan usage. Try again later.',
    'response_refused': 'ChatGPT declined the request. Reword it and try again.',
    'pictures_refused': ('ChatGPT did not accept the pictures made from your file. Try another model from '
                         '"mirum models", or describe the part in words.'),
    'busy': 'Another terminal is using your sign-in. Try again in a moment.',
    'stream_timeout': 'ChatGPT took too long to answer. Try again, or describe a simpler part.',
}


class SignInError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(MESSAGES.get(code, 'The connection to ChatGPT did not work. Try again in a moment.'))


def _provider():
    use_backend()
    from chatgpt_connection import provider
    return provider


@contextlib.contextmanager
def _errors():
    provider = _provider()
    try:
        yield
    except provider.ConnectionError as exc:
        raise SignInError(exc.code) from None


def config_folder() -> Path:
    if os.environ.get('MIRUM_HOME'):
        return Path(os.environ['MIRUM_HOME'])
    if os.name == 'nt':  # inside the user's profile, which Windows keeps to that user
        return Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / 'Mirum'
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'mirum'


def _try_lock(fd: int) -> bool:
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


class Store:
    """One signed-in account and this computer's opaque host ID, in one owner-only file."""

    def __init__(self, folder: Path | None = None):
        self.folder = folder or config_folder()
        self.path = self.folder / 'chatgpt.json'

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _make_folder(self) -> None:
        if not self.folder.is_dir():
            self.folder.parent.mkdir(parents=True, exist_ok=True)
            self.folder.mkdir(mode=0o700, exist_ok=True)

    def _write(self, data: dict) -> None:
        self._make_folder()
        fd, temporary = tempfile.mkstemp(dir=self.folder)  # created 0600
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                json.dump(data, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            Path(temporary).unlink(missing_ok=True)

    @contextlib.contextmanager
    def lock(self):
        """One writer at a time across terminals: OpenAI replaces the refresh token on every use. The operating
        system drops the lock if a terminal is closed, so none is ever left behind."""
        self._make_folder()
        fd = os.open(self.folder / 'chatgpt.lock', os.O_CREAT | os.O_RDWR, 0o600)
        try:
            deadline = time.monotonic() + 60
            while not _try_lock(fd):
                if time.monotonic() > deadline:
                    raise SignInError('busy')
                time.sleep(0.05)
            yield
        finally:
            os.close(fd)

    def host_id(self) -> str:
        with self.lock():
            data = self._read()
            if not isinstance(data.get('host_id'), str):
                data['host_id'] = uuid.uuid4().urn
                self._write(data)
            return data['host_id']

    def load(self):
        record = self._read().get('account')
        if not isinstance(record, dict):
            return None
        try:
            return _provider().Credentials(**{**record, 'scopes': tuple(record['scopes'])})
        except (TypeError, KeyError):
            return None

    def save(self, credentials) -> None:
        """Call with ``lock`` held."""
        self._write({**self._read(), 'account': asdict(credentials)})

    def setting(self, name: str, value=None):
        if value is None:
            return self._read().get(name)
        with self.lock():
            self._write({**self._read(), name: value})
        return value


# ------------------------------------------------------------------ the browser part

_PAGE = ('<!doctype html><meta charset="utf-8"><title>Mirum</title>'
         '<body style="font:16px system-ui;margin:15vh auto;max-width:30em;padding:0 1em"><h1>{}</h1><p>{}</p>')


def _listener(host_header: str, answer: dict, done: threading.Event, state: str):
    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def do_GET(self):  # noqa: N802 - the name http.server calls
            url = urlsplit(self.path)
            query = parse_qs(url.query, keep_blank_values=True)
            # A page elsewhere can make the browser call this port: only the exact host, path and state count.
            if (self.headers.get('Host') != host_header or url.path != '/auth/callback'
                    or any(len(v) > 1 for v in query.values())
                    or not secrets.compare_digest(query.get('state', [''])[0].encode(), state.encode())):
                return self._send(404, 'Nothing here', 'Go back to the terminal.')
            if not done.is_set():
                answer.update({k: v[0] for k, v in query.items()})
                done.set()
            if 'error' in query:
                return self._send(200, 'Not signed in', 'You can close this tab and go back to the terminal.')
            return self._send(200, 'Back to the terminal', 'Mirum is finishing the sign-in there. '
                                                           'You can close this tab.')

        def _send(self, status, title, text):
            body = _PAGE.format(title, text).encode()
            self.send_response(status)
            for name, value in (('Content-Type', 'text/html; charset=utf-8'), ('Content-Length', str(len(body))),
                                ('Cache-Control', 'no-store'), ('Referrer-Policy', 'no-referrer'),
                                ('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'")):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # the address holds a one-time code
            pass
    return Handler


def _server(answer, done, state):
    class Server(ThreadingHTTPServer):  # threads: browsers open spare connections that would block a single one
        daemon_threads = True
        allow_reuse_address = os.name != 'nt'  # on Windows it would let another program share the port

    # OpenAI lets the port differ between sign-ins, so a busy port (the Codex CLI uses the same one) is no problem.
    for port in (CALLBACK_PORT, 0):
        try:
            server = Server(('127.0.0.1', port), None)
        except OSError:
            continue
        server.RequestHandlerClass = _listener(f'127.0.0.1:{server.server_port}', answer, done, state)
        return server
    raise SignInError('provider_error')


def sign_in(store: Store, http, *, other_account: bool = False, open_browser=webbrowser.open, say=print,
            wait_s: float = WAIT_S):
    """The new credentials, saved. Raises ``SignInError``. OpenAI ties a registration to one account, so a
    different account (``other_account``) starts a new registration."""
    provider = _provider()
    held = store.load()
    before = None if other_account else held
    state, nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    client_id = before.client_id if before else provider.REGISTRATION_CLIENT
    answer: dict = {}
    done = threading.Event()
    server = _server(answer, done, state)
    redirect = f'http://127.0.0.1:{server.server_port}/auth/callback'
    threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True).start()
    try:
        url = provider.authorize_url(
            host_id=store.host_id(), client_id=client_id, redirect_uri=redirect, state=state, nonce=nonce,
            challenge=challenge, enable_plan=bool(before and provider.PLAN_SCOPE not in before.scopes))
        if not open_browser(url):
            say(f'Open this address in the browser on this computer:\n{url}')
        deadline = time.monotonic() + wait_s
        while not done.wait(0.2):  # short waits, so Ctrl+C works on Windows
            if time.monotonic() > deadline:
                raise SignInError('sign_in_expired')
        time.sleep(0.2)  # let the browser receive its page
    finally:
        server.shutdown()
        server.server_close()
    if answer.get('error') == 'access_denied':
        raise SignInError('consent_denied')
    issued, code = answer.get('client_id'), answer.get('code')
    if client_id == provider.REGISTRATION_CLIENT:
        client_id = issued
    if (answer.get('error') or not code or not client_id or client_id == provider.REGISTRATION_CLIENT
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', client_id) or issued not in (None, client_id)):
        raise SignInError('sign_in_failed')
    with _errors():
        credentials = provider.OpenAIProvider(http).exchange(
            client_id=client_id, code=code, verifier=verifier, nonce=nonce, redirect_uri=redirect)
    if before and before.client_id == client_id and before.subject != credentials.subject:
        raise SignInError('sign_in_failed')
    with store.lock():
        store.save(credentials)
    if held and held.refresh_token and held.client_id != credentials.client_id:
        with contextlib.suppress(provider.ConnectionError):
            provider.OpenAIProvider(http).revoke(held)  # the other account's sign-in is no longer kept here
    return credentials


class Account:
    """The signed-in account's plan: list its models and ask one of them."""

    def __init__(self, store: Store, http):
        self.store, self.http = store, http

    def _token(self) -> str:
        provider = _provider()
        with self.store.lock():
            held = self.store.load()
            if held is None or held.reauth_required or not held.access_token:
                raise SignInError('sign_in_required')
            if provider.PLAN_SCOPE not in held.scopes:
                raise SignInError('plan_disabled')
            due = held.refresh_at if held.refresh_at is not None else held.expires_at - provider.REFRESH_WINDOW
            if time.time() >= due:
                if not held.refresh_token:
                    raise SignInError('sign_in_required')
                try:
                    held = provider.OpenAIProvider(self.http).refresh(held)
                except provider.ConnectionError as exc:
                    if exc.code == 'sign_in_required':
                        self.store.save(_cleared(held))
                    raise SignInError(exc.code) from None
                self.store.save(held)
                if provider.PLAN_SCOPE not in held.scopes:
                    raise SignInError('plan_disabled')
            return held.access_token

    def models(self) -> dict:
        token = self._token()
        with _errors():
            return _provider().OpenAIProvider(self.http).models(token)

    def ask(self, model: str, prompt: str, instructions: str, images: tuple = ()) -> str:
        """``images`` are ``data:`` addresses of pictures, sent beside the prompt."""
        token = self._token()
        provider = _provider()
        more = {'images': images, 'time_limit': PICTURES_WAIT_S} if images else {}
        try:
            return provider.OpenAIProvider(self.http).complete(token, model, prompt=prompt, instructions=instructions,
                                                               **more)
        except provider.ConnectionError as exc:
            refused = images and exc.code == 'provider_error' and exc.status in (400, 413, 415, 422)
            raise SignInError('pictures_refused' if refused else exc.code) from None


def _cleared(credentials):
    """Signed out, but the registration OpenAI issued is kept for the next sign-in."""
    return replace(credentials, access_token='', id_token='', refresh_token=None, scopes=(), expires_at=0,
                   reauth_required=True, refresh_at=None)


def sign_out(store: Store, http) -> bool:
    """True when OpenAI confirmed it. The tokens on this computer are gone either way."""
    with store.lock():
        held = store.load()
        if held is None:
            return True
        try:
            return _provider().OpenAIProvider(http).revoke(held)
        finally:
            store.save(_cleared(held))


def http_client():
    import httpx
    return httpx.Client(timeout=httpx.Timeout(30, connect=10, read=105))
