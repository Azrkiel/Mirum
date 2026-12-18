"""Versioned, provider-free metadata for the checked-design capabilities.

This registry does not probe native availability or execute geometry. The beam
adapter lives in ``cantilever``; generator adapters resolve lazily from the
descriptor's import string. Importing this module loads only pydantic,
``cem.core`` and the pure-pydantic glider requirement models: no provider,
CadQuery, solver, trimesh, scipy or web framework (a test pins this).
"""
from __future__ import annotations

import importlib
import importlib.util
import json
from math import nextafter
from typing import TYPE_CHECKING, Annotated, Any, Literal, Protocol

from pydantic import StringConstraints, ValidationError

from cem.core import StrictModel
from cem.glider.requirements import GliderMissionRequirements
from .plate_spec import PLATE_NUMERICAL_V1
from .spec import CantileverSpec
from .thermal_bar import CHECKS as THERMAL_CHECKS, GEOMETRY_LIMIT_MM, VOLUME_RELATIVE_LIMIT
from vendor.mirum_kernel import thermal

if TYPE_CHECKING:
    from .contracts import CandidateSpec, EngineeringBrief, GeneratorCandidate


REQUIRED_CHECKS = (
    'native_geometry', 'dimensional_evidence_budget', 'independent_step_read',
    'independent_step_transfer', 'single_rectangular_solid', 'planar_faces',
    'finite_measurements', 'size_requirements', 'datum_frame', 'axis_aligned_faces',
    'rectangular_face_pairs', 'complete_prism_metrics', 'measured_root_section',
    'mesh_convergence', 'analytic_benchmark', 'equilibrium', 'small_deflection',
    'small_strain', 'stress_allowable', 'displacement_requirement',
)

UNSUPPORTED_FEATURES = (
    'holes', 'fillets', 'extra_bodies', 'varying_cross_section', 'other_supports',
    'other_loads', 'shear_deformation', 'fatigue', 'buckling', 'contact', 'thermal',
    'general_3d_stress', 'physical_material_qualification', 'manufacturing_variation',
    'standards_certification',
)


class NumericalPolicy(StrictModel):
    version: Literal['beam_numerical_v1'] = 'beam_numerical_v1'
    min_slenderness: float = 10.0
    max_displacement_span_ratio: float = 0.02
    max_strain: float = 0.005
    max_topology_tolerance_mm: float = 1e-6
    topology_to_dimensional_tolerance_ratio: float = 0.1
    dimension_guard_topology_multiplier: float = 2.0
    datum_budget_mm: float = 1e-6
    face_normal_error: float = 1e-9
    metric_absolute_error: float = 1e-6
    metric_relative_error: float = 1e-8
    convergence_relative_error: float = 1e-7
    analytic_relative_error: float = 1e-7
    equilibrium_relative_error: float = 1e-7
    mesh_elements: tuple[int, ...] = (4, 8, 16)
    min_dimensional_tolerance_mm: float = 1e-5
    max_dimensional_tolerance_mm: float = 0.1
    max_section_tolerance_ratio: float = 0.01
    max_length_mm: float = 10000.0
    max_section_mm: float = 1000.0
    max_modulus_mpa: float = 10000000.0
    max_allowable_mpa: float = 100000.0
    max_force_n: float = 100000000.0
    max_displacement_mm: float = 100.0


class ResourcePolicy(StrictModel):
    version: Literal['engineering_resources_v1'] = 'engineering_resources_v1'
    max_candidates: int = 4
    active_jobs: int = 1
    queue_size: int = 0
    native_stage_seconds: int = 30
    native_memory_mib: int = 1536
    native_output_bytes: int = 1048576
    overall_seconds: int = 420
    ai_calls: int = 1
    ai_repairs: int = 1
    ai_call_seconds: int = 45
    prompt_characters: int = 8000
    structured_response_bytes: int = 16 * 1024
    run_bytes: int = 32 * 1024**2
    retained_artifact_runs: int = 50
    storage_bytes: int = 512 * 1024**2
    bundle_retention_seconds: int = 6 * 3600
    state_retention_seconds: int = 7 * 86400
    api_processes: int = 1
    replicas: int = 1


class CapabilityDescriptor(StrictModel):
    id: Literal['rectangular_cantilever'] = 'rectangular_cantilever'
    version: Literal['1.0.0'] = '1.0.0'
    units: Literal['mm_N_MPa'] = 'mm_N_MPa'
    geometry_scope: str = 'single_solid_axis_aligned_rectangular_prism_positive_xyz'
    support: str = 'ideal_clamp_x0'
    load: str = 'static_transverse_positive_z_tip_force'
    physics_method: str = 'euler_bernoulli_beam_fem_v1'
    engineering_certified: Literal[False] = False
    standards: Literal['not_evaluated'] = 'not_evaluated'
    modes: tuple[str, ...] = ('fixed_design', 'bounded_thickness')
    selection_rule: str = 'smallest passing thickness in the reviewed set'
    required_inputs: tuple[str, ...] = (
        'fixed_length_width', 'digital_dimensional_tolerance', 'thickness_mode_and_choices',
        'tip_force', 'displacement_limit', 'elastic_modulus', 'allowable_stress',
        'material_and_allowable_reference', 'acknowledged_support_load_and_material_assumptions',
    )
    required_checks: tuple[str, ...] = REQUIRED_CHECKS
    exports: tuple[str, ...] = (
        'step', 'glb', 'source', 'brief', 'specification', 'attempts', 'report_json',
        'report_markdown', 'manifest', 'zip',
    )
    unsupported_features: tuple[str, ...] = UNSUPPORTED_FEATURES
    runtime_requirements: tuple[str, ...] = (
        'Linux bounded subprocesses', 'CadQuery 2.6.1', 'OCP 7.8.1.1.post1',
        'NumPy 2.2.6', 'mandatory native and beam evidence; probe before execution',
    )
    limitations: tuple[str, ...] = (
        'Homogeneous linear elasticity; ideal clamp; static transverse +Z end force at X=L',
        'Digital dimensional evidence; no physical testing, manufacturing release or standards conformity',
        'User-approved illustrative or sourced material values; no certified stock-property claim',
        'Required physics evidence cannot be replaced by geometry validity',
        'B01 reference search: 27.47 s and small artifacts; worst-case budgets remain unqualified',
        'V1 exports and operational limits are contracts for later consumers, not current API availability',
    )
    numerical: NumericalPolicy = NumericalPolicy()
    resources: ResourcePolicy = ResourcePolicy()


