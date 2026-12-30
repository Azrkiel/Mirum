"""R15 regressions from the second code review."""
import ast
import asyncio
import math

import pytest

import process_runner
from engineering.program import retention
from engineering.program import wide_beam_attempts as wba
from engineering.program.adapters import wide_beam as wb
from engineering.program.wide_beam_tolerances import vectors_agree
from tests.test_wide_beam_attempts import bundle, compiled, hexid, lock, world  # noqa: F401
from tests.test_wide_beam_r14 import _published
from tests.test_wide_beam_r15_history import _archived, _snapshot
from tests.test_wide_beam_r15_settings import _with
from tests.test_wide_beam_worker import ROOT


def test_cpu_a_child_collected_survives_the_exit_of_that_child(monkeypatch, tmp_path):
    def proc(pid, parent, own, waited):
        fields = ['S', parent, *[0] * 9, own, 0, waited, 0, *[0] * 4, 5]
        (tmp_path / str(pid)).mkdir(exist_ok=True)
        (tmp_path / str(pid) / 'stat').write_text(f'{pid} (x) ' + ' '.join(map(str, fields)))

    monkeypatch.setattr(process_runner, '_PROC', tmp_path)
    monkeypatch.setattr(process_runner, '_scan_token_pids', lambda token: ([10, 11], True))
    meter = process_runner._CpuMeter('a' * 32)
    proc(10, 1, 0, 0)
    proc(11, 10, 0, 7000)
    first = meter.seconds()
    (tmp_path / '11' / 'stat').unlink()
    (tmp_path / '11').rmdir()
    proc(10, 1, 0, 7000)
    assert first > 0 and meter.seconds() == first


@pytest.mark.parametrize('change', [dict(status=None), dict(status='fail'), dict(receipt_sha256='0' * 64),
                                    dict(step_sha256='0' * 64)])
def test_audit_that_does_not_repeat_the_grade_is_refused(world, change):
    w = world()
    verify = w.grader.verify
    w.grader.verify = lambda *args: dict(verify(*args), **change)
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    attempt = w.attempt(rid)
    assert (attempt.audit.ok, attempt.audit.reason, attempt.audit.stage) == (False, 'audit_mismatch', 'audit')
    assert attempt.summary()['verdict'] is None
    assert w.svc.settle(rid).reason == 'wide_beam_audit_failed'


def test_unreadable_work_folder_counts_as_over_its_limit(world, monkeypatch):
    from engineering.program import wide_beam_resources
    w = world()
    w.attempts.work_limit_bytes = 200_000

    def unreadable(root):
        raise PermissionError('scratch')

    monkeypatch.setattr(wide_beam_resources, '_bytes', unreadable)
    rid = w.candidate(1, None, thickness='8')
    w.grade(rid)
    assert w.attempt(rid).grade.reason == 'work_storage_limit'


def test_archive_under_the_earlier_history_name_is_the_same_history(world, tmp_path, monkeypatch):
    w = world()
    first = _published(w, 1, None, '8')
    folder = tmp_path / 'history' / w.pid
    _archived(w, folder, schema_version='mirum_program_history_v0_1')
    monkeypatch.setattr(retention, '_replay_bytes', lambda path, snapshot, rid: b'')
    monkeypatch.setattr(retention, '_check_replay', lambda data, snapshot: (first.revision_id, None))
    retention._verify_existing(folder, w.pid, _snapshot(w))


def _stop(monkeypatch, report):
    async def worker(ctx, stage, request):
        return {'effective': report}

    monkeypatch.setattr(wb, '_worker', worker)
    case = wb.load_reviewed_case()
    reviewed = dict(limit=0.5, floor=0.001, length=100, width=20)
    with pytest.raises(wb._Stop) as stopped:
        asyncio.run(wb._settings(None, case, wb.case_sha256(case), reviewed, {}))
    return stopped.value.outcome


def test_failed_coarse_solve_is_a_mismatch_unless_the_runtime_is_missing(monkeypatch):
    failed = dict(_with(), applied={'error': 'ValueError: primary DOF order'})
    assert _stop(monkeypatch, failed) == 'settings_mismatch'
    assert _stop(monkeypatch, dict(failed, runtime=None, runtime_error='ImportError')) == 'unavailable'


@pytest.mark.parametrize('bad', [[0, 0, math.nan], [0, 0, True], [0, 0], None, [0, 0, '50'], [0, 0, 50.1]])
def test_vector_agreement_refuses_unusable_or_distant_values(bad):
    assert vectors_agree([0, 0, 50], [0, 0, 50 + 1e-9], 5e-7)
    assert not vectors_agree([0, 0, 50], bad, 5e-7)


def test_audit_record_with_a_bad_program_digest_is_refused():
    record = dict(ok=True, reason=None, receipt_sha256='a' * 64, step_sha256='b' * 64, status='pass')
    assert wba.Audit.from_dict(dict(record, program={'x.py': 'c' * 64})).program == {'x.py': 'c' * 64}
    with pytest.raises(ValueError):
        wba.Audit.from_dict(dict(record, program={'x.py': 'c'}))


def test_every_repository_module_of_the_audit_path_is_pinned():
    todo, seen = ['tools/wide_beam_fea/field_audit.py'], set()
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        for node in ast.walk(ast.parse((ROOT / name).read_text(encoding='utf-8'))):
            if isinstance(node, ast.ImportFrom):
                package = name.split('/')[:-1]
                base = '.'.join(package[:len(package) - node.level + 1]) if node.level else ''
                module = '.'.join(filter(None, [base, node.module]))
                wanted = [module, *(f'{module}.{alias.name}' for alias in node.names)]
            elif isinstance(node, ast.Import):
                wanted = [alias.name for alias in node.names]
            else:
                continue
            for module in wanted:
                for root in ('', 'backend/'):
                    path = root + module.replace('.', '/') + '.py'
                    if (ROOT / path).is_file():
                        todo.append(path)
    assert {'tools/wide_beam_fea/replay.py', 'backend/cad_evaluations/wide_beam.py'} <= seen
    assert seen <= set(wb.AUDITOR_SHA256), sorted(seen - set(wb.AUDITOR_SHA256))
