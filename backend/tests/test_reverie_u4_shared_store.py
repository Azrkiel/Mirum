"""U4 distributed half: the shared store client (engineering/program/remote/shared_store.py).

Everything runs against local stand-ins: a directory, and a small S3-compatible HTTP server on 127.0.0.1 that checks
each request's signature and payload hash. No request leaves the machine."""
from __future__ import annotations

import hashlib
import http.server
import json
import random
import sys
import threading
import urllib.parse
import xml.sax.saxutils as sx
from pathlib import Path

import pytest

from engineering.program.build_store import BuildStore, entry_key
from engineering.program.content_store import ContentStore, sha256_hex
from engineering.program.remote import shared_store as S

ROOT = Path(__file__).resolve().parents[2]
E = hashlib.sha256(b'').hexdigest()
AK, SK, REGION = 'AKTEST', 'secret/test+key', 'us-ashburn-1'


def test_sigv4_matches_the_aws_published_examples():
    h = {'content-type': 'application/x-www-form-urlencoded; charset=utf-8', 'host': 'iam.amazonaws.com',
         'x-amz-date': '20150830T123600Z'}
    a = S.sigv4_authorization('GET', 'https://iam.amazonaws.com/?Action=ListUsers&Version=2010-05-08', h, E,
                              access_key='AKIDEXAMPLE', secret_key='wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY',
                              region='us-east-1', service='iam', amz_date='20150830T123600Z')
    assert a.endswith('Signature=5d672d79c15b13162d9279b0855cfba6789a8edb4c82c400e06b5924a6f2b5d7')
    h = {'host': 'examplebucket.s3.amazonaws.com', 'range': 'bytes=0-9', 'x-amz-content-sha256': E,
         'x-amz-date': '20130524T000000Z'}
    a = S.sigv4_authorization('GET', 'https://examplebucket.s3.amazonaws.com/test.txt', h, E,
                              access_key='AKIAIOSFODNN7EXAMPLE', secret_key='wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY',
                              region='us-east-1', service='s3', amz_date='20130524T000000Z')
    assert a == ('AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, '
                 'SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, '
                 'Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41')


def test_oci_endpoint_and_settings():
    assert S.oci_endpoint('axabc123', 'us-ashburn-1') == 'https://axabc123.compat.objectstorage.us-ashburn-1.oraclecloud.com'
    with pytest.raises(ValueError):
        S.oci_endpoint('evil.com/x', 'us-ashburn-1')
    env = {'MIRUM_SHARED_STORE_OCI_NAMESPACE': 'axabc123', 'MIRUM_SHARED_STORE_REGION': 'us-ashburn-1',
           'MIRUM_SHARED_STORE_BUCKET': 'mirum-store', 'MIRUM_SHARED_STORE_ACCESS_KEY': 'AKIDVALUE123',
           'MIRUM_SHARED_STORE_SECRET_KEY': 'SECRETVALUE456'}
    b = S.S3Backend.from_env(env=env)
    assert b.endpoint == 'https://axabc123.compat.objectstorage.us-ashburn-1.oraclecloud.com'
    assert 'AKIDVALUE123' not in repr(b) and 'SECRETVALUE456' not in repr(b)
    with pytest.raises(S.S3Error) as exc:
        S.S3Backend.from_env(env={k: v for k, v in env.items() if 'SECRET' not in k})
    assert 'MIRUM_SHARED_STORE_SECRET_KEY' in str(exc.value) and 'AKIDVALUE123' not in str(exc.value)
    with pytest.raises(S.S3Error):
        S.S3Backend.from_env(env={**env, 'MIRUM_SHARED_STORE_ENDPOINT': 'http://plain.example'})


class _S3StandIn(http.server.BaseHTTPRequestHandler):
    objects: dict = {}
    log: list = []

    def log_message(self, *a):  # quiet
        pass

    def _check(self, body: bytes) -> bool:
        hdr = {k.lower(): v for k, v in self.headers.items()}
        auth = hdr.pop('authorization', '')
        signed = auth.split('SignedHeaders=')[1].split(',')[0].split(';')
        url = f'http://{hdr["host"]}{self.path}'
        if hdr.get('x-amz-content-sha256') != hashlib.sha256(body).hexdigest():
            return False
        want = S.sigv4_authorization(self.command, url, {k: hdr[k] for k in signed}, hdr['x-amz-content-sha256'],
                                     access_key=AK, secret_key=SK, region=REGION, service='s3',
                                     amz_date=hdr['x-amz-date'])
        return want == auth

    def _reply(self, code, body=b''):
        self.send_response(code)
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_PUT(self):
        body = self.rfile.read(int(self.headers.get('content-length', 0)))
        self.log.append(('PUT', self.path))
        if not self._check(body):
            return self._reply(403)
        self.objects[urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)] = body
        self._reply(200)

    def do_GET(self):
        self.log.append(('GET', self.path))
        if not self._check(b''):
            return self._reply(403)
        u = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        path = urllib.parse.unquote(u.path)
        if q.get('list-type') == '2':
            bucket = path.rstrip('/') + '/'
            keys = sorted(k[len(bucket):] for k in self.objects if k.startswith(bucket + q.get('prefix', '')))
            start = int(q.get('continuation-token', '0'))
            page, more = keys[start:start + 2], start + 2 < len(keys)  # tiny pages, to test continuation
            xml = ('<?xml version="1.0"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                   + ''.join(f'<Contents><Key>{sx.escape(k)}</Key></Contents>' for k in page)
                   + f'<IsTruncated>{"true" if more else "false"}</IsTruncated>'
                   + (f'<NextContinuationToken>{start + 2}</NextContinuationToken>' if more else '')
                   + '</ListBucketResult>')
            return self._reply(200, xml.encode())
        if path in self.objects:
            return self._reply(200, self.objects[path])
        self._reply(404)


