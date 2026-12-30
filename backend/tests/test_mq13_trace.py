"""Opt-in MQ13 HTTP qualification and lightweight evidence-export regressions."""
from contextlib import asynccontextmanager, contextmanager, ExitStack, suppress
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha1, sha256
from importlib.metadata import version as package_version
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import sys
import tempfile
import time
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'backend/engineering/fixtures/wide_beam/beam.mir'
CASE = ROOT / 'backend/cad_evaluations/wide-beam-v1.json'
PROTOCOL = ROOT / 'docs/cad-evaluations/wide-beam-cli-protocol.md'
SLOTS = (
    ('01-baseline', '8', 'pass'),
    ('02-weak', '6', 'fail'),
    ('03-stock-repair', '7.25', 'pass'),
    ('04-borderline', '6.56162', 'inconclusive'),
    ('05-lower-interior', '6.25', 'fail'),
)
ROLLBACK = '06-disabled-restart'
OBJECTIVE = 'minimum_nominal_volume_among_audited_passes'
REVIEWER = 'MQ13 synthetic fixture reviewer'
RESOURCE_LOG = 'engineering.program.wide_beam_resources'
PINNED_IMAGE = 'sha256:976669ddd8ade41cf3ed1213704470597149684928a50ed52c99a87c49a07171'
# SQLite files and the owner lock at the volume root (engineering.store.SQLiteStore.DATABASE_FILES).
# Their bytes change on checkpoints and restarts. Their content is compared row by row instead.
DATABASE_FILES = ('engineering.sqlite3', 'engineering.sqlite3-wal', 'engineering.sqlite3-shm', 'owner.lock')
# Rows rewritten by every JobController startup (engineering/jobs.py _recover_workers).
PROCESS_METADATA = re.compile(r'(process_owner|unverified_owner:.*)\Z')
LOCATION = re.compile(r'[0-9a-f]{32}\Z')
REQUIRED_MOUNTS = {'/': 'ro', '/workspace': 'ro', '/provenance': 'ro', '/results': 'rw', '/tmp': 'rw'}
# Mounts Docker adds to every container: kernel trees and the generated name-resolution files.
DOCKER_DEFAULT_FILES = ('/etc/hostname', '/etc/hosts', '/etc/resolv.conf')
DOCKER_SYSTEM_MOUNTS = {
    '/proc': ('rw', 'proc'), '/sys': ('ro', 'sysfs'), '/sys/fs/cgroup': ('ro', 'cgroup2'),
    '/dev': ('rw', 'tmpfs'), '/dev/pts': ('rw', 'devpts'), '/dev/mqueue': ('rw', 'mqueue'),
    '/dev/shm': ('rw', 'tmpfs'), '/sys/firmware': ('ro', 'tmpfs'),
    **{'/proc/' + n: ('ro', 'proc') for n in ('bus', 'fs', 'irq', 'sys', 'sysrq-trigger')},
    **{'/proc/' + n: ('ro', 'tmpfs') for n in ('acpi', 'scsi', 'asound')},
    **{'/proc/' + n: ('rw', 'tmpfs') for n in ('interrupts', 'kcore', 'keys', 'latency_stats', 'timer_list')},
}
THREAD_PINS = ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'CCX_NPROC_EQUATION_SOLVER',
               'CCX_NPROC_STIFFNESS', 'CCX_NPROC_RESULTS')
# Appendix B recomputation tolerances (frontend/wide_beam_workspace.py _RECHECK_ABS_MM for the allowance and interval).
RECHECK_ABS_MM = 1e-11
MARGIN_ABS_MM = 1e-10


def _utc():
    return datetime.now(timezone.utc)


def _write_json(path, data):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    temporary.replace(path)


def _new_output(mount):
    if not mount.is_absolute() or not mount.is_dir() or any(mount.iterdir()):
        raise ValueError('MQ13 requires an existing empty absolute host output directory')
    out = mount / _utc().strftime('mq13-%Y%m%dT%H%M%S%fZ')
    out.mkdir()
    return out


def _assert_isolation(mounts, interfaces):
    for path, mode in REQUIRED_MOUNTS.items():
        assert mounts.get(path, (None, None))[0] == mode, f'MQ13 requires {path} mounted {mode}'
        if path != '/':
            assert not any(other.startswith(path + '/') for other in mounts), f'nested mount under {path}'
    for path in mounts:
        assert (path in REQUIRED_MOUNTS or path in DOCKER_DEFAULT_FILES
                or (path in DOCKER_SYSTEM_MOUNTS and mounts[path] == DOCKER_SYSTEM_MOUNTS[path])), (
            f'unexpected mount {path}')
    assert mounts['/tmp'][1] == 'tmpfs', 'MQ13 requires disposable tmpfs scratch'
    assert interfaces == {'lo'}, 'MQ13 requires loopback-only networking'


def _assert_privileges(status):
    fields = {key: value.strip() for key, value in
              (line.split(':', 1) for line in status.splitlines() if ':' in line)}
    for name in ('CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb'):
        assert int(fields.get(name, 'f'), 16) == 0, f'MQ13 requires every capability dropped ({name})'
    assert fields.get('NoNewPrivs') == '1', 'MQ13 requires no-new-privileges'


def _preflight(output):
    assert os.name == 'posix' and platform.system() == 'Linux' and platform.machine() == 'x86_64'
    assert Path('/.dockerenv').is_file() and os.geteuid() == os.getegid() == 10001
    assert ROOT == Path('/workspace') and Path.cwd() == ROOT
    assert output == Path('/results') and output.resolve() == output
    mounts = {}
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        mount, filesystem = line.split(' - ', 1)
        fields = mount.split()
        mounts[fields[4]] = (fields[5].split(',')[0], filesystem.split()[0])
    interfaces = {line.split(':', 1)[0].strip()
                  for line in Path('/proc/net/dev').read_text().splitlines()[2:]}
    _assert_isolation(mounts, interfaces)
    _assert_privileges(Path('/proc/self/status').read_text())


