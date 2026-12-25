"""Bounded Mirum product adapter for the public plate study.

``author(brief, base_url, timeout_s)`` drives the real checked workflow over
``/engineering/v1`` on a loopback server only: typed form draft -> review of exactly the
normalized specification the product echoes -> job -> poll -> the published
``generator-body.step`` bytes, unchanged. Nothing is generated or executed on this host,
no credentials, cookies or proxies are used, redirects are never followed, and every
response is bounded in bytes and by one overall deadline.

The only product capability with plate bores is ``editable_plate@1.0.0``. Its bore pattern
is fixed by the product (Ø6 mm, Y = ±15 mm, X = ±(W/2 - 10) or ±30 mm), so a brief maps to
it only when every scored requirement is exactly that pattern; anything else is
``unsupported`` instead of a silently different design. No product route ingests a starter
STEP, so every repair brief is ``unsupported``.
"""
from datetime import datetime, timezone
from hashlib import sha256
import http.client
import json
from math import isfinite
import re
import time
from urllib.parse import urlsplit
from uuid import uuid4

from vendor.mirum_editable_plate import DIAMETER, FRAME_ID, INTENTS, Plate, PlateError

from . import cases

STATUSES = ('submitted', 'unsupported', 'timeout', 'refused', 'submit_failed')
PREFIX = '/engineering/v1'
# Pinned against engineering.capabilities.EDITABLE_PLATE by a test (no registry import here).
CAPABILITY = dict(id='editable_plate', version='1.0.0', numerical_policy_version='editable_plate_numerical_v1',
                  resource_policy_version='engineering_resources_v1')
STEP_FORMAT = 'generator-body-step'
REVIEWER = 'mirum-product-study adapter'
MAX_STEP_BYTES = cases.MAX_STEP_BYTES
MAX_JSON_BYTES = 256 * 1024
REQUEST_TIMEOUT_S = 30.0
CANCEL_TIMEOUT_S = 2.0
POLL_INTERVAL_S = 1.0          # the job read is limited to 120/minute per client
TERMINAL = ('completed', 'unavailable', 'cancelled')
# Literal loopback only; "localhost" connects to the IPv4 literal, never through name resolution.
_LOOPBACK = {'127.0.0.1': '127.0.0.1', '::1': '::1', 'localhost': '127.0.0.1'}
_ID = re.compile(r'[0-9a-f]{32}')
_SHA = re.compile(r'[0-9a-f]{64}')
# Product refusals of this request; every other unexpected status is a failed submission.
_REFUSALS = frozenset((401, 403, 413, 422, 429))


class _Stop(Exception):
    status = 'submit_failed'


class _Failed(_Stop):
    pass


class _Timeout(_Stop):
    status = 'timeout'


class _Refused(_Stop):
    status = 'refused'


class _Unsupported(_Stop):
    status = 'unsupported'


def _finite(value):
    return type(value) in (int, float) and isfinite(value)


def plan(brief):
    """``(editable_plate specification, None)`` or ``(None, reason)``. Pure; no I/O."""
    def no(reason):
        return None, reason
    if not isinstance(brief, dict):
        return no('brief must be an object')
    if brief.get('track') == 'repair' or brief.get('starter_available'):
        return no('the product route has no starter STEP ingestion')
    if brief.get('family') != 'plate' or brief.get('track') != 'design':
        return no('only plate design briefs map to editable_plate')
    keepouts = brief.get('keepouts_mm')
    if (not isinstance(keepouts, dict) or any(v is not None for v in keepouts.values())
            or brief.get('wall_probes_mm') or brief.get('board_available')):
        return no('editable_plate has no keepout, board or wall features')
    dims = brief.get('dimensions_mm')
    if not (isinstance(dims, list | tuple) and len(dims) == 3 and all(_finite(v) and v > 0 for v in dims)):
        return no('dimensions must be three positive finite numbers')
    width, height, thickness = map(float, dims)
    depth, bore = brief.get('mount_depth_mm'), brief.get('bore_diameter_mm')
    if not (_finite(depth) and 0 < depth <= thickness):
        return no('editable_plate bores run through the thickness; the mount depth must fit inside it')
    if not (_finite(bore) and float(bore) == DIAMETER):
        return no(f'editable_plate bores are fixed at diameter {DIAMETER:g} mm')
    mounts = brief.get('mounts_mm')
    if not (isinstance(mounts, list | tuple)
            and all(isinstance(m, list | tuple) and len(m) == 2 and all(_finite(v) for v in m) for m in mounts)):
        return no('mounts must be a list of finite (x, y) centres')
    wanted = sorted((float(x), float(y)) for x, y in mounts)
    for intent in INTENTS:
        spec = dict(width_mm=width, height_mm=height, thickness_mm=thickness, intent=intent,
                    datum_ref=FRAME_ID, units='mm')
        try:
            plate = Plate(**spec)
        except PlateError:
            continue
        if sorted(plate.centers.values()) == wanted:
            return spec, None
    return no('the fixed editable_plate bore pattern cannot place the brief mount centres')