CAPABILITY = CapabilityDescriptor()


class UnsupportedCapability(ValueError):
    def as_dict(self) -> dict:
        return {'state': 'unsupported', 'reason': str(self)}


Sha256 = Annotated[str, StringConstraints(min_length=64, max_length=64, pattern=r'^[0-9a-f]{64}$')]
GENERATOR_SPEC_PREFIX = 'specification.'
# Payloads every generator package carries beside its own ``generator-*`` files.
GENERATOR_BASE_PAYLOADS = ('brief.json', 'selected_spec.json', 'attempts.json', 'report.json', 'report.md')
GENERATOR_DIAGNOSTIC_BASE = ('brief.json', 'attempts.json', 'report.json', 'report.md')
GENERATOR_PREFIX = 'generator-'
# Families the glider CEM can build. Pinned against ``cem.glider.model.SUPPORTED_FAMILIES``
# by a CI drift test; copied here so this registry imports no solver code.
GLIDER_SUPPORTED_FAMILIES = ('conventional', 't_tail', 'v_tail')
REGEN_MIN_VOXEL_SIZE_MM = 0.4


class PolicyReference(StrictModel):
    """A read-only snapshot of a constant owned by another module.

    No decision reads ``value``. A drift test resolves ``module.attribute`` and
    asserts equality, so a changed constant fails CI instead of drifting silently.
    Inline literals carry no module; ``source`` names ``file:line``.
    """
    name: str
    module: str | None = None
    attribute: str | None = None
    value: float | int | str | bool
    source: str

    def resolve(self):
        if self.module is None or self.attribute is None:
            raise ValueError('Inline policy literal has no importable owner')
        return getattr(importlib.import_module(self.module), self.attribute)


class ConditionalCheck(StrictModel):
    """A required check that exists only when a specification leaf has one value."""
    path: str
    equals: str
    check_id: str


def _leaf(payload: Any, path: str):
    for part in path.split('.'):
        if not isinstance(payload, dict) or part not in payload:
            return None
        payload = payload[part]
    return payload


def _leaves(payload: dict, prefix: str = '') -> list[str]:
    names = []
    for key in sorted(payload):
        name = f'{prefix}{key}'
        names += _leaves(payload[key], name + '.') if isinstance(payload[key], dict) and payload[key] else [name]
    return names


class GeneratorDescriptor(StrictModel):
    id: str
    version: str
    label: str
    numerical_version: str
    spec_schema: str
    base_checks: tuple[str, ...]
    conditional_checks: tuple[ConditionalCheck, ...] = ()
    unsupported_features: tuple[str, ...]
    refuse_with: str | None = None
    selection_rule: str
    numerical: tuple[PolicyReference, ...]
    runtime_limits: tuple[PolicyReference, ...]
    primary_artifact: str
    payloads: tuple[str, ...]
    adapter: str
    proposers: dict[str, str] = {}
    # What a passing run means (Wave E contract). Labels in the API, UI and package come from
    # this, never from the job outcome alone: "accepted" never reads as more than this claim.
    claim: Literal['geometry_checks_only', 'screening_only', 'checked_design', 'thermal_benchmark']
    engineering_certified: Literal[False] = False
    standards: Literal['not_evaluated'] = 'not_evaluated'
    limitations: tuple[str, ...]
    # The engineering budget binds every capability; only regen overrides run_bytes (owner decision Q1 a).
    resources: ResourcePolicy = ResourcePolicy()

    @property
    def all_check_ids(self) -> tuple[str, ...]:
        return self.base_checks + tuple(c.check_id for c in self.conditional_checks)

    def parse_spec(self, payload: dict):
        """Validate through the strict spec model's JSON boundary; errors propagate."""
        schema = resolve(self.spec_schema)
        encoded = json.dumps(payload, allow_nan=False)
        return (schema.model_validate_json(encoded) if hasattr(schema, 'model_validate_json')
                else schema.validate_json(encoded))

    def required_checks(self, specification: dict) -> tuple[str, ...]:
        return self.base_checks + tuple(c.check_id for c in self.conditional_checks
                                        if _leaf(specification, c.path) == c.equals)

    def review_fields(self, specification: dict) -> tuple[str, ...]:
        return tuple(GENERATOR_SPEC_PREFIX + name for name in _leaves(specification))

    def refuse(self, specification: Any) -> tuple[tuple[str, str], ...]:
        """Return ``(field, reason)`` for every unsupported request; empty means supported."""
        if self.refuse_with is None or not isinstance(specification, dict):
            return ()
        return tuple(resolve(self.refuse_with)(specification))

    def expected_limits(self, specification: dict) -> dict:
        """The closed limit table: ``{check_id: tuple[ComparisonLimit, ...]}``.

        Built only from this descriptor's pinned ``PolicyReference`` values and the
        reviewed specification, never from a generator report. A check absent from the
        table has no pinned limit set yet and can never be accepted.
        """
        from .contracts import ComparisonLimit
        pinned = {r.name: r.value for r in self.numerical}
        table = {}
        for check_id, rows in _LIMIT_TABLE[self.id](specification).items():
            table[check_id] = tuple(ComparisonLimit(name=name, unit=unit, comparison=comparison,
                                                    value=float(pinned[ref] if isinstance(ref, str) else ref))
                                    for name, unit, comparison, ref in rows)
        return table

    @property
    def diagnostic_payloads(self) -> tuple[str, ...]:
        return tuple(p for p in self.payloads if p.endswith('.json'))


class GliderCapabilitySpec(StrictModel):
    requirements: GliderMissionRequirements
    calibration_version: Sha256
    selection_rule: Literal['max_objective_value'] = 'max_objective_value'


# Closed limit tables: ``(limit name, unit, comparison, pinned constant name | literal)``.
# They hold only what section 5.3 and the pinned constants already fix. Each adapter PR
# completes its own table (all three are now complete): a check missing
# here cannot be accepted until then, so nothing is ever approved on a guessed limit.
DRAGSTER_STYLE_INDEX = {'wedge': 0, 'teardrop': 1, 'narrow_waist': 2}   # pinned to ``styles.REGISTRY`` by a test


