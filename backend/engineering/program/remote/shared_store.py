"""A content store shared between machines (Reverie scale plan, U4.2, distributed half).

Blobs travel in packs: one object holds many content-addressed blobs and a second object indexes them, so a whole
build's entries cost a few requests instead of one per blob. That matters on a free object-storage tier, which
counts requests (Oracle's Always Free tier: 50,000 Object Storage API requests a month).

The shared store is untrusted (R5's threat model, U4.5):

- every pack is checked against the SHA-256 in its name and every blob against its digest before it reaches a local
  ``ContentStore``; anything that fails is reported and dropped, never used;
- an index is a claim, not a fact: names it maps (``refs``) are used only to find an entry to compare with
  (``cross_check``), never as an answer. A shared query memo would be such a claim (input hash to output), so the
  memo is not shared;
- entries are kept under a namespace derived from the build environment (kernel binary, C library, adapter, policy),
  so entries from different kernel binaries are never mixed;
- under Kevin's decision of 2026-12-22 (keep rebuilding parts), a stored build never stands in for a part: the store
  carries content-addressed sources (a lock file's imports, fetched by hash) and lets a machine compare its own fresh
  builds with another machine's. Nothing here certifies anything.

``Budget`` reserves every request in a ledger on disk before it is sent and refuses the request that would pass a
monthly request limit or a stored-bytes limit, so a free tier is never exceeded by this client.

Backends: ``DirBackend`` (a directory, the local stand-in) and ``S3Backend`` (any S3-compatible endpoint, signed
with AWS Signature Version 4 in the standard library; Oracle Object Storage's Amazon S3 Compatibility API is
``oci_endpoint(namespace, region)``). Credentials come from the caller (``S3Backend.from_env``), are never written
anywhere and never appear in an error.

PURE: stdlib only.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from engineering.program.content_store import ContentStore, canonical, sha256_hex

__all__ = ['SHARED_STORE_VERSION', 'Budget', 'BudgetExceeded', 'DirBackend', 'S3Backend', 'SharedStore',
           'build_namespace', 'oci_endpoint', 'sigv4_authorization', 'FREE_TIER_REQUESTS', 'FREE_TIER_BYTES']

SHARED_STORE_VERSION = 'mirum_shared_store_v0_1'
PACK_BYTES = 64 * 1024 * 1024
# Oracle Always Free: 50,000 Object Storage API requests a month; 10 GB Standard tier on a paid account (20 GB in
# all on a free-only account). The defaults stop at 80% of each (proposed), leaving room for the console and
# anything else in the tenancy.
FREE_TIER_REQUESTS = 40_000
FREE_TIER_BYTES = 8 * 1000 ** 3
EMPTY_SHA256 = hashlib.sha256(b'').hexdigest()


def oci_endpoint(namespace: str, region: str) -> str:
    """Oracle Object Storage's Amazon S3 Compatibility API endpoint (path-style addressing)."""
    for part in (namespace, region):
        if not part or not all(c.isalnum() or c in '-_' for c in part):
            raise ValueError('namespace and region are plain names')
    return f'https://{namespace}.compat.objectstorage.{region}.oraclecloud.com'


def build_namespace(environment: dict) -> str:
    """The namespace for build entries made in ``environment`` (S2's BuildEnvironment: adapter version, OCP wheel
    hash, tolerance policy, C library). Another kernel binary or C library gives another namespace."""
    return 'build-' + sha256_hex(canonical({'version': SHARED_STORE_VERSION, 'environment': environment}))[:32]


# ---------------------------------------------------------------- budget

class BudgetExceeded(Exception):
    pass


