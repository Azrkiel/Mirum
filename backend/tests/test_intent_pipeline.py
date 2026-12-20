"""J1: the free-form pipeline measures a delivered single solid against the reviewed record.

Model seams are fixtures; CadQuery, the native acceptance worker and the SSE path are real.
The readers are replaced by fixtures here (their real CAD path is in test_step_readers_cad.py and the
J1 gate), so this file checks the wiring: plan review, which bytes are read, and the level.
"""
import asyncio
import json
import os
from unittest.mock import AsyncMock

import pytest

os.environ.setdefault('GEMINI_API_KEY_HEAVY', 'offline-fixture-never-sent')

BOX = "import cadquery as cq\nresult = cq.Workplane('XY').box(10, 20, 3)\n"


def _measure(extents):
    return dict(reader='x', version='x', ok=True, failure=None, volume_mm3=600.0, extents_mm=extents, holes=[])


@pytest.fixture
def run(monkeypatch):
    pytest.importorskip('cadquery')
    import agents
    import main
    from generation_plans import GenerationPlan
    from schemas import AssemblyManifest, DesignRequirements, PartDefinition
    from verification.requirements_record import build_record
    requirements = DesignRequirements(primary_function='box', material_class='aluminum',
                                      key_dimensions={'length_mm': 20, 'width_mm': 10, 'height_mm': 3})
    manifest = AssemblyManifest(assembly_name='box', parts=[PartDefinition(
        part_id='box', description='10 x 20 x 3 mm box', anchor_tags=['>Z'])], mating_rules=[])
    monkeypatch.setattr(agents, 'classify_part', AsyncMock(return_value={'domain': 'A', 'reasoning': 'f',
                                                                         'key_params': ''}))
    monkeypatch.setattr(agents, 'run_machinist', AsyncMock(return_value=BOX))
    monkeypatch.setattr(agents, '_score_and_log', AsyncMock())
    monkeypatch.setattr(agents.genai, 'GenerativeModel', lambda *a, **k: pytest.fail('live model call'))
    seen = []

    def go(extents=(20.0, 10.0, 3.0), freecad=None, reviewed_plan=True, approved=True):
        async def fake_read(step_bytes):
            seen.append(step_bytes)
            occt = _measure(list(extents))
            return occt, freecad if freecad is not None else dict(occt, reader='freecad')
        monkeypatch.setattr('verification.step_readers.read_both', fake_read)
        record = build_record(requirements, 'A 20 x 10 x 3 mm aluminum box', reviewed=False)
        plan = GenerationPlan(requirements, manifest, record) if reviewed_plan else None
        if plan is None:
            monkeypatch.setattr(main, 'run_rea', AsyncMock(return_value=requirements))
            monkeypatch.setattr(main, 'run_planner', AsyncMock(return_value=manifest))

        async def collect():
            return [json.loads(e[6:]) async for e in main._pipeline('A 20 x 10 x 3 mm aluminum box', plan=plan,
                                                                     check_route=False,
                                                                     record_reviewed=approved)]
        events = asyncio.run(collect())
        return [e for e in events if e.get('step') == 'complete'][-1]
    go.seen = seen
    return go


def test_reviewed_plan_and_matching_solid_reach_l1(run):
    done = run()
    assert done['status'] == 'done' and done['assurance_level'] == 'L1', done['intent_check']
    assert done['intent_check']['state'] == 'passed' and done['requirements_record']['reviewed'] is True
    assert run.seen and run.seen[0][:12] == b'ISO-10303-21'  # the accepted STEP bytes were read


def test_wrong_dimension_is_delivered_at_l0_with_the_failure(run):
    done = run(extents=(21.0, 10.0, 3.0))
    assert done['status'] == 'done' and done['assurance_level'] == 'L0'
    assert 'envelope' in done['intent_check']['failures']


def test_missing_second_reader_is_unavailable_not_l1(run):
    done = run(freecad=dict(reader='freecad', ok=False, failure='binary_missing'))
    assert done['assurance_level'] == 'L0' and done['intent_check']['state'] == 'unavailable'


def test_without_plan_review_never_l1(run):
    done = run(reviewed_plan=False)
    assert done['assurance_level'] == 'L0' and done['intent_check']['state'] == 'not_evaluated'


def test_plan_without_approval_is_not_reviewed(run):
    done = run(approved=False)
    assert done['assurance_level'] == 'L0' and done['requirements_record']['reviewed'] is False


def test_build_request_review_flag_defaults_false():
    import main
    assert main.BuildRequest(prompt='x').record_reviewed is False