def _dragster_limits(spec: dict) -> dict:
    """The 14 required checks, from ``dragsters.tolerances``, the ``validation_v2`` constants and the spec."""
    pinned = {r.name: r.value for r in DRAGSTER.numerical}
    bounds_tol = pinned['WEDGE_BOUNDS_TOL_MM' if spec.get('style') == 'wedge' else 'LOFT_BOUNDS_TOL_MM']
    wall_tol = pinned['WALL_DISTANCE_TOL_MM']
    # Same expressions the verifiers use: ``t - WALL_DISTANCE_TOL_MM`` and ``g - tol``.
    # The ``*_echo`` rows bind a value the report repeats to the reviewed spec, so the policy
    # (not only the adapter's constructor) refuses a report that echoes anything else.
    wall = (('min_wall_mm', 'mm', 'ge', float(spec.get('min_wall_mm', 0)) - wall_tol),
            ('required_wall_echo', 'mm', 'eq', float(spec.get('min_wall_mm', 0))))
    void = (('residual_void', 'mm3', 'le', 'VOID_TOLERANCE_MM3'),)
    side = float((spec.get('wheels') or {}).get('side_clearance_mm', 0))
    clearance = (('min_distance_mm', 'mm', 'ge', side - wall_tol),
                 ('max_intersection_volume_mm3', 'mm3', 'le', 'VOID_TOLERANCE_MM3'),
                 ('side_clearance_echo', 'mm', 'eq', side))
    # validation_v2 checks the wedge volume against max(0.1, 1e-6 * expected) in mm3 and the loft
    # styles against LOFT_VOLUME_REL_TOL * expected; the measurement is the excess over that threshold.
    volume = ((('volume_excess_mm3', 'mm3', 'le', 0.0),) if spec.get('style') == 'wedge'
              else (('volume_relative_error', 'ratio', 'le', 'LOFT_VOLUME_REL_TOL'),))
    return {
        'single_valid_solid': (('solid_count', 'count', 'eq', 1),),
        'absolute_bounds': (('bounds_deviation', 'mm', 'le', bounds_tol),),
        'symmetry': (('ymin_plus_ymax', 'mm', 'abs_le', bounds_tol), ('centroid_y', 'mm', 'abs_le', 'CENTROID_Y_TOL_MM')),
        'reference_volume': volume,
        'pocket_void': void, 'front_axle_void': void, 'rear_axle_void': void,
        'pocket_wall': wall, 'front_bore_wall': wall, 'rear_bore_wall': wall,
        'spec_revalidation': (('revalidated', 'count', 'eq', 1),
                              ('style_index', 'count', 'eq', DRAGSTER_STYLE_INDEX.get(spec.get('style'), -1))),
        'wheel_clearance_front': clearance, 'wheel_clearance_rear': clearance,
        # hardware.py: ``zmin >= g - tol and zmin > 0``; the strict part is its own 0/1 row.
        'body_above_ground': (('zmin_mm', 'mm', 'ge', float(spec.get('ground_clearance_mm', 0)) - bounds_tol),
                              ('zmin_positive', 'count', 'eq', 1),
                              ('ground_clearance_echo', 'mm', 'eq', float(spec.get('ground_clearance_mm', 0)))),
    }


def _regen_limits(spec: dict) -> dict:
    pinned = {r.name: r.value for r in REGEN.numerical}
    voxel = spec.get('voxel_size_mm', 0)
    # Same expression as ``RegenChamberSpec.min_feature_mm - voxel_size_mm`` in regen_mesh.
    floor = max(0.5, 4.0 * voxel) - voxel
    unresolved = ('unresolved', 'count', 'le', 0)
    wall = (('floor_applied', 'mm', 'eq', floor), ('stations_below_floor', 'count', 'le', 0), unresolved)
    channels = spec.get('channel_count', 0)
    return {
        'components': (('unexpected_components', 'count', 'le', 0),),
        'edge_manifold': (('edges_not_used_twice', 'count', 'le', 0),),
        'winding': (('directed_edge_conflicts', 'count', 'le', 0), ('non_positive_volume', 'count', 'le', 0)),
        'bbox': (('bbox_max_error', 'mm', 'le', pinned['BBOX_TOLERANCE_VOXELS'] * voxel),),
        'volume': (('volume_relative_error', 'ratio', 'le', 'VOLUME_TOLERANCE'),),
        'channel_count': (('channel_count', 'count', 'eq', channels), ('channel_count_max', 'count', 'eq', channels)),
        'hot_wall': wall, 'cold_wall': wall, 'rib': wall,
        'circuit_fidelity': (('nonconforming_patches', 'count', 'le', 0),
                             ('unsplit_over_radius_target', 'count', 'le', 0), unresolved),
        'circuit_coverage': (('failed_samples', 'count', 'le', 0), ('void_components', 'count', 'eq', 1), unresolved),
        'wall_thickness': (('violations', 'count', 'le', 0), ('marginal', 'count', 'le', 0),
                           ('too_deep', 'count', 'le', 0), ('exhausted', 'count', 'le', 0), unresolved),
        'evidence_binding': (('passed', 'count', 'eq', 1), ('geometry_source_picogk_builder', 'count', 'eq', 1),
                             ('not_certified', 'count', 'eq', 1)),
    }