@dataclass
class Budget:
    """Requests and stored bytes, per UTC month, in a JSON ledger on disk. ``share`` is this machine's part of the
    tenancy's limits (0.5 for each of two machines). ``reserve`` writes the ledger before it returns; a request it
    refuses is never sent."""

    path: Path
    requests_per_month: int = FREE_TIER_REQUESTS
    bytes_cap: int = FREE_TIER_BYTES
    share: float = 1.0
    clock: object = time.time

    def __post_init__(self) -> None:
        self.path = Path(self.path)

    def _month(self) -> str:
        return _dt.datetime.fromtimestamp(self.clock(), _dt.timezone.utc).strftime('%Y-%m')

    def state(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            data = {}
        month = self._month()
        if data.get('month') != month:
            data = {'month': month, 'requests': 0, 'stored_bytes': data.get('stored_bytes', 0)}
        return data

    def limits(self) -> tuple[int, int]:
        return int(self.requests_per_month * self.share), int(self.bytes_cap * self.share)

    def reserve(self, kind: str, nbytes: int = 0) -> dict:
        data = self.state()
        max_requests, max_bytes = self.limits()
        if data['requests'] + 1 > max_requests:
            raise BudgetExceeded(f'monthly request limit reached ({max_requests} for this machine)')
        if kind == 'put' and data['stored_bytes'] + nbytes > max_bytes:
            raise BudgetExceeded(f'stored-bytes limit reached ({max_bytes} bytes for this machine)')
        data['requests'] += 1
        if kind == 'put':
            data['stored_bytes'] += nbytes
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f'.{self.path.name}.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(data, sort_keys=True), encoding='utf-8')
        os.replace(tmp, self.path)
        return data


# ---------------------------------------------------------------- backends

@dataclass
class DirBackend:
    """A directory standing in for a bucket; counts requests as an object store would."""

    root: Path
    budget: Budget | None = None
    requests: int = 0

    def __post_init__(self) -> None:
        self.root = Path(self.root)

    def _reserve(self, kind, nbytes=0):
        if self.budget is not None:
            self.budget.reserve(kind, nbytes)
        self.requests += 1

    def _path(self, key: str) -> Path:
        if '..' in key.split('/') or key.startswith('/'):
            raise ValueError('bad key')
        return self.root / key

    def put(self, key: str, data: bytes) -> None:
        self._reserve('put', len(data))
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f'.{p.name}.{os.getpid()}.tmp')
        tmp.write_bytes(data)
        os.replace(tmp, p)

    def get(self, key: str) -> bytes | None:
        self._reserve('get')
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError:
            return None

    def list(self, prefix: str) -> list[str]:
        self._reserve('list')
        base = self.root
        if not base.exists():
            return []
        keys = [p.relative_to(base).as_posix() for p in base.rglob('*') if p.is_file() and not p.name.startswith('.')]
        return sorted(k for k in keys if k.startswith(prefix))


def _uri_encode(text: str, keep_slash: bool) -> str:
    return urllib.parse.quote(text, safe='/~' if keep_slash else '~')


def sigv4_authorization(method: str, url: str, headers: dict, payload_sha256: str, *, access_key: str,
                        secret_key: str, region: str, service: str, amz_date: str) -> str:
    """The ``Authorization`` header for one request (AWS Signature Version 4). ``headers`` must already hold every
    header to sign (host and x-amz-date among them)."""
    u = urllib.parse.urlsplit(url)
    path = u.path or '/'
    canonical_uri = _uri_encode(urllib.parse.unquote(path), keep_slash=True) if service == 's3' else \
        _uri_encode(path, keep_slash=True)
    pairs = urllib.parse.parse_qsl(u.query, keep_blank_values=True)
    canonical_query = '&'.join(f'{_uri_encode(k, False)}={_uri_encode(v, False)}' for k, v in sorted(pairs))
    hdrs = {k.lower().strip(): ' '.join(str(v).strip().split()) for k, v in headers.items()}
    signed = ';'.join(sorted(hdrs))
    canonical_headers = ''.join(f'{k}:{hdrs[k]}\n' for k in sorted(hdrs))
    creq = '\n'.join([method, canonical_uri, canonical_query, canonical_headers, signed, payload_sha256])
    date = amz_date[:8]
    scope = f'{date}/{region}/{service}/aws4_request'
    to_sign = '\n'.join(['AWS4-HMAC-SHA256', amz_date, scope, hashlib.sha256(creq.encode()).hexdigest()])

    def h(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode(), hashlib.sha256).digest()

    k = h(h(h(h(('AWS4' + secret_key).encode(), date), region), service), 'aws4_request')
    sig = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    return f'AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed}, Signature={sig}'