def _endpoint(base_url):
    if not isinstance(base_url, str) or len(base_url) > 200:
        raise ValueError('base_url must be a short loopback http URL')
    parts = urlsplit(base_url)
    try:
        port = parts.port
    except ValueError:
        raise ValueError('invalid base_url port') from None
    if (parts.scheme != 'http' or parts.username is not None or parts.password is not None
            or parts.path not in ('', '/') or parts.query or parts.fragment
            or parts.hostname not in _LOOPBACK):
        raise ValueError('base_url must be http://127.0.0.1, http://[::1] or http://localhost with an optional port')
    return _LOOPBACK[parts.hostname], port or 80


class _Client:
    def __init__(self, host, port):
        self.host, self.port = host, port

    def call(self, method, path, payload, deadline, limit):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _Timeout()
        body = None if payload is None else json.dumps(payload, allow_nan=False, separators=(',', ':')).encode()
        headers = {'Accept': 'application/json'}
        if body is not None:
            headers['Content-Type'] = 'application/json'
        connection = http.client.HTTPConnection(self.host, self.port, timeout=min(remaining, REQUEST_TIMEOUT_S))
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            declared = response.getheader('Content-Length')
            if declared is not None and (not declared.isascii() or not declared.isdigit() or int(declared) > limit):
                raise _Failed()
            chunks, size = [], 0
            while True:
                if time.monotonic() >= deadline:
                    raise _Timeout()
                block = response.read(min(65536, limit + 1 - size))
                if not block:
                    break
                size += len(block)
                if size > limit:
                    raise _Failed()
                chunks.append(block)
            data = b''.join(chunks)
            if declared is not None and int(declared) != len(data):
                raise _Failed()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, data
        except _Stop:
            raise
        except (OSError, http.client.HTTPException, ValueError):
            raise (_Timeout() if time.monotonic() >= deadline else _Failed()) from None
        finally:
            connection.close()

    def json(self, method, path, payload, deadline, expect):
        status, _, data = self.call(method, path, payload, deadline, MAX_JSON_BYTES)
        if status != expect:
            raise _Refused() if status in _REFUSALS else _Failed()
        try:
            value = json.loads(data)
        except ValueError:
            raise _Failed() from None
        if not isinstance(value, dict):
            raise _Failed()
        return value


def _field(record, name, kind=dict):
    value = record.get(name) if isinstance(record, dict) else None
    if not isinstance(value, kind) or isinstance(value, bool) and kind is not bool:
        raise _Failed()
    return value


def _identifier(record, name, pattern=_ID):
    value = _field(record, name, str)
    if not pattern.fullmatch(value):
        raise _Failed()
    return value