def _glider_limits(spec: dict) -> dict:
    """Every glider check, from the ``cem/evidence.validate`` floors (pinned names) and the spec.

    Literals not in ``GLIDER.numerical`` carry their ``backend/cem/evidence.py`` line:
    spar enclosure tolerance 2e-7 (:67), root inertia floor 1e-16 (:264), stress slack
    ``1+1e-5`` (:263). Counts of 0 are "no failure" tallies of the report's own flags.
    """
    construction = _leaf(spec, 'requirements.construction')
    max_mass = _leaf(spec, 'requirements.constraints.max_mass_kg')
    table = {
        'discovery_archive': (('archive_elites', 'count', 'ge', 1),),
        'candidate_selection': (('candidates', 'count', 'ge', 1),),
        'design_binding': (('binding_mismatches', 'count', 'eq', 0),),
        'closure': (('closure_failures', 'count', 'eq', 0),),
        'part_accounting': (('bundle_parts', 'count', 'ge', 'parts_min'),
                            ('part_count_headroom', 'count', 'ge', 0),
                            ('part_accounting_failures', 'count', 'eq', 0)),
        'spar_enclosure': (('spar_enclosure_tolerance_m', 'm', 'le', 2e-7),
                           ('spar_enclosure_excess_m', 'm', 'le', 0),
                           ('spar_enclosure_failures', 'count', 'eq', 0)),
        'mass_closure': (('mass_relative_error', 'ratio', 'le', 'mass_relative_error_max'),),
        'measured_mass_aero': (('measured_mass_kg', 'kg', 'le', max_mass if isinstance(max_mass, (int, float)) else 0.5),
                               ('measured_mass_aero_invalid', 'count', 'eq', 0)),
        'validity_envelope': (('min_station_reynolds', 'ratio', 'ge', 'min_station_reynolds'),
                              ('min_confidence', 'ratio', 'ge', 'min_confidence')),
        'spar_structure': (('spar_stress_to_allowable', 'ratio', 'le', 1.0 + 1e-5),
                           ('measured_spar_root_inertia_m4', 'm4', 'ge', 1e-16),
                           ('spar_structure_failures', 'count', 'eq', 0)),
        'uncertainty_bands': (('uncertainty_samples', 'count', 'eq', 'uncertainty_samples'),
                              ('sustained_samples', 'count', 'eq', 0),
                              ('band_violations', 'count', 'eq', 0)),
        'minimum_performance': (('minimum_performance_failures', 'count', 'eq', 0),),
        'artifact_binding': (('artifact_hash_mismatches', 'count', 'eq', 0),
                             ('bundle_bytes', 'count', 'le', 'artifact_bytes_max')),
    }
    if construction == 'foam_core_wing_v1':
        table['foam_core'] = (('foam_core_failures', 'count', 'eq', 0),)
    if construction == 'segmented_foam_wing_v1':
        table['segmented_structure'] = (('segmented_structure_failures', 'count', 'eq', 0),)
    return table


def _plate_limits(spec: dict) -> dict:
    """The 13 required plate checks, from ``plate_spec.PLATE_NUMERICAL_V1`` (never retyped) and the reviewed brief.

    Every check carries an ``evaluated`` count: a check not reached because an earlier guard or check
    rejected the decisive candidate is not evaluated, hence failed. The 6 is the six faces of the box
    ``plate_verify`` demands. Two-sided guards are split into a lower and an upper row.
    """
    p = PLATE_NUMERICAL_V1
    requirements = spec.get('requirements') or {}
    tol = float(requirements.get('dimensional_tolerance_mm', 0))
    evaluated = ('evaluated', 'count', 'eq', 1)
    return {
        'thin_ratio': (evaluated, ('width_to_thickness', 'ratio', 'ge', p['thin_ratio_min'])),
        'aspect_ratio': (evaluated, ('aspect_ratio_lower', 'ratio', 'ge', p['aspect_ratio_min']),
                         ('aspect_ratio_upper', 'ratio', 'le', p['aspect_ratio_max'])),
        'material': (evaluated, ('poissons_ratio_lower', 'ratio', 'ge', p['poissons_ratio_min']),
                     ('poissons_ratio_upper', 'ratio', 'le', p['poissons_ratio_max']),
                     ('youngs_modulus_positive', 'count', 'eq', 1)),
        'geometry': (evaluated, ('solid_count', 'count', 'eq', 1), ('face_count', 'count', 'eq', 6),
                     ('planar_face_count', 'count', 'eq', 6), ('axis_aligned_face_count', 'count', 'eq', 6),
                     ('dimension_error_mm', 'mm', 'le', tol), ('origin_offset_mm', 'mm', 'le', tol),
                     ('volume_relative_error', 'ratio', 'le', p['geometry_volume_relative'])),
        'small_deflection': (evaluated, ('deflection_to_thickness', 'ratio', 'le', p['small_deflection_max_ratio'])),
        'equilibrium': (evaluated, ('equilibrium_relative_error', 'ratio', 'le', p['equilibrium'])),
        'mesh_convergence_deflection': (evaluated, ('deflection_relative_change', 'ratio', 'le',
                                                    p['mesh_convergence_deflection'])),
        'mesh_convergence_stress': (evaluated, ('stress_relative_change', 'ratio', 'le', p['mesh_convergence_stress'])),
        'symmetry': (evaluated, ('quarter_model_by_construction', 'count', 'eq', 1)),
        'benchmark_deflection': (evaluated, ('deflection_reference_error', 'ratio', 'le', p['benchmark_deflection'])),
        'benchmark_stress': (evaluated, ('stress_reference_error', 'ratio', 'le', p['benchmark_stress'])),
        'deflection_limit': (evaluated, ('deflection_with_shear_allowance_mm', 'mm', 'le',
                                         float(requirements.get('max_deflection_mm', 0)))),
        'stress_limit': (evaluated, ('von_mises_max_mpa', 'MPa', 'le',
                                     float(requirements.get('allowable_stress_mpa', 0)))),
    }


def _bay_limits(spec):
    return {
        'bay_envelope': (('length', 'mm', 'le', spec['length_mm']),
                         ('width', 'mm', 'le', spec['width_mm'])),
        'mounting_alignment': (('max_offset', 'mm', 'le', 0.05),
                               ('correspondences', 'count', 'eq', 4 * spec['module_count'])),
        'occurrence_binding': (('diagnostics', 'count', 'eq', 0),),
    }


def _editable_plate_limits(_spec):
    return {check: (('diagnostics', 'count', 'eq', 0),)
            for check in ('plate_envelope', 'plate_bores', 'plate_binding')}


def _thermal_limits(spec):
    complete = ('stage_complete', 'count', 'eq', 'complete')
    return {
        'bar_geometry': (('bounds_error', 'mm', 'le', 'bounds_mm'),
                         ('volume_error', 'ratio', 'le', 'volume_relative'),
                         ('face_mismatches', 'count', 'eq', 'no_mismatch')),
        'conduction': (complete, ('rise_error', 'ratio', 'le', 'rise_relative'),
                       ('refinement_change', 'ratio', 'le', 'refinement_inclusive'),
                       ('heat_imbalance', 'ratio', 'le', 'heat_imbalance')),
        'expansion': (complete, ('expansion_error', 'ratio', 'le', 'expansion_relative'),
                      ('uniform_error', 'ratio', 'le', 'expansion_relative'),
                      ('refinement_change', 'ratio', 'le', 'refinement_inclusive'),
                      ('transfer_error', 'delta_K', 'le', 'transfer_delta_k'),
                      ('coverage', 'ratio', 'eq', 'complete')),
        'clearance': (complete, ('absolute_error', 'mm', 'le', 'clearance_mm'),
                      ('remaining_gap', 'mm', 'ge', spec['clearance_allowance_mm'])),
    }


