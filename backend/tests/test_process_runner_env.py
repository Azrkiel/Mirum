"""ProcessRunner must not leak secrets to children when env is omitted."""
import json
import os
import sys

import pytest

pytestmark = [pytest.mark.asyncio, pytest.mark.skipif(os.name != "posix", reason="POSIX process groups")]

DUMP = "import json, os; print(json.dumps(dict(os.environ)))"


async def run(env=None, **kw):
    from backend.process_runner import ProcessRunner
    runner = ProcessRunner(max_processes=1, timeout=20, **kw)
    try:
        out = await runner.run([sys.executable, "-c", DUMP], **({} if env is None else {"env": env}))
    finally:
        await runner.close()
    assert out["returncode"] == 0, out
    return json.loads(out["stdout"])


async def test_default_env_drops_secrets(monkeypatch):
    for name in ("GEMINI_API_KEY_HEAVY", "GOOGLE_API_KEY", "SOME_TOKEN", "DB_PASSWORD", "MY_SECRET",
                 "GEMINI_MODEL_X", "GOOGLE_APPLICATION_CREDENTIALS"):
        monkeypatch.setenv(name, "leak")
    monkeypatch.setenv("MIRUM_WORK_DIR", "/tmp/mirum/work")
    monkeypatch.setenv("MIRUM_API_KEY", "leak")
    child = await run()
    for name in ("GEMINI_API_KEY_HEAVY", "GOOGLE_API_KEY", "SOME_TOKEN", "DB_PASSWORD", "MY_SECRET",
                 "GEMINI_MODEL_X", "GOOGLE_APPLICATION_CREDENTIALS", "MIRUM_API_KEY"):
        assert name not in child
    assert "leak" not in json.dumps(child)
    assert "PATH" in child
    assert child["MIRUM_WORK_DIR"] == "/tmp/mirum/work"
    assert len(child["MIRUM_PROCESS_TOKEN"]) == 32


async def test_a_child_does_not_reserve_memory_for_every_processor(monkeypatch):
    """Its memory limit counts reserved address space. With a share for each of 32 processors, importing CadQuery did not fit in it."""
    for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MALLOC_ARENA_MAX"):
        monkeypatch.delenv(name, raising=False)
    few = {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MALLOC_ARENA_MAX": "2"}
    for child in (await run(), await run(env={"PATH": os.environ["PATH"]})):
        assert {name: child.get(name) for name in few} == few
    child = await run(env={"PATH": os.environ["PATH"], "OMP_NUM_THREADS": "3"})  # what a caller asks for stays
    assert child["OMP_NUM_THREADS"] == "3" and child["MALLOC_ARENA_MAX"] == "2"


async def test_a_program_that_is_not_python_gets_exactly_its_environment(tmp_path):
    from backend.process_runner import ProcessRunner
    runner = ProcessRunner(max_processes=1, timeout=20)
    try:
        out = await runner.run(["/usr/bin/env"], env={"LANG": "C"})
    finally:
        await runner.close()
    names = {line.split("=")[0] for line in out["stdout"].splitlines()}
    assert {"LANG", "MIRUM_PROCESS_TOKEN"} <= names <= {"LANG", "LC_CTYPE", "MIRUM_PROCESS_TOKEN", "MIRUM_ENGINEERING_OWNER"}


@pytest.mark.parametrize('failed_phase', ['spawned', 'cleanup', 'reaped'])
async def test_observation_failure_never_changes_child_result(failed_phase):
    from backend.process_runner import process_observer
    seen = []
    def observer(token, phase):
        seen.append(phase)
        if phase == failed_phase:
            raise OSError('unavailable process telemetry')
    ctx = process_observer.set(observer)
    try:
        child = await run()
        assert len(child['MIRUM_PROCESS_TOKEN']) == 32
        assert seen == ['spawned', 'cleanup', 'reaped']
    finally:
        process_observer.reset(ctx)


async def test_explicit_child_cannot_inherit_credentials_or_claim_ownership(monkeypatch):
    monkeypatch.setenv('MIRUM_WORKSPACE_TOKEN', 'ambient')
    monkeypatch.setenv('MIRUM_RUN_ID', 'ambient-run')
    assert 'MIRUM_WORKSPACE_TOKEN' not in await run(env=dict(os.environ))
    monkeypatch.setenv('MIRUM_ENGINEERING_OWNER', 'forged')
    child = await run(env={'ADMIN_API_KEY': 'private', 'MIRUM_ENGINEERING_OWNER': 'forged',
                           'DATABASE_URL': 'private', 'OMP_NUM_THREADS': '1'})
    assert 'ADMIN_API_KEY' not in child and 'DATABASE_URL' not in child
    assert 'MIRUM_ENGINEERING_OWNER' not in child
    assert child['OMP_NUM_THREADS'] == '1'
    assert 'MIRUM_ENGINEERING_OWNER' not in await run()


@pytest.mark.parametrize('name,value', [
    ('MALLOC_ARENA_MAX', '2'),
    ('MPLCONFIGDIR', '/tmp/job/matplotlib'),
    ('MIRUM_XFOIL_BIN', '/opt/solver/xfoil'),
    ('MIRUM_AVL_BIN', '/opt/solver/avl'),
])
async def test_native_worker_controls_are_explicit_only(monkeypatch, name, value):
    monkeypatch.setenv(name, 'ambient')
    defaults = await run()
    if name == 'MALLOC_ARENA_MAX':
        assert defaults[name] == '2'  # main's safe Python default, never inherited 'ambient'
    else:
        assert name not in defaults
    child = await run(env={name: value, 'ADMIN_API_KEY': 'private'})
    assert 'ADMIN_API_KEY' not in child
    assert child.get(name) == value


async def test_explicit_env_is_honoured():
    child = await run(env={'OMP_NUM_THREADS': '2', 'CUSTOM_FLAG': 'private'})
    assert child['OMP_NUM_THREADS'] == '2'
    assert 'CUSTOM_FLAG' not in child
    assert "MIRUM_PROCESS_TOKEN" in child


async def test_mirum_secret_like_names_dropped(monkeypatch):
    for name in ("MIRUM_DB_PASS", "MIRUM_DATABASE_URL", "MIRUM_X_DSN", "MIRUM_AUTH_HEADER",
                 "MIRUM_PRIVATE_BLOB", "MIRUM_SIGNING", "MIRUM_COOKIE_JAR", "MIRUM_SESSION_ID",
                 "MIRUM_CRED_FILE", "MIRUM_REDIS_URI"):
        monkeypatch.setenv(name, "leak")
    monkeypatch.setenv("MIRUM_WORK_DIR", "/tmp/mirum/work")
    child = await run()
    assert not [k for k in child if k.startswith("MIRUM_") and child[k] == "leak"]
    assert child["MIRUM_WORK_DIR"] == "/tmp/mirum/work"
    assert "MIRUM_PROCESS_TOKEN" in child
