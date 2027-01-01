"""J0 gate row: every result event carries an assurance level earned from its own checks.

Three layers:
1. Static: in backend/main.py every dict with ``step: complete`` is built inside a
   ``_complete_event(...)`` call (or bound to a name only passed to it), and no f-string or
   json.dumps elsewhere emits one. So a new complete path cannot skip the ladder.
2. Driven: the real pipeline (CadQuery and the native acceptance worker are real; model seams
   are fixtures) on the success path and each error path; every complete event carries the level.
3. Family edges: the v1 job view and the dragster SSE complete event.
"""
import ast
import asyncio
import json
import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

os.environ.setdefault('GEMINI_API_KEY_HEAVY', 'offline-fixture-never-sent')

from engineering import assurance as A  # noqa: E402

MAIN = Path(__file__).resolve().parents[1] / 'main.py'
LADDER_KEYS = {'assurance_level', 'assurance_checks', 'assurance_detail'}


def _is_complete_dict(node) -> bool:
    if not isinstance(node, ast.Dict):
        return False
    return any(isinstance(k, ast.Constant) and k.value == 'step' and isinstance(v, ast.Constant)
               and v.value == 'complete' for k, v in zip(node.keys, node.values))


def _calls_complete_event(node) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == '_complete_event'


def test_static_every_complete_dict_goes_through_the_builder():
    tree = ast.parse(MAIN.read_text(encoding='utf-8'))
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    complete_dicts = [n for n in ast.walk(tree) if _is_complete_dict(n)]
    assert len(complete_dicts) >= 12  # one per complete site found when J0 was written
    for node in complete_dicts:
        parent = parents[node]
        if _calls_complete_event(parent) and parent.args and parent.args[0] is node:
            continue
        # payload = {...}; ... _complete_event(payload, ...) in the same function, and nowhere else.
        assert isinstance(parent, ast.Assign) and len(parent.targets) == 1, ast.dump(parent)[:200]
        name = parent.targets[0].id
        func = parent
        while not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            func = parents[func]
        uses = [n for n in ast.walk(func) if isinstance(n, ast.Name) and n.id == name
                and isinstance(n.ctx, ast.Load)]
        assert uses and all(_calls_complete_event(parents[u]) and parents[u].args[0] is u for u in uses), name
    # No f-string or other literal emits a complete event by hand.
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert "'step': 'complete'" not in node.value and '"step": "complete"' not in node.value


def test_static_route_event_carries_the_ceiling():
    source = MAIN.read_text(encoding='utf-8')
    assert "'assurance_ceiling': decision.assurance_ceiling" in source


def test_builder_attaches_the_level_and_keeps_assurance():
    import main
    done = json.loads(main._complete_event({'step': 'complete', 'assurance': 'unverified_geometry',
                                            'status': 'done', 'glb': 'Z2xURg=='},
                                           sandbox_execution='passed', geometry_certificate='passed')[6:])
    assert done['assurance'] == 'unverified_geometry' and done['assurance_level'] == 'L0'
    assert done['assurance_checks'] == ['sandbox_execution']
    error = json.loads(main._complete_event({'step': 'complete', 'assurance': 'unverified_geometry',
                                             'status': 'error'}, sandbox_execution='passed')[6:])
    assert error['assurance_level'] == A.NONE and error['assurance_checks'] == []
    assert error['assurance_detail']['reason'] == 'no delivered result'


# --- driven paths ---------------------------------------------------------------------------

BOX = "import cadquery as cq\nresult = cq.Workplane('XY').box(10, 20, 3)\n"


@pytest.fixture
def pipeline(monkeypatch):
    pytest.importorskip('cadquery')
    import agents
    import main
    from schemas import AssemblyManifest, DesignRequirements, PartDefinition
    manifest = AssemblyManifest(assembly_name='box', parts=[PartDefinition(
        part_id='box', description='10 x 20 x 3 mm box', anchor_tags=['>Z'])], mating_rules=[])
    monkeypatch.setattr(main, 'run_rea', AsyncMock(return_value=DesignRequirements(primary_function='box')))
    monkeypatch.setattr(main, 'run_planner', AsyncMock(return_value=manifest))
    monkeypatch.setattr(agents, 'classify_part', AsyncMock(return_value={'domain': 'A', 'reasoning': 'f',
                                                                         'key_params': ''}))
    monkeypatch.setattr(agents, 'run_machinist', AsyncMock(return_value=BOX))
    monkeypatch.setattr(agents, '_score_and_log', AsyncMock())
    monkeypatch.setattr(agents.genai, 'GenerativeModel', lambda *a, **k: pytest.fail('live model call'))

    def run(prompt='fixture box'):
        async def collect():
            return [json.loads(item[6:]) async for item in main._pipeline(prompt, check_route=False)]
        return asyncio.run(collect())
    return run


def _completes(events):
    found = [e for e in events if e.get('step') == 'complete']
    assert len(found) == 1, events
    assert LADDER_KEYS <= set(found[0]), found[0]
    assert found[0]['assurance'] == 'unverified_geometry'
    return found[0]