_LIMIT_TABLE = {'thermal_bar': _thermal_limits, 'editable_plate': _editable_plate_limits,
                'equipment_bay': _bay_limits, 'co2_dragster': _dragster_limits, 'regen_chamber': _regen_limits, 'glider_cem': _glider_limits,
                'rectangular_plate': _plate_limits}


def refuse_dragster(spec: dict):
    if spec.get('schema_version') == 1:
        yield 'specification.schema_version', 'Version 1 dragster specs stay on the original endpoint; v1 checked runs need schema_version 2'
    if spec.get('stock') is not None:
        yield 'specification.stock', 'Stock containment is not one of the pinned required checks; remove the stock block'


def refuse_regen(spec: dict):
    voxel = spec.get('voxel_size_mm')
    if isinstance(voxel, (int, float)) and not isinstance(voxel, bool) and voxel < REGEN_MIN_VOXEL_SIZE_MM:
        yield 'specification.voxel_size_mm', f'Voxel sizes below {REGEN_MIN_VOXEL_SIZE_MM} mm are not supported'


def refuse_glider(spec: dict):
    requirements = spec.get('requirements')
    if not isinstance(requirements, dict):
        return
    environment = requirements.get('environment')
    if isinstance(environment, dict) and (environment.get('kind') in ('thermal', 'ridge')
                                          or environment.get('thermal') or environment.get('ridge')):
        yield 'specification.requirements.environment', 'Thermal and ridge environments are not supported'
    discovery = requirements.get('discovery')
    families = discovery.get('families', 'all') if isinstance(discovery, dict) else 'all'
    if families == 'all' or (isinstance(families, list) and not set(families) <= set(GLIDER_SUPPORTED_FAMILIES)):
        yield ('specification.requirements.discovery.families',
               'List only supported families explicitly: ' + ', '.join(GLIDER_SUPPORTED_FAMILIES))


def _ref(name, module, attribute, value, source):
    return PolicyReference(name=name, module=module, attribute=attribute, value=value, source=source)


def _inline(name, value, source):
    return PolicyReference(name=name, value=value, source=source)


_TOL = 'backend/dragsters/tolerances.py'
_VAL = 'backend/dragsters/validation_v2.py'
_MESH = 'backend/engineering/regen_mesh.py'
_RSPEC = 'backend/engineering/regen_spec.py'
_EVID = 'backend/cem/evidence.py'

DRAGSTER = GeneratorDescriptor(
    id='co2_dragster', version='2.0.0', label='CO2 dragster body (specification v2)',
    numerical_version='co2_dragster_numerical_v1',
    spec_schema='dragsters.spec_v2:SPEC_V2_ADAPTER',
    base_checks=('single_valid_solid', 'absolute_bounds', 'symmetry', 'reference_volume',
                 'pocket_void', 'front_axle_void', 'rear_axle_void', 'pocket_wall',
                 'front_bore_wall', 'rear_bore_wall', 'spec_revalidation',
                 'wheel_clearance_front', 'wheel_clearance_rear', 'body_above_ground'),
    unsupported_features=('schema_version_1', 'styles_outside_registry', 'stock_containment',
                          'wheels_or_hardware_as_step_parts',
                          'fillets', 'spoilers', 'decals', 'performance_claims', 'competition_legality_claims'),
    refuse_with='engineering.capabilities:refuse_dragster',
    selection_rule='single reviewed specification',
    numerical=(
        _ref('LOFT_VOLUME_REL_TOL', 'dragsters.tolerances', 'LOFT_VOLUME_REL_TOL', 0.010, _TOL),
        _ref('LOFT_BOUNDS_TOL_MM', 'dragsters.tolerances', 'LOFT_BOUNDS_TOL_MM', 0.05, _TOL),
        _ref('WEDGE_BOUNDS_TOL_MM', 'dragsters.tolerances', 'WEDGE_BOUNDS_TOL_MM', 0.01, _TOL),
        _ref('WALL_DISTANCE_TOL_MM', 'dragsters.tolerances', 'WALL_DISTANCE_TOL_MM', 0.01, _TOL),
        _ref('VOID_TOLERANCE_MM3', 'dragsters.tolerances', 'VOID_TOLERANCE_MM3', 0.001, _TOL),
        _ref('STATION_STEP_MM', 'dragsters.tolerances', 'STATION_STEP_MM', 10.0, _TOL),
        _ref('CROWN_POINTS', 'dragsters.tolerances', 'CROWN_POINTS', 33, _TOL),
        _ref('CENTROID_Y_TOL_MM', 'dragsters.validation_v2', 'CENTROID_Y_TOL_MM', 0.01, _VAL),
        _ref('AXIS_TOL_MM', 'dragsters.validation_v2', 'AXIS_TOL_MM', 1e-3, _VAL),
        _ref('RADIUS_TOL_MM', 'dragsters.validation_v2', 'RADIUS_TOL_MM', 1e-4, _VAL),
        _ref('PLANE_TOL_MM', 'dragsters.validation_v2', 'PLANE_TOL_MM', 1e-4, _VAL),
        _ref('PARALLEL_TOL', 'dragsters.validation_v2', 'PARALLEL_TOL', 1e-9, _VAL),
        _ref('SAMPLE_STEP_MM', 'dragsters.validation_v2', 'SAMPLE_STEP_MM', 0.25, _VAL),
        _ref('PROBE_MARGIN_MM', 'dragsters.validation_v2', 'PROBE_MARGIN_MM', 0.05, _VAL),
        _inline('WEDGE_VOLUME_ABS_TOL_MM3', 0.1, _VAL + ':197'),
        _inline('WEDGE_VOLUME_REL_TOL', 1e-6, _VAL + ':197')),
    runtime_limits=(
        _inline('ProcessRunner.timeout_s', 30, 'backend/dragsters/service.py:48'),
        _inline('ProcessRunner.memory_mb', 1536, 'backend/dragsters/service.py:48'),
        _inline('ProcessRunner.output_limit_bytes', 1048576, 'backend/dragsters/service.py:48')),
    primary_artifact='generator-body.step',
    payloads=('generator-spec.json', 'generator-report.json', 'generator-body.step', 'generator-preview.glb'),
    adapter='engineering.dragster_adapter:DragsterAdapter',
    claim='geometry_checks_only',
    proposers={'rules': 'engineering.dragster_proposer:RulesProposer',
               'ai': 'engineering.dragster_proposer:AiProposer'},
    limitations=('Digital geometry checks of a parametric body; no aerodynamic, performance or competition-legality claim',
                 'Verifier failures end as unavailable without a package; no rejected report is written',
                 'Runs past 420 s or 32 MiB are unavailable here; the original endpoint still serves them'))

