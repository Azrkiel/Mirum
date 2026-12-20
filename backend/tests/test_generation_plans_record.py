"""A stored plan keeps the requirements record that was shown for review (unification J1, D9).

``/generate`` resolves the plan through ``GenerationPlans.lookup``. If the record is lost there, the
pipeline rebuilds an unreviewed one and no result can reach L1 through the real endpoints.
"""
from hypothesis import given, settings, strategies as st

from generation_plans import GenerationPlan, GenerationPlans, PlanBinding
from tests.hypothesis_profiles import examples
from schemas import AssemblyManifest, DesignRequirements, PartDefinition
from verification.requirements_record import build_record

BINDING = PlanBinding(b'session', 'chatgpt', 'fixture-model', 'A box')


def _plan(dimensions):
    requirements = DesignRequirements(primary_function='box', material_class='aluminum', key_dimensions=dimensions)
    manifest = AssemblyManifest(assembly_name='box', parts=[PartDefinition(
        part_id='box', description='box', anchor_tags=['>Z'])], mating_rules=[])
    return GenerationPlan(requirements, manifest, build_record(requirements, 'A box', reviewed=False))


@settings(max_examples=examples(50))
@given(st.dictionaries(st.sampled_from(['length_mm', 'width_mm', 'height_mm', 'fillet_radius_mm']),
                       st.floats(0.1, 5000, allow_nan=False)))
def test_lookup_returns_the_stored_record_every_time(dimensions):
    plans, plan = GenerationPlans(), _plan(dimensions)
    plan_id = plans.store(BINDING, plan, ttl=60)
    for _ in range(2):
        found = plans.lookup(plan_id, BINDING)
        assert found == plan
        assert found.record.as_reviewed().reviewed is True
        assert plan.record.reviewed is False


def test_lookup_without_a_record_stays_none():
    plans, plan = GenerationPlans(), _plan({})
    bare = GenerationPlan(plan.requirements, plan.manifest)
    assert plans.lookup(plans.store(BINDING, bare, ttl=60), BINDING).record is None
