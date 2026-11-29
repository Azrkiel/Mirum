"""N2e-2 step 5: routing. ('equipment_bay', 'mirum-native') reaches NativeBayAdapter and never the OCCT adapter."""
from __future__ import annotations

import asyncio
import pytest

from engineering.language.semantic import compile_source
from engineering.program.planning import generator_candidates
from tests.bay_canned import NATIVE, native_source

BAY = 'equipment_bay'


def _candidate():
    return generator_candidates(compile_source(native_source()).brief_content)[0]


def test_the_factory_routes_a_native_bay_to_the_bay_adapter_and_everything_else_as_before():
    from engineering.program.adapters import adapter_for
    from engineering.program.adapters.native import NativePlateAdapter
    from engineering.program.adapters.native_bay import NativeBayAdapter
    assert type(adapter_for(NATIVE, capability=BAY)) is NativeBayAdapter
    assert type(adapter_for(NATIVE, capability='editable_plate')) is NativePlateAdapter
    assert type(adapter_for(NATIVE)) is NativePlateAdapter
    assert type(adapter_for(NATIVE, capability='thermal_bar')) is NativePlateAdapter  # refuses at supports()
    with pytest.raises(TypeError):
        adapter_for(NATIVE, capability=BAY, sha256='0' * 64, bogus=1)


def test_the_equipment_bay_generator_default_is_unchanged_and_rejects_other_backends():
    from engineering.equipment_bay_adapter import EquipmentBayAdapter
    assert EquipmentBayAdapter().backend == 'occt'
    assert EquipmentBayAdapter(backend=NATIVE).backend == NATIVE
    with pytest.raises(ValueError):
        EquipmentBayAdapter(backend='picogk')


def test_a_native_bay_generator_never_constructs_the_occt_adapter(monkeypatch):
    import engineering.program.adapters.native_bay as native_bay
    import engineering.program.adapters.occt as occt
    from engineering.equipment_bay_adapter import EquipmentBayAdapter
    from engineering.program.kernel import BuildResult, Built
    from engineering.service import EngineeringUnavailable

    def boom(self, *args, **kwargs):
        raise AssertionError('a native bay generator must never construct the OCCT adapter')

    monkeypatch.setattr(occt.OcctAdapter, '__init__', boom)
    seen = []

    class FakeNative:
        def __init__(self, **kw):
            seen.append(('init', kw))

        async def build(self, plan, ctx):
            seen.append(('build', plan.backend, plan.capability_id))
            return Built(BuildResult(backend=NATIVE, adapter_version='x', mode='native', capability_id=BAY,
                                     capability_version='1.0.0', outcome='unavailable',
                                     reasons=('runtime_missing',)))

    monkeypatch.setattr(native_bay, 'NativeBayAdapter', FakeNative)
    with pytest.raises(EngineeringUnavailable):
        asyncio.run(EquipmentBayAdapter(backend=NATIVE).evaluate(_candidate()))
    assert seen[-1] == ('build', NATIVE, BAY)


def test_an_occt_bay_generator_still_builds_with_the_occt_adapter(monkeypatch):
    import engineering.program.adapters.occt as occt
    from engineering.equipment_bay_adapter import EquipmentBayAdapter
    from engineering.service import EngineeringUnavailable
    seen = []

    class FakeOcct:
        def __init__(self, **kw):
            seen.append(kw)

        async def build(self, plan, ctx):
            seen.append(plan.backend)
            raise EngineeringUnavailable('stop')

    monkeypatch.setattr(occt, 'OcctAdapter', FakeOcct)
    candidate = generator_candidates(compile_source(
        (native_source()).replace(b'backend = "mirum-native"', b'backend = "occt"')).brief_content)[0]
    with pytest.raises(EngineeringUnavailable):
        asyncio.run(EquipmentBayAdapter().evaluate(candidate))
    assert seen == [{'capability': BAY}, 'occt']


def test_the_programs_runtime_registers_the_native_bay_under_its_own_key():
    from pathlib import Path
    # read as text: importing engineering.api_programs needs fastapi, which the host venv lacks
    source = (Path(__file__).resolve().parents[1] / 'engineering' / 'api_programs.py').read_text()
    assert "(BAY_ID, 'mirum-native')" in source and "EquipmentBayAdapter(backend='mirum-native')" in source
    assert 'engineering.jobs.generators.setdefault(BAY_ID, EquipmentBayAdapter())' in source  # OCCT key unchanged


def test_a_native_bay_job_with_no_native_generator_is_unavailable_and_never_occt():
    from types import SimpleNamespace
    from engineering.jobs import JobController, UnavailableCapability

    class Boom:
        def __init__(self, *a, **k):
            raise AssertionError('another adapter was constructed for a native bay job')

    brief = SimpleNamespace(content=SimpleNamespace(capability=SimpleNamespace(id=BAY)))
    controller = SimpleNamespace(generators={BAY: Boom, (BAY, 'occt'): Boom}, adapter=Boom)
    with pytest.raises(UnavailableCapability):
        JobController._adapter_for(controller, brief, NATIVE)  # a missing generator is unavailable
    marker = object()
    controller.generators[(BAY, NATIVE)] = marker
    assert JobController._adapter_for(controller, brief, NATIVE) is marker  # the routed generator
    assert JobController._adapter_for(controller, brief, 'occt') is Boom  # the OCCT path is untouched