REGEN = GeneratorDescriptor(
    id='regen_chamber', version='1.0.0', label='Regenerative-cooled chamber geometry',
    numerical_version='regen_chamber_numerical_v1',
    spec_schema='engineering.regen_spec:RegenChamberSpec',
    base_checks=('components', 'edge_manifold', 'winding', 'bbox', 'volume', 'channel_count',
                 'hot_wall', 'cold_wall', 'rib', 'circuit_fidelity', 'circuit_coverage',
                 'wall_thickness', 'evidence_binding'),
    unsupported_features=('voxel_size_below_0.4_mm', 'step_export', 'gas_dynamics', 'thermal_analysis',
                          'structural_analysis', 'manufacturing_analysis'),
    refuse_with='engineering.capabilities:refuse_regen',
    selection_rule='single reviewed specification',
    numerical=(
        _ref('VOLUME_TOLERANCE', 'engineering.regen_mesh', 'VOLUME_TOLERANCE', 0.02, _MESH),
        _ref('BBOX_TOLERANCE_VOXELS', 'engineering.regen_mesh', 'BBOX_TOLERANCE_VOXELS', 2.0, _MESH),
        _ref('STATION_COUNT', 'engineering.regen_mesh', 'STATION_COUNT', 7, _MESH),
        _ref('SPECK_VOLUME_MM3', 'engineering.regen_mesh', 'SPECK_VOLUME_MM3', 1e-3, _MESH),
        _ref('WP_MAX_ADAPT_LEAVES', 'engineering.regen_mesh', 'WP_MAX_ADAPT_LEAVES', 50000, _MESH),
        _ref('WP_LEAF_BUDGET', 'engineering.regen_mesh', 'WP_LEAF_BUDGET', 40000000, _MESH),
        _ref('WP_PAIR_BUDGET', 'engineering.regen_mesh', 'WP_PAIR_BUDGET', 60000000, _MESH),
        _ref('WP_MEMORY_BUDGET', 'engineering.regen_mesh', 'WP_MEMORY_BUDGET', 1536 << 20, _MESH),
        _ref('WP_NEIGHBOR_BUDGET', 'engineering.regen_mesh', 'WP_NEIGHBOR_BUDGET', 20000, _MESH),
        _ref('WP_COVERAGE_BUDGET', 'engineering.regen_mesh', 'WP_COVERAGE_BUDGET', 60000000, _MESH),
        _ref('WP_QUEUE_BUDGET', 'engineering.regen_mesh', 'WP_QUEUE_BUDGET', 100000, _MESH),
        _ref('WP_SCRATCH_BUDGET', 'engineering.regen_mesh', 'WP_SCRATCH_BUDGET', 32 << 20, _MESH),
        _ref('MAX_SLOPE', 'engineering.regen_spec', 'MAX_SLOPE', 0.7002075382097097, _RSPEC),
        _ref('MAX_BOUNDING_VOXELS', 'engineering.regen_spec', 'MAX_BOUNDING_VOXELS', 3e8, _RSPEC)),
    runtime_limits=(
        _ref('BUILDER_TIMEOUT_S', 'engineering.regen_cli', 'BUILDER_TIMEOUT_S', 600, 'backend/engineering/regen_cli.py'),
        _inline('JobRunner.timeout_s', 900, 'backend/engineering/regen_web.py:64'),
        _inline('JobRunner.output_limit_bytes', 1 << 30, 'backend/engineering/regen_web.py:64'),
        _inline('worker.RLIMIT_AS_bytes', 4 << 30, 'backend/engineering/regen_web.py:385')),
    primary_artifact='generator-cleaned.stl',
    payloads=('generator-cleaned.stl', 'generator-report.json', 'generator-spec.canonical.json'),
    adapter='engineering.regen_adapter:RegenAdapter',
    claim='geometry_checks_only',
    # E05 (Wave E P3) installs this module; until then the declared proposer is "not installed".
    proposers={'ai': 'engineering.regen_proposer:AiProposer'},
    limitations=('Geometry only: no gas dynamics, thermal, structural or manufacturing analysis',
                 'Simplified C1 cosine contour, not an optimized nozzle',
                 'Cancelling a run leaves the builder process to its own time limit',
                 'Runs past 420 s or 256 MiB are unavailable here; the original endpoint still serves them'),
    # Reference cleaned STL is 68-108 MB, over the 32 MiB default. Owner decision 2026-11-19 (Q1 a):
    # regen-only run_bytes = 256 MiB; storage_bytes and every other limit are unchanged.
    resources=ResourcePolicy(run_bytes=256 * 1024**2))

GLIDER = GeneratorDescriptor(
    id='glider_cem', version='1.0.0', label='Glider CEM discovery and design',
    numerical_version='glider_cem_numerical_v1',
    spec_schema='engineering.capabilities:GliderCapabilitySpec',
    base_checks=('discovery_archive', 'candidate_selection', 'design_binding', 'closure',
                 'part_accounting', 'spar_enclosure', 'mass_closure', 'measured_mass_aero',
                 'validity_envelope', 'spar_structure', 'uncertainty_bands', 'minimum_performance',
                 'artifact_binding'),
    conditional_checks=(
        ConditionalCheck(path='requirements.construction', equals='foam_core_wing_v1', check_id='foam_core'),
        ConditionalCheck(path='requirements.construction', equals='segmented_foam_wing_v1',
                         check_id='segmented_structure')),
    unsupported_features=('thermal_or_ridge_environment', 'families_outside_supported_set', 'shape_comparison',
                          'flight_test_calibration_updates', 'novel_shapes', 'picogk_builder',
                          'manufacturing_readiness', 'certification'),
    refuse_with='engineering.capabilities:refuse_glider',
    selection_rule='max_objective_value',
    numerical=(
        _inline('min_station_reynolds', 30000.0, _EVID + ':268'),
        _inline('min_confidence', 0.8, _EVID + ':267'),
        _inline('mass_relative_error_max', 0.05, _EVID + ':258'),
        _inline('spar_stress_allowable_factor_slack', 1e-5, _EVID + ':263'),
        _inline('uncertainty_samples', 200, _EVID + ':270'),
        _inline('parts_min', 3, _EVID + ':281'),
        _inline('parts_max', 16, _EVID + ':280'),
        _inline('parts_max_segmented', 32, _EVID + ':280'),
        _inline('artifact_bytes_max', 64 * 1024 * 1024, _EVID + ':304')),
    runtime_limits=(),
    primary_artifact='generator-bundle.zip',
    payloads=('generator-bundle.zip', 'generator-result.json'),
    adapter='engineering.glider_adapter:GliderAdapter',
    claim='screening_only',
    # E05 (Wave E P3) installs this module; until then the declared proposer is "not installed".
    proposers={'ai': 'engineering.glider_proposer:AiProposer'},
    limitations=('Reduced-order computational model; verified_gain and manufacturing_ready stay false',
                 'Floors are inline literals in cem/evidence.py; implementation_sha256 in each report binds them',
                 'Runs past 420 s or 32 MiB are unavailable here; the original endpoint still serves them'))

