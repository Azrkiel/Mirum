"""J1: typed requirements record built from REA requirements without a model."""
import pytest
from hypothesis import given, settings, strategies as st

from schemas import DesignRequirements
from tests.hypothesis_profiles import examples
from verification.requirements_record import (RequirementsRecord, build_record, classify, parse_prompt_holes,
                                              parse_prompt_mass_limit, strict_density)

PURE = settings(max_examples=examples(200))


@pytest.mark.parametrize('name,role', [
    ('length_mm', ('envelope', 'length')), ('total_length_mm', ('envelope', 'length')),
    ('plate_thickness_mm', ('envelope', 'thickness')), ('outer_diameter_mm', ('envelope', 'diameter')),
    ('width', ('envelope', 'width')), ('overall_height_mm', ('envelope', 'height')),
    ('hole_diameter_mm', ('hole_diameter', None)), ('mounting_hole_diameter_mm', ('hole_diameter', None)),
    ('inner_diameter_mm', ('hole_diameter', None)), ('bore_diameter_mm', ('hole_diameter', None)),
    ('hole_count', ('hole_count', None)), ('number_of_holes', ('hole_count', None)),
    ('shaft_diameter_mm', ('unmeasurable', None)), ('wall_thickness_mm', ('unmeasurable', None)),
    ('flange_thickness_mm', ('unmeasurable', None)), ('fillet_radius_mm', ('unmeasurable', None)),
    ('hole_spacing_mm', ('unmeasurable', None)), ('slot_width_mm', ('unmeasurable', None)),
])
def test_classify(name, role):
    assert classify(name) == role


@pytest.mark.parametrize('prompt,expected', [
    ('plate with four 6 mm holes', [(4, 6.0)]),
    ('4x Ø6 holes and 2 x Ø8.5', [(4, 6.0), (2, 8.5)]),
    ('4 holes of 6 mm diameter', [(4, 6.0)]),
    ('two 5mm mounting holes', [(2, 5.0)]),
    ('8 holes', [(8, None)]),
    ('4x M6 holes', [(4, None)]),
    ('a plate', []),
    ('a hole saw', []),
])
def test_prompt_holes(prompt, expected):
    holes, _ = parse_prompt_holes(prompt)
    assert [(h.count, h.diameter_mm) for h in holes] == expected


def test_thread_sizes_are_unmeasurable_not_guessed():
    holes, issues = parse_prompt_holes('4x M6 holes')
    assert holes[0].diameter_mm is None and issues[0].reason == 'thread_size_without_diameter'


@pytest.mark.parametrize('prompt,limit', [
    ('under 200 g', 0.2), ('max mass 1.5 kg', 1.5), ('weighs less than 2 kg', 2.0),
    ('no more than 350 grams', 0.35), ('mass limit of 0.8 kg', 0.8), ('a 200 g weight', None), ('nothing', None),
])
def test_mass_limits(prompt, limit):
    got, _ = parse_prompt_mass_limit(prompt)
    assert got == pytest.approx(limit) if limit is not None else got is None


def test_conflicting_mass_limits_are_unmeasurable():
    got, issues = parse_prompt_mass_limit('under 200 g, and max mass 1 kg')
    assert got is None and issues[0].reason == 'conflicting_mass_limits'


def test_strict_density_never_falls_back():
    assert strict_density('aluminium') == ('aluminum', 2700.0)
    assert strict_density('Stainless') == ('stainless_steel', 7900.0)
    assert strict_density('unobtainium') == ('unobtainium', None)
    assert strict_density(None) == (None, None)


def test_build_plate_record():
    req = DesignRequirements(primary_function='plate', material_class='steel',
                             key_dimensions={'length_mm': 100, 'width_mm': 60, 'thickness_mm': 5, 'hole_diameter_mm': 6})
    rec = build_record(req, 'A 100 x 60 x 5 mm steel plate with four 6 mm holes, under 400 g', reviewed=False)
    assert not rec.reviewed and rec.as_reviewed().reviewed
    assert [(d.kind, d.value_mm) for d in rec.dimensions] == [('length', 100.0), ('thickness', 5.0), ('width', 60.0)]
    assert [(h.count, h.diameter_mm) for h in rec.holes] == [(4, 6.0)]
    assert rec.mass_limit_kg == pytest.approx(0.4) and rec.density_kg_m3 == 7850.0 and not rec.unmeasurable


def test_unclassified_items_are_kept_as_unmeasurable():
    req = DesignRequirements(primary_function='x', key_dimensions={'length_mm': 10, 'fillet_radius_mm': 2,
                                                                   'bad_mm': -1})
    rec = build_record(req, 'x')
    assert {(u.item, u.reason) for u in rec.unmeasurable} == {('fillet_radius_mm', 'unclassified_dimension'),
                                                             ('bad_mm', 'non_positive_value')}


def test_conflicting_hole_counts():
    req = DesignRequirements(primary_function='x', key_dimensions={'length_mm': 10, 'hole_count': 6})
    rec = build_record(req, 'plate with four holes')
    assert any(u.reason == 'conflicting_hole_counts' for u in rec.unmeasurable)


def test_mass_limit_without_a_known_material_is_unmeasurable():
    rec = build_record(DesignRequirements(primary_function='x', key_dimensions={'length_mm': 10}), 'under 100 g')
    assert any(u.reason == 'unknown_material' for u in rec.unmeasurable)


NAMES = st.sampled_from(['length_mm', 'width_mm', 'height', 'hole_diameter_mm', 'hole_count', 'shaft_diameter',
                         'outer_diameter_mm', 'fillet', 'x', '', 'a b c'])
VALUES = st.one_of(st.floats(allow_nan=True, allow_infinity=True), st.integers(-5, 2000))


@PURE
@given(st.dictionaries(NAMES, VALUES, max_size=6), st.text(max_size=200),
       st.sampled_from([None, 'steel', 'aluminum', 'unobtainium', '']))
def test_builder_is_total_deterministic_and_order_independent(dims, prompt, material):
    try:
        req = DesignRequirements(primary_function='x', key_dimensions=dims or None, material_class=material)
    except Exception:
        return
    a = build_record(req, prompt)
    assert isinstance(a, RequirementsRecord)
    assert a == build_record(req, prompt)
    reordered = DesignRequirements(primary_function='x', key_dimensions=dict(reversed(list(dims.items()))) or None,
                                   material_class=material)
    b = build_record(reordered, prompt)
    assert (a.dimensions, a.holes, a.unmeasurable, a.mass_limit_kg) == (b.dimensions, b.holes, b.unmeasurable,
                                                                        b.mass_limit_kg)
    assert RequirementsRecord.model_validate_json(a.model_dump_json()) == a


def test_none_requirements():
    rec = build_record(None, '')
    assert rec.stated_count() == 0 and not rec.reviewed
