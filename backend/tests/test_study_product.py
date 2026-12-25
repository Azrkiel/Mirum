"""Product adapter for the public plate study, against a local fake of the real v1 route semantics.

No reference STEP fixtures: every brief is the published case brief or a synthetic edit of it,
and the fake server returns synthetic bytes.
"""
import copy
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading
import unittest
from unittest import mock

from cad_evaluations import study_product as sp
from cad_evaluations.cases import case_by_id

P = '/engineering/v1'
BRIEF_SHA = 'a' * 64
STEP = b'ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n'
SPEC = dict(width_mm=80.0, height_mm=54.0, thickness_mm=6.0, intent='edge-driven',
            datum_ref='plate.datum', units='mm')


def compatible_brief():
    """plate-01-design with its mounts moved onto the product's fixed bore pattern (synthetic)."""
    brief = copy.deepcopy(case_by_id('plate-01-design').brief())
    brief['mounts_mm'] = [[-30.0, -15.0], [-30.0, 15.0], [30.0, -15.0], [30.0, 15.0]]
    return brief


class FakeMirum:
    """Mirrors api_v1: drafts 201, briefs 201, jobs 202, job read 200, artifact stream with X-Content-SHA256."""

    def __init__(self, **options):
        self.o = dict(issues=[], draft_spec=None, lifecycles=['running', 'completed'], outcome='accepted',
                      step=STEP, sha=None, job_id='c' * 32, override={}, fields=None)
        self.o.update(options)
        self.requests, self.polls, self.draft = [], 0, None
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                owner.handle(self, 'GET')

            def do_POST(self):
                owner.handle(self, 'POST')

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f'http://127.0.0.1:{self.port}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def routes(self, method):
        return [r['route'] for r in self.requests if method is None or r['method'] == method]

    @staticmethod
    def send(h, status, payload=None, raw=None, headers=()):
        body = raw if raw is not None else json.dumps(payload).encode()
        h.send_response(status)
        names = {k.lower() for k, _ in headers}
        for k, v in headers:
            h.send_header(k, v)
        if 'content-length' not in names:
            h.send_header('Content-Length', str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    def job(self, lifecycle):
        done = lifecycle in ('completed', 'unavailable', 'cancelled')
        outcome = self.o['outcome'] if lifecycle == 'completed' else 'not_evaluated'
        return dict(job_id=self.o['job_id'], capability=sp.CAPABILITY, brief_sha256=BRIEF_SHA,
                    lifecycle=lifecycle, outcome=outcome, delivery='available' if done else 'pending',
                    artifacts={sp.STEP_FORMAT: outcome == 'accepted'} if done else {})

    def handle(self, h, method):
        length = int(h.headers.get('Content-Length') or 0)
        body = json.loads(h.rfile.read(length)) if length else None
        path = h.path
        jid = self.o['job_id']
        route = {('POST', P + '/drafts'): 'drafts', ('POST', P + '/briefs'): 'briefs',
                 ('POST', P + '/jobs'): 'jobs', ('GET', f'{P}/jobs/{jid}'): 'job',
                 ('POST', f'{P}/jobs/{jid}/cancel'): 'cancel',
                 ('GET', f'{P}/jobs/{jid}/artifacts/{sp.STEP_FORMAT}'): 'artifact'}.get((method, path), 'unknown')
        self.requests.append(dict(method=method, path=path, route=route, body=body,
                                  headers={k.lower(): v for k, v in h.headers.items()}))
        if route in self.o['override']:
            status, payload, headers = self.o['override'][route]
            return self.send(h, status, payload, headers=headers)
        if route == 'drafts':
            spec = self.o['draft_spec'] or body['input']['specification']
            fields = self.o['fields'] or ['specification.' + k for k in sorted(spec)]
            self.draft = dict(
                draft_id='d' * 32, revision=1, clarifications=[],
                content=dict(schema_version='engineering_generator_brief_v1', capability=body['input']['capability'],
                             specification=spec, required_checks=['plate_envelope', 'plate_bores', 'plate_binding']),
                provenance=dict(record_id='r', created_at='2026-01-01T00:00:00+00:00', input_mode='form',
                                field_origins=[dict(field=f, origin='user_supplied', reference='Typed normalized input')
                                               for f in fields]))
            return self.send(h, 201, dict(draft=self.draft, input=body['input'], issues=self.o['issues'],
                                          brief_sha256=BRIEF_SHA, fixed_requirements_sha256='f' * 64))
        if route == 'briefs':
            return self.send(h, 201, dict(schema_version='engineering_brief_v1', brief_id='b' * 32,
                                          draft_id=self.draft['draft_id'], draft_revision=1, content=self.draft['content'],
                                          fixed_requirements_sha256='f' * 64, brief_sha256=BRIEF_SHA, review=body,
                                          provenance=self.draft['provenance']))
        if route == 'jobs':
            return self.send(h, 202, self.job('admitted'))
        if route == 'job':
            lifecycle = self.o['lifecycles'][min(self.polls, len(self.o['lifecycles']) - 1)]
            self.polls += 1
            return self.send(h, 200, self.job(lifecycle))
        if route == 'cancel':
            return self.send(h, 200, self.job('running'))
        if route == 'artifact':
            step = self.o['step']
            return self.send(h, 200, raw=step, headers=[('Content-Type', 'application/step'),
                                                        ('X-Content-SHA256', self.o['sha'] or sha256(step).hexdigest())])
        return self.send(h, 404, dict(detail='not found'))


def fast(test):
    return mock.patch.object(sp, 'POLL_INTERVAL_S', 0.02)(test)


class PlanTests(unittest.TestCase):
    def test_plate_01_design_is_unsupported_by_the_fixed_bore_pattern(self):
        spec, reason = sp.plan(case_by_id('plate-01-design').brief())
        self.assertIsNone(spec)
        self.assertIn('mount', reason)

    def test_repair_is_unsupported_without_starter_ingestion(self):
        spec, reason = sp.plan(case_by_id('plate-01-repair').brief())
        self.assertIsNone(spec)
        self.assertIn('starter', reason)

    def test_compatible_brief_maps_to_exact_editable_plate_spec(self):
        self.assertEqual(sp.plan(compatible_brief()), (SPEC, None))
        # The study manifest round-trips briefs through JSON; the mapping must not depend on tuples.
        self.assertEqual(sp.plan(json.loads(json.dumps(compatible_brief()))), (SPEC, None))

    def test_requirements_the_product_cannot_express_are_unsupported(self):
        edits = [
            lambda b: b.update(bore_diameter_mm=8),
            lambda b: b.update(mount_depth_mm=7),
            lambda b: b.update(family='tray'),
            lambda b: b['keepouts_mm'].update(connector_access=[-8, 11, 0, 8, 27, 6]),
            lambda b: b.update(wall_probes_mm=[[0, 0, 0, 1, 1, 1]]),
            lambda b: b.update(mounts_mm=b['mounts_mm'][:3]),
            lambda b: b.update(dimensions_mm=[80, 54, True]),
            lambda b: b.update(dimensions_mm=[80, 54, float('nan')]),
        ]
        for edit in edits:
            brief = compatible_brief()
            edit(brief)
            spec, reason = sp.plan(brief)
            self.assertIsNone(spec, brief)
            self.assertTrue(reason)
        self.assertEqual(sp.plan('not a brief')[0], None)

    def test_capability_reference_matches_the_registry(self):
        from engineering.capabilities import EDITABLE_PLATE
        self.assertEqual(sp.CAPABILITY, dict(id=EDITABLE_PLATE.id, version=EDITABLE_PLATE.version,
                                             numerical_policy_version=EDITABLE_PLATE.numerical_version,
                                             resource_policy_version=EDITABLE_PLATE.resources.version))
        from engineering.bundles import ALL_FORMATS
        self.assertEqual(ALL_FORMATS[sp.STEP_FORMAT][0], EDITABLE_PLATE.primary_artifact)


class EndpointTests(unittest.TestCase):
    def test_only_plain_loopback_http_is_accepted_before_any_network(self):
        for url in ('http://example.com', 'http://10.0.0.1:8000', 'https://127.0.0.1:8000',
                    'http://user:pw@127.0.0.1:8000', 'http://127.0.0.1:8000/other', 'http://127.0.0.1:8000?x=1',
                    'http://127.0.0.1:8000#f', 'http://127.0.0.1:99999', 'file:///etc/passwd',
                    'http://127.0.0.1.nip.io', 'http://0.0.0.0:8000', 'http://[::ffff:10.0.0.1]', None, 8000):
            with mock.patch('http.client.HTTPConnection') as connection:
                with self.assertRaises(ValueError, msg=url):
                    sp.author(compatible_brief(), url, 5)
                connection.assert_not_called()

    def test_timeout_is_a_bounded_integer(self):
        for value in (0, 301, True, 1.5, '5'):
            with self.assertRaises(ValueError):
                sp.author(compatible_brief(), 'http://127.0.0.1:8000', value)

    def test_unsupported_briefs_make_no_requests(self):
        with FakeMirum() as fake:
            for name in ('plate-01-design', 'plate-01-repair'):
                self.assertEqual(sp.author(case_by_id(name).brief(), fake.url, 5), ('unsupported', None))
            self.assertEqual(fake.requests, [])


class AuthorTests(unittest.TestCase):
    @fast
    def test_submits_the_exact_published_product_bytes(self):
        with FakeMirum() as fake:
            self.assertEqual(sp.author(compatible_brief(), fake.url, 10), ('submitted', STEP))
            self.assertEqual(fake.routes(None), ['drafts', 'briefs', 'jobs', 'job', 'job', 'artifact'])
            draft = fake.requests[0]['body']
            self.assertEqual(draft, dict(mode='form', capability='editable_plate',
                                         input=dict(capability=sp.CAPABILITY, specification=SPEC)))
            review = fake.requests[1]['body']
            self.assertEqual(review['draft_id'], 'd' * 32)
            self.assertEqual(review['draft_revision'], 1)
            self.assertEqual(review['brief_sha256'], BRIEF_SHA)
            self.assertEqual(sorted(review['acknowledged_fields']), sorted('specification.' + k for k in SPEC))
            self.assertTrue(review['reviewed_at'].endswith('+00:00'))
            job = fake.requests[2]['body']
            self.assertEqual(job['brief_id'], 'b' * 32)
            self.assertFalse(job['idempotency_key'].startswith('program-revision:'))
            self.assertLessEqual(len(job['idempotency_key']), 128)
            for r in fake.requests:   # no credentials, cookies or forwarded identity ever leave the adapter
                self.assertFalse({'authorization', 'cookie', 'x-mirum-access-token', 'x-forwarded-for'} & set(r['headers']))

    @fast
    def test_localhost_name_connects_to_the_ipv4_loopback_literal(self):
        with FakeMirum() as fake:
            self.assertEqual(sp.author(compatible_brief(), f'http://localhost:{fake.port}/', 10), ('submitted', STEP))

    def test_draft_issue_states_map_to_unsupported_or_refused(self):
        for state, expected in (('unsupported', 'unsupported'), ('clarification_required', 'refused')):
            issue = dict(field='specification.width_mm', state=state, reason='x')
            with FakeMirum(issues=[issue]) as fake:
                self.assertEqual(sp.author(compatible_brief(), fake.url, 10), (expected, None))
                self.assertEqual(fake.routes(None), ['drafts'])

    def test_a_different_normalized_specification_is_never_reviewed(self):
        with FakeMirum(draft_spec=dict(SPEC, width_mm=81.0)) as fake:
            self.assertEqual(sp.author(compatible_brief(), fake.url, 10), ('submit_failed', None))
            self.assertEqual(fake.routes(None), ['drafts'])
        with FakeMirum(fields=['specification.width_mm']) as fake:
            self.assertEqual(sp.author(compatible_brief(), fake.url, 10), ('submit_failed', None))
            self.assertEqual(fake.routes(None), ['drafts'])

    @fast
    def test_rejected_job_is_refused_and_downloads_nothing(self):
        with FakeMirum(outcome='rejected') as fake:
            self.assertEqual(sp.author(compatible_brief(), fake.url, 10), ('refused', None))
            self.assertNotIn('artifact', fake.routes(None))

    @fast
    def test_unavailable_or_cancelled_job_is_submit_failed(self):
        for lifecycle in ('unavailable', 'cancelled'):
            with FakeMirum(lifecycles=[lifecycle]) as fake:
                self.assertEqual(sp.author(compatible_brief(), fake.url, 10), ('submit_failed', None))
                self.assertNotIn('artifact', fake.routes(None))

    @fast
    def test_overall_deadline_times_out_and_cancels_the_job(self):
        with FakeMirum(lifecycles=['running']) as fake:
            self.assertEqual(sp.author(compatible_brief(), fake.url, 1), ('timeout', None))
            self.assertEqual(fake.routes('POST')[-1], 'cancel')
            self.assertNotIn('artifact', fake.routes(None))

    @fast
    def test_artifact_integrity_and_size_are_enforced(self):
        with FakeMirum(sha='0' * 64) as fake:
            self.assertEqual(sp.author(compatible_brief(), fake.url, 10), ('submit_failed', None))
        with FakeMirum(step=b'not a step file') as fake:
            self.assertEqual(sp.author(compatible_brief(), fake.url, 10), ('submit_failed', None))
        with FakeMirum() as fake, mock.patch.object(sp, 'MAX_STEP_BYTES', 16):
            self.assertEqual(sp.author(compatible_brief(), fake.url, 10), ('submit_failed', None))

    def test_json_responses_are_bounded(self):
        with FakeMirum() as fake, mock.patch.object(sp, 'MAX_JSON_BYTES', 64):
            self.assertEqual(sp.author(compatible_brief(), fake.url, 10), ('submit_failed', None))

    def test_redirects_are_not_followed(self):
        with FakeMirum(override={'drafts': (307, {}, [('Location', 'http://example.com/engineering/v1/drafts')])}) as fake:
            self.assertEqual(sp.author(compatible_brief(), fake.url, 10), ('submit_failed', None))
            self.assertEqual(len(fake.requests), 1)

    def test_http_refusals_and_failures(self):
        for status, expected in ((401, 'refused'), (422, 'refused'), (429, 'refused'), (413, 'refused'),
                                 (404, 'submit_failed'), (409, 'submit_failed'), (503, 'submit_failed')):
            with FakeMirum(override={'drafts': (status, dict(detail='x'), [])}) as fake:
                self.assertEqual(sp.author(compatible_brief(), fake.url, 10), (expected, None), status)

    def test_untrusted_identifiers_never_enter_a_path(self):
        with FakeMirum(job_id='../../admin') as fake:
            self.assertEqual(sp.author(compatible_brief(), fake.url, 10), ('submit_failed', None))
            self.assertEqual(fake.routes(None), ['drafts', 'briefs', 'jobs'])

    def test_unreachable_server_is_submit_failed(self):
        probe = socket.socket()
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
        probe.close()
        self.assertEqual(sp.author(compatible_brief(), f'http://127.0.0.1:{port}', 3), ('submit_failed', None))


if __name__ == '__main__':
    unittest.main()
