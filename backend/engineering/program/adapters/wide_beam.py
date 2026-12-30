"""Pinned wide-beam worker adapter (handbook increment 2, lane H2).

`grade_wide_beam` grades exactly one reviewed thickness selection of the registered case
mirum-cad-wide-beam-v1 / wide-cantilever-50n and returns a bounded `WideBeamOutcome`:

1. settings  a worker process in the pinned image reports the constants the solver code actually consumes and
             exercises the compiled comparator; each is compared with the reviewed case. Any disagreement refuses
             dispatch (`settings_mismatch`) before geometry exists.
2. generate  the uniform prism is exported through the grader's deterministic fixture path into a private attempt
             directory and sealed: written once to a read-only file whose SHA-256 is fixed for the attempt.
             (A study harness may instead supply bytes, e.g. a committed control; they are sealed the same way.)
3. inspect   a second process rereads the sealed bytes with the product OCCT measurement and with the grader's
             admission rules. Both measured thicknesses must agree with the selection within 1e-6 mm, otherwise the
             attempt is a `delivery_mismatch` and nothing is graded.
4. score     `python -m cad_evaluations.wide_beam score` on the sealed bytes into a fresh directory; the stdout
             summary and receipt are parsed with bounds and bound to the sealed digest and reviewed case.
5. audit     `verify <sealed> <receipt> --artifacts <dir>` must reproduce the receipt's verdict exactly.

Only an audited `pass` is `publishable`; that is necessary, not sufficient, for promotion (the settlement
transaction still owns review, parent, delivered-file and cancellation checks).

Every process runs under ProcessRunner (own session, per-call token, SIGKILL of the tree on deadline, output
overflow or cancellation) with the single fixed PROFILE. A second /proc sweep keyed to the attempt records how many
survivors it had to kill. No ProcessRunner default, global quota or timeout is changed.

Call these coroutines outside database transactions: an attempt takes minutes of subprocess and file work.
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
import hashlib
from importlib.machinery import all_suffixes
import json
import math
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import sys
import tempfile
import time
from typing import Any, Mapping

from ..wide_beam_tolerances import FORCE_TOLERANCE_N, READOUT_TOLERANCE_MM, row_tolerance, vectors_agree
from ._wide_beam_worker import _PROBE_DEPTH_MM, consumed_summary

__all__ = [
    'ADAPTER_VERSION', 'AGREEMENT_TOLERANCE_MM', 'AUDITOR_SHA256', 'auditor_identity', 'check_auditor', 'CASE_PATH', 'DIMENSION_AGREEMENT', 'OUTCOMES', 'OUTCOME_SCHEMA',
    'PROFILE', 'ResourceProfile', 'VERDICTS', 'WideBeamOutcome', 'WideBeamRequestError', 'case_sha256',
    'compare_settings', 'reviewed_settings', 'dimension_agreement', 'file_sha256', 'grade_wide_beam', 'load_reviewed_case',
    'normalize_selection', 'probe_wide_beam_settings', 'reaudit_wide_beam',
]

ADAPTER_VERSION = 'mirum-wide-beam-adapter/1'
OUTCOME_SCHEMA = 'mirum-wide-beam-attempt/1'
DIMENSION_AGREEMENT = 'mirum-wide-beam-selected-vs-measured/1'
AGREEMENT_TOLERANCE_MM = 1e-6

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND = REPO_ROOT / 'backend'
CASE_PATH = BACKEND / 'cad_evaluations' / 'wide-beam-v1.json'
WORKER = Path(__file__).resolve().with_name('_wide_beam_worker.py')
GRADER_MODULE = 'cad_evaluations.wide_beam'
# Every repository module the raw audit runs. A receipt names only the solver sources, and only as they are at the
# time. A change here needs a new review. The pins detect drift, not someone who can also edit this table.
AUDITOR_SHA256 = {
    'backend/_memory_entry.py': '165fe682dba9e384bd677ba54ee6209b3aca1fe0397d0cb28c049bd97e9ed6f3',
    'backend/cad_evaluations/__init__.py': '5f8261ff21bb5098ec8909f7efd4c8b7c37a9f03a8c4ec58ef447f6ab0e79ca0',
    'backend/verification/__init__.py': '9522d1ffeb1cd318c2a2d370ee9cb5391ad57ef596fb38fb51d70064783592b2',
    'backend/cad_evaluations/stiffness_geometry.py': 'd0c75d9972080670def57bc9486e83034c483b351b8eddd5753f2c06dcc6ccea',
    'backend/cad_evaluations/wide_beam.py': '6c43cae118467d217fbc35e64d896d71955f38e7b887d2f7c01f182f1437f41c',
    'backend/verification/solid_set.py': '89403dfad23809fd8c69462ddadd87692e2cb5ed5368443f837c2b5f8e89bd14',
    'tools/wide_beam_fea/model.py': 'c1940f902f03e47c32929e013d25f7c5b807f2630fdf02b3a2565df802a6e718',
    'tools/wide_beam_fea/primary.py': '157c6cfb2d487664367f708411a038234194a060ec54073a3f456757def8ba3c',
    'tools/wide_beam_fea/reference.py': 'b06f27ef775a168b76ff8a4b34091024564e5494e017d4d7d3ed465307695dd0',
    'tools/wide_beam_fea/replay.py': 'f99e9e0b1fb009d08ff47bdd264c5163265a10c2b2f35203c295076d250b0fc2',
    'tools/wide_beam_fea/field_audit.py': 'bb278677b822f90c6051ec87c3ce8f3c037a733d69ecc3529e06429798132f18',
    'tools/wide_beam_fea/interval_campaign.py': '4d4605b4c0633d82d4224546caeeda9258eeb0f76d84cd60a021c9cff4de694f',
    'tools/wide_beam_fea/q2_residual.py': '227a9e3acd6fdaf7b7eb06cdd5e8d9c7faf97cb5bb8a1bfa3859b2750b979b2a'}

VERDICTS = ('pass', 'fail', 'inconclusive')
SCORE_STATUSES = VERDICTS + ('missing', 'invalid', 'grader_failure')
OUTCOMES = VERDICTS + ('missing', 'invalid', 'delivery_mismatch', 'settings_mismatch', 'grader_failure', 'timeout',
                       'audit_failed', 'evidence_invalid', 'unavailable', 'cancelled')
_THREAD_VARS = ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'CCX_NPROC_EQUATION_SOLVER', 'CCX_NPROC_STIFFNESS',
                'CCX_NPROC_RESULTS')
_ATTEMPT_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')
_WORKER_STAGES = ('settings', 'generate', 'inspect')
_TIMEOUT_REASONS = ('solver_wall_timeout', 'scoring_runtime_budget')

_UNIT_SUFFIXES = {'mm': ('length', 'mm'), 'cm': ('length', 'cm'), 'm': ('length', 'm'), 'um': ('length', 'um'),
                  'in': ('length', 'in'), 'n': ('force', 'N'), 'kn': ('force', 'kN'), 'lbf': ('force', 'lbf'),
                  'pa': ('stress', 'Pa'), 'kpa': ('stress', 'kPa'), 'mpa': ('stress', 'MPa'), 'gpa': ('stress', 'GPa'),
                  'psi': ('stress', 'psi')}
_EXPECTED_LOAD = 'uniform traction on full +X face'
_EXPECTED_SUPPORT = 'zero XYZ displacement on full -X face'
_READOUTS = {'area_weighted_mean_tip_uz': 'area-weighted mean +Z displacement over the tip'}
_MATERIAL_MODEL = 'synthetic_homogeneous_linear_elastic'
# Contact counts as inconclusive on both sides: only a value strictly below limit - allowance passes and only one
# strictly above limit + allowance fails. Probed at each contact value and its adjacent representable doubles.
_CONTACT_COMPARATOR = {'inconclusive': {'below_lower': 'pass', 'lower_contact': 'inconclusive',
                                        'above_lower': 'inconclusive', 'below_upper': 'inconclusive',
                                        'upper_contact': 'inconclusive', 'above_upper': 'fail'}}


@dataclass(frozen=True)
class ResourceProfile:
    """The one resource profile for this lane. Not a global quota: it bounds only wide-beam processes."""
    name: str
    memory_mb: int          # RLIMIT_AS per process, inherited by the CLI's solver worker, Gmsh and CalculiX
    probe_seconds: float    # each of settings, generate, inspect
    score_seconds: float    # outer kill; the CLI enforces the registered 900 s wall itself and writes a receipt
    verify_seconds: float
    output_limit: int       # stdout + stderr bytes retained per process
    max_receipt_bytes: int
    max_step_bytes: int
    score_cpu_seconds: float = 900.0  # registered aggregate CPU limit; the scoring processes are killed at it


PROFILE = ResourceProfile(name='wide-beam-study-local-v1', memory_mb=8192, probe_seconds=120.0, score_seconds=960.0,
                          verify_seconds=300.0, output_limit=1024 * 1024, max_receipt_bytes=8 * 1024 * 1024,
                          max_step_bytes=8 * 1024 * 1024)


class WideBeamRequestError(ValueError):
    """The request itself is unusable. Nothing was started and no attempt directory was created."""


@dataclass(frozen=True)
class WideBeamOutcome:
    """Terminal record of one attempt. `as_record()` is what the adapter also writes to <attempt_dir>/outcome.json."""
    outcome: str                         # one of OUTCOMES (never 'cancelled': cancellation raises)
    reason: str | None
    publishable: bool                    # True only for an audited pass
    attempt_id: str
    attempt_dir: str
    reviewed_case_sha256: str
    selection: dict
    step_source: str | None = None       # 'generated' or 'supplied'
    step_sha256: str | None = None
    step_bytes: int | None = None
    sealed_step: str | None = None
    measured_thickness_mm: float | None = None
    dimension_check: dict | None = None
    settings_check: dict | None = None
    effective_settings: dict | None = None
    boundary: dict | None = None
    receipt_sha256: str | None = None
    receipt_path: str | None = None
    artifacts_dir: str | None = None
    measurement: dict | None = None      # full-precision receipt measurement, only for audited verdicts
    audit: dict | None = None
    runtime_measurements: dict | None = None
    runtime_fingerprint_sha256: str | None = None
    stages: tuple = ()
    artifact_bytes: int = 0
    elapsed_seconds: float = 0.0
    profile: dict = field(default_factory=dict)
    adapter_version: str = ADAPTER_VERSION
    schema: str = OUTCOME_SCHEMA

    @property
    def scientific(self) -> bool:
        """True when the outcome is an audited engineering verdict rather than an operational result."""
        return self.outcome in VERDICTS

    def as_record(self) -> dict:
        return json.loads(json.dumps(asdict(self), sort_keys=True, allow_nan=False))


class _Stop(Exception):
    def __init__(self, outcome: str, reason: str, **extra):
        super().__init__(reason)
        self.outcome, self.reason, self.extra = outcome, reason, extra


class _Bad(ValueError):
    pass


# --------------------------------------------------------------------------- identities and pure checks


def canonical_sha256(document) -> str:
    """Same canonical form as tools/wide_beam_fea/model.document_sha256."""
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def case_sha256(case: Mapping) -> str:
    return canonical_sha256(case)


def load_reviewed_case(path: os.PathLike | str = CASE_PATH) -> dict:
    """The checked-in case document. Product code should pass the case document the user actually reviewed."""
    return json.loads(Path(path).read_text(encoding='utf-8'))


def file_sha256(path: os.PathLike | str) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as source:
        for block in iter(lambda: source.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def auditor_identity() -> dict:
    """SHA-256 of the raw audit program files as they are now."""
    return {name: file_sha256(REPO_ROOT / name) for name in AUDITOR_SHA256}


def check_auditor() -> dict:
    """The verified identity, or ValueError before an unreviewed audit program can run."""
    try:
        identity = auditor_identity()
    except OSError as exc:
        raise ValueError(f'auditor_mismatch: {type(exc).__name__}') from None
    changed = sorted(name for name in AUDITOR_SHA256 if identity.get(name) != AUDITOR_SHA256[name])
    # Repository folders come before the libraries on the child's path, so a file there could replace a library or
    # run at interpreter start-up. Path entries outside the repository belong to the runtime image.
    libraries = sys.stdlib_module_names | {'numpy', 'scipy', 'cadquery', 'OCP', 'sitecustomize', 'usercustomize'}
    suffixes = (*all_suffixes(), '.pyw')
    try:
        own = REPO_ROOT.resolve()
        # The child starts in the repository root, so a relative entry is relative to that.
        entries = [Path(own, entry).resolve() for entry in os.environ.get('PYTHONPATH', '').split(os.pathsep) if entry]
        for root in dict.fromkeys([own, BACKEND.resolve(), *(e for e in entries if own in e.parents)]):
            if root.is_file():
                changed.append(root.name)  # an archive on the path is not inspected, so it is refused
                continue
            if root not in (own, BACKEND.resolve()) and not root.exists():
                continue
            changed += sorted(entry.name for entry in root.iterdir() if entry.name.split('.')[0] in libraries
                              and (any(child.name.split('.')[0] == '__init__' for child in entry.iterdir())
                                   if entry.is_dir() else entry.name.endswith(suffixes)))
    except OSError as exc:
        raise ValueError(f'auditor_mismatch: {type(exc).__name__}') from None
    if changed:
        raise ValueError('auditor_mismatch: ' + ', '.join(changed))
    return identity


def reviewed_units(case: Mapping) -> dict:
    """Units declared by the field names of the reviewed case, which its digest covers. Two units show as both."""
    found = {'length': set(), 'force': set(), 'stress': set()}

    def walk(value):
        if isinstance(value, Mapping):
            for key, item in value.items():
                for token in reversed(str(key).split('_')[1:]):
                    if token not in _UNIT_SUFFIXES:
                        break
                    kind, unit = _UNIT_SUFFIXES[token]
                    found[kind].add(unit)
                walk(item)

    for section in ('geometry', 'material', 'support', 'load', 'measurement'):
        walk(case.get(section))
    return {kind: ', '.join(sorted(units)) or None for kind, units in found.items()}


def dimension_agreement(selected_mm: float, measured_mm: float,
                        tolerance_mm: float = AGREEMENT_TOLERANCE_MM) -> dict:
    """Inclusive, unrounded agreement of the selected and measured thickness (handbook section 5.1)."""
    difference = abs(selected_mm - measured_mm)
    return {'rule': DIMENSION_AGREEMENT, 'selected_mm': selected_mm, 'measured_mm': measured_mm,
            'difference_mm': difference, 'tolerance_mm': tolerance_mm, 'agrees': bool(difference <= tolerance_mm)}


def normalize_selection(value, unit: str, case: Mapping) -> dict:
    """Canonical mm selection inside the reviewed domain, or WideBeamRequestError."""
    from engineering.program.errors import ProgramError
    from engineering.program.units import normalize

    try:
        thickness = normalize(value, unit, 'length', field='thickness').value
    except ProgramError as exc:
        raise WideBeamRequestError(f'selection_unit: {exc}') from None
    low, high = _reviewed(case)['depth_range']
    if not low <= thickness <= high:
        raise WideBeamRequestError(f'selection_out_of_domain: {thickness!r} mm outside [{low}, {high}] mm')
    return {'value': value, 'unit': unit, 'thickness_mm': thickness, 'domain_mm': [low, high]}


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _floats(values):
    if not isinstance(values, (list, tuple)) or not all(_number(v) for v in values):
        return None
    return [float(v) for v in values]


def _reviewed(case) -> dict:
    if not isinstance(case, Mapping):
        raise WideBeamRequestError('reviewed_case_incomplete: expected the reviewed case document')
    try:
        geometry, measurement = case['geometry'], case['measurement']
        values = {'limit': measurement['limit_mm'], 'floor': measurement['minimum_allowance_mm'],
                  'length': geometry['length_mm'], 'width': geometry['width_mm'],
                  'depth_range': geometry['depth_range_mm'], 'max_step_bytes': case['max_step_bytes']}
        for key in ('contract', 'case_id', 'receipt_schema', 'material', 'support', 'load'):
            case[key]
    except (KeyError, TypeError) as exc:
        raise WideBeamRequestError(f'reviewed_case_incomplete: {exc}') from None
    depth = _floats(values['depth_range'])
    if (not all(_number(values[k]) and values[k] > 0 for k in ('limit', 'floor', 'length', 'width'))
            or depth is None or len(depth) != 2 or not 0 < depth[0] <= depth[1]
            or type(values['max_step_bytes']) is not int or values['max_step_bytes'] <= 0):
        raise WideBeamRequestError('reviewed_case_incomplete: malformed limit, allowance, size or domain')
    values['depth_range'] = list(values['depth_range'])
    return values


def _same_number(reviewed, actual) -> bool:
    """Exact numeric identity (no tolerance, booleans and non-finite values refused)."""
    return _number(reviewed) and _number(actual) and reviewed == actual


def _same_vector(reviewed, actual) -> bool:
    reviewed, actual = _floats(reviewed), _floats(actual)
    return reviewed is not None and actual is not None and len(reviewed) == len(actual) and reviewed == actual


def compare_settings(reviewed_case: Mapping, reviewed_case_sha256: str, effective: Mapping) -> dict:
    """Field-by-field comparison of the reviewed case with the worker-reported effective settings.

    Returns {'passed', 'fields', 'mismatches'}; each row is {'field', 'reviewed', 'effective', 'unit', 'agrees'}
    (the comparator row also carries the exact probed 'points_mm' and 'points_hex'). Consumed solver values are
    reported per path ('primary.*', 'reference.*', 'equilibrium.*', 'calibration.*', 'decision.*') and compared
    exactly; the descriptive settings bound into receipts are compared as 'receipt_settings.*'. What a coarse solve
    of each path applied and read out is compared as 'applied.*', within wide_beam_tolerances. The historical
    top-level summary keys must equal their derivation from the paths ('effective.consumed_summary').
    Raises KeyError/TypeError/IndexError when `effective` is not a worker settings report (for example the
    pre-path report shape, which carried no per-path consumed values)."""
    case = reviewed_case
    rows = []

    def row(name, reviewed, actual, unit=None, agrees=None):
        rows.append({'field': name, 'reviewed': reviewed, 'effective': actual, 'unit': unit,
                     'agrees': bool(reviewed == actual if agrees is None else agrees)})

    grader, probe = effective['grader_case'], effective['probe']
    paths, recorded = effective['paths'], effective['receipt_settings']
    geometry, material, support = case['geometry'], case['material'], case['support']
    load, measurement = case['load'], case['measurement']
    row('case_sha256', reviewed_case_sha256, grader['case_sha256'])
    for key in ('contract', 'case_id', 'receipt_schema'):
        row(key, case.get(key), grader.get(key))
    row('units', reviewed_units(case), effective['units'])
    resultant = _floats(load.get('resultant_n'))
    magnitude = math.hypot(*resultant) if resultant and len(resultant) == 3 else None
    modulus, poisson = material.get('youngs_modulus_mpa'), material.get('poisson_ratio')
    limit = measurement.get('limit_mm')

    def vector(name, actual):
        row(name, resultant, actual, 'N', _same_vector(resultant, actual))

    def scalar(name, reviewed, actual, unit):
        row(name, reviewed, actual, unit, _same_number(reviewed, actual))

    # Values consumed by each numerical path, read from the module that uses them. Exact comparison: the reviewed
    # number must be the number the path computes with.
    for name in ('primary', 'reference'):
        consumed = paths[name]
        vector(f'{name}.load.resultant_n', consumed['load_resultant_n'])
        scalar(f'{name}.material.youngs_modulus_mpa', modulus, consumed['modulus_mpa'], 'MPa')
        scalar(f'{name}.material.poisson_ratio', poisson, consumed['poisson_ratio'], '1')
    vector('equilibrium.load.resultant_n', paths['equilibrium']['load_resultant_n'])
    scalar('calibration.load.magnitude_n', magnitude, paths['calibration']['force_n'], 'N')
    scalar('calibration.material.youngs_modulus_mpa', modulus, paths['calibration']['modulus_mpa'], 'MPa')
    scalar('decision.measurement.limit_mm', limit, paths['decision']['limit_mm'], 'mm')
    bound = paths['decision']['verdict_bound']
    row('decision.verdict_binding', True, bound, None, bound is True)
    # The historical top-level keys (modulus_mpa, poisson_ratio, force_n, load_resultant_n, limit_mm,
    # settings_limit_mm) are kept for readers of older records. They must be derived from the per-path values
    # above, with None where paths disagree, never copied from a settings document. Here 'reviewed' is the
    # derivation recomputed by the adapter, not a value from the reviewed case.
    derived = consumed_summary(paths, recorded)
    row('effective.consumed_summary', derived, {key: effective.get(key) for key in derived})
    # The settings document bound into every receipt must describe the consumed values.
    vector('receipt_settings.load.resultant_n', recorded['load_resultant_n'])
    scalar('receipt_settings.material.youngs_modulus_mpa', modulus, recorded['modulus_mpa'], 'MPa')
    scalar('receipt_settings.material.poisson_ratio', poisson, recorded['poisson_ratio'], '1')
    scalar('receipt_settings.measurement.limit_mm', limit, recorded['limit_mm'], 'mm')
    uniform = (load.get('distribution') == 'full_face_uniform_traction'
               and _floats(load.get('tip_centroid_couple_n_mm')) == [0.0, 0.0, 0.0]
               and _floats(load.get('normal')) == [1.0, 0.0, 0.0] and load.get('x_mm') == geometry.get('length_mm'))
    row('load.distribution', _EXPECTED_LOAD if uniform else f"unsupported: {load.get('distribution')}",
        effective['load_distribution'])
    clamped = (sorted(support.get('constraints') or []) == ['ux', 'uy', 'uz'] and support.get('coverage') == 'full_face'
               and _floats(support.get('normal')) == [-1.0, 0.0, 0.0] and support.get('x_mm') == 0)
    row('support', _EXPECTED_SUPPORT if clamped else f"unsupported: {support.get('coverage')}", effective['support'])
    applied = effective['applied']
    if 'error' in applied:
        row('applied', 'coarse solve completed', applied['error'])
    else:
        def summed(name, reviewed, actual, unit):
            row(name, reviewed, actual, unit, vectors_agree(reviewed, actual, row_tolerance(name)))

        reviewed_load = _EXPECTED_LOAD if uniform else f"unsupported: {load.get('distribution')}"
        reviewed_support = _EXPECTED_SUPPORT if clamped else f"unsupported: {support.get('coverage')}"
        for name in ('primary', 'reference'):
            seen = applied[name]
            summed(f'applied.{name}.load.resultant_n', resultant, seen['force_n'], 'N')
            summed(f'applied.{name}.load.tip_centroid_couple_n_mm', _floats(load.get('tip_centroid_couple_n_mm')),
                   seen['couple_n_mm'], 'N*mm')
            spread = seen['load_distribution_error_n']
            row(f'applied.{name}.load.distribution', reviewed_load,
                _EXPECTED_LOAD if seen['load_full_face'] is True and _number(spread) and spread <= FORCE_TOLERANCE_N
                else f"other: full face {seen['load_full_face']}, {spread!r} N from uniform")
            moved = seen['clamp_max_displacement_mm']
            row(f'applied.{name}.support', reviewed_support,
                _EXPECTED_SUPPORT if seen['clamp_full_face'] is True and _same_number(0, moved)
                else f"other: full face {seen['clamp_full_face']}, {moved!r} mm at the clamp")
            error = seen['readout_error_mm']
            row(f'applied.{name}.measurement.quantity', _READOUTS.get(measurement.get('quantity')),
                _READOUTS['area_weighted_mean_tip_uz'] if _number(error) and error <= READOUT_TOLERANCE_MM
                else f'other: {error!r} mm from the area mean')
        # The registered calibration: the same force pulled along +X, the same modulus, no lateral contraction.
        patch = applied['tensile_patch']
        summed('applied.tensile_patch.load.resultant_n', None if magnitude is None else [magnitude, 0.0, 0.0],
               patch['force_n'], 'N')
        scalar('applied.tensile_patch.material.youngs_modulus_mpa', modulus, patch['modulus_mpa'], 'MPa')
        scalar('applied.tensile_patch.material.poisson_ratio', 0.0, patch['poisson_ratio'], '1')
        rows[-1]['source'] = 'registered_calibration'
    # The solver code has no material-model identifier to report; this is the adapter's supported model, labelled
    # as such so it is not read as a worker-reported effective value.
    row('material.model', material.get('model'), _MATERIAL_MODEL)
    rows[-1]['source'] = 'adapter_supported_model'
    row('measurement.quantity', _READOUTS.get(measurement.get('quantity'), f"unsupported: {measurement.get('quantity')}"),
        effective['readout'])
    scalar('geometry.dimension_tolerance_mm', geometry.get('dimension_tolerance_mm'),
           effective['geometry_tolerance_mm'], 'mm')
    if 'error' in probe:
        row('measurement.comparator', 'probe completed', probe['error'])
    else:
        # Exact values probed (limit -/+ floor and their adjacent doubles) travel with the verdicts, so a
        # disagreement can be read without rounding hiding which side of a boundary was exercised.
        rows.append({'field': 'measurement.comparator',
                     'reviewed': _CONTACT_COMPARATOR.get(measurement.get('contact'),
                                                         f"unsupported: {measurement.get('contact')}"),
                     'effective': probe['comparator'], 'unit': None,
                     'agrees': _CONTACT_COMPARATOR.get(measurement.get('contact')) == probe['comparator'],
                     'points_mm': probe.get('points_mm'), 'points_hex': probe.get('points_hex')})
        scalar('measurement.minimum_allowance_mm', measurement.get('minimum_allowance_mm'), probe['allowance_mm'],
               'mm')
        scalar('measurement.limit_mm (comparator)', limit, probe['limit_mm'], 'mm')
        try:
            depth = probe['depth_mm']
            expected = magnitude * geometry['length_mm'] ** 3 / (
                3 * material['youngs_modulus_mpa'] * (geometry['width_mm'] * depth ** 3 / 12))
            agrees = math.isclose(expected, probe['euler_bernoulli_mm'], rel_tol=1e-12, abs_tol=0)
        except (TypeError, ZeroDivisionError, KeyError):
            expected, agrees = None, False
        row('load_and_modulus (beam estimate at probe depth)', expected, probe['euler_bernoulli_mm'], 'mm', agrees)
    mismatches = [entry for entry in rows if not entry['agrees']]
    return {'passed': not mismatches, 'fields': rows, 'mismatches': mismatches}


# --------------------------------------------------------------------------- bounded process stages


def _stage_argv(python: str, stage: str, args) -> list[str]:
    if stage in _WORKER_STAGES:
        return [python, str(WORKER)]
    module = 'tools.wide_beam_fea.field_audit' if stage == 'verify' else GRADER_MODULE
    return [python, '-m', module, stage, *map(str, args)]


def _child_env(tag: str, scratch: Path) -> dict:
    paths = [str(REPO_ROOT), str(BACKEND)]
    for entry in os.environ.get('PYTHONPATH', '').split(os.pathsep):
        if entry and entry not in paths:
            paths.append(entry)
    env = {key: os.environ[key] for key in ('PATH', 'LANG', 'LC_ALL', 'SYSTEMROOT') if key in os.environ}
    env.setdefault('LANG', 'C')
    env.update({name: '1' for name in _THREAD_VARS})
    env.update(PYTHONPATH=os.pathsep.join(paths), PYTHONDONTWRITEBYTECODE='1', PYTHONHASHSEED='0',
               HOME=str(scratch), TMPDIR=str(scratch), TMP=str(scratch), TEMP=str(scratch),
               MIRUM_WIDE_BEAM_ATTEMPT=tag)
    return env


def _sweep(tag: str) -> list[int] | None:
    """Kill processes carrying the attempt tag and report any unverifiable cleanup.

    The result covers tagged processes only (process_runner.CLEANUP_SCOPE).
    """
    from process_runner import sweep_process_tag
    needle = b'MIRUM_WIDE_BEAM_ATTEMPT=' + tag.encode('ascii')
    killed, remaining, complete = sweep_process_tag(needle)
    return killed if complete and not remaining else None


@dataclass
class _Context:
    python: str
    profile: ResourceProfile
    tag: str
    env: dict
    stages: list = field(default_factory=list)


def _context(python, scratch: Path) -> _Context:
    tag = secrets.token_hex(16)
    return _Context(python=python or sys.executable, profile=PROFILE, tag=tag, env=_child_env(tag, scratch))


async def _stage(ctx: _Context, stage: str, args=(), *, request=None, seconds: float):
    from process_runner import CLEANUP_SCOPE, ProcessRunner

    runner = ProcessRunner(max_processes=1, timeout=seconds, output_limit=ctx.profile.output_limit,
                           memory_mb=ctx.profile.memory_mb,
                           **({'cpu_seconds': ctx.profile.score_cpu_seconds} if stage == 'score' else {}))
    stdin = b'' if request is None else json.dumps(request, sort_keys=True, allow_nan=False).encode()
    started, result = time.monotonic(), None
    try:
        result = await runner.run(_stage_argv(ctx.python, stage, args), input=stdin, cwd=str(REPO_ROOT), env=ctx.env)
    finally:
        await runner.close()
        lingering = _sweep(ctx.tag)
        entry = {'stage': stage, 'deadline_seconds': seconds, 'elapsed_seconds': time.monotonic() - started,
                 'lingering_pids_killed': None if lingering is None else len(lingering),
                 'cleanup_scope': CLEANUP_SCOPE}
        if isinstance(result, dict):
            entry.update(returncode=result.get('returncode'), code=result.get('code'),
                         stderr_tail=(result.get('stderr') or '')[-2000:])
        else:
            entry.update(returncode=None, code='CANCELLED', stderr_tail='')
        ctx.stages.append(entry)
    return result


def _process_problem(result, stage):
    code = result.get('code') if isinstance(result, dict) else 'NO_RESULT'
    if code == 'TIMEOUT':
        return 'timeout', f'{stage}_deadline'
    if code == 'CPU_LIMIT':
        return 'timeout', f'{stage}_cpu_limit'
    if code == 'OUTPUT_LIMIT':
        return 'evidence_invalid', f'{stage}_output_limit'
    if code:
        return 'unavailable', f'{stage}_{str(code).lower()}'
    return None


def _strict_pairs(pairs):
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise _Bad('duplicate key')
    return dict(pairs)


def _reject_constant(name):
    raise _Bad(f'non-finite number {name}')


def _loads(data, limit: int):
    if isinstance(data, str):
        data = data.encode('utf-8')
    if not isinstance(data, bytes) or not data.strip() or len(data) > limit:
        raise _Bad('empty or oversized JSON')
    try:
        return json.loads(data, object_pairs_hook=_strict_pairs, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise _Bad(str(exc)[:200]) from None


async def _worker(ctx: _Context, stage: str, request: dict) -> dict:
    failure = 'unavailable' if stage == 'settings' else 'grader_failure'
    result = await _stage(ctx, stage, request=dict(request, operation=stage), seconds=ctx.profile.probe_seconds)
    problem = _process_problem(result, stage)
    if problem:
        raise _Stop(*problem)
    if result.get('returncode') != 0:
        raise _Stop(failure, f"{stage}_worker_exit_{result.get('returncode')}")
    try:
        response = _loads(result.get('stdout'), ctx.profile.output_limit)
    except _Bad as exc:
        raise _Stop('evidence_invalid', f'{stage}_output: {exc}') from None
    if not isinstance(response, dict):
        raise _Stop('evidence_invalid', f'{stage}_output_shape')
    if 'error' in response:
        raise _Stop(failure, f"{stage}: {str(response['error'])[:500]}")
    return response


def _read_regular(path: Path, limit: int) -> bytes:
    """Bounded read of a regular, non-symlinked file. Raises _Stop."""
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode):
            raise _Stop('evidence_invalid', f'{path.name}_not_regular_file')
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0))
        with os.fdopen(fd, 'rb') as source:
            data = source.read(limit + 1)
    except FileNotFoundError:
        raise _Stop('evidence_invalid', f'{path.name}_absent') from None
    if len(data) > limit:
        raise _Stop('evidence_invalid', f'{path.name}_size_limit')
    return data


def _seal(directory: Path, data: bytes) -> tuple[Path, str]:
    sealed_dir = directory / 'sealed'
    sealed_dir.mkdir(mode=0o700)
    path = sealed_dir / 'candidate.step'
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
    with os.fdopen(os.open(path, flags, 0o400), 'wb') as target:
        target.write(data)
        target.flush()
        os.fsync(target.fileno())
    digest = hashlib.sha256(data).hexdigest()
    _check_sealed(path, digest)
    return path, digest


def _check_sealed(path: Path, digest: str) -> None:
    try:
        if file_sha256(path) != digest:
            raise _Stop('evidence_invalid', 'sealed_step_changed')
    except FileNotFoundError:
        raise _Stop('evidence_invalid', 'sealed_step_absent') from None


def _read_receipt(path: Path, limit: int) -> dict:
    try:
        receipt = _loads(_read_regular(path, limit), limit)
    except _Bad as exc:
        raise _Stop('evidence_invalid', f'receipt_unparseable: {exc}') from None
    if not isinstance(receipt, dict):
        raise _Stop('evidence_invalid', 'receipt_shape')
    body = {key: value for key, value in receipt.items() if key != 'receipt_sha256'}
    if receipt.get('receipt_sha256') != canonical_sha256(body):
        raise _Stop('evidence_invalid', 'receipt_digest')
    return receipt


def _bind_receipt(receipt: dict, summary: dict, digest: str, case: Mapping, case_digest: str) -> None:
    binding = receipt.get('binding')
    if not isinstance(binding, dict):
        raise _Stop('evidence_invalid', 'receipt_binding_absent')
    if binding.get('step_sha256') != digest or summary.get('step_sha256') != digest:
        raise _Stop('evidence_invalid', 'receipt_bound_to_other_step')
    if (receipt.get('schema') != case['receipt_schema'] or binding.get('contract') != case['contract']
            or binding.get('case_id') != case['case_id'] or binding.get('case_sha256') != case_digest):
        raise _Stop('evidence_invalid', 'receipt_bound_to_other_case')
    if receipt.get('status') != summary.get('status') or receipt.get('receipt_sha256') != summary.get('receipt_sha256'):
        raise _Stop('evidence_invalid', 'receipt_disagrees_with_score_output')
    if receipt['status'] in VERDICTS:
        measurement = receipt.get('measurement')
        if not isinstance(measurement, dict) or measurement.get('status') != receipt['status']:
            raise _Stop('evidence_invalid', 'receipt_measurement_absent')
        if summary.get('measurement') != measurement:
            raise _Stop('evidence_invalid', 'receipt_disagrees_with_score_output')


async def _audit(ctx: _Context, sealed: Path, digest: str, score_dir: Path, receipt: dict) -> dict:
    try:
        check_auditor()
    except ValueError as exc:
        return {'ok': False, 'outcome': 'audit_failed', 'reason': str(exc)}
    result = await _stage(ctx, 'verify', (sealed, score_dir / 'receipt.json', '--artifacts', score_dir),
                          seconds=ctx.profile.verify_seconds)
    problem = _process_problem(result, 'verify')
    if problem:
        return {'ok': False, 'outcome': problem[0], 'reason': problem[1]}
    code = result.get('returncode')
    if code != 0:
        lines = (result.get('stderr') or '').strip().splitlines()
        return {'ok': False, 'outcome': 'audit_failed', 'reason': f"verify_exit_{code}: {lines[-1][:300] if lines else ''}"}
    try:
        audited = _loads(result.get('stdout'), ctx.profile.output_limit)
    except _Bad as exc:
        return {'ok': False, 'outcome': 'audit_failed', 'reason': f'verify_output: {exc}'}
    expected = {'receipt_sha256': receipt['receipt_sha256'], 'step_sha256': digest, **receipt['measurement']}
    if audited != expected:
        return {'ok': False, 'outcome': 'audit_failed', 'reason': 'audit_disagrees_with_receipt'}
    return {'ok': True, 'outcome': audited['status'], 'reason': None, 'status': audited['status'],
            'receipt_sha256': audited['receipt_sha256'], 'step_sha256': digest, 'artifacts_checked': True}


# --------------------------------------------------------------------------- attempt


async def _settings(ctx: _Context, case: Mapping, case_digest: str, reviewed: dict, state: dict) -> None:
    probe = {'limit_mm': reviewed['limit'], 'allowance_floor_mm': reviewed['floor'],
             'length_mm': reviewed['length'], 'width_mm': reviewed['width']}
    response = await _worker(ctx, 'settings', {'probe': probe})
    effective = response.get('effective')
    try:
        check = compare_settings(case, case_digest, effective)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise _Stop('evidence_invalid', f'settings_output_shape: {type(exc).__name__}: {exc}') from None
    state.update(effective_settings=effective, settings_check=check)
    no_runtime = effective.get('runtime') is None or effective.get('runtime_error')
    if not check['passed'] and not (no_runtime and [r['field'] for r in check['mismatches']] == ['applied']):
        raise _Stop('settings_mismatch', 'effective_settings_disagree_with_reviewed_case: '
                    + ', '.join(entry['field'] for entry in check['mismatches']))
    if no_runtime:
        raise _Stop('unavailable', f"pinned_runtime: {effective.get('runtime_error')}")


def _measured_thickness(inspected: dict, selected: float) -> dict:
    admission = inspected.get('admission')
    if not isinstance(admission, dict):
        raise _Stop('evidence_invalid', 'inspect_output_shape')
    if 'invalid' in admission:
        raise _Stop('invalid', str(admission['invalid']), boundary=admission.get('boundary'))
    if 'geometry' not in admission:
        raise _Stop('grader_failure', f"admission: {str(admission.get('error', 'no result'))[:500]}")
    independent = inspected.get('independent')
    if not isinstance(independent, dict) or 'error' in independent:
        reason = independent.get('error') if isinstance(independent, dict) else 'absent'
        raise _Stop('evidence_invalid', f'independent_measurement: {reason}')
    bounds = _floats(independent.get('bounds_mm'))
    if independent.get('solid_count') != 1 or independent.get('closed_solid_count') != 1 or not bounds \
            or len(bounds) != 6:
        raise _Stop('evidence_invalid', 'independent_measurement_disagrees_with_admission')
    try:
        grader_depth = admission['geometry']['dimensions_mm'][2]
    except (KeyError, IndexError, TypeError):
        raise _Stop('evidence_invalid', 'admission_output_shape') from None
    if not _number(grader_depth):
        raise _Stop('evidence_invalid', 'admission_output_shape')
    check = dimension_agreement(selected, bounds[5] - bounds[2])
    second = dimension_agreement(selected, grader_depth)
    check.update(method=independent.get('method'), bounds_mm=bounds, volume_mm3=independent.get('volume_mm3'),
                 grader_measured_mm=grader_depth, grader_difference_mm=second['difference_mm'],
                 agrees=check['agrees'] and second['agrees'])
    return check


async def _attempt(ctx, state, directory: Path, case, case_digest, reviewed, selection, supplied) -> None:
    await _settings(ctx, case, case_digest, reviewed, state)
    thickness, limit = selection['thickness_mm'], ctx.profile.max_step_bytes
    if supplied is None:
        state['step_source'] = 'generated'
        generated = directory / 'generate'
        generated.mkdir(mode=0o700)
        response = await _worker(ctx, 'generate', {'thickness_mm': thickness, 'directory': str(generated)})
        if response.get('path') != 'fixture.step':
            raise _Stop('evidence_invalid', 'generate_output_path')
        data = _read_regular(generated / 'fixture.step', limit)
        if not data or hashlib.sha256(data).hexdigest() != response.get('step_sha256'):
            raise _Stop('evidence_invalid', 'generated_digest_disagreement')
    else:
        state['step_source'] = 'supplied'
        data = bytes(supplied)
        if not data:
            raise _Stop('missing', 'empty_or_absent_step')
        if len(data) > min(limit, reviewed['max_step_bytes']):
            raise _Stop('invalid', 'step_size_limit')
    sealed, digest = _seal(directory, data)
    state.update(step_sha256=digest, step_bytes=len(data), sealed_step=str(sealed))

    inspected = await _worker(ctx, 'inspect', {'step': str(sealed)})
    if inspected.get('step_sha256') != digest:
        raise _Stop('evidence_invalid', 'inspected_bytes_differ')
    check = _measured_thickness(inspected, thickness)
    state.update(dimension_check=check, measured_thickness_mm=check['measured_mm'])
    if not check['agrees']:
        raise _Stop('delivery_mismatch', 'measured_thickness_differs_from_selection')

    score_dir = directory / 'score'
    _check_sealed(sealed, digest)
    result = await _stage(ctx, 'score', (sealed, score_dir), seconds=ctx.profile.score_seconds)
    problem = _process_problem(result, 'score')
    if problem:
        raise _Stop(*problem)
    code = result.get('returncode')
    if code not in (0, 1):
        raise _Stop('grader_failure', f'score_exit_{code}')
    try:
        summary = _loads(result.get('stdout'), ctx.profile.output_limit)
    except _Bad as exc:
        raise _Stop('evidence_invalid', f'score_output: {exc}') from None
    status = summary.get('status') if isinstance(summary, dict) else None
    if status not in SCORE_STATUSES:
        raise _Stop('evidence_invalid', f'unknown_score_status: {str(status)[:80]!r}')
    if (code == 1) != (status == 'grader_failure'):
        raise _Stop('evidence_invalid', 'score_exit_status_disagreement')
    receipt_path = score_dir / 'receipt.json'
    if status == 'grader_failure' and not receipt_path.exists():
        reason = str(summary.get('reason'))
        raise _Stop('timeout' if reason in _TIMEOUT_REASONS else 'grader_failure', reason)
    receipt = _read_receipt(receipt_path, ctx.profile.max_receipt_bytes)
    _bind_receipt(receipt, summary, digest, case, case_digest)
    runtime = receipt['binding'].get('runtime')
    state.update(receipt_sha256=receipt['receipt_sha256'], receipt_path=str(receipt_path), artifacts_dir=str(score_dir),
                 runtime_measurements=receipt.get('runtime_measurements'),
                 runtime_fingerprint_sha256=None if runtime is None else canonical_sha256(runtime))
    if status == 'grader_failure':
        reason = str(receipt.get('reason'))
        raise _Stop('timeout' if reason in _TIMEOUT_REASONS else 'grader_failure', reason)
    if status in ('missing', 'invalid'):
        raise _Stop(status, str(receipt.get('reason')), boundary=receipt.get('boundary'))
    try:
        grader_depth = receipt['geometry']['dimensions_mm'][2]
    except (KeyError, IndexError, TypeError):
        raise _Stop('evidence_invalid', 'receipt_geometry_absent') from None
    if not _number(grader_depth):
        raise _Stop('evidence_invalid', 'receipt_geometry_invalid')
    if not dimension_agreement(thickness, grader_depth)['agrees']:
        # Preserve the earlier inspection separately from the depth that caused refusal.
        state['measured_thickness_mm'] = grader_depth
        raise _Stop('delivery_mismatch', 'graded_thickness_differs_from_selection')

    audit = await _audit(ctx, sealed, digest, score_dir, receipt)
    state['audit'] = audit
    if not audit['ok']:
        raise _Stop(audit['outcome'], audit['reason'])
    _check_sealed(sealed, digest)
    state.update(outcome=status, reason=None, measurement=receipt['measurement'])


def _artifact_bytes(directory: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(directory):
        for name in files:
            try:
                info = os.lstat(os.path.join(root, name))
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
    return total


def _finish(state: dict, ctx: _Context, directory: Path, started: float) -> WideBeamOutcome:
    outcome = WideBeamOutcome(
        **state, publishable=state['outcome'] == 'pass' and bool((state.get('audit') or {}).get('ok')),
        stages=tuple(ctx.stages), artifact_bytes=_artifact_bytes(directory),
        elapsed_seconds=time.monotonic() - started, profile=asdict(ctx.profile))
    try:
        with open(directory / 'outcome.json', 'x', encoding='utf-8') as target:
            json.dump(outcome.as_record(), target, indent=2, sort_keys=True)
            target.write('\n')
    except (OSError, ValueError):
        pass  # the returned outcome is authoritative; the file is an archive convenience
    return outcome


async def grade_wide_beam(*, selected_thickness, unit: str = 'mm', reviewed_case: Mapping,
                          workspace: os.PathLike | str, attempt_id: str | None = None, step: bytes | None = None,
                          python: str | None = None) -> WideBeamOutcome:
    """Generate (or accept), seal, inspect, score and audit one reviewed thickness selection.

    selected_thickness, unit  the frozen candidate selection; any supported length unit, normalized to mm.
    reviewed_case             the case document the user reviewed (compared with the solver's effective settings).
    workspace                 existing caller-owned directory; a fresh private <workspace>/wide-beam-<id>-* is
                              created and retained (sealed STEP, receipt, raw artifacts, outcome.json).
    attempt_id                server-created attempt identity, [A-Za-z0-9][A-Za-z0-9_.-]{0,63}; random if None.
    step                      study harness only: grade these bytes instead of generating the prism.
    python                    interpreter of the pinned image; defaults to sys.executable.

    Raises WideBeamRequestError before starting anything; re-raises CancelledError after killing the process tree
    and writing outcome.json with outcome 'cancelled'. Every other result is returned as a WideBeamOutcome."""
    reviewed = _reviewed(reviewed_case)
    try:
        case_digest = case_sha256(reviewed_case)
    except (TypeError, ValueError) as exc:
        raise WideBeamRequestError(f'reviewed_case_incomplete: {exc}') from None
    selection = normalize_selection(selected_thickness, unit, reviewed_case)
    if step is not None and not isinstance(step, (bytes, bytearray, memoryview)):
        raise WideBeamRequestError('step must be bytes or None')
    if attempt_id is None:
        attempt_id = secrets.token_hex(8)
    if not isinstance(attempt_id, str) or not _ATTEMPT_ID.fullmatch(attempt_id):
        raise WideBeamRequestError('attempt_id must match [A-Za-z0-9][A-Za-z0-9_.-]{0,63}')
    root = Path(workspace)
    if not root.is_dir():
        raise WideBeamRequestError(f'workspace is not an existing directory: {root}')

    started = time.monotonic()
    directory = Path(tempfile.mkdtemp(prefix=f'wide-beam-{attempt_id}-', dir=root))
    scratch = directory / 'tmp'
    scratch.mkdir(mode=0o700)
    ctx = _context(python, scratch)
    state: dict[str, Any] = {'outcome': 'grader_failure', 'reason': 'incomplete', 'attempt_id': attempt_id,
                             'attempt_dir': str(directory), 'reviewed_case_sha256': case_digest,
                             'selection': selection}
    try:
        await _attempt(ctx, state, directory, reviewed_case, case_digest, reviewed, selection, step)
    except _Stop as stop:
        state.update(outcome=stop.outcome, reason=stop.reason, **stop.extra)
    except asyncio.CancelledError:
        state.update(outcome='cancelled', reason='cancelled_by_caller')
        _finish(state, ctx, directory, started)
        raise
    except OSError as exc:
        state.update(outcome='unavailable', reason=f'storage: {type(exc).__name__}: {exc}'[:500])
    except Exception as exc:  # never a grade: record the adapter fault
        state.update(outcome='grader_failure', reason=f'adapter: {type(exc).__name__}: {exc}'[:500])
    if state['outcome'] not in VERDICTS:
        state['measurement'] = None
    return _finish(state, ctx, directory, started)


def reviewed_settings(case: Mapping) -> dict:
    """{row name: reviewed value} of a complete settings check, from the reviewed case alone.

    The publication gate compares a stored check with these, so rows that agree on a wrong value are refused."""
    material, limit = case['material'], case['measurement']['limit_mm']
    resultant = _floats(case['load']['resultant_n'])
    solver = {'load_resultant_n': resultant, 'modulus_mpa': material['youngs_modulus_mpa'],
              'poisson_ratio': material['poisson_ratio']}
    seen = {'force_n': None, 'couple_n_mm': None, 'clamp_max_displacement_mm': None, 'clamp_full_face': None,
            'load_full_face': None, 'load_distribution_error_n': None, 'readout_error_mm': None}
    # Only the reviewed column is kept, so what would be reported by the worker is left empty here.
    report = {'grader_case': {'case_sha256': None}, 'units': None, 'receipt_settings': dict(solver, limit_mm=limit),
              'paths': {'primary': solver, 'reference': solver, 'equilibrium': solver,
                        'calibration': {'force_n': math.hypot(*resultant), 'modulus_mpa': solver['modulus_mpa']},
                        'decision': {'limit_mm': limit, 'verdict_bound': True}},
              'applied': {'primary': seen, 'reference': seen,
                          'tensile_patch': {'force_n': None, 'modulus_mpa': None, 'poisson_ratio': None}},
              'load_distribution': None, 'support': None, 'readout': None, 'geometry_tolerance_mm': None,
              'probe': {'comparator': None, 'allowance_mm': None, 'limit_mm': None, 'depth_mm': _PROBE_DEPTH_MM,
                        'euler_bernoulli_mm': 0.0}}
    return {row['field']: row['reviewed'] for row in compare_settings(case, case_sha256(case), report)['fields']}


async def probe_wide_beam_settings(reviewed_case: Mapping, *, python: str | None = None) -> dict:
    """Admission-time check: effective solver settings versus the reviewed case, without geometry.

    Returns {'outcome': 'ok'|'settings_mismatch'|'unavailable'|'evidence_invalid'|..., 'reason',
    'reviewed_case_sha256', 'settings_check', 'effective_settings', 'adapter_version', 'solver_version',
    'stages'}. solver_version is None when the worker never reported its settings."""
    reviewed = _reviewed(reviewed_case)
    case_digest = case_sha256(reviewed_case)
    state: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix='wide-beam-settings-') as scratch:
        ctx = _context(python, Path(scratch))
        try:
            await _settings(ctx, reviewed_case, case_digest, reviewed, state)
            outcome, reason = 'ok', None
        except _Stop as stop:
            outcome, reason = stop.outcome, stop.reason
    effective = state.get('effective_settings')
    return {'outcome': outcome, 'reason': reason, 'reviewed_case_sha256': case_digest,
            'settings_check': state.get('settings_check'), 'effective_settings': effective,
            'adapter_version': ADAPTER_VERSION,
            'solver_version': effective.get('solver_version') if isinstance(effective, Mapping) else None,
            'stages': ctx.stages}


async def reaudit_wide_beam(attempt_dir: os.PathLike | str, *, step_sha256: str, receipt_sha256: str,
                            python: str | None = None) -> dict:
    """Re-run `verify --artifacts` on a retained attempt before settlement or after recovery.

    Checks the sealed STEP digest and the receipt identity recorded for the attempt, then requires the audit to
    reproduce the receipt's verdict. Returns {'ok', 'outcome', 'reason', 'status'?, 'stages'}; never raises for
    evidence problems."""
    directory = Path(attempt_dir)
    sealed, score_dir = directory / 'sealed' / 'candidate.step', directory / 'score'
    with tempfile.TemporaryDirectory(prefix='wide-beam-reaudit-') as scratch:
        ctx = _context(python, Path(scratch))
        try:
            _check_sealed(sealed, step_sha256)
            receipt = _read_receipt(score_dir / 'receipt.json', ctx.profile.max_receipt_bytes)
            if receipt['receipt_sha256'] != receipt_sha256:
                raise _Stop('evidence_invalid', 'receipt_replaced')
            if receipt.get('status') not in VERDICTS or not isinstance(receipt.get('measurement'), dict):
                raise _Stop('evidence_invalid', 'receipt_not_a_verdict')
            if (receipt.get('binding') or {}).get('step_sha256') != step_sha256:
                raise _Stop('evidence_invalid', 'receipt_bound_to_other_step')
            audit = await _audit(ctx, sealed, step_sha256, score_dir, receipt)
            if audit['ok']:
                _check_sealed(sealed, step_sha256)
        except _Stop as stop:
            audit = {'ok': False, 'outcome': stop.outcome, 'reason': stop.reason}
        except OSError as exc:
            audit = {'ok': False, 'outcome': 'evidence_invalid', 'reason': f'retained_evidence: {type(exc).__name__}'}
    audit['stages'] = ctx.stages
    return audit