def test_driven_success_without_a_reviewed_record_is_l0(pipeline):
    # J1: without a plan preview the record is unreviewed, so intent_check cannot pass (plan D9).
    done = _completes(pipeline())
    assert done['status'] == 'done' and done['assurance_level'] == 'L0'
    states = {c['id']: c['state'] for c in done['assurance_detail']['checks']}
    assert states['sandbox_execution'] == 'passed' and states['geometry_certificate'] == 'passed'
    assert states['intent_check'] in ('not_evaluated', 'unavailable')
    assert done['requirements_record']['reviewed'] is False


def test_driven_machinist_failure_is_none(pipeline, monkeypatch):
    import main
    from agents import ScriptError
    monkeypatch.setattr(main, 'run_critic_loop', AsyncMock(side_effect=ScriptError('fixture', script='x')))
    err = _completes(pipeline())
    assert err['status'] == 'error' and err['assurance_level'] == A.NONE


def test_driven_unexpected_failure_is_none(pipeline, monkeypatch):
    import main
    monkeypatch.setattr(main, 'run_critic_loop', AsyncMock(side_effect=RuntimeError('fixture')))
    err = _completes(pipeline())
    assert err['status'] == 'error' and err['assurance_level'] == A.NONE


def test_driven_certificate_failure_is_none(pipeline, monkeypatch):
    from process_runner import ProcessRunner
    original = ProcessRunner.run

    async def fail_native(self, command, **kwargs):
        if len(command) > 1 and Path(command[1]).name == 'acceptance_worker.py':
            Path(command[-1]).write_text(json.dumps({'passed': False, 'checks': {}, 'failures': ['fixture']}),
                                         encoding='utf-8')
            return {'code': None, 'returncode': 0, 'stdout': '', 'stderr': ''}
        return await original(self, command, **kwargs)
    monkeypatch.setattr(ProcessRunner, 'run', fail_native)
    err = _completes(pipeline())
    assert err['status'] == 'error' and err['assurance_level'] == A.NONE and not err.get('glb')


def test_driven_provider_failure_is_none(pipeline, monkeypatch):
    import main
    from generation_provider import ChatGPTGenerationError
    monkeypatch.setattr(main, 'run_rea', AsyncMock(side_effect=ChatGPTGenerationError('stream_timeout')))
    err = _completes(pipeline())
    assert err['status'] == 'error' and err['assurance_level'] == A.NONE


# --- family edges ---------------------------------------------------------------------------

def test_dragster_complete_event_carries_the_level(monkeypatch):
    from dragsters import api
    from engineering.capabilities import DRAGSTER
    checks = {c: {'passed': True} for c in DRAGSTER.base_checks}
    done = api.complete_event(dict(report=dict(passed=True, checks=checks)))
    assert done['assurance_level'] == 'L1' and set(done['assurance_checks']) == set(DRAGSTER.base_checks)
    for name in DRAGSTER.base_checks:
        for broken in ({**checks, name: {'passed': False}}, {k: v for k, v in checks.items() if k != name}):
            assert A.below(api.complete_event(dict(report=dict(passed=True, checks=broken)))['assurance_level'],
                           'L1')
    assert api.error_event()['assurance_level'] == A.NONE


def _golden():
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    import test_engineering_beam_golden as golden
    return golden


def test_job_view_assurance_for_the_accepted_beam_run_and_record_bytes_unchanged():
    from engineering.api_v1 import job_assurance
    golden = _golden()
    run = golden._run()
    before = run.model_dump_json().encode()
    got = job_assurance(run, run.capability.id)
    assert got['level'] == 'L4' and set(got['checks']) == set(run.attempts[-1].candidate.content.required_checks)
    assert run.model_dump_json().encode() == before
    assert (len(before), __import__('hashlib').sha256(before).hexdigest()) == golden.PINS['run']


def test_job_view_assurance_drops_on_an_injected_beam_fault():
    from engineering.api_v1 import job_assurance
    from engineering.contracts import CheckState
    run = _golden()._run()
    attempt = run.attempts[-1]
    for i, check in enumerate(attempt.checks):
        for state in (CheckState.FAILED, CheckState.NOT_EVALUATED, CheckState.UNAVAILABLE):
            broken = attempt.checks[:i] + (check.model_copy(update=dict(state=state)),) + attempt.checks[i + 1:]
            fake = type('Run', (), dict(outcome=run.outcome, attempts=(attempt.model_copy(update=dict(checks=broken)),)))
            assert A.below(job_assurance(fake, run.capability.id)['level'], 'L4'), (check.check_id, state)
        dropped = attempt.checks[:i] + attempt.checks[i + 1:]
        fake = type('Run', (), dict(outcome=run.outcome, attempts=(attempt.model_copy(update=dict(checks=dropped)),)))
        assert A.below(job_assurance(fake, run.capability.id)['level'], 'L4'), check.check_id


def test_job_view_undelivered_runs_earn_none():
    from engineering.api_v1 import job_assurance
    from engineering.contracts import Outcome
    run = _golden()._run()
    for outcome in (Outcome.REJECTED, Outcome.NOT_EVALUATED):
        fake = type('Run', (), dict(outcome=outcome, attempts=run.attempts))
        assert job_assurance(fake, run.capability.id)['level'] == A.NONE
    empty = type('Run', (), dict(outcome=Outcome.NOT_EVALUATED, attempts=()))
    assert job_assurance(empty, 'co2_dragster')['level'] == A.NONE
