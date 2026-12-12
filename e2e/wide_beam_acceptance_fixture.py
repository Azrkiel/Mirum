"""H4/H5 fixture volume and isolated application for the historical beam session."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
API = '/engineering/v1'
PROGRAM = 'cb9e2ce76a904f02b2b6dd875e732a9a'
HISTORICAL = (
    ('820ec22d51674185865836d8e8b68333', 8, 'pass',
     'bd000c3a7bb6997373b1bb8205f24ee437fe693975cc27e85b6bfeb428c42faa'),
    ('471ea054dace49e7a6de071ff22d49d2', 6, 'fail', None),
    ('fb17a3a4184f455dbd6e49fb6ebc63fd', 7.25, 'pass',
     '772c0ecb9a4801aac749a11041e60b88445429af5f2b41e5a4932f143703e0f8'),
    ('27873f731d9e472489082f6712bdda37', 6.56162, 'inconclusive', None),
)
HEAD = HISTORICAL[2][0]
OBJECTIVE = 'minimum_nominal_volume_among_audited_passes'


def digest(data):
    return sha256(data).hexdigest()


def catalogue_source(stock='7.25,8', choice='0.725 cm'):
    base = ROOT / 'backend/engineering/fixtures/wide_beam/beam.mir'
    return base.read_text(encoding='utf-8').replace(
        'thickness = 8 mm;',
        f'thickness = {choice};\n  stock_mm = "{stock}";\n  objective = "{OBJECTIVE}";',
    )


DELIVERY_WINDOW_SECONDS = 1800
# (table, key column, rebased column). The only cells prepare() may change in the copy.
REBASED_CELLS = (('publications', 'job', 'expires'), ('jobs', 'id', 'expires'))


def logical_digests(db, masked_jobs=()):
    """Per-table digests of every row plus the schema. In the rebased cells of ``masked_jobs`` the expiry is
    replaced by None, so equality with the seed proves that nothing else in the copy differs."""
    masks = {table: (key, column) for table, key, column in REBASED_CELLS}
    out = {'sqlite_master': digest(repr(db.execute(
        'SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name').fetchall()).encode())}
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                              "AND substr(name, 1, 7) != 'sqlite_' ORDER BY name").fetchall():
        columns = [row[1] for row in db.execute(f'PRAGMA table_info("{name}")')]
        key, column = masks.get(name, (None, None))
        rows = []
        for row in db.execute(f'SELECT * FROM "{name}"'):
            row = list(row)
            if column in columns and row[columns.index(key)] in masked_jobs:
                row[columns.index(column)] = None
            rows.append(repr(row))
        out[name] = digest('\n'.join(sorted(rows)).encode())
    return out


def _flat_copy(origin, target, what):
    if origin.is_symlink() or not origin.is_dir() or any(
            not file.is_file() or file.is_symlink() for file in origin.iterdir()):
        raise ValueError(f'Expected a flat, regular-file capture for {what}')
    shutil.copytree(origin, target)


def prepare(seed_db, seed_bundles, out, seed_archive=None):
    """Use SQLite backup on a closed, standalone capture. Copy only published bundles.

    ``seed_archive`` (optional) is the captured ``wide-beam-study/archive`` directory. When given, it is copied
    so the runner can re-validate each attempt's sealed evidence with the product validator."""
    seed_db = seed_db.resolve(strict=True)
    seed_bundles = seed_bundles.resolve(strict=True)
    if any(seed_db.with_name(seed_db.name + suffix).exists() for suffix in ('-wal', '-shm')):
        raise ValueError('Use the standalone offline SQLite backup, with no WAL or SHM sidecars')
    volume = out / 'volume'
    volume.mkdir()
    (volume / 'bundles').mkdir()
    archive_locations = []
    if seed_archive is not None:
        seed_archive = seed_archive.resolve(strict=True)
        target = volume / 'wide-beam-study' / 'archive'
        target.mkdir(parents=True)
        for location in sorted(seed_archive.iterdir()):
            if not re.fullmatch('[0-9a-f]{32}', location.name):
                raise ValueError('Unexpected entry in the attempt archive capture')
            _flat_copy(location, target / location.name, location.name)
            archive_locations.append(location.name)
    fingerprint = digest(seed_db.read_bytes())
    with closing(sqlite3.connect(seed_db.as_uri() + '?mode=ro&immutable=1', uri=True)) as source:
        with closing(sqlite3.connect(volume / 'engineering.sqlite3')) as db:
            source.backup(db)
            assert db.execute('PRAGMA quick_check').fetchall() == [('ok',)]
            assert db.execute('SELECT id, head FROM programs').fetchall() == [(PROGRAM, HEAD)]
            published = set(db.execute("SELECT id FROM program_revisions WHERE state='published'").fetchall())
            assert published == {(rid,) for rid, _, _, step_sha in HISTORICAL if step_sha}
            copies = {}
            for rid, _, _, step_sha in HISTORICAL:
                state, job = db.execute('SELECT state, job_id FROM program_revisions WHERE id=?', (rid,)).fetchone()
                assert state in ({'published'} if step_sha else {'rejected', 'failed'})
                assert re.fullmatch('[0-9a-f]{32}', job)
                if step_sha:
                    target = volume / 'bundles' / job
                    _flat_copy(seed_bundles / job, target, rid)
                    step = (target / 'model.step').read_bytes()
                    assert digest(step) == step_sha, rid
                    copies[rid] = {'job_id': job, 'sha256': step_sha, 'bytes': len(step)}
            # The product has no injectable clock for publisher leases: they compare against wall time. The
            # recorded publication window is therefore replayed by moving only the copied deliveries' expiry
            # timestamps (publications.expires and jobs.expires) by one common offset, which preserves their
            # relative order and spacing. Every other cell is proven unchanged below. Availability observed in
            # the replay is availability under this rebased window, not the original delivery's availability.
            publications = db.execute('SELECT job, expires FROM publications ORDER BY expires').fetchall()
            expiries = {job: expires for job, expires in publications}
            jobs = {row['job_id'] for row in copies.values()}
            recorded = {rid: expiries[row['job_id']] for rid, row in copies.items()}
            oldest, newest = min(recorded.values()), max(recorded.values())
            assert newest - oldest < 6 * 3600, 'Archived downloads did not overlap'
            prepared_at = time.time()
            offset = prepared_at + DELIVERY_WINDOW_SECONDS - oldest
            for job in sorted(jobs):
                assert db.execute('UPDATE publications SET expires=expires+? WHERE job=?', (offset, job)).rowcount == 1
                assert db.execute('UPDATE jobs SET expires=expires+? WHERE id=?', (offset, job)).rowcount == 1
            db.commit()
            seed_tables = logical_digests(source, jobs)
            copy_tables = logical_digests(db, jobs)
            changed = sorted(name for name in seed_tables.keys() | copy_tables.keys()
                             if seed_tables.get(name) != copy_tables.get(name))
            if changed:
                raise AssertionError(f'Copy differs from the seed outside the rebased expiry cells: {changed}')
    assert digest(seed_db.read_bytes()) == fingerprint
    return {'kind': 'offline historical product capture with rebased delivery expiry on a disposable copy',
            'database_sha256': fingerprint, 'prepared_at': prepared_at, 'expiry_offset_seconds': offset,
            'delivery_window_seconds': DELIVERY_WINDOW_SECONDS,
            'recorded_expiry': recorded,
            'recorded_delivery_expired_at_prepare': {rid: value <= prepared_at for rid, value in recorded.items()},
            'rebased_cells': [f'{table}.{column} where {key} in copied jobs' for table, key, column in REBASED_CELLS],
            'seed_table_digests': seed_tables, 'published_step_copies': copies,
            'attempt_archive_locations': archive_locations}