@pytest.fixture
def s3(tmp_path):
    _S3StandIn.objects, _S3StandIn.log = {}, []
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _S3StandIn)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f'http://127.0.0.1:{srv.server_address[1]}', _S3StandIn
    srv.shutdown()


def _blobs(store: ContentStore, n: int, seed: int = 1) -> list[str]:
    rng = random.Random(seed)
    return [store.put(bytes(rng.getrandbits(8) for _ in range(rng.randint(1, 3000)))) for _ in range(n)]


@pytest.fixture(params=['dir', 's3'])
def backend(request, tmp_path, s3):
    budget = S.Budget(tmp_path / 'budget.json')
    if request.param == 'dir':
        return S.DirBackend(tmp_path / 'bucket', budget=budget)
    url, _ = s3
    return S.S3Backend(url, 'mirum-store', REGION, AK, SK, budget=budget)


def test_publish_then_fetch_round_trips_in_packs(backend, tmp_path):
    a = ContentStore(tmp_path / 'a')
    ds = _blobs(a, 60)
    shared = S.SharedStore(backend, 'content')
    out = shared.publish(a, ds, pack_bytes=40_000)
    assert out['blobs'] == 60 and out['packs'] >= 2
    puts = backend.requests
    again = S.SharedStore(backend, 'content').publish(a, ds, pack_bytes=40_000)
    assert again['blobs'] == 0 and again['already_shared'] == 60
    b = ContentStore(tmp_path / 'b')
    got = S.SharedStore(backend, 'content').fetch(b, ds + ['0' * 64])
    assert got['fetched'] == 60 and got['absent'] == ['0' * 64] and got['refused'] == []
    assert all(b.get(d) == a.get(d) for d in ds)
    assert backend.requests - puts < 2 * out['packs'] + 10  # requests grow with packs, not with blobs


def test_a_tampered_pack_or_index_is_refused_and_nothing_reaches_the_local_store(tmp_path):
    a = ContentStore(tmp_path / 'a')
    ds = _blobs(a, 20)
    be = S.DirBackend(tmp_path / 'bucket')
    S.SharedStore(be, 'content').publish(a, ds, pack_bytes=20_000)
    packs = sorted((tmp_path / 'bucket' / 'content' / 'packs').iterdir())
    raw = bytearray(packs[0].read_bytes())
    raw[5] ^= 0xFF
    packs[0].write_bytes(bytes(raw))
    idx_path = sorted((tmp_path / 'bucket' / 'content' / 'index').iterdir())[-1]
    idx = json.loads(idx_path.read_text())
    victim = sorted(idx['blobs'])[0]
    idx['blobs'][victim] = [idx['blobs'][victim][0] + 1, idx['blobs'][victim][1]]  # off by one byte
    idx_path.write_text(json.dumps(idx))
    (tmp_path / 'bucket' / 'content' / 'index' / ('f' * 64 + '.json')).write_text('not json')
    b = ContentStore(tmp_path / 'b')
    sh = S.SharedStore(be, 'content')
    got = sh.fetch(b, ds)
    reasons = {(r['what'], r['reason']) for r in sh.rejected}
    assert ('pack', 'bytes do not match its name') in reasons and ('index', 'malformed') in reasons
    if idx['pack_sha256'] != packs[0].name:
        assert ('blob', 'bytes do not match its digest') in reasons
    assert got['fetched'] + len(got['refused']) == 20 and got['refused']
    assert all(b.get(d) in (None, a.get(d)) for d in ds)  # never a wrong blob
    assert not b.corrupted


def test_entries_from_another_kernel_binary_are_never_seen(tmp_path):
    env_a = {'adapter_version': '1', 'ocp_wheel_sha256': 'a' * 64, 'tolerance_policy': 'p', 'c_library': 'glibc 2.36'}
    variants = [{**env_a, 'ocp_wheel_sha256': 'b' * 64}, {**env_a, 'c_library': 'musl 1.2'},
                {**env_a, 'adapter_version': '2'}]
    be = S.DirBackend(tmp_path / 'bucket')
    st = ContentStore(tmp_path / 'a')
    ds = _blobs(st, 5)
    S.SharedStore(be, S.build_namespace(env_a)).publish(st, ds)
    for env in variants:
        assert S.build_namespace(env) != S.build_namespace(env_a)
        assert S.SharedStore(be, S.build_namespace(env)).fetch(ContentStore(tmp_path / 'x'), ds)['absent'] == sorted(ds)