def _urllib_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float = 60.0):
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - https endpoint from the caller
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class S3Error(Exception):
    pass


@dataclass
class S3Backend:
    """An S3-compatible bucket (path-style). The bucket must already exist: creating one is the owner's step."""

    endpoint: str
    bucket: str
    region: str
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)
    budget: Budget | None = None
    transport: object = _urllib_transport
    clock: object = time.time
    requests: int = 0

    @classmethod
    def from_env(cls, budget: Budget | None = None, env=os.environ) -> 'S3Backend':
        """``MIRUM_SHARED_STORE_ENDPOINT`` (or ``MIRUM_SHARED_STORE_OCI_NAMESPACE`` with ``..._REGION``),
        ``..._BUCKET``, ``..._REGION``, ``..._ACCESS_KEY``, ``..._SECRET_KEY``."""
        p = 'MIRUM_SHARED_STORE_'
        missing = [p + k for k in ('BUCKET', 'REGION', 'ACCESS_KEY', 'SECRET_KEY') if not env.get(p + k)]
        if not env.get(p + 'ENDPOINT') and not env.get(p + 'OCI_NAMESPACE'):
            missing.append(p + 'OCI_NAMESPACE (or ' + p + 'ENDPOINT)')
        if missing:
            raise S3Error('missing settings: ' + ', '.join(missing))
        region = env[p + 'REGION']
        try:
            endpoint = env.get(p + 'ENDPOINT') or oci_endpoint(env[p + 'OCI_NAMESPACE'], region)
        except ValueError as exc:
            raise S3Error(str(exc)) from None
        if not endpoint.startswith('https://'):
            raise S3Error('the endpoint must be https')
        return cls(endpoint.rstrip('/'), env[p + 'BUCKET'], region, env[p + 'ACCESS_KEY'], env[p + 'SECRET_KEY'],
                   budget=budget)

    def _request(self, method: str, key: str = '', query: dict | None = None, body: bytes = b'',
                 kind: str = 'get'):
        if self.budget is not None:
            self.budget.reserve(kind, len(body))
        self.requests += 1
        url = f'{self.endpoint}/{_uri_encode(self.bucket, False)}'
        if key:
            url += '/' + _uri_encode(key, keep_slash=True)
        if query:
            url += '?' + urllib.parse.urlencode(sorted(query.items()), quote_via=urllib.parse.quote)
        payload = hashlib.sha256(body).hexdigest()
        amz_date = _dt.datetime.fromtimestamp(self.clock(), _dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        headers = {'host': urllib.parse.urlsplit(url).netloc, 'x-amz-date': amz_date,
                   'x-amz-content-sha256': payload}
        if method == 'PUT':
            headers['content-length'] = str(len(body))
        headers['authorization'] = sigv4_authorization(method, url, headers, payload, access_key=self.access_key,
                                                       secret_key=self.secret_key, region=self.region,
                                                       service='s3', amz_date=amz_date)
        status, data = self.transport(method, url, headers, body if method == 'PUT' else None)
        return status, data

    def put(self, key: str, data: bytes) -> None:
        status, body = self._request('PUT', key, body=data, kind='put')
        if status not in (200, 201):
            raise S3Error(f'PUT {key} failed with HTTP {status}')

    def get(self, key: str) -> bytes | None:
        status, body = self._request('GET', key)
        if status == 404:
            return None
        if status != 200:
            raise S3Error(f'GET {key} failed with HTTP {status}')
        return body

    def list(self, prefix: str) -> list[str]:
        keys, token = [], None
        while True:
            q = {'list-type': '2', 'prefix': prefix}
            if token:
                q['continuation-token'] = token
            status, body = self._request('GET', query=q, kind='list')
            if status != 200:
                raise S3Error(f'LIST {prefix} failed with HTTP {status}')
            root = ET.fromstring(body)
            ns = root.tag[:root.tag.index('}') + 1] if root.tag.startswith('{') else ''
            keys += [c.findtext(ns + 'Key') for c in root.findall(ns + 'Contents')]
            if (root.findtext(ns + 'IsTruncated') or 'false').lower() != 'true':
                return sorted(k for k in keys if k)
            token = root.findtext(ns + 'NextContinuationToken')
            if not token:
                return sorted(k for k in keys if k)


# ---------------------------------------------------------------- the shared store

@dataclass
class SharedStore:
    """Packs of content-addressed blobs under ``<namespace>/``: ``packs/<sha256>`` and ``index/<sha256>.json``
    ({version, pack_sha256, blobs: {digest: [offset, length]}, refs: {name: digest}})."""

    backend: object
    namespace: str
    rejected: list = field(default_factory=list)  # {'what', 'id', 'reason'} per thing found and refused, in order
    keep_packs: bool = True  # keep each verified pack in memory for the life of this object (one read per pack)
    _catalog: dict | None = None
    _packs: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.namespace or '/' in self.namespace or '..' in self.namespace:
            raise ValueError('namespace is one plain path segment')

    def _key(self, *parts: str) -> str:
        return '/'.join((self.namespace,) + parts)

    def catalog(self, refresh: bool = False) -> dict:
        """{'blobs': {digest: (pack, offset, length)}, 'refs': {name: digest}} from every index (refs are claims)."""
        if self._catalog is not None and not refresh:
            return self._catalog
        blobs, refs = {}, {}
        for key in self.backend.list(self._key('index') + '/'):
            raw = self.backend.get(key)
            try:
                idx = json.loads(raw or b'')
                pack = idx['pack_sha256']
                assert key.endswith(f'/index/{pack}.json') and idx['version'] == SHARED_STORE_VERSION
                entries = {d: (pack, int(o), int(n)) for d, (o, n) in idx['blobs'].items()}
            except Exception:  # noqa: BLE001 - a malformed index is refused, never used
                self.rejected.append({'what': 'index', 'id': key, 'reason': 'malformed'})
                continue
            for d, e in entries.items():
                blobs.setdefault(d, e)
            for name, d in sorted((idx.get('refs') or {}).items()):
                refs.setdefault(name, d)
        self._catalog = {'blobs': blobs, 'refs': refs}
        return self._catalog

    def publish(self, local: ContentStore, digests, refs: dict | None = None, pack_bytes: int = PACK_BYTES) -> dict:
        """Upload the blobs in ``digests`` the shared store does not hold yet, in packs of at most ``pack_bytes``;
        ``refs`` ride in the last pack's index. Returns counts."""
        have = self.catalog()['blobs']
        todo = sorted(d for d in set(digests) if d not in have)
        packs, current, size, sent_blobs, sent_bytes = [], [], 0, 0, 0
        for d in todo:
            data = local.get(d)
            if data is None:
                self.rejected.append({'what': 'local blob', 'id': d, 'reason': 'missing or corrupted'})
                continue
            if current and size + len(data) > pack_bytes:
                packs.append(current)
                current, size = [], 0
            current.append((d, data))
            size += len(data)
        if current or refs:
            packs.append(current)
        for i, group in enumerate(packs):
            body, index, off = bytearray(), {}, 0
            for d, data in group:
                index[d] = [off, len(data)]
                body += data
                off += len(data)
            body = bytes(body)
            pack = sha256_hex(body)
            idx = {'version': SHARED_STORE_VERSION, 'pack_sha256': pack, 'blobs': index,
                   'refs': dict(sorted((refs or {}).items())) if i == len(packs) - 1 else {}}
            self.backend.put(self._key('packs', pack), body)
            self.backend.put(self._key('index', pack + '.json'), canonical(idx))
            sent_blobs += len(group)
            sent_bytes += len(body)
        self._catalog = None
        return {'packs': len(packs), 'blobs': sent_blobs, 'bytes': sent_bytes, 'already_shared': len(set(digests))
                - len(todo)}

    def fetch(self, local: ContentStore, digests) -> dict:
        """Bring the blobs in ``digests`` that ``local`` lacks into it, each checked by hash. Returns counts and the
        digests found nowhere or refused."""
        cat = self.catalog()['blobs']
        want = sorted(d for d in set(digests) if local.get(d) is None)
        by_pack: dict[str, list] = {}
        absent = []
        for d in want:
            if d in cat:
                by_pack.setdefault(cat[d][0], []).append(d)
            else:
                absent.append(d)
        got, refused = 0, []
        for pack, ds in sorted(by_pack.items()):
            body = self._packs.get(pack)
            if body is None:
                body = self.backend.get(self._key('packs', pack))
                if body is not None and sha256_hex(body) == pack and self.keep_packs:
                    self._packs[pack] = body
            if body is None or sha256_hex(body) != pack:
                self.rejected.append({'what': 'pack', 'id': pack, 'reason': 'missing' if body is None else
                                      'bytes do not match its name'})
                refused += ds
                continue
            for d in ds:
                _, off, n = cat[d]
                blob = body[off:off + n]
                if off < 0 or n < 0 or off + n > len(body) or sha256_hex(blob) != d:
                    self.rejected.append({'what': 'blob', 'id': d, 'reason': 'bytes do not match its digest'})
                    refused.append(d)
                    continue
                local.put(blob)
                got += 1
        return {'fetched': got, 'absent': absent, 'refused': refused}

    def claimed_ref(self, name: str) -> str | None:
        """What the shared store claims ``name`` points at: for finding an entry to compare with, never an answer."""
        return self.catalog()['refs'].get(name)


def publish_builds(shared: SharedStore, store: ContentStore, keys) -> dict:
    """Share the build entries ``refs/build-<key>`` of a local build store (manifest, STEP, report, certificate)."""
    digests, refs = set(), {}
    for key in keys:
        m = store.ref('build-' + key)
        man = store.get_json(m) if m else None
        if not man:
            continue
        refs['build-' + key] = m
        digests |= {m, man['step_sha256'], man['report_sha256'], man['certificate_sha256']}
    return shared.publish(store, digests, refs)


def cross_check(shared: SharedStore, unit: str, environment: dict, *, step: bytes, report: dict,
                certificate: dict, work: Path) -> str:
    """Compare this machine's fresh build of ``unit`` with the entry another machine shared: 'equal', 'missing',
    or the reason it differs or was refused (BuildStore.check's answers). Nothing is taken from the entry. Reuse one
    ``shared`` object across a run's checks: it reads the index once and each pack once."""
    from engineering.program.build_store import BuildStore, entry_key
    key = entry_key(unit, environment)
    claimed = shared.claimed_ref('build-' + key)
    if claimed is None:
        return 'missing'
    tmp = ContentStore(Path(work))
    out = shared.fetch(tmp, [claimed])
    man = tmp.get_json(claimed) if not out['refused'] else None
    if not man:
        return 'refused'
    shared.fetch(tmp, [man.get('step_sha256', ''), man.get('report_sha256', ''), man.get('certificate_sha256', '')])
    tmp.set_ref('build-' + key, claimed)
    return BuildStore(tmp).check(unit, environment, step=step, report=report, certificate=certificate)