@contextmanager
def fixture_app(out):
    """Serve product handlers over the copied store with a fixture-only write allowlist."""
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse
    from engineering.api_programs import attach_program_routes, create_program_runtime
    from engineering.api_v1 import attach_v1_routes, create_runtime

    # Never inherit a publication archive or any other host location: everything stays under ``out``.
    os.environ.pop('MIRUM_ENGINEERING_PROGRAM_ARCHIVE_DIR', None)
    os.environ['MIRUM_ENGINEERING_DATA_DIR'] = str(out / 'volume')
    os.environ['MIRUM_WORK_DIR'] = str(out / 'scratch')
    os.environ['MIRUM_ENGINEERING_PROGRAMS'] = '1'
    os.environ['MIRUM_WIDE_BEAM_STUDY'] = '1'
    os.environ['MIRUM_ENGINEERING_AI_DRAFTS'] = '0'
    runtime = create_runtime()
    try:
        assert not runtime.ai_enabled
        assert not runtime.store.db.execute("SELECT 1 FROM program_revisions WHERE state='running'").fetchone()
        client, = runtime.store.db.execute('SELECT client FROM programs WHERE id=?', (PROGRAM,)).fetchone()
        limiter = SimpleNamespace(_key_func=lambda _request: client, limit=lambda *_args, **_kw: lambda fn: fn)
        app = FastAPI()
        app.state.engineering = runtime
        app.state.programs = create_program_runtime(runtime)
        assert app.state.programs is not None, 'Could not construct product program runtime'
        app.state.engineering_v1 = runtime
        traffic = []
        app.state.fixture_traffic = traffic

        @app.middleware('http')
        async def fixture_guard(request: Request, next_handler):
            path = request.url.path
            allow_stage = request.method == 'POST' and path in (
                f'{API}/programs/{PROGRAM}/revisions', f'{API}/mel/plan')
            if request.method != 'GET' and not allow_stage:
                traffic.append((request.method, path, 405))
                return JSONResponse({'fixture': 'write outside draft/plan scope blocked'}, status_code=405)
            response = await next_handler(request)
            traffic.append((request.method, path, response.status_code))
            return response

        attach_program_routes(app, limiter)
        attach_v1_routes(app, limiter)
        yield app
    finally:
        runtime.store.close()
        if 'traffic' in locals():
            (out / 'api-traffic.json').write_text(json.dumps(traffic, indent=2) + '\n', encoding='utf-8')