def test_the_budget_refuses_before_sending_and_never_passes_its_limits(tmp_path):
    rng = random.Random(3)
    for trial in range(30):
        now = [1_766_000_000.0]
        budget = S.Budget(tmp_path / f'b{trial}.json', requests_per_month=rng.randint(1, 25),
                          bytes_cap=rng.randint(1, 50_000), share=rng.choice([1.0, 0.5]), clock=lambda: now[0])
        be = S.DirBackend(tmp_path / f'bucket{trial}', budget=budget)
        sent = 0
        for _ in range(40):
            try:
                if rng.random() < 0.5:
                    be.put(f'k{rng.randint(0, 9)}', b'x' * rng.randint(0, 4000))
                else:
                    be.get('k1')
                sent += 1
            except S.BudgetExceeded:
                pass
        state = budget.state()
        max_r, max_b = budget.limits()
        assert be.requests == sent == state['requests'] <= max_r and state['stored_bytes'] <= max_b
        now[0] += 40 * 86400  # next month: requests start again, stored bytes stay
        assert budget.state()['requests'] == 0 and budget.state()['stored_bytes'] == state['stored_bytes']


def test_the_s3_client_sends_nothing_once_the_budget_is_spent(tmp_path, s3):
    url, srv = s3
    budget = S.Budget(tmp_path / 'b.json', requests_per_month=3)
    be = S.S3Backend(url, 'mirum-store', REGION, AK, SK, budget=budget)
    be.put('k', b'1')
    assert be.get('k') == b'1' and be.get('missing') is None
    with pytest.raises(S.BudgetExceeded):
        be.get('k')
    assert len(srv.log) == 3


def test_a_wrong_secret_is_refused_by_the_stand_in(tmp_path, s3):
    url, _ = s3
    with pytest.raises(S.S3Error) as exc:
        S.S3Backend(url, 'mirum-store', REGION, AK, 'wrong').put('k', b'1')
    assert 'wrong' not in str(exc.value) and '403' in str(exc.value)


def _fake_build(i: int):
    return (f'STEP part {i}\n'.encode() * 50, {'volume': 1000.0 + i, 'faces': 6},
            {'level': 'L2', 'unit': f'u{i}', 'obligations': ['volume']})


def test_two_machines_compare_their_builds_and_never_take_one(tmp_path, s3):
    url, _ = s3
    env = {'adapter_version': '1', 'ocp_wheel_sha256': 'a' * 64, 'tolerance_policy': 'p', 'c_library': 'glibc'}
    be = S.S3Backend(url, 'mirum-store', REGION, AK, SK, budget=S.Budget(tmp_path / 'b.json'))
    shared = S.SharedStore(be, S.build_namespace(env))
    units = [sha256_hex(f'unit {i}'.encode()) for i in range(12)]
    a = BuildStore(ContentStore(tmp_path / 'machine-a', compress=True))
    for i, u in enumerate(units):
        step, report, cert = _fake_build(i)
        a.put(u, env, step=step, report=report, certificate=cert)
    out = S.publish_builds(shared, a.store, [entry_key(u, env) for u in units])
    assert out['blobs'] >= 12 and out['packs'] == 1
    verdicts = []
    for i, u in enumerate(units):
        step, report, cert = _fake_build(i)
        if i == 3:
            cert = {**cert, 'level': 'L4'}  # machine B's fresh build differs from what A shared
        verdicts.append(S.cross_check(S.SharedStore(be, S.build_namespace(env)), u, env, step=step, report=report,
                                      certificate=cert, work=tmp_path / f'w{i}'))
    assert verdicts[3] == 'certificate' and verdicts.count('equal') == 11
    other = {**env, 'c_library': 'musl'}
    assert S.cross_check(S.SharedStore(be, S.build_namespace(other)), units[0], other,
                         step=_fake_build(0)[0], report=_fake_build(0)[1], certificate=_fake_build(0)[2],
                         work=tmp_path / 'wx') == 'missing'


def test_part_sources_fetched_by_hash_compile_to_the_same_root(tmp_path):
    sys.path.insert(0, str(ROOT / 'scripts'))
    import mel_u3_models as M
    from engineering.language.units import compile_units
    root, store, info = M.mixed(parts=8, groups=2, per=4)
    a = ContentStore(tmp_path / 'a')
    digests = [a.put(src) for src in store.values()]
    be = S.DirBackend(tmp_path / 'bucket')
    S.SharedStore(be, 'content').publish(a, digests)
    b = ContentStore(tmp_path / 'b')
    assert S.SharedStore(be, 'content').fetch(b, digests)['fetched'] == len(digests)
    ga = compile_units(root, store.get, verify=True)
    gb = compile_units(root, b.get, verify=True)
    assert ga.root == gb.root and sorted(ga.units) == sorted(gb.units)