def _submit(client, spec, deadline, job):
    prepared = client.json('POST', PREFIX + '/drafts', dict(
        mode='form', capability=CAPABILITY['id'], input=dict(capability=CAPABILITY, specification=spec)),
        deadline, 201)
    issues = _field(prepared, 'issues', list)
    if issues:
        if any(isinstance(i, dict) and i.get('state') == 'unsupported' for i in issues):
            raise _Unsupported()
        raise _Refused()
    draft = _field(prepared, 'draft')
    content = _field(draft, 'content')
    # Review only what the product will run: its normalized specification must be exactly ours.
    if content.get('capability') != CAPABILITY or content.get('specification') != spec:
        raise _Failed()
    fields = sorted('specification.' + name for name in spec)
    origins = _field(_field(draft, 'provenance'), 'field_origins', list)
    if sorted(o.get('field') if isinstance(o, dict) else None for o in origins) != fields:
        raise _Failed()
    revision = _field(draft, 'revision', int)
    if revision < 1:
        raise _Failed()
    brief_sha = _identifier(prepared, 'brief_sha256', _SHA)
    review = dict(draft_id=_identifier(draft, 'draft_id'), draft_revision=revision, brief_sha256=brief_sha,
                  acknowledged_fields=fields, reviewed_at=datetime.now(timezone.utc).isoformat(),
                  reviewed_by=REVIEWER)
    brief = client.json('POST', PREFIX + '/briefs', review, deadline, 201)
    if brief.get('brief_sha256') != brief_sha or _field(brief, 'content').get('specification') != spec:
        raise _Failed()
    record = client.json('POST', PREFIX + '/jobs', dict(
        brief_id=_identifier(brief, 'brief_id'), idempotency_key='product-study-' + uuid4().hex), deadline, 202)
    job['id'] = _identifier(record, 'job_id')
    path = f"{PREFIX}/jobs/{job['id']}"
    while True:
        if record.get('capability') != CAPABILITY or record.get('job_id') != job['id']:
            raise _Failed()
        lifecycle = _field(record, 'lifecycle', str)
        if lifecycle in TERMINAL:
            job['terminal'] = True
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _Timeout()
        time.sleep(min(POLL_INTERVAL_S, remaining))
        record = client.json('GET', path, None, deadline, 200)
    outcome = record.get('outcome')
    if lifecycle == 'completed' and outcome == 'rejected':
        raise _Refused()
    if (lifecycle != 'completed' or outcome != 'accepted' or record.get('delivery') != 'available'
            or _field(record, 'artifacts').get(STEP_FORMAT) is not True):
        raise _Failed()
    status, headers, data = client.call('GET', f'{path}/artifacts/{STEP_FORMAT}', None, deadline, MAX_STEP_BYTES)
    if status != 200:
        raise _Refused() if status in _REFUSALS else _Failed()
    if (headers.get('content-length') is None or headers.get('x-content-sha256') != sha256(data).hexdigest()
            or not 0 < len(data) <= MAX_STEP_BYTES or not data.startswith(b'ISO-10303-21;')):
        raise _Failed()
    return data


def author(brief: dict, base_url: str, timeout_s: int) -> tuple[str, bytes | None]:
    """One product attempt. Returns ``('submitted', step)`` or ``(failure status, None)``.

    Raises ``ValueError`` (before any network use) for a non-loopback URL or a timeout
    outside 1..300 s: those are operator errors, not product outcomes.
    """
    if type(timeout_s) is not int or not 1 <= timeout_s <= 300:
        raise ValueError('timeout_s must be an integer from 1 to 300')
    host, port = _endpoint(base_url)
    spec, _reason = plan(brief)
    if spec is None:
        return 'unsupported', None
    client = _Client(host, port)
    job = dict(id=None, terminal=False)
    try:
        return 'submitted', _submit(client, spec, time.monotonic() + timeout_s, job)
    except _Stop as stop:
        if job['id'] is not None and not job['terminal']:
            try:   # best effort: never leave an abandoned job holding the product's native slot
                client.call('POST', f"{PREFIX}/jobs/{job['id']}/cancel", None,
                            time.monotonic() + CANCEL_TIMEOUT_S, MAX_JSON_BYTES)
            except _Stop:
                pass
        return stop.status, None