def _file_digest(path):
    with path.open('rb') as source:
        digest = sha256()
        for chunk in iter(lambda: source.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _provenance(metadata, commit_body, hostname, source, argv):
    container = metadata.get('container_id', '')
    commit = metadata.get('checkout_base_commit')
    assert re.fullmatch('[0-9a-f]{64}', container) and hostname == container[:12], 'container identity'
    assert metadata.get('image_id') == PINNED_IMAGE, 'pinned Docker image identity'
    command = (metadata.get('entrypoint') or []) + (metadata.get('cmd') or [])
    assert command and command == list(argv), 'inspected container command differs from this process'
    assert re.match(rb'tree [0-9a-f]{40}\n', commit_body), 'invalid Git commit object'
    git_object = f'commit {len(commit_body)}\0'.encode() + commit_body
    assert commit == sha1(git_object).hexdigest(), 'checkout base commit identity'
    files = {}
    for path in sorted(source.rglob('*')):
        assert not path.is_symlink(), f'symlink in source snapshot: {path}'
        if path.is_dir():
            continue
        assert path.is_file(), f'non-regular file in source snapshot: {path}'
        files[path.relative_to(source).as_posix()] = {
            'sha256': _file_digest(path), 'executable': bool(path.stat().st_mode & 0o111),
        }
    assert files, 'empty source snapshot'
    encoded = json.dumps(files, sort_keys=True, separators=(',', ':')).encode()
    return dict(metadata, command=command, source_sha256=sha256(encoded).hexdigest(), source_files=files)


def _effective_scratch():
    """Scratch roots the product actually holds. compiler caches MIRUM_WORK_DIR when first imported,
    and the OCCT, native and plate adapters create their work directories under that cached value."""
    import compiler

    return {'compiler._WORK_DIR': Path(compiler._WORK_DIR).resolve(),
            'MIRUM_WORK_DIR': Path(os.environ.get('MIRUM_WORK_DIR', '')).resolve(),
            'tempfile.gettempdir': Path(tempfile.gettempdir()).resolve()}


def _assert_runtime_paths(store, volume, scratch):
    roots = _effective_scratch()
    wrong = sorted(name for name, path in roots.items() if path != scratch)
    assert not wrong, f'unexpected effective scratch directory in {wrong}'
    assert store.root == volume, 'unexpected effective store directory'
    with store.transaction() as db:
        databases = [(name, Path(path).resolve()) for _, name, path in db.execute('PRAGMA database_list')]
    assert databases == [('main', volume / 'engineering.sqlite3')], 'unexpected engineering database'


@contextmanager
def _evidence_slot(out, name, record):
    path = out / f'{name}.json'
    record.update(status='running', started_at=_utc().isoformat())
    _write_json(path, record)
    try:
        yield record
    except BaseException as exc:
        record.update(status='failed', error=f'{type(exc).__name__}: {exc}')
        raise
    else:
        record['status'] = 'passed'
    finally:
        record['finished_at'] = _utc().isoformat()
        _write_json(path, record)


def _export_archives(source, target, identities):
    from engineering.program.wide_beam_attempts import ARCHIVE_VERSION, ArchiveIdentity, DirectoryArchive

    staging = DirectoryArchive(target / '.partial')
    results = {}
    for location in sorted(set(DirectoryArchive(source).locations()) | identities.keys(), key=str):
        identity = identities.get(location)
        row = results[str(location)] = {'status': 'incomplete',
                                        'identity_basis': 'durable_attempt' if identity else 'source_manifest'}
        if not isinstance(location, str) or not LOCATION.fullmatch(location):
            # Checked before any path is joined: no copy or rename may leave sealed-archives/.
            row.update(status='invalid', error='invalid archive location')
            continue
        archive = source / location
        candidate = staging.root / location
        try:
            if not archive.is_dir():
                row['error'] = 'archive directory missing'
                continue
            if archive.is_symlink():
                row.update(status='invalid', error='archive directory is a symlink')
                continue
            staging.root.mkdir(parents=True, exist_ok=True)
            shutil.copytree(archive, candidate, symlinks=True)
            files = list(candidate.iterdir())
            manifest = candidate / 'manifest.json'
            if any(path.is_symlink() or not path.is_file() for path in files):
                row.update(status='invalid', error='archive contains non-regular files')
                continue
            if not manifest.is_file():
                row['error'] = 'manifest missing'
                continue
            row['status'] = 'invalid'
            data = manifest.read_bytes()
            document = json.loads(data)
            entries = document['files']
            names = {entry['path'] for entry in entries}
            if (document['schema_version'] != ARCHIVE_VERSION or document['location'] != location
                    or not entries or len(entries) != len(names)
                    or names != {path.name for path in files if path != manifest}):
                row['error'] = 'manifest does not describe this archive'
                continue
            copied = ArchiveIdentity(location, sha256(data).hexdigest(), len(entries),
                                     sum(entry['bytes'] for entry in entries))
            if identity is None:
                # An assertion may stop the trace before it records this attempt.
                source_manifest = archive / manifest.name
                if sha256(data).hexdigest() != _file_digest(source_manifest):
                    row['error'] = 'copied manifest differs from source manifest'
                    continue
                identity = copied
            if copied != identity:
                row['error'] = 'copied archive identity differs from durable attempt'
                continue
            row['identity'] = asdict(identity)
            problem = staging.validate(identity)
            if problem is not None:
                row['error'] = problem
                continue
            row['status'] = 'incomplete'
            candidate.rename(target / location)
            row['status'] = 'validated'
        except Exception as exc:
            row['error'] = f'{type(exc).__name__}: {exc}'
        finally:
            for path in (target / location, candidate):
                with suppress(OSError):
                    if path.exists():
                        row['path'] = path.relative_to(target).as_posix()
                        break
    return results


def _resource_reports(logs, attempts, *, complete):
    reports, errors, observed = [], [], set()
    prefix = 'wide_beam_resources '
    for log in logs:
        if log.name != RESOURCE_LOG:
            continue
        message = log.getMessage()
        if not message.startswith(prefix):
            continue
        try:
            report = json.loads(message.removeprefix(prefix))
            json.dumps(report, allow_nan=False)
            ids = (report['attempt_id'], report['revision_id'])
            if not all(isinstance(value, str) for value in ids) or not isinstance(report['stages'], list):
                raise ValueError('invalid resource report fields')
            if report.get('reason') == 'resource_report_incomplete' or not report['stages']:
                raise ValueError('incomplete resource report')
            if ids in observed:
                raise ValueError('duplicate attempt resource report')
        except (ValueError, TypeError, KeyError) as exc:
            errors.append({'error': str(exc), 'message': message})
        else:
            reports.append(report)
            observed.add(ids)
    expected = {(attempt.attempt_id, attempt.revision_id) for attempt in attempts}
    missing = expected - observed
    unexpected = observed - expected if complete else set()
    if missing or unexpected:
        errors.append({'missing': sorted(missing), 'unexpected': sorted(unexpected)})
    return reports, errors


@contextmanager
def _run_record(out, run, records, archive_root, attempts, caplog):
    path = out / 'run.json'
    _write_json(path, run)
    trace_error = None
    try:
        yield
    except BaseException as exc:
        trace_error = exc
        raise
    finally:
        try:
            run['resources'], run['resource_errors'] = _resource_reports(
                caplog.records, attempts, complete=trace_error is None)
        except Exception as exc:
            run.update(resources=[], resource_errors=[{'error': f'{type(exc).__name__}: {exc}'}])

        run.update(archive_exports={}, exported_archives=[])
        try:
            identities = {attempt.archive.location: attempt.archive for attempt in attempts}
            run['archive_exports'] = exports = _export_archives(archive_root, out / 'sealed-archives', identities)
            run['exported_archives'] = [location for location, row in exports.items() if row['status'] == 'validated']
            if set(exports) != identities.keys() or set(run['exported_archives']) != identities.keys():
                run['archive_export_error'] = 'archive exports differ from validated durable attempt archives'
        except Exception as exc:
            run['archive_export_error'] = f'{type(exc).__name__}: {exc}'

        evidence_error = None
        if run['resource_errors']:
            evidence_error = AssertionError('invalid resource evidence, see run.json')
        elif 'archive_export_error' in run:
            evidence_error = AssertionError(run['archive_export_error'])
        error = trace_error if trace_error is not None else evidence_error
        run.update(status='passed' if error is None else 'failed', finished_at=_utc().isoformat(),
                   slots={slot: row['status'] for slot, row in records.items()})
        if error is not None:
            run['error'] = f'{type(error).__name__}: {error}'
        try:
            _write_json(path, run)
        except Exception as exc:
            if error is None:
                raise
            error.add_note(f'run.json finalization failed: {type(exc).__name__}: {exc}')
        if trace_error is None and evidence_error is not None:
            raise evidence_error


@contextmanager
def _product_app(root, monkeypatch, *, enabled):
    """Use the parity TestClient pattern without importing main or injecting an adapter."""
    import config
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from engineering.api_programs import attach_program_routes, create_program_runtime
    from engineering.api_v1 import attach_v1_routes, create_runtime

    volume, scratch = root / 'engineering', root / 'scratch'
    assert volume.resolve() == volume and scratch.resolve() == scratch
    scratch.mkdir(exist_ok=True, mode=0o700)
    monkeypatch.setenv('MIRUM_ENGINEERING_PROGRAMS', '1')
    monkeypatch.setenv('MIRUM_ENGINEERING_DATA_DIR', str(volume))
    monkeypatch.setenv('MIRUM_WORK_DIR', str(scratch))
    monkeypatch.setenv('TMPDIR', str(scratch))
    monkeypatch.setattr(tempfile, 'tempdir', str(scratch))
    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1' if enabled else '0')
    monkeypatch.setenv('MIRUM_ENGINEERING_AI_DRAFTS', '0')
    monkeypatch.setattr(config, 'ENGINEERING_AI_DRAFTS', False)
    monkeypatch.delenv('MIRUM_ENGINEERING_PROGRAM_ARCHIVE_DIR', raising=False)

    @asynccontextmanager
    async def lifespan(app):
        assert Path(os.environ['MIRUM_ENGINEERING_DATA_DIR']).resolve() == volume
        runtime = create_runtime()
        try:
            assert not runtime.ai_enabled
            _assert_runtime_paths(runtime.store, volume, scratch)
            app.state.engineering = app.state.engineering_v1 = runtime
            app.state.programs = create_program_runtime(runtime)
            assert app.state.programs is not None, 'Program runtime failed to start'
            try:
                study = app.state.programs.service.wide_beam
                assert (study is not None) == enabled
                if study is not None:
                    study_root = volume / 'wide-beam-study'
                    assert study.archive.root.resolve() == study_root / 'archive'
                    assert study.work_root.resolve() == study_root / 'work'
                yield
            finally:
                await app.state.programs.service.close()
        finally:
            try:
                await runtime.jobs.close()
            finally:
                runtime.store.close()

    # Fixed test ownership as in parity_app. No access-token middleware, provider or socket.
    limiter = SimpleNamespace(_key_func=lambda request: request.headers['x-test-client'],
                              limit=lambda *_args: lambda fn: fn,
                              shared_limit=lambda _rate, *, scope: lambda fn: fn)
    app = FastAPI(lifespan=lifespan)
    attach_program_routes(app, limiter)
    attach_v1_routes(app, limiter)
    with TestClient(app, headers={'x-test-client': 'mq13'}) as client:
        yield client, app.state.programs.service


def _request(client, record, method, path, expected=200, *, artifact=None, **kwargs):
    from engineering.program.interface import API_PREFIX

    response = client.request(method, API_PREFIX + path, **kwargs)
    entry = {'at': _utc().isoformat(), 'method': method, 'path': path, 'status': response.status_code}
    record.setdefault('http', []).append(entry)
    if artifact is not None and response.status_code == 200:
        data = response.content
        digest = sha256(data).hexdigest()
        artifact.write_bytes(data)
        entry.update(file=artifact.name, bytes=len(data), sha256=digest,
                     header_sha256=response.headers.get('x-content-sha256'),
                     header_length=response.headers.get('content-length'))
        assert entry['header_sha256'] == digest
        assert entry['header_length'] == str(len(data))
        assert response.status_code == expected, entry
        return data, digest
    try:
        entry['body'] = response.json()
    except ValueError:
        entry['body'] = response.text
    assert response.status_code == expected, entry
    return entry['body']


def _source(thickness, *, catalogue=False):
    selection = '0.725 cm' if thickness == '7.25' else f'{thickness} mm'
    fields = f'thickness = {selection};'
    if catalogue:
        fields += f'\n  stock_mm = "7.25,8";\n  objective = "{OBJECTIVE}";'
    return SOURCE.read_text(encoding='utf-8').replace('thickness = 8 mm;', fields).encode('utf-8')


def _stage_headers(slot, parent, guard):
    """The M3 stage helper's guard headers plus the media type and source id (pinned by a drift test)."""
    from engineering.program import interface as api

    headers = {'Content-Type': api.REVERIE_MEDIA_TYPE, api.HEADER_SOURCE_ID: f'{slot}.mir'}
    if parent is not None:
        headers[api.HEADER_EXPECTED_PARENT] = parent
    if guard is not None:
        headers[api.HEADER_REQUIRE_REQUIREMENTS] = guard
    return headers


def _review_body(staged):
    """The M3 review helper's body with the MQ13 reviewer name (pinned by a drift test)."""
    return {'brief_sha256': staged['revision']['brief_sha256'],
            'acknowledged_fields': staged['review_fields'], 'reviewed_by': REVIEWER}


def _lock_identity(data, staged):
    """Parse the downloaded execution lock with the product loader and bind it to the staged revision."""
    from engineering.program.hashing import execution_lock_v0_2_sha256
    from engineering.program.ir import load_execution_lock_json

    lock = load_execution_lock_json(data)
    assert execution_lock_v0_2_sha256(lock) == staged['lock_sha256'], 'execution lock digest'
    assert lock.capability_id == 'wide_beam', 'execution lock capability'
    backend = getattr(lock, 'backend_lock', None)
    assert backend is not None and backend.mode == 'native' and backend.native_versions, (
        'execution lock lacks a native backend identity')
    return {'lock_sha256': staged['lock_sha256'], 'schema_version': lock.schema_version,
            'capability': f'{lock.capability_id}@{lock.capability_version}', 'backend': backend.backend,
            'adapter_version': backend.adapter_version,
            'native_versions': {item.name: item.version for item in backend.native_versions}}


def _stage_review(client, service, out, slot, record, pid, source, parent, *, guard=None, check_omission=False):
    headers = _stage_headers(slot, parent, guard)
    record.update(program_id=pid, expected_parent=parent, stage_headers=headers)
    if slot == '03-stock-repair':
        wrong_guard = _stage_headers(slot, parent, '0' * 64)
        _refuse_without_writes(client, service, record, f'/programs/{pid}/revisions', 409,
                               'requirements_changed', content=source, headers=wrong_guard)
    staged = _request(client, record, 'POST', f'/programs/{pid}/revisions', 201,
                      content=source, headers=headers)
    rev = staged['revision']
    rid = rev['revision_id']
    record.update(revision_id=rid, staged=rev)
    assert (rev['program_id'], rev['parent'], rev['state']) == (pid, parent, 'staged')
    assert rev['source_sha256'] == sha256(source).hexdigest()
    if guard is not None:
        assert rev['fixed_requirements_sha256'] == guard
        assert {'specification.stock_mm', 'specification.objective'} <= set(staged['review_fields'])
    for fmt, suffix in (('program-source', 'mir'), ('program-ir', 'ir.json'), ('execution-lock', 'lock.json')):
        data, _ = _request(client, record, 'GET', f'/revisions/{rid}/artifacts/{fmt}',
                           artifact=out / f'{slot}.{suffix}')
        if fmt == 'program-source':
            assert data == source
        elif fmt == 'execution-lock':
            record['execution_lock'] = _lock_identity(data, rev)
    review = _review_body(staged)
    record['synthetic_fixture_review'] = review
    if check_omission:
        field = 'specification.support_region'
        assert field in staged['review_fields']
        incomplete = dict(review, acknowledged_fields=[f for f in staged['review_fields'] if f != field])
        _refuse_without_writes(client, service, record, f'/revisions/{rid}/review', 422,
                               'invalid_field', json=incomplete)
        _refuse_without_writes(client, service, record, f'/revisions/{rid}/run', 409, 'not_finalized')
    reviewed = _request(client, record, 'POST', f'/revisions/{rid}/review', json=review)['revision']
    # Review finalizes the brief only. The revision row is unchanged (facade.ProgramInterface.review).
    assert reviewed == rev
    return rev


def _wait_for_settlement(client, record, rid):
    deadline = time.monotonic() + 450
    statuses = []
    record['status_polls'] = statuses
    while True:
        response = client.get(f'/engineering/v1/revisions/{rid}')
        assert response.status_code == 200, response.text
        final = response.json()['revision']
        record['last_status'] = final
        if not statuses or statuses[-1]['state'] != final['state']:
            statuses.append({'state': final['state'], 'at': _utc().isoformat()})
        if final['result_kind'] != 'pending':
            return final
        assert time.monotonic() < deadline, f'{rid} did not settle within 450 s'
        time.sleep(1)


def _assert_receipt(attempt, archived, shown, expected, case_path, protocol_digest):
    from engineering.program.adapters.wide_beam import case_sha256, load_reviewed_case

    sealed = (archived / 'sealed-input.step').read_bytes()
    assert (archived / 'candidate.step').read_bytes() == sealed
    receipt = json.loads((archived / 'receipt.json').read_bytes())
    native = json.loads((archived / 'native-outcome.json').read_bytes())
    body = dict(receipt)
    claimed = body.pop('receipt_sha256')
    canonical = json.dumps(body, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    assert sha256(canonical).hexdigest() == claimed, 'receipt body differs from its sealed digest'
    measurement = receipt['measurement']
    low, high = measurement['displacement_interval_mm']
    limit, displacement = measurement['limit_mm'], measurement['displacement_mm']
    allowance = max(0.001, 2 * abs(measurement['last_primary_change_mm']),
                    2 * abs(measurement['last_reference_change_mm']),
                    abs(displacement - measurement['reference_displacement_mm']))
    assert limit == 0.5

    def close(recorded, recomputed, tolerance):
        return math.isclose(recorded, recomputed, rel_tol=0, abs_tol=tolerance)

    assert close(measurement['signed_margin_mm'], limit - displacement, MARGIN_ABS_MM), 'signed margin'
    assert close(measurement['numerical_uncertainty_mm'], allowance, RECHECK_ABS_MM), 'allowance'
    assert close(low, displacement - allowance, RECHECK_ABS_MM) and close(
        high, displacement + allowance, RECHECK_ABS_MM), 'interval'
    assert ('pass' if high < limit else 'fail' if low > limit else 'inconclusive') == expected
    assert [len(receipt[solver]) for solver in ('primary', 'reference')] == [4, 3]
    assert native['outcome'] == receipt['status'] == measurement['status'] == expected
    assert native['attempt_id'] == attempt.attempt_id
    assert native['settings_check']['passed'] and native['dimension_check']['agrees']
    assert native['audit']['ok'] and native['audit']['artifacts_checked']
    assert receipt['geometry']['dimensions_mm'][2] == shown['measured_mm']
    assert receipt['binding']['sources_sha256'][PROTOCOL.relative_to(ROOT).as_posix()] == protocol_digest
    delivered_case = case_sha256(load_reviewed_case(case_path))
    assert (native['reviewed_case_sha256'] == receipt['binding']['case_sha256']
            == attempt.case_sha256 == delivered_case), (
        'delivered case digest differs from receipt, attempt or native outcome')
    digest = sha256(sealed).hexdigest()
    assert (native['step_sha256'] == receipt['binding']['step_sha256']
            == shown['step_sha256'] == attempt.step_sha256 == digest), (
        'sealed STEP digest differs from receipt, attempt or shown evidence')
    assert native['step_bytes'] == attempt.step_bytes == len(sealed)
    assert (native['receipt_sha256'] == receipt['receipt_sha256'] == shown['receipt_sha256']
            == attempt.grade.receipt_sha256), 'receipt digest differs from attempt grade or shown evidence'
    assert (attempt.audit.ok, attempt.audit.status, attempt.audit.step_sha256, attempt.audit.receipt_sha256) == (
        True, expected, digest, receipt['receipt_sha256'])
    assert shown['audited'] is True
    for key in ('displacement_mm', 'limit_mm', 'signed_margin_mm', 'numerical_uncertainty_mm',
                'displacement_interval_mm'):
        assert shown[key] == measurement[key], key
    return sealed, receipt['binding']['runtime']


SOLVER_BINARIES = ('/usr/bin/ccx', '/usr/lib/x86_64-linux-gnu/libgmsh.so.4.8',
                   '/usr/lib/x86_64-linux-gnu/libspooles.so.2.2')


def _debian_manifest():
    import subprocess
    return subprocess.check_output(['/usr/bin/dpkg-query', '-W', '-f=${Package}=${Version}\n'], timeout=15)


def _assert_solver_runtime(runtime, *, environ, python, installed=package_version, file_digest=_file_digest,
                           manifest=_debian_manifest):
    """The solver and runtime identity sealed in a receipt must be this container's own."""
    assert runtime['platform'] == 'linux/amd64' and runtime['python'] == python, 'solver platform or Python'
    assert runtime['python_packages'], 'solver Python packages'
    for name, expected in runtime['python_packages'].items():
        assert installed(name) == expected, f'solver package {name}'
    assert set(THREAD_PINS) <= set(runtime['threads']), 'solver thread pins'
    for name, expected in runtime['threads'].items():
        assert environ.get(name) == expected, f'solver thread pin {name}'
    assert set(runtime['binaries_sha256']) == set(SOLVER_BINARIES), 'solver binary paths'
    for path, expected in runtime['binaries_sha256'].items():
        assert file_digest(Path(path)) == expected, f'solver binary {path}'
    raw = manifest()
    assert runtime['debian_manifest_sha256'] == sha256(raw).hexdigest(), 'Debian manifest'
    packages = dict(line.split('=', 1) for line in raw.decode().splitlines())
    assert runtime['debian_packages'] and runtime['debian_packages'].items() <= packages.items(), 'Debian packages'


def _check_head(client, out, slot, record, pid, head, retained=()):
    """The current head, and every previously accepted revision still in history with available bytes."""
    rid, accepted = head
    history = _request(client, record, 'GET', f'/programs/{pid}/history')
    assert history['program_id'] == pid and history['head_revision_id'] == rid
    current, = (row for row in history['revisions'] if row['is_current'])
    assert (current['revision_id'], current['state'], current['artifacts']) == (rid, 'published', 'available')
    step, digest = _request(client, record, 'GET', f'/revisions/{rid}/artifacts/step',
                            artifact=out / f'{slot}.accepted.step')
    payload, = (item for item in current['bundle']['payloads'] if item['path'] == 'model.step')
    assert step == accepted and digest == payload['sha256']
    rows = {row['revision_id']: row for row in history['revisions']}
    for prior, prior_step in retained:
        assert prior != rid
        row = rows.get(prior)
        assert row is not None, f'prior accepted revision {prior} missing from history'
        assert (row['state'], row['artifacts'], row['is_current']) == ('published', 'available', False), (
            f'prior accepted revision {prior} not retained')
        data, digest = _request(client, record, 'GET', f'/revisions/{prior}/artifacts/step',
                                artifact=out / f'{slot}.retained-{prior}.step')
        payload, = (item for item in row['bundle']['payloads'] if item['path'] == 'model.step')
        assert data == prior_step and digest == payload['sha256'], f'prior accepted STEP {prior} changed'
    record['retained_heads'] = [prior for prior, _ in retained]
    return history


def _run_slot(client, service, out, slot, record, staged, head, thickness, verdict, accepted):
    rid = staged['revision_id']
    run = _request(client, record, 'POST', f'/revisions/{rid}/run')['revision']
    assert run['revision_id'] == rid and run['state'] == 'running'
    final = _wait_for_settlement(client, record, rid)
    evidence = _request(client, record, 'GET', f'/revisions/{rid}/evidence')
    report = evidence['wide_beam']
    attempt, = service.wide_beam.attempts_for(rid)
    record['durable_attempt'] = attempt.to_dict()
    shown, = report['attempts']
    assert shown['attempt_id'] == attempt.attempt_id
    assert attempt.program_id == final['program_id'] == staged['program_id']
    assert attempt.revision_id == shown['revision_id'] == final['revision_id'] == rid
    assert evidence['revision'] == final
    assert final['parent'] == shown['expected_parent'] == staged['parent']
    selection = report['selection']
    assert selection['brief_sha256'] == final['brief_sha256'] == staged['brief_sha256']
    assert selection['fixed_requirements_sha256'] == staged['fixed_requirements_sha256']
    assert selection['case_sha256'] == attempt.case_sha256 and selection['reviewed_by'] == REVIEWER
    assert selection['selected_mm'] == shown['selected_mm'] == float(thickness)
    if slot == '03-stock-repair':
        assert (selection['value'], selection['unit']) == ('0.725', 'cm')
        assert selection['permitted'] == {'kind': 'catalogue', 'values_mm': [7.25, 8.0]}
    assert shown['measured_mm'] == pytest.approx(float(thickness), abs=1e-6, rel=0)
    assert shown['verdict'] == verdict
    assert shown['job_id'] == attempt.job_id and attempt.job_id
    assert attempt.archive is not None and attempt.archive.manifest_sha256 == shown['archive_manifest_sha256']
    archive = service.wide_beam.archive
    assert archive.validate(attempt.archive) is None
    sealed, runtime = _assert_receipt(attempt, archive.root / attempt.archive.location, shown, verdict,
                                      out / CASE.name, _file_digest(out / PROTOCOL.name))
    _assert_solver_runtime(runtime, environ=os.environ, python=platform.python_version())
    record['solver_runtime'] = runtime
    if verdict == 'pass':
        assert (final['state'], final['result_kind'], final['reason']) == ('published', 'published', None)
        assert evidence['evidence']['verdict'] == 'verified'
        assert evidence['evidence']['step_sha256'] == shown['step_sha256']
        head = rid, sealed
        accepted.append(head)
    else:
        assert attempt.state == 'withheld'
        assert (final['state'], final['result_kind'], final['reason']) == ('failed', 'failed', f'wide_beam_{verdict}')
        _request(client, record, 'GET', f'/revisions/{rid}/artifacts/step', 404)
    _check_head(client, out, slot, record, staged['program_id'], head,
                [prior for prior in accepted if prior[0] != head[0]])
    return head, attempt


def _sqlite_value(value):
    if isinstance(value, (bytes, bytearray, memoryview)):
        return 'sha256:' + sha256(bytes(value)).hexdigest()
    return value


def _volume_files(root, *, excluded=DATABASE_FILES):
    files = {}
    for path in sorted(root.rglob('*')):
        if path.parent == root and path.name in excluded:
            continue
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            files[name] = {'symlink': os.readlink(path)}
        elif path.is_dir():
            files[name] = {'directory': True}
        elif path.is_file():
            files[name] = {'bytes': path.stat().st_size, 'sha256': _file_digest(path)}
        else:
            files[name] = {'special': True}
    return files


def _durable_work(service):
    """Every table and schema object in the store, and every file on the volume (archive, work,
    bundles and blobs) apart from the SQLite files themselves."""
    store = service.store
    with store.transaction() as db:
        schema = [list(row) for row in db.execute(
            'SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name')]
        tables = {}
        for kind, name, _, _ in schema:
            if kind != 'table':
                continue
            cursor = db.execute('SELECT * FROM "{}"'.format(name.replace('"', '""')))
            columns = [column[0] for column in cursor.description]
            rows = [{column: _sqlite_value(value) for column, value in zip(columns, row)} for row in cursor]
            tables[name] = sorted(rows, key=lambda row: json.dumps(row, sort_keys=True, default=str))
    root = Path(store.root)
    scratch = root.parent / 'scratch'
    assert not scratch.is_symlink(), 'scratch root is a symlink'
    return {'schema': schema, 'tables': tables, 'files': _volume_files(root),
            'scratch': _volume_files(scratch, excluded=()) if scratch.is_dir() else None}


def _without_process_owner(state):
    tables = dict(state['tables'])
    tables['metadata'] = [row for row in tables.get('metadata', [])
                          if not PROCESS_METADATA.match(str(row.get('key')))]
    return dict(state, tables=tables)


def _assert_durable_work(before, after, *, restart=False):
    if restart:
        before, after = _without_process_owner(before), _without_process_owner(after)
    assert before['scratch'] == after['scratch'], 'scratch files changed'
    assert before['schema'] == after['schema'], 'database schema changed'
    changed = sorted(table for table in before['tables'].keys() | after['tables'].keys()
                     if before['tables'].get(table) != after['tables'].get(table))
    assert not changed, f'durable rows changed in {changed}'
    files = sorted(name for name in before['files'].keys() | after['files'].keys()
                   if before['files'].get(name) != after['files'].get(name))
    assert not files, f'durable files changed: {files}'


def _refuse_without_writes(client, service, record, path, expected, code, **kwargs):
    state = record.setdefault('refusals', {})[code] = {'before': _durable_work(service)}
    try:
        refusal = _request(client, record, 'POST', path, expected, **kwargs)
    finally:
        state['after'] = _durable_work(service)
    assert refusal['code'] == code
    _assert_durable_work(state['before'], state['after'])
    return refusal


def _assert_retained_evidence(before, after):
    assert isinstance(before['wide_beam'], dict)
    assert 'wide_beam' in after, 'wide_beam evidence unreadable after rollback'
    assert after == before, 'retained evidence changed across rollback'


def _repair_source(record, guard, *, tested, accepted_mm):
    from frontend.wide_beam_workspace import approve_proposal, rank_stock

    stock = [{'value': '0.725', 'unit': 'cm'}, {'value': '8', 'unit': 'mm'}]
    ranking = rank_stock(stock, requirements_sha256=guard, tested=tested, accepted_thickness_mm=accepted_mm)
    proposal = ranking.proposal
    assert proposal is not None and proposal.basis == 'estimate'
    approval = approve_proposal(ranking, proposal.proposal_id, reviewer=REVIEWER, acknowledged=True)
    record['stock_proposal'] = {'authorized': stock, 'tested': ranking.tested, 'basis': proposal.basis,
                                'volume_mm3': proposal.option.volume_mm3,
                                'volume_saving_mm3': proposal.volume_saving_mm3, 'approval': asdict(approval)}
    assert approval.thickness_mm == '7.25'
    assert (proposal.option.volume_mm3, proposal.volume_saving_mm3) == (14500, 1500)
    return _source(approval.thickness_mm, catalogue=True)


@pytest.mark.skipif(os.environ.get('MIRUM_MQ13_NATIVE') != '1', reason='set MIRUM_MQ13_NATIVE=1 to run MQ13')
def test_mq13_native_http_trace(monkeypatch, caplog):
    mount = Path(os.environ.get('MIRUM_MQ13_OUTPUT', ''))
    _preflight(mount)
    out = _new_output(mount)
    print(f'MQ13 evidence: {out}', flush=True)
    records = {slot: {'status': 'planned', 'expected_thickness_mm': float(mm), 'expected_verdict': verdict}
               for slot, mm, verdict in SLOTS}
    records[ROLLBACK] = {'status': 'planned'}
    for slot, record in records.items():
        record['planned_at'] = _utc().isoformat()
        _write_json(out / f'{slot}.json', record)
    run = {'kind': 'fresh native CAD and solver HTTP trace with synthetic fixture review',
           'started_at': _utc().isoformat(), 'platform': platform.platform(),
           'python': platform.python_version(), 'status': 'running'}
    caplog.set_level('INFO', logger=RESOURCE_LOG)
    attempts = []
    with tempfile.TemporaryDirectory(prefix='mq13-', dir='/tmp') as directory:
        root = Path(directory)
        archive_root = root / 'engineering/wide-beam-study/archive'
        with _run_record(out, run, records, archive_root, attempts, caplog):
            from engineering.program.adapters.wide_beam import case_sha256, load_reviewed_case

            metadata = json.loads(Path('/provenance/launch.json').read_bytes())
            commit_body = Path('/provenance/base.commit').read_bytes()
            provenance = _provenance(metadata, commit_body, platform.node(), ROOT, sys.orig_argv)
            files = provenance.pop('source_files')
            _write_json(out / 'source-manifest.json', files)
            run.update(provenance)
            run['harness_sha256'] = files[Path(__file__).relative_to(ROOT).as_posix()]['sha256']
            shutil.copyfile(CASE, out / CASE.name)
            shutil.copyfile(PROTOCOL, out / PROTOCOL.name)
            run['case_sha256'] = case_sha256(load_reviewed_case(out / CASE.name))
            assert run['case_sha256'] == case_sha256(load_reviewed_case()), 'effective reviewed case'
            # Keep the rollback evidence slot open across the first runtime's shutdown.
            with ExitStack() as rollback:
                _run_trace(root, monkeypatch, out, records, run, archive_root, attempts, rollback)
            assert len(attempts) == len(SLOTS) and all(row['status'] == 'passed' for row in records.values())
            _record_handoff_identity(run, records)
            for path in (CASE, PROTOCOL):
                assert _file_digest(out / path.name) == files[path.relative_to(ROOT).as_posix()]['sha256']


def _record_handoff_identity(run, records):
    """One execution lock and one solver runtime across the trace, recorded in run.json."""
    locks = {slot: row['execution_lock'] for slot, row in records.items()}
    runtimes = [records[slot]['solver_runtime'] for slot, _, _ in SLOTS]
    run['execution_locks'] = {slot: lock['lock_sha256'] for slot, lock in locks.items()}
    run['execution_lock'] = next(iter(locks.values()))
    run['solver_runtime'] = runtimes[0]
    assert all(lock == run['execution_lock'] for lock in locks.values()), 'execution locks differ between slots'
    assert all(runtime == runtimes[0] for runtime in runtimes), 'solver runtime differs between slots'


def _run_trace(tmp_path, monkeypatch, out, records, run, archive_root, attempts, rollback):
    from engineering.program.wide_beam_attempts import DirectoryArchive

    with _product_app(tmp_path, monkeypatch, enabled=True) as (client, service):
        pid = _request(client, run, 'POST', '/programs', 201)['program_id']
        run['program_id'] = pid
        empty = _request(client, run, 'GET', f'/programs/{pid}/history')
        assert empty['head_revision_id'] is None and empty['revisions'] == []
        head, fixed, accepted = None, None, []
        for slot, mm, verdict in SLOTS:
            with _evidence_slot(out, slot, records[slot]) as record:
                guard = None
                source = _source(mm)
                if slot == '03-stock-repair':
                    guard = fixed
                    tested = [({'value': str(a.selected_mm), 'unit': 'mm'}, a.grade.status) for a in attempts]
                    source = _repair_source(record, guard, tested=tested, accepted_mm=attempts[0].selected_mm)
                rev = _stage_review(client, service, out, slot, record, pid, source, head[0] if head else None,
                                    guard=guard, check_omission=head is None)
                if fixed is None:
                    fixed = rev['fixed_requirements_sha256']
                assert rev['fixed_requirements_sha256'] == fixed
                head, attempt = _run_slot(client, service, out, slot, record, rev, head, mm, verdict, accepted)
                assert all(attempt.job_id != previous.job_id for previous in attempts)
                assert all(attempt.step_sha256 != previous.step_sha256 for previous in attempts)
                assert all(attempt.grade.receipt_sha256 != previous.grade.receipt_sha256 for previous in attempts)
                attempts.append(attempt)
        record = rollback.enter_context(_evidence_slot(out, ROLLBACK, records[ROLLBACK]))
        staged = _stage_review(client, service, out, ROLLBACK, record, pid, _source('8', catalogue=True),
                               head[0], guard=fixed)
        pending = staged['revision_id']
        record['before'] = before = _durable_work(service)
        assert {row['id'] for row in before['tables']['jobs']} == {a.job_id for a in attempts}
        assert {row['id'] for row in before['tables']['wide_beam_attempts']} == {a.attempt_id for a in attempts}
        record['journal_before'] = _request(client, record, 'GET', f'/programs/{pid}/journal')
        record['evidence_before'] = _request(client, record, 'GET', f'/revisions/{head[0]}/evidence')

    with _product_app(tmp_path, monkeypatch, enabled=False) as (client, service):
        record['after_restart'] = _durable_work(service)
        _assert_durable_work(before, record['after_restart'], restart=True)
        refusal = _refuse_without_writes(client, service, record, f'/revisions/{pending}/run', 503, 'runtime_missing')
        assert (refusal['kind'], refusal['code'], refusal['changed']) == (
            'unavailable', 'runtime_missing', 'nothing_written')
        assert _request(client, record, 'GET', f'/revisions/{pending}')['revision'] == staged
        _request(client, record, 'GET', f'/revisions/{pending}/artifacts/step', 404)
        _check_head(client, out, ROLLBACK, record, pid, head, [prior for prior in accepted if prior[0] != head[0]])
        record['after'] = _durable_work(service)
        record['journal_after'] = _request(client, record, 'GET', f'/programs/{pid}/journal')
        _assert_durable_work(before, record['after'], restart=True)
        assert record['journal_after'] == record['journal_before']
        record['evidence_after'] = saved = _request(client, record, 'GET', f'/revisions/{head[0]}/evidence')
        _assert_retained_evidence(record['evidence_before'], saved)
        assert saved['evidence']['step_sha256'] == sha256(head[1]).hexdigest()
        archive = DirectoryArchive(archive_root)
        record['retained_archives'] = [asdict(a.archive) for a in attempts]
        assert all(archive.validate(a.archive) is None for a in attempts)


def test_mq13_retains_slot_and_sealed_archive_on_assertion(tmp_path):
    from engineering.program.wide_beam_attempts import DirectoryArchive

    mount = tmp_path / 'host-mount'
    mount.mkdir()
    archive = DirectoryArchive(tmp_path / 'private')
    source = tmp_path / 'score'
    source.mkdir()
    (source / 'sealed-input.step').write_bytes(b'synthetic archive export fixture')
    identity = archive.seal('a' * 32, source)
    out = _new_output(mount)
    record = {'status': 'planned'}

    with pytest.raises(AssertionError, match='qualification check'):
        try:
            with _evidence_slot(out, '01-baseline', record) as slot:
                slot['revision_id'] = 'b' * 32
                raise AssertionError('qualification check')
        finally:
            _export_archives(archive.root, out / 'sealed-archives', {identity.location: identity})

    saved = json.loads((out / '01-baseline.json').read_bytes())
    assert saved['status'] == 'failed'
    assert saved['revision_id'] == 'b' * 32
    assert saved['error'] == 'AssertionError: qualification check'
    assert datetime.fromisoformat(saved['finished_at']).tzinfo == timezone.utc
    exported = DirectoryArchive(out / 'sealed-archives')
    assert exported.locations() == ['a' * 32]
    assert exported.validate(identity) is None
    with pytest.raises(ValueError, match='empty'):
        _new_output(mount)


def test_mq13_stock_source_keeps_the_fixed_requirements(monkeypatch):
    from engineering.language.semantic import compile_source

    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1')
    initial = compile_source(_source('8')).brief_content
    record = {}
    tested = [({'value': '8', 'unit': 'mm'}, 'pass'), ({'value': '6', 'unit': 'mm'}, 'fail')]
    source = _repair_source(record, initial.fixed_requirements_sha256, tested=tested, accepted_mm=8)
    repair = compile_source(source).brief_content
    assert b'thickness = 0.725 cm;' in source
    assert repair.specification.thickness_mm == 7.25
    assert repair.specification.values_mm == [7.25, 8.0]
    assert repair.specification.objective == OBJECTIVE
    assert {'specification.stock_mm', 'specification.objective'} <= set(repair.review_fields)
    assert repair.fixed_requirements_sha256 == initial.fixed_requirements_sha256
    assert repair.brief_sha256 != initial.brief_sha256


@pytest.mark.parametrize('trace_fails, payload', [(True, '{'), (False, '{'), (False, None)])
def test_mq13_finalizes_after_bad_resource_evidence(tmp_path, caplog, trace_fails, payload):
    import logging
    from engineering.program.wide_beam_attempts import DirectoryArchive

    archive = DirectoryArchive(tmp_path / 'private')
    source = tmp_path / 'score'
    source.mkdir()
    (source / 'sealed-input.step').write_bytes(b'synthetic STEP')
    identity = archive.seal('a' * 32, source)
    attempts = [SimpleNamespace(attempt_id='a' * 32, revision_id='b' * 32, archive=identity)]
    caplog.set_level(logging.INFO, logger=RESOURCE_LOG)
    run = {'status': 'running'}
    expected = 'qualification check' if trace_fails else 'resource'
    with pytest.raises(AssertionError, match=expected):
        with _run_record(tmp_path, run, {'01-baseline': {'status': 'failed' if trace_fails else 'passed'}},
                         archive.root, attempts, caplog):
            if payload is not None:
                logging.getLogger(RESOURCE_LOG).info('wide_beam_resources %s', payload)
            if trace_fails:
                raise AssertionError('qualification check')

    saved = json.loads((tmp_path / 'run.json').read_bytes())
    assert saved['status'] == 'failed' and saved['finished_at']
    assert saved['resource_errors'] and saved['exported_archives'] == [identity.location]
    assert saved['archive_exports'][identity.location]['status'] == 'validated'
    assert expected in saved['error']


@pytest.mark.parametrize('trace_fails', [False, True])
def test_mq13_archive_failure_is_recorded_with_valid_resources(tmp_path, caplog, trace_fails):
    import logging
    from engineering.program.wide_beam_attempts import DirectoryArchive

    archive = DirectoryArchive(tmp_path / 'private')
    source = tmp_path / 'score'
    source.mkdir()
    (source / 'sealed-input.step').write_bytes(b'synthetic STEP')
    a, b, c = (letter * 32 for letter in 'abc')
    attempts = [SimpleNamespace(attempt_id=location, revision_id='d' * 32,
                                archive=archive.seal(location, source)) for location in (a, b, c)]
    (archive.root / b / 'sealed-input.step').write_bytes(b'synthetic STOP')
    caplog.set_level(logging.INFO, logger=RESOURCE_LOG)
    expected = 'trace failed first' if trace_fails else 'archive exports differ'
    with pytest.raises(AssertionError, match=expected):
        with _run_record(tmp_path, {'status': 'running'}, {}, archive.root, attempts, caplog):
            for attempt in attempts:
                logging.getLogger(RESOURCE_LOG).info('wide_beam_resources %s', json.dumps(
                    {'attempt_id': attempt.attempt_id, 'revision_id': attempt.revision_id, 'stages': [{'stage': 'test'}]}))
            if trace_fails:
                raise AssertionError('trace failed first')

    saved = json.loads((tmp_path / 'run.json').read_bytes())
    assert saved['status'] == 'failed' and expected in saved['error']
    assert saved['resource_errors'] == [] and len(saved['resources']) == 3
    assert saved['archive_exports'][b]['status'] == 'invalid'
    assert saved['exported_archives'] == [a, c]


@pytest.mark.parametrize('operation', ['copy', 'rename'])
def test_mq13_archive_export_continues_and_validates_each_copy(tmp_path, monkeypatch, operation):
    from engineering.program.wide_beam_attempts import DirectoryArchive

    archive = DirectoryArchive(tmp_path / 'private')
    target = tmp_path / 'sealed-archives'
    source = tmp_path / 'score'
    source.mkdir()
    (source / 'sealed-input.step').write_bytes(b'synthetic STEP')
    a, b, c, d, e = (character * 32 for character in 'abcde')
    identities = {location: archive.seal(location, source) for location in (a, b, c, d)}
    (archive.root / c / 'sealed-input.step').write_bytes(b'synthetic STOP')
    (archive.root / e).mkdir()

    if operation == 'copy':
        copytree = shutil.copytree

        def interrupted(src, dst, **kwargs):
            if src.name == b:
                dst.mkdir()
                raise OSError('copy failed')
            return copytree(src, dst, **kwargs)

        monkeypatch.setattr(shutil, 'copytree', interrupted)
    else:
        rename = Path.rename

        def interrupted(src, dst):
            if dst.name == b:
                raise OSError('rename failed')
            return rename(src, dst)

        monkeypatch.setattr(Path, 'rename', interrupted)
    exports = _export_archives(archive.root, target, identities)
    assert {key: item['status'] for key, item in exports.items()} == {
        a: 'validated', b: 'incomplete', c: 'invalid', d: 'validated', e: 'incomplete',
    }
    assert exports[b]['path'] == f'.partial/{b}'
    assert exports[b]['error'] == f'OSError: {operation} failed'
    assert DirectoryArchive(target).validate(identities[d]) is None


STORE_TABLES = (
    'programs', 'program_revisions', 'program_journal', 'program_evidence', 'drafts', 'draft_owners',
    'briefs', 'jobs', 'publications', 'retention', 'wide_beam_selections', 'wide_beam_attempts',
    'wide_beam_attempt_journal', 'metadata', 'proposals', 'audits', 'generator_spend', 'ai_client_requests',
)


@contextmanager
def _synthetic_volume(tmp_path):
    import sqlite3

    volume = tmp_path / 'engineering'
    (volume / 'wide-beam-study/archive').mkdir(parents=True)
    (volume / 'wide-beam-study/work').mkdir()
    db = sqlite3.connect(volume / 'engineering.sqlite3')
    db.row_factory = sqlite3.Row
    try:
        for name in STORE_TABLES:
            db.execute(f'CREATE TABLE {name} (id TEXT PRIMARY KEY, key TEXT, state TEXT, payload BLOB)')
            db.execute(f"INSERT INTO {name} VALUES ('same-id', 'same-key', 'original', x'00ff')")
        db.commit()
        yield volume, db, SimpleNamespace(store=SimpleNamespace(root=volume, transaction=lambda: db))
    finally:
        db.close()


@pytest.mark.parametrize('change', ['program_revisions', 'jobs', 'wide_beam_attempts', 'metadata',
                                    'generator_spend', 'ai_client_requests', 'schema', 'archive', 'work'])
def test_mq13_refusal_detects_any_table_schema_or_volume_write(tmp_path, monkeypatch, change):
    with _synthetic_volume(tmp_path) as (volume, db, service):
        def request(*args, **kwargs):
            if change == 'schema':
                db.execute('CREATE TABLE unexpected (id TEXT)')
            elif change == 'archive':
                (volume / 'wide-beam-study/archive' / ('a' * 32)).mkdir()
            elif change == 'work':
                (volume / 'wide-beam-study/work/partial.inp').write_bytes(b'synthetic scratch')
            else:
                db.execute(f"UPDATE {change} SET state = 'mutated'")
            db.commit()
            return {'code': 'invalid_field'}

        monkeypatch.setitem(globals(), '_request', request)
        record = {}
        expected = {'schema': 'schema', 'archive': 'files', 'work': 'files'}.get(change, change)
        with pytest.raises(AssertionError, match=expected):
            _refuse_without_writes(None, service, record, '/synthetic', 422, 'invalid_field')
        state = record['refusals']['invalid_field']
        json.dumps(state, allow_nan=False)
        if change in STORE_TABLES:
            assert state['before']['tables'][change][0]['state'] == 'original'
            assert state['after']['tables'][change][0]['state'] == 'mutated'
            assert state['before']['tables'][change][0]['payload'] == 'sha256:' + sha256(b'\x00\xff').hexdigest()


def test_mq13_refusal_detects_scratch_even_with_database_filename(tmp_path):
    scratch = tmp_path / 'scratch'
    scratch.mkdir()
    with _synthetic_volume(tmp_path) as (_, _, service):
        before = _durable_work(service)
        (scratch / 'engineering.sqlite3').write_bytes(b'unexpected')
        with pytest.raises(AssertionError, match='scratch'):
            _assert_durable_work(before, _durable_work(service), restart=True)


def test_mq13_restart_ignores_only_sqlite_files_and_process_owner(tmp_path):
    from engineering.store import SQLiteStore

    assert DATABASE_FILES == SQLiteStore.DATABASE_FILES
    with _synthetic_volume(tmp_path) as (volume, db, service):
        db.execute("INSERT INTO metadata VALUES ('process_owner', 'process_owner', 'old', NULL)")
        db.commit()
        before = _durable_work(service)
        assert 'engineering.sqlite3' not in before['files'] and 'wide-beam-study/work' in before['files']
        db.execute("UPDATE metadata SET state = 'new' WHERE key = 'process_owner'")
        db.execute("INSERT INTO metadata VALUES ('unverified', 'unverified_owner:old', 'old', NULL)")
        db.commit()
        (volume / 'owner.lock').write_bytes(b'')
        after = _durable_work(service)
        _assert_durable_work(before, after, restart=True)
        with pytest.raises(AssertionError, match='metadata'):
            _assert_durable_work(before, after)
        db.execute("UPDATE metadata SET state = 'changed' WHERE key = 'same-key'")
        db.commit()
        with pytest.raises(AssertionError, match='metadata'):
            _assert_durable_work(before, _durable_work(service), restart=True)


def _fails(message):
    """Expect exactly this assertion message, not merely some AssertionError from an earlier check."""
    return pytest.raises(AssertionError, match=rf'^{re.escape(message)}(\n|$)')


@pytest.mark.parametrize('change', ['extension', 'geometry', 'revision'])
def test_mq13_rollback_requires_unchanged_readable_evidence(change):
    before = {'revision': {'revision_id': 'same', 'state': 'published'},
              'evidence': {'step_sha256': 'same', 'verdict': 'verified'}, 'wide_beam': {'attempts': []}}
    after = {key: dict(value) for key, value in before.items()}
    _assert_retained_evidence(before, after)
    if change == 'extension':
        del after['wide_beam']
    elif change == 'geometry':
        after['evidence']['verdict'] = 'changed'
    else:
        after['revision']['state'] = 'failed'
    with _fails('wide_beam evidence unreadable after rollback' if change == 'extension'
                else 'retained evidence changed across rollback'):
        _assert_retained_evidence(before, after)


def _solver_runtime():
    return {'platform': 'linux/amd64', 'python': '3.10.22', 'python_packages': {'numpy': '2.2.6'},
            'threads': {name: '1' for name in THREAD_PINS}, 'binaries_sha256': dict.fromkeys(SOLVER_BINARIES, 'b' * 64),
            'debian_packages': {'calculix-ccx': '2.20-1'},
            'debian_manifest_sha256': sha256(b'calculix-ccx=2.20-1\n').hexdigest()}


def _receipt_fixture(tmp_path, **changes):
    """A sealed synthetic receipt whose digest is the Appendix B canonical digest of its body."""
    from engineering.program.adapters.wide_beam import case_sha256

    sealed = b'synthetic STEP'
    digest = sha256(sealed).hexdigest()
    case_path = tmp_path / 'case.json'
    _write_json(case_path, {'case_id': 'delivered'})
    case_digest = case_sha256(json.loads(case_path.read_bytes()))
    protocol_digest = 'e' * 64
    measurement = {'displacement_mm': 0.25, 'reference_displacement_mm': 0.25, 'limit_mm': 0.5,
                   'signed_margin_mm': 0.25, 'numerical_uncertainty_mm': 0.001,
                   'displacement_interval_mm': [0.249, 0.251],
                   'last_primary_change_mm': 0, 'last_reference_change_mm': 0, 'status': 'pass'}
    for key, offset in changes.items():
        if key in ('low', 'high'):
            measurement['displacement_interval_mm'][key == 'high'] += offset
        else:
            measurement[key] += offset
    receipt = {'measurement': measurement, 'status': 'pass',
               'primary': [None] * 4, 'reference': [None] * 3, 'geometry': {'dimensions_mm': [100, 20, 8]},
               'binding': {'sources_sha256': {PROTOCOL.relative_to(ROOT).as_posix(): protocol_digest},
                           'case_sha256': case_digest, 'step_sha256': digest, 'runtime': _solver_runtime()}}
    receipt_digest = sha256(json.dumps(receipt, sort_keys=True, separators=(',', ':'),
                                       allow_nan=False).encode()).hexdigest()
    receipt['receipt_sha256'] = receipt_digest
    native = {'outcome': 'pass', 'attempt_id': 'a' * 32, 'settings_check': {'passed': True},
              'dimension_check': {'agrees': True}, 'audit': {'ok': True, 'artifacts_checked': True},
              'reviewed_case_sha256': case_digest, 'step_sha256': digest, 'step_bytes': len(sealed),
              'receipt_sha256': receipt_digest}
    attempt = SimpleNamespace(attempt_id=native['attempt_id'], step_bytes=len(sealed), case_sha256=case_digest,
                              step_sha256=digest, grade=SimpleNamespace(receipt_sha256=receipt_digest),
                              audit=SimpleNamespace(ok=True, status='pass', step_sha256=digest,
                                                    receipt_sha256=receipt_digest))
    shown = dict(measurement, measured_mm=8, step_sha256=digest, receipt_sha256=receipt_digest, audited=True)
    for name in ('sealed-input.step', 'candidate.step'):
        (tmp_path / name).write_bytes(sealed)
    _write_json(tmp_path / 'receipt.json', receipt)
    _write_json(tmp_path / 'native-outcome.json', native)
    return attempt, shown, case_path, protocol_digest, sealed


@pytest.mark.parametrize('change', ['step', 'receipt', 'case', 'body'])
def test_mq13_receipt_binds_attempt_and_delivered_case(tmp_path, change):
    attempt, shown, case_path, protocol_digest, sealed = _receipt_fixture(tmp_path)
    assert _assert_receipt(attempt, tmp_path, shown, 'pass', case_path, protocol_digest) == (
        sealed, _solver_runtime())
    if change == 'step':
        attempt.step_sha256 = '1' * 64
    elif change == 'receipt':
        attempt.grade.receipt_sha256 = '2' * 64
    elif change == 'case':
        _write_json(case_path, {'case_id': 'substituted'})
    else:
        # Sealed one way, body altered afterwards: every copy of the digest still agrees.
        receipt = json.loads((tmp_path / 'receipt.json').read_bytes())
        receipt['primary'][0] = {'mean_tip_displacement_mm': 0.1}
        _write_json(tmp_path / 'receipt.json', receipt)
    with _fails({'step': 'sealed STEP digest differs from receipt, attempt or shown evidence',
                 'receipt': 'receipt digest differs from attempt grade or shown evidence',
                 'case': 'delivered case digest differs from receipt, attempt or native outcome',
                 'body': 'receipt body differs from its sealed digest'}[change]):
        _assert_receipt(attempt, tmp_path, shown, 'pass', case_path, protocol_digest)


@pytest.mark.parametrize('field, offset, accepted', [
    ('signed_margin_mm', 5e-11, True), ('signed_margin_mm', 5e-10, False),
    ('numerical_uncertainty_mm', 5e-12, True), ('numerical_uncertainty_mm', 5e-11, False),
    ('low', -5e-12, True), ('high', 5e-11, False),
])
def test_mq13_receipt_uses_appendix_b_tolerances(tmp_path, field, offset, accepted):
    attempt, shown, case_path, protocol_digest, _ = _receipt_fixture(tmp_path, **{field: offset})
    if accepted:
        _assert_receipt(attempt, tmp_path, shown, 'pass', case_path, protocol_digest)
    else:
        with pytest.raises(AssertionError, match='margin|allowance|interval'):
            _assert_receipt(attempt, tmp_path, shown, 'pass', case_path, protocol_digest)


def test_mq13_rejects_resealed_debian_manifest():
    runtime = _solver_runtime()
    runtime['debian_manifest_sha256'] = 'e' * 64
    with pytest.raises(AssertionError, match='Debian manifest'):
        _assert_solver_runtime(runtime, environ=runtime['threads'], python=runtime['python'],
                               installed=runtime['python_packages'].__getitem__, file_digest=lambda path: 'b' * 64)


def test_mq13_rejects_unregistered_binary_before_opening_it():
    runtime = _solver_runtime()
    runtime['binaries_sha256']['/dev/zero'] = 'b' * 64

    def checked(path):
        assert str(path) != '/dev/zero', 'untrusted path reached reader'
        return 'b' * 64

    with pytest.raises(AssertionError, match='solver binary paths'):
        _assert_solver_runtime(runtime, environ=runtime['threads'], python=runtime['python'],
                               installed=runtime['python_packages'].__getitem__, file_digest=checked)


@pytest.mark.parametrize('change', ['python', 'package', 'thread', 'binary', 'missing_pin'])
def test_mq13_solver_runtime_must_be_this_container(change):
    runtime, environ = _solver_runtime(), {name: '1' for name in THREAD_PINS}
    installed, binaries = {'numpy': '2.2.6'}, dict(runtime['binaries_sha256'])
    options = dict(environ=environ, python='3.10.22', installed=installed.__getitem__,
                   file_digest=lambda path: binaries[path.as_posix()], manifest=lambda: b'calculix-ccx=2.20-1\n')
    _assert_solver_runtime(runtime, **options)
    if change == 'python':
        options['python'] = '3.12.1'
    elif change == 'package':
        installed['numpy'] = '2.3.0'
    elif change == 'thread':
        environ['OMP_NUM_THREADS'] = '4'
    elif change == 'binary':
        binaries['/usr/bin/ccx'] = 'c' * 64
    else:
        del runtime['threads']['CCX_NPROC_RESULTS']
    with _fails({'python': 'solver platform or Python', 'package': 'solver package numpy',
                 'thread': 'solver thread pin OMP_NUM_THREADS', 'binary': 'solver binary /usr/bin/ccx',
                 'missing_pin': 'solver thread pins'}[change]):
        _assert_solver_runtime(runtime, **options)


@pytest.mark.parametrize('change', [None, 'lock', 'runtime'])
def test_mq13_run_records_one_lock_and_solver_runtime(change):
    lock = {'lock_sha256': 'f' * 64, 'native_versions': {'cadquery': '2.6.1'}}
    records = {slot: {'execution_lock': dict(lock), 'solver_runtime': _solver_runtime()} for slot, _, _ in SLOTS}
    records[ROLLBACK] = {'execution_lock': dict(lock)}
    if change == 'lock':
        records[ROLLBACK]['execution_lock']['lock_sha256'] = '0' * 64
    elif change == 'runtime':
        records['04-borderline']['solver_runtime']['python'] = '3.12.1'
    run = {}
    if change is None:
        _record_handoff_identity(run, records)
        assert run['execution_lock'] == lock and run['solver_runtime'] == _solver_runtime()
        assert set(run['execution_locks']) == set(records)
    else:
        with _fails({'lock': 'execution locks differ between slots',
                     'runtime': 'solver runtime differs between slots'}[change]):
            _record_handoff_identity(run, records)


def test_mq13_execution_lock_is_parsed_and_bound(monkeypatch):
    from engineering.language.semantic import compile_source
    from engineering.program.hashing import canonical_json, execution_lock_v0_2_sha256
    from engineering.program.ir import execution_lock_v0_2
    from engineering.program.kernel import NativeVersion, ProbeResult, backend_lock, make_description

    monkeypatch.setenv('MIRUM_WIDE_BEAM_STUDY', '1')
    ir = compile_source(_source('8')).ir
    description = make_description('occt', mode='native', adapter_version='adapter_1')
    probe = ProbeResult(backend='occt', mode='native', available=True,
                        native_versions=(NativeVersion(name='cadquery', version='2.6.1'),))
    lock = execution_lock_v0_2(ir, backend_lock(description, probe))
    data = canonical_json(lock).encode()
    staged = {'lock_sha256': execution_lock_v0_2_sha256(lock)}
    identity = _lock_identity(data, staged)
    assert identity['capability'].startswith('wide_beam@') and identity['native_versions'] == {'cadquery': '2.6.1'}
    assert identity['backend'] == 'occt' and identity['lock_sha256'] == staged['lock_sha256']
    with pytest.raises(AssertionError, match='digest'):
        _lock_identity(data, {'lock_sha256': '0' * 64})
    altered = json.loads(data)
    altered['backend_lock']['native_versions'][0]['version'] = '9.9.9'
    with pytest.raises(AssertionError, match='digest'):
        _lock_identity(json.dumps(altered).encode(), staged)


@pytest.mark.parametrize('change', ['checkout', 'output', 'network', 'scratch', 'root', 'submount',
                                    'host_bind', 'docker_socket', 'read_only_extra', 'dev_bind', 'sys_rw'])
def test_mq13_isolation_requires_effective_mounts_and_loopback(change):
    flags = {'/': ('ro', 'overlay'), '/workspace': ('ro', 'ext4'),
             '/results': ('rw', 'ext4'), '/tmp': ('rw', 'tmpfs'),
             '/provenance': ('ro', 'ext4'),
             # Docker defaults are accepted.
             '/proc': ('rw', 'proc'), '/proc/kcore': ('rw', 'tmpfs'), '/dev': ('rw', 'tmpfs'),
             '/dev/shm': ('rw', 'tmpfs'), '/sys': ('ro', 'sysfs'), '/sys/fs/cgroup': ('ro', 'cgroup2'),
             '/etc/hosts': ('rw', 'ext4'), '/etc/hostname': ('rw', 'ext4'), '/etc/resolv.conf': ('rw', 'ext4')}
    devices = {'lo'}
    _assert_isolation(flags, devices)
    if change == 'network':
        devices.add('eth0')
    elif change == 'scratch':
        flags['/tmp'] = ('rw', 'ext4')
    elif change == 'submount':
        flags['/workspace/backend'] = ('rw', 'ext4')
    elif change == 'host_bind':
        flags['/host'] = ('rw', 'ext4')
    elif change == 'dev_bind':
        flags['/dev/extra'] = ('rw', 'ext4')
    elif change == 'sys_rw':
        flags['/sys'] = ('rw', 'sysfs')
    elif change == 'docker_socket':
        flags['/var/run/docker.sock'] = ('rw', 'tmpfs')
    elif change == 'read_only_extra':
        flags['/etc/ssh'] = ('ro', 'ext4')
    else:
        path = {'checkout': '/workspace', 'output': '/results', 'root': '/'}[change]
        flags[path] = ('rw' if change != 'output' else 'ro', 'ext4')
    with _fails({'checkout': 'MQ13 requires /workspace mounted ro', 'output': 'MQ13 requires /results mounted rw',
                 'root': 'MQ13 requires / mounted ro', 'network': 'MQ13 requires loopback-only networking',
                 'scratch': 'MQ13 requires disposable tmpfs scratch',
                 'submount': 'nested mount under /workspace', 'host_bind': 'unexpected mount /host',
                 'docker_socket': 'unexpected mount /var/run/docker.sock',
                 'read_only_extra': 'unexpected mount /etc/ssh', 'dev_bind': 'unexpected mount /dev/extra',
                 'sys_rw': 'unexpected mount /sys'}[change]):
        _assert_isolation(flags, devices)


@pytest.mark.parametrize('change', ['bounding', 'effective', 'ambient', 'missing', 'new_privileges'])
def test_mq13_preflight_requires_dropped_capabilities_and_no_new_privileges(change):
    fields = {'Name': 'python', 'NoNewPrivs': '1', 'CapInh': '0' * 16, 'CapPrm': '0' * 16,
              'CapEff': '0' * 16, 'CapBnd': '0' * 16, 'CapAmb': '0' * 16}

    def status():
        return ''.join(f'{key}:\t{value}\n' for key, value in fields.items())

    _assert_privileges(status())
    if change == 'bounding':
        fields['CapBnd'] = '00000000a80425fb'  # Docker's default bounding set
    elif change == 'effective':
        fields['CapEff'] = '0000000000000400'
    elif change == 'ambient':
        fields['CapAmb'] = '0000000000000001'
    elif change == 'missing':
        del fields['CapBnd']
    else:
        fields['NoNewPrivs'] = '0'
    with _fails({'bounding': 'MQ13 requires every capability dropped (CapBnd)',
                 'effective': 'MQ13 requires every capability dropped (CapEff)',
                 'ambient': 'MQ13 requires every capability dropped (CapAmb)',
                 'missing': 'MQ13 requires every capability dropped (CapBnd)',
                 'new_privileges': 'MQ13 requires no-new-privileges'}[change]):
        _assert_privileges(status())


def test_mq13_runtime_paths_read_the_scratch_root_the_product_holds(tmp_path, monkeypatch):
    import sqlite3

    volume, scratch = tmp_path / 'engineering', tmp_path / 'scratch'
    volume.mkdir()
    scratch.mkdir()
    volume, scratch = volume.resolve(), scratch.resolve()
    monkeypatch.setenv('MIRUM_WORK_DIR', str(scratch))
    monkeypatch.setattr(tempfile, 'tempdir', str(scratch))
    monkeypatch.setitem(sys.modules, 'compiler', SimpleNamespace(_WORK_DIR=scratch))
    with sqlite3.connect(volume / 'engineering.sqlite3') as db:
        store = SimpleNamespace(root=volume, transaction=lambda: db)
        _assert_runtime_paths(store, volume, scratch)
        # compiler cached another root at import. The environment and tempfile still agree.
        monkeypatch.setitem(sys.modules, 'compiler', SimpleNamespace(_WORK_DIR=tmp_path / 'stale'))
        with pytest.raises(AssertionError, match=r'scratch.*compiler\._WORK_DIR'):
            _assert_runtime_paths(store, volume, scratch)
        monkeypatch.setitem(sys.modules, 'compiler', SimpleNamespace(_WORK_DIR=scratch))
        monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
        with pytest.raises(AssertionError, match='tempfile'):
            _assert_runtime_paths(store, volume, scratch)
        monkeypatch.setattr(tempfile, 'tempdir', str(scratch))
    with sqlite3.connect(tmp_path / 'other.sqlite3') as db:
        store = SimpleNamespace(root=volume, transaction=lambda: db)
        with pytest.raises(AssertionError, match='database'):
            _assert_runtime_paths(store, volume, scratch)


def test_mq13_provenance_binds_pinned_image_container_commit_and_source(tmp_path):
    from hashlib import sha1

    commit_body = b'tree ' + b'c' * 40 + b'\n\nSynthetic commit\n'
    commit = sha1(f'commit {len(commit_body)}\0'.encode() + commit_body).hexdigest()
    container = 'a' * 64
    source = tmp_path / 'snapshot'
    source.mkdir()
    (source / 'input.py').write_bytes(b'original tracked content')
    argv = ['python', '-B', '-m', 'pytest', 'backend/tests/test_mq13_trace.py::test_mq13_native_http_trace']
    metadata = {'container_id': container, 'image_id': PINNED_IMAGE, 'checkout_base_commit': commit,
                'entrypoint': argv[:1], 'cmd': argv[1:]}
    original = _provenance(metadata, commit_body, container[:12], source, argv)
    assert original['image_id'] == PINNED_IMAGE and original['checkout_base_commit'] == commit
    assert original['command'] == argv
    (source / 'input.py').write_bytes(b'different tracked content at the same base')
    assert _provenance(metadata, commit_body, container[:12], source, argv)['source_sha256'] != original['source_sha256']
    command = 'inspected container command differs from this process'
    for changed, message in ((dict(metadata, image_id='sha256:' + 'b' * 64), 'pinned Docker image identity'),
                             (dict(metadata, checkout_base_commit='d' * 40), 'checkout base commit identity'),
                             (dict(metadata, container_id='e' * 64), 'container identity'),
                             (dict(metadata, cmd=argv[1:-1]), command),
                             (dict(metadata, entrypoint=None, cmd=None), command), ({}, 'container identity')):
        with _fails(message):
            _provenance(changed, commit_body, container[:12], source, argv)


class _RouteClient:
    """Answers _request calls from a route table: bytes become artifact downloads, anything else JSON."""

    def __init__(self, routes):
        self.routes = routes

    def request(self, method, url, **kwargs):
        from engineering.program.interface import API_PREFIX

        status, body = self.routes[(method, url.removeprefix(API_PREFIX))]
        if isinstance(body, bytes):
            headers = {'x-content-sha256': sha256(body).hexdigest(), 'content-length': str(len(body))}
            return SimpleNamespace(status_code=status, content=body, headers=headers, text='')
        return SimpleNamespace(status_code=status, content=b'', headers={}, json=lambda: body, text='')


@pytest.mark.parametrize('change', [None, 'missing', 'expired', 'state', 'current', 'bytes'])
def test_mq13_head_check_requires_prior_accepted_revision_retained(tmp_path, change):
    pid, prior, current = 'p' * 32, 'a' * 32, 'c' * 32
    prior_step, current_step = b'accepted 8 mm STEP', b'accepted 7.25 mm STEP'

    def row(rid, step, is_current):
        return {'revision_id': rid, 'state': 'published', 'artifacts': 'available', 'is_current': is_current,
                'bundle': {'payloads': [{'path': 'model.step', 'sha256': sha256(step).hexdigest()}]}}

    served = prior_step
    rows = [row(prior, prior_step, False), row(current, current_step, True)]
    if change == 'missing':
        rows = rows[1:]
    elif change == 'expired':
        rows[0]['artifacts'] = 'expired'
    elif change == 'state':
        rows[0]['state'] = 'failed'
    elif change == 'current':
        rows[0]['is_current'] = True
    elif change == 'bytes':
        served = b'replaced STEP'
        rows[0]['bundle']['payloads'][0]['sha256'] = sha256(served).hexdigest()
    client = _RouteClient({
        ('GET', f'/programs/{pid}/history'): (200, {'program_id': pid, 'head_revision_id': current,
                                                     'revisions': rows}),
        ('GET', f'/revisions/{current}/artifacts/step'): (200, current_step),
        ('GET', f'/revisions/{prior}/artifacts/step'): (200, served),
    })
    record = {}
    head = current, current_step
    # Without the prior revision the current-head check alone passes, as before.
    if change != 'current':
        _check_head(client, tmp_path, '03-stock-repair', record, pid, head)
    if change is None:
        _check_head(client, tmp_path, '03-stock-repair', record, pid, head, [(prior, prior_step)])
        assert record['retained_heads'] == [prior]
        assert (tmp_path / f'03-stock-repair.retained-{prior}.step').read_bytes() == prior_step
    else:
        with pytest.raises((AssertionError, ValueError)):
            _check_head(client, tmp_path, '03-stock-repair', record, pid, head, [(prior, prior_step)])


def test_mq13_archive_export_rejects_location_before_joining_paths(tmp_path):
    from engineering.program.wide_beam_attempts import DirectoryArchive

    archive = DirectoryArchive(tmp_path / 'private')
    source = tmp_path / 'score'
    source.mkdir()
    (source / 'sealed-input.step').write_bytes(b'synthetic STEP')
    identity = archive.seal('a' * 32, source)
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'manifest.json').write_bytes(b'{}')
    target = tmp_path / 'results' / 'sealed-archives'
    target.parent.mkdir()
    hostile = ('../outside', str(tmp_path / 'absolute'), 'A' * 32)
    exports = _export_archives(archive.root, target, {'a' * 32: identity, **{key: identity for key in hostile}})
    assert exports['a' * 32]['status'] == 'validated'
    for location in hostile:
        assert exports[location] == {'status': 'invalid', 'identity_basis': 'durable_attempt',
                                     'error': 'invalid archive location'}
    assert sorted(path.name for path in target.iterdir()) == ['.partial', 'a' * 32]
    assert list((target / '.partial').iterdir()) == []
    assert not (tmp_path / 'absolute').exists()


def test_mq13_stage_and_review_requests_match_m3_helpers():
    """Appendix A starts from the M3 native helpers. Pin MQ13's requests to theirs so the copies cannot drift."""
    from tests import test_program_equipment_bay_native as m3
    from engineering.program import interface as api

    calls = []

    class Recorder:
        def post(self, url, headers=None, content=None, json=None):
            calls.append({'url': url, 'content': content, 'json': json,
                          'headers': {key.lower(): value for key, value in (headers or {}).items()}})
            return SimpleNamespace(status_code=200, text='')

    world = SimpleNamespace(c=Recorder())
    pid, parent, guard, source = 'p' * 32, 'a' * 32, 'f' * 64, b'synthetic MEL'
    staged = {'revision': {'revision_id': 'r' * 32, 'brief_sha256': 'b' * 64},
              'review_fields': ['specification.support_region', 'specification.stock_mm']}
    m3.stage(world, pid, source, parent, guard)
    m3.review(world, SimpleNamespace(json=lambda: staged))
    stage_call, review_call = calls
    assert stage_call['url'] == f'{api.API_PREFIX}/programs/{pid}/revisions' and stage_call['content'] == source
    ours = {key.lower(): value for key, value in _stage_headers('01-baseline', parent, guard).items()}
    shared = set(stage_call['headers']) - {'x-test-client', 'x-mirum-access-token'}
    assert shared == {api.HEADER_EXPECTED_PARENT.lower(), api.HEADER_REQUIRE_REQUIREMENTS.lower()}
    assert {key: ours[key] for key in shared} == {key: stage_call['headers'][key] for key in shared}
    assert set(ours) - shared == {'content-type', api.HEADER_SOURCE_ID.lower()}
    assert review_call['url'] == f"{api.API_PREFIX}/revisions/{'r' * 32}/review"
    assert dict(review_call['json'], reviewed_by=REVIEWER) == _review_body(staged)