# Rectangular plate bending (E03). Own block: every number is a scalar item of
# ``plate_spec.PLATE_NUMERICAL_V1``, read programmatically and never retyped here.
_PLATE_NUMERICAL_SOURCE = 'backend/engineering/plate_spec.py:PLATE_NUMERICAL_V1'
# Execution order of ``plate_verify``: the first failed check in this list is the real rejection.
PLATE_CHECK_ORDER = ('thin_ratio', 'aspect_ratio', 'material', 'geometry', 'small_deflection', 'equilibrium',
                     'mesh_convergence_deflection', 'mesh_convergence_stress', 'symmetry',
                     'benchmark_deflection', 'benchmark_stress', 'deflection_limit', 'stress_limit')

PLATE = GeneratorDescriptor(
    id='rectangular_plate', version='1.0.0', label='Rectangular plate under uniform pressure',
    numerical_version=PLATE_NUMERICAL_V1['version'],
    spec_schema='engineering.plate_spec:PlateBrief',
    base_checks=PLATE_CHECK_ORDER,
    unsupported_features=('holes_or_cutouts', 'stiffeners_or_ribs', 'thickness_variation',
                          'mixed_or_partial_edge_conditions', 'free_edges', 'point_supports',
                          'corner_lift_off', 'large_deflection', 'buckling_or_in_plane_loads', 'laminates',
                          'composites', 'anisotropy', 'sandwich_panels', 'dynamic_or_impact_loads', 'fatigue',
                          'contact', 'thermal_loads', 'non_uniform_or_point_loads',
                          'thick_plate_shear_deformation', 'plasticity', 'manufacturing_variation',
                          'physical_material_qualification', 'standards_certification'),
    selection_rule='smallest passing thickness in the reviewed set',
    numerical=tuple(_inline(name, value, _PLATE_NUMERICAL_SOURCE) for name, value in PLATE_NUMERICAL_V1.items()
                    if isinstance(value, (int, float, str)) and not isinstance(value, bool)),
    runtime_limits=(
        _inline('ProcessRunner.timeout_s', 30, 'backend/engineering/service.py:34'),
        _inline('ProcessRunner.memory_mb', 1536, 'backend/engineering/service.py:34'),
        _inline('ProcessRunner.output_limit_bytes', 1048576, 'backend/engineering/service.py:34')),
    primary_artifact='generator-body.step',
    payloads=('generator-body.step', 'generator-report.json', 'generator-spec.canonical.json'),
    adapter='engineering.plate_adapter:PlateAdapter',
    claim='checked_design',
    proposers={},
    limitations=('Kirchhoff thin-plate theory; transverse shear is covered only by the stated deflection allowance',
                 'Simply supported: edges and corners are held against lift; the corner hold-down forces are reported, not designed away',
                 'Clamped: ideal rigid clamp on all four edges',
                 'Small deflection, linear elastic, uniform pressure and one uniform edge condition only',
                 'No safety factor is applied: the allowable stress and deflection are the user design limits',
                 'Digital checks only; no physical validation, material certification, manufacturing variation or standards conformity'))

EQUIPMENT_BAY = GeneratorDescriptor(
    id='equipment_bay', version='1.0.0', label='Equipment bay',
    numerical_version='equipment_bay_numerical_v1',
    spec_schema='engineering.equipment_bay:EquipmentBaySpec',
    base_checks=('bay_envelope', 'mounting_alignment', 'occurrence_binding'),
    unsupported_features=('noncatalog_parts', 'arbitrary_layout', 'physical_fit'),
    selection_rule='first fitting uniform orientation from the reviewed pair',
    numerical=(), runtime_limits=(),
    primary_artifact='generator-body.step',
    payloads=('generator-body.step', 'generator-bom.json', 'generator-report.json'),
    adapter='engineering.equipment_bay_adapter:EquipmentBayAdapter',
    claim='geometry_checks_only',
    limitations=('Digital geometry criteria for two rows and a uniform 0° or 90° orientation',),
)

EDITABLE_PLATE = GeneratorDescriptor(
    id='editable_plate', version='1.0.0', label='Editable four-bore plate',
    numerical_version='editable_plate_numerical_v1',
    spec_schema='engineering.editable_plate:EditablePlateSpec',
    base_checks=('plate_envelope', 'plate_bores', 'plate_binding'),
    unsupported_features=('nonrectangular_stock', 'blind_bores', 'physical_fit', 'structural_analysis'),
    selection_rule='rebuild the reviewed width and hole placement intent',
    numerical=(
        _inline('length_mm', 1e-6, 'backend/vendor/mirum_editable_plate.py'),
        _inline('axis_component', 1e-8, 'backend/vendor/mirum_editable_plate.py'),
        _inline('volume_mm3', 1e-5, 'backend/vendor/mirum_editable_plate.py'),
        _ref('volume_relative', 'vendor.mirum_editable_plate', 'VOLUME_RELATIVE_TOL', 1e-9,
             'backend/vendor/mirum_editable_plate.py:VOLUME_RELATIVE_TOL'),
        _inline('diagnostics', 0, 'backend/engineering/editable_plate.py'),
    ),
    runtime_limits=(),
    primary_artifact='generator-body.step',
    payloads=('generator-body.step', 'generator-report.json'),
    adapter='engineering.editable_plate_adapter:EditablePlateAdapter',
    claim='geometry_checks_only',
    limitations=('Digital geometry checks for one rectangular plate family',),
)
THERMAL_BAR = GeneratorDescriptor(
    id='thermal_bar', version='1.0.0', label='Steady-state thermal bar',
    numerical_version='thermal_bar_numerical_v1',
    spec_schema='engineering.thermal_bar:ThermalBarSpec', base_checks=THERMAL_CHECKS,
    unsupported_features=('transient_heat', 'convection', 'restrained_thermal_stress', 'contact'),
    selection_rule='one reviewed bar with a one-way temperature transfer',
    numerical=tuple(_inline(name, value, 'backend/engineering/thermal_bar.py') for name, value in (
        ('bounds_mm', GEOMETRY_LIMIT_MM), ('volume_relative', VOLUME_RELATIVE_LIMIT),
        ('no_mismatch', 0), ('complete', 1), ('rise_relative', thermal.RISE_LIMIT),
        ('refinement_inclusive', nextafter(thermal.CHANGE_LIMIT, 0.0)),
        ('heat_imbalance', thermal.IMBALANCE_LIMIT), ('expansion_relative', thermal.EXPANSION_LIMIT),
        ('transfer_delta_k', thermal.TRANSFER_LIMIT_K), ('clearance_mm', thermal.CLEARANCE_LIMIT_M * 1000),
    )),
    runtime_limits=(), primary_artifact='generator-body.step',
    payloads=('generator-body.step', 'generator-report.json'),
    adapter='engineering.thermal_bar_adapter:ThermalBarAdapter', claim='thermal_benchmark',
    limitations=('Steady one-dimensional conduction and free axial expansion for a homogeneous bar',),
)

_PROGRAM_GENERATORS = (EQUIPMENT_BAY, EDITABLE_PLATE, THERMAL_BAR)

GENERATORS: tuple[GeneratorDescriptor, ...] = (DRAGSTER, REGEN, GLIDER, PLATE)


def list_capabilities() -> tuple[CapabilityDescriptor | GeneratorDescriptor, ...]:
    """The beam stays first: ``frontend/engineering_ui.py`` reads ``capabilities[0]``."""
    return (CAPABILITY, *GENERATORS)


def get_generator(capability_id: str) -> GeneratorDescriptor | None:
    return next((g for g in (*GENERATORS, *_PROGRAM_GENERATORS) if g.id == capability_id), None)


def get_capability(capability_id: str, version: str, *,
                   numerical_policy_version: str = 'beam_numerical_v1',
                   resource_policy_version: str = 'engineering_resources_v1'
                   ) -> CapabilityDescriptor | GeneratorDescriptor:
    for descriptor in (*list_capabilities(), *_PROGRAM_GENERATORS):
        numerical = (descriptor.numerical.version if isinstance(descriptor, CapabilityDescriptor)
                     else descriptor.numerical_version)
        resources = descriptor.resources.version
        if (capability_id, version, numerical_policy_version, resource_policy_version) == (
                descriptor.id, descriptor.version, numerical, resources):
            return descriptor
    raise UnsupportedCapability('Capability/policy version unavailable; prepare and review a supported brief')


def resolve(reference: str) -> Any:
    """Resolve a lazy ``module:attribute`` import string."""
    module, _, attribute = reference.partition(':')
    return getattr(importlib.import_module(module), attribute)


def adapter_installed(descriptor: GeneratorDescriptor) -> bool:
    module = descriptor.adapter.partition(':')[0]
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def get_adapter(capability_id: str, version: str, **policies) -> CapabilityAdapter:
    """Lazy fixed registration; metadata imports do not initialize native CAD."""
    descriptor = get_capability(capability_id, version, **policies)
    if isinstance(descriptor, CapabilityDescriptor):
        from .cantilever import CantileverAdapter
        return CantileverAdapter()
    module, _, attribute = descriptor.adapter.partition(':')
    try:
        loaded = importlib.import_module(module)
    except ModuleNotFoundError as missing:
        if missing.name == module:
            raise UnsupportedCapability('adapter not installed') from None
        raise
    return getattr(loaded, attribute)()


def validate_beam_request(specification: dict, *, features: tuple[str, ...] = (),
                          support: str = 'ideal_clamp_x0',
                          load: str = 'static_transverse_positive_z_tip_force',
                          mode: str = 'fixed_design',
                          candidate_heights_mm: list[float] | None = None) -> tuple[CantileverSpec, ...]:
    """Preparation only: validate every option, then expose the normalized set.

    Execution must consume an unchanged finalized brief (B03/B07). The legacy
    approved_candidates/generate_with_feedback functions deliberately keep order.
    """
    if features:
        raise UnsupportedCapability(f'Unsupported features: {", ".join(features)}')
    if support != CAPABILITY.support or load != CAPABILITY.load:
        raise UnsupportedCapability('Unsupported support or load; only ideal clamp and +Z tip force are supported')
    if mode not in CAPABILITY.modes:
        raise UnsupportedCapability('Unsupported design mode')
    if candidate_heights_mm is not None and type(candidate_heights_mm) is not list:
        raise UnsupportedCapability('Candidate choices must be a reviewed list')
    heights = candidate_heights_mm if candidate_heights_mm is not None else []
    if ((mode == 'fixed_design' and heights) or
            (mode == 'bounded_thickness' and not 1 <= len(heights) <= CAPABILITY.resources.max_candidates)):
        raise UnsupportedCapability('Fixed mode uses its specification thickness; sizing needs one to four choices')
    try:
        spec = CantileverSpec.model_validate(specification)
        candidates = [CantileverSpec.model_validate(dict(spec.model_dump(), height_mm=h))
                      for h in heights] if heights else [spec]
    except ValidationError as error:
        raise UnsupportedCapability(f'Unsupported beam requirements: {error}') from None
    by_height = {candidate.height_mm: candidate for candidate in candidates}
    return tuple(by_height[height] for height in sorted(by_height))


class CapabilityAdapter(Protocol):
    """B04 supplies native implementation; does not modify the glider CEM API."""
    descriptor: CapabilityDescriptor | GeneratorDescriptor

    def candidates(self, brief: EngineeringBrief) -> tuple[CandidateSpec | GeneratorCandidate, ...]: ...
    async def evaluate(self, candidate: CandidateSpec | GeneratorCandidate) -> dict: ...

    def measurements(self, report_bytes: bytes) -> dict:
        """Generators only: parse the generator's own report into
        ``{check_id: {measurement name: value}}``. The policy requires the typed checks'
        measurements to equal this exactly."""
        ...
