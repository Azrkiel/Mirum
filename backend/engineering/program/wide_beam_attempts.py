"""H3 durable wide-beam attempts: reviewed selection, attempt store, journal, settlement gate and recovery.

Scope: the separately versioned wide cantilever (contract mirum-cad-wide-beam-v1, case wide-cantilever-50n)
checked for programs whose execution lock names ``WIDE_BEAM_CAPABILITY``. Every other capability is untouched.

Flow (RevisionService owns the calls; nothing here moves a program head):

1. Review handoff. ``select`` freezes one reviewed thickness (value, unit, canonical mm, permitted range or
   catalogue, case digest, reviewer) for a STAGED revision, bound to its parent, brief and fixed requirements.
2. Admission. ``admit`` persists the attempt intent in the caller's transaction before any dispatch. A repeated
   request identity returns the same attempt; the same identity with other inputs, or a second identity while
   one attempt is active, is refused.
3. Worker handoff. ``claim`` seals the delivered STEP digest and issues a lease (``WorkOrder``);
   ``record_grade`` and ``record_completion`` accept output only under that lease and never after a cancel.
   ``execute`` is the in-process driver over a grader (``CliGrader`` for the pinned CLI). Solving, auditing and
   archiving run outside every database transaction.
4. Settlement. ``publication_problem`` is read inside RevisionService's settlement transaction and returns None
   only for a matching reviewed selection, a complete attempt bound to this revision, parent, brief, case and
   delivered STEP, a recomputed audited pass, a measured thickness that agrees with the selection, and a present
   evidence archive. ``settled`` records the attempt's terminal state in the same transaction.
5. Recovery. ``recover`` never grades: an incomplete attempt becomes interrupted, a cancel flag wins, a complete
   attempt keeps its evidence after a full archive check and settles through the normal path.

Importing this module loads no native kernel, solver, web framework or client library.
"""
from __future__ import annotations

import asyncio
import dataclasses
from contextlib import contextmanager
from contextvars import copy_context
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .revision_store import RevisionStore
from .wide_beam_tolerances import SETTINGS_ROWS, row_tolerance, vectors_agree

__all__ = [
    'WIDE_BEAM_CAPABILITY', 'SELECTION_VERSION', 'ATTEMPT_VERSION', 'ARCHIVE_VERSION', 'AGREEMENT_RULE',
    'AGREEMENT_TOLERANCE_MM', 'DEPTH_RANGE_MM', 'LIMIT_MM', 'MINIMUM_ALLOWANCE_MM', 'MAX_STEP_BYTES', 'VERDICTS',
    'GRADE_STATUSES', 'ACTIVE_STATES', 'FINAL_STATES', 'WITHHELD_PROBLEMS', 'JOURNAL_EVENTS', 'UNITS',
    'SelectionError', 'Selection', 'Grade', 'Audit', 'ArchiveIdentity', 'Attempt', 'WorkOrder', 'AttemptRefusal',
    'is_wide_beam', 'to_mm', 'normalize_permitted', 'permits', 'allowance', 'decide', 'thickness_agrees',
    'recomputed_status', 'grade_from_receipt', 'retire_program', 'WideBeamAttempts', 'DirectoryArchive',
    'CliGrader', 'ELIGIBILITY_VERSION', 'settings_check_sha256', 'settings_rows_agree', 'SETTINGS_ROWS', 'eligibility_sha256',
]

WIDE_BEAM_CAPABILITY = 'wide_beam'
SELECTION_VERSION = 'mirum_wide_beam_selection_v0_1'
ATTEMPT_VERSION = 'mirum_wide_beam_attempt_v0_1'
ARCHIVE_VERSION = 'mirum_wide_beam_archive_v0_1'
ELIGIBILITY_VERSION = 'mirum_wide_beam_eligibility_v0_1'
AGREEMENT_RULE = 'wide_beam_thickness_agreement_v1'
AGREEMENT_TOLERANCE_MM = 0.000001  # the case's digital dimension tolerance, applied inclusively
DEPTH_RANGE_MM = (6.0, 8.0)        # registered qualified thickness interval, inclusive
LIMIT_MM = 0.5
MINIMUM_ALLOWANCE_MM = 0.001
MAX_STEP_BYTES = 8 * 1024 * 1024
VERDICTS = ('pass', 'fail', 'inconclusive')
GRADE_STATUSES = VERDICTS + ('missing', 'invalid', 'grader_failure', 'delivery_mismatch')
ACTIVE_STATES = ('admitted', 'dispatched', 'graded', 'complete')
FINAL_STATES = ('published', 'withheld', 'failed', 'cancelled', 'stale', 'interrupted')
# Settlement reasons that are a measured or admissibility outcome of the design (retained as reviewable
# evidence); every other refusal is operational.
WITHHELD_PROBLEMS = frozenset({'wide_beam_fail', 'wide_beam_inconclusive', 'wide_beam_delivery_mismatch',
                               'wide_beam_missing', 'wide_beam_invalid'})
JOURNAL_EVENTS = ('selected', 'admitted', 'duplicate', 'dispatched', 'graded', 'completed', 'late_output_refused',
                  'cancel_requested', 'settings_refused', 'stage_failed', 'settings_checked',
                  'eligible', 'recovery_started') + FINAL_STATES
# Journal detail keys never returned to a client: raw exception text and host process identities.
_CLIENT_HIDDEN = frozenset({'error', 'runtime_pid', 'runtime_owner'})
UNITS = {'mm': Decimal(1), 'cm': Decimal(10), 'm': Decimal(1000), 'in': Decimal('25.4'), 'um': Decimal('0.001')}
DEFAULT_ARCHIVE_BYTES = 256 * 1024 * 1024
_NAMED_FAILURES = ('case_mismatch', 'receipt_reused', 'worker_unavailable')
_MEASUREMENT_NUMBERS = ('displacement_mm', 'limit_mm', 'signed_margin_mm', 'numerical_uncertainty_mm',
                        'reference_displacement_mm', 'cross_solver_difference_mm', 'last_primary_change_mm',
                        'last_reference_change_mm')
_TEXT = 240
_MANIFEST = 'manifest.json'


# ------------------------------------------------------------------ small validators

def _is_hex(value, n: int) -> bool:
    return isinstance(value, str) and re.fullmatch(f'[0-9a-f]{{{n}}}', value) is not None


def _hex(value, n: int, what: str, *, optional: bool = False):
    if value is None and optional:
        return None
    if not _is_hex(value, n):
        raise ValueError(f'{what} must be {n} lowercase hex characters')
    return value


def _finite(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f'{what} must be a finite number')
    return float(value)


def _text(value, limit: int = _TEXT) -> str:
    return str(value).encode('ascii', 'replace').decode('ascii')[:limit]


_REASON_CODE = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}')


def _client_grade_reason(status, reason):
    """Client view of a grade reason. A grader failure can carry exception text or CLI stderr; keep only its
    leading code (``code`` or ``code: detail``), else the bare status. Other statuses are receipt codes."""
    if reason is None or status != 'grader_failure':
        return reason
    code = reason.split(':', 1)[0].strip()
    return code if _REASON_CODE.fullmatch(code) else 'grader_failure'


def _client_audit_reason(reason):
    """Client view of an audit reason. A failed audit carries exception text or verify CLI stderr; keep only
    its leading code (``code`` or ``code: detail``), else 'audit_failed'."""
    if reason is None:
        return None
    code = reason.split(':', 1)[0].strip()
    return code if _REASON_CODE.fullmatch(code) else 'audit_failed'


class EligibilityRefused(ValueError):
    """The publication transaction cannot bind an eligibility record; ``reason`` is a settlement reason."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _opt_text(value, what: str):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > _TEXT or not value.isascii():
        raise ValueError(f'{what} must be ASCII text of at most {_TEXT} characters')
    return value


def _canonical(data) -> str:
    return json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _strict_loads(data):
    """JSON with duplicate keys and non-finite constants refused (no last-wins, no NaN)."""
    def pairs(items):
        out = {}
        for key, value in items:
            if key in out:
                raise ValueError('duplicate JSON key')
            out[key] = value
        return out

    def constant(name):
        raise ValueError(f'non-finite JSON constant {name}')

    return json.loads(data, object_pairs_hook=pairs, parse_constant=constant)


def settings_check_sha256(check) -> str | None:
    """Digest of a probe's settings_check, or None when it is not a canonical JSON object."""
    if not isinstance(check, dict):
        return None
    try:
        return _sha256(_canonical(check).encode())
    except (TypeError, ValueError):
        return None


_ESTIMATE_ROW = 'load_and_modulus (beam estimate at probe depth)'  # the one row compared at 1e-12 relative


def _estimates_agree(first, second) -> bool:
    try:
        return math.isclose(first, second, rel_tol=1e-12, abs_tol=0)
    except TypeError:
        return False


def settings_rows_agree(check, expected=None, *, earlier=False) -> bool:
    """True only when the record has every registered row once and each agrees by its own values.

    The summary flags are not consulted. ``expected`` gives the reviewed value of each row, from the reviewed case.
    ``earlier`` also accepts the row set recorded before the coarse solves existed, for revisions already published."""
    rows = check.get('fields') if isinstance(check, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return False
    names = [row.get('field') for row in rows]
    if not all(isinstance(name, str) for name in names) or len(names) != len(set(names)):
        return False
    if set(names) != SETTINGS_ROWS and not (
            earlier and set(names) == {name for name in SETTINGS_ROWS if not name.startswith('applied.')}):
        return False
    for row in rows:
        if (not {'field', 'reviewed', 'effective'} <= set(row)
                or row.get('agrees') is not True):
            return False
        reviewed, effective = row['reviewed'], row['effective']
        if expected is not None and reviewed != expected[row['field']] and not (
                row['field'] == _ESTIMATE_ROW and _estimates_agree(reviewed, expected[_ESTIMATE_ROW])):
            return False
        if reviewed == effective:
            continue
        tolerance = row_tolerance(row['field'])
        if tolerance is not None:
            if not vectors_agree(reviewed, effective, tolerance):
                return False
            continue
        if row['field'] != _ESTIMATE_ROW or not _estimates_agree(reviewed, effective):
            return False
    return True


def eligibility_sha256(record: dict) -> str:
    return _sha256(_canonical(record).encode())


def _exact_keys(data, names, what: str) -> dict:
    if not isinstance(data, dict) or set(data) != set(names):
        raise ValueError(f'{what} fields are not the registered set')
    return data


# ------------------------------------------------------------------ units, admission and the decision rule

class SelectionError(ValueError):
    def __init__(self, reason: str, detail: str | None = None):
        super().__init__(reason if detail is None else f'{reason}: {detail}')
        self.reason, self.detail = reason, detail


def is_wide_beam(revision) -> bool:
    return getattr(getattr(revision, 'lock', None), 'capability_id', None) == WIDE_BEAM_CAPABILITY


def to_mm(value, unit) -> float:
    """Canonical millimetres from a reviewed value and unit (decimal arithmetic, then one rounding)."""
    if unit not in UNITS:
        raise SelectionError('unit_unsupported', _text(unit))
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise SelectionError('value_invalid')
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise SelectionError('value_invalid') from None
    if not number.is_finite():
        raise SelectionError('value_invalid')
    return float(number * UNITS[unit])


def normalize_permitted(raw) -> dict:
    """{'kind': 'range', 'low_mm', 'high_mm'} or {'kind': 'catalogue', 'values_mm': [...]}, inside the
    qualified interval. The engineer's authorization from brief review; bounds what can be selected."""
    low_q, high_q = DEPTH_RANGE_MM
    try:
        if isinstance(raw, dict) and raw.get('kind') == 'range' and set(raw) == {'kind', 'low_mm', 'high_mm'}:
            low, high = _finite(raw['low_mm'], 'low_mm'), _finite(raw['high_mm'], 'high_mm')
            if low_q <= low <= high <= high_q:
                return {'kind': 'range', 'low_mm': low, 'high_mm': high}
        elif isinstance(raw, dict) and raw.get('kind') == 'catalogue' and set(raw) == {'kind', 'values_mm'}:
            values = raw['values_mm']
            if isinstance(values, (list, tuple)) and 0 < len(values) <= 32:
                floats = sorted({_finite(v, 'values_mm') for v in values})
                if all(low_q <= v <= high_q for v in floats):
                    return {'kind': 'catalogue', 'values_mm': floats}
    except ValueError:
        pass
    raise SelectionError('permitted_invalid')


def permits(permitted: dict, selected_mm: float) -> bool:
    if permitted['kind'] == 'range':
        return permitted['low_mm'] <= selected_mm <= permitted['high_mm']
    return any(thickness_agrees(v, selected_mm) for v in permitted['values_mm'])


def allowance(last_primary_change_mm, last_reference_change_mm, cross_solver_difference_mm) -> float:
    """U = max(0.001, 2 dp, 2 dr, |d - r|): the registered empirical numerical allowance (v1)."""
    return max(MINIMUM_ALLOWANCE_MM, 2 * last_primary_change_mm, 2 * last_reference_change_mm,
               cross_solver_difference_mm)


def decide(displacement_mm, allowance_mm, limit_mm=LIMIT_MM) -> str:
    """Full-precision comparator. Contact with either boundary is inconclusive."""
    if displacement_mm < limit_mm - allowance_mm:
        return 'pass'
    if displacement_mm > limit_mm + allowance_mm:
        return 'fail'
    return 'inconclusive'


def thickness_agrees(selected_mm, measured_mm, tolerance_mm=AGREEMENT_TOLERANCE_MM) -> bool:
    """AGREEMENT_RULE: |measured - selected| <= tolerance, inclusive, in canonical mm."""
    return (math.isfinite(selected_mm) and math.isfinite(measured_mm)
            and abs(measured_mm - selected_mm) <= tolerance_mm)


def _measurement(raw) -> dict:
    data = {name: _finite(raw[name], name) for name in _MEASUREMENT_NUMBERS}
    status = raw['status']
    if status not in VERDICTS:
        raise ValueError('measurement status')
    interval = raw['displacement_interval_mm']
    if not isinstance(interval, (list, tuple)) or len(interval) != 2:
        raise ValueError('displacement_interval_mm')
    data['displacement_interval_mm'] = [_finite(interval[0], 'interval'), _finite(interval[1], 'interval')]
    data['status'] = status
    return data


def recomputed_status(measurement) -> str | None:
    """The verdict recomputed from the recorded solver quantities, or None when the record is internally
    inconsistent (allowance, cross-solver difference, margin, interval or limit do not recompute exactly)."""
    if not measurement:
        return None
    m = measurement
    d, ref = m['displacement_mm'], m['reference_displacement_mm']
    if m['limit_mm'] != LIMIT_MM or m['cross_solver_difference_mm'] != abs(d - ref):
        return None
    u = allowance(m['last_primary_change_mm'], m['last_reference_change_mm'], m['cross_solver_difference_mm'])
    if (m['numerical_uncertainty_mm'] != u or m['signed_margin_mm'] != LIMIT_MM - d
            or m['displacement_interval_mm'] != [d - u, d + u]):
        return None
    status = decide(d, u)
    return status if status == m['status'] else None


# ------------------------------------------------------------------ records

@dataclass(frozen=True)
class Selection:
    """The reviewed thickness of one candidate revision (frozen at candidate review)."""
    revision_id: str
    program_id: str
    expected_parent: str | None
    brief_sha256: str
    fixed_requirements_sha256: str
    case_sha256: str
    value: str
    unit: str
    selected_mm: float
    permitted: dict
    reviewed_by: str
    recorded_at: float
    agreement_rule: str = AGREEMENT_RULE
    agreement_tolerance_mm: float = AGREEMENT_TOLERANCE_MM
    schema_version: str = SELECTION_VERSION

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @property
    def sha256(self) -> str:
        return _sha256(_canonical(self.to_dict()).encode())

    def same_choice(self, other: 'Selection') -> bool:
        a, b = self.to_dict(), other.to_dict()
        a.pop('recorded_at')
        b.pop('recorded_at')
        return a == b

    @classmethod
    def from_dict(cls, data) -> 'Selection':
        _exact_keys(data, [f.name for f in dataclasses.fields(cls)], 'selection')
        if (data['schema_version'] != SELECTION_VERSION or data['agreement_rule'] != AGREEMENT_RULE
                or data['agreement_tolerance_mm'] != AGREEMENT_TOLERANCE_MM or data['unit'] not in UNITS):
            raise ValueError('selection version, rule or unit')
        selected = _finite(data['selected_mm'], 'selected_mm')
        if to_mm(data['value'], data['unit']) != selected:
            raise ValueError('selected_mm does not normalize from value and unit')
        reviewed_by = data['reviewed_by']
        if not isinstance(reviewed_by, str) or not reviewed_by or _opt_text(reviewed_by, 'reviewed_by') is None:
            raise ValueError('reviewed_by')
        return cls(revision_id=_hex(data['revision_id'], 32, 'revision_id'),
                   program_id=_hex(data['program_id'], 32, 'program_id'),
                   expected_parent=_hex(data['expected_parent'], 32, 'expected_parent', optional=True),
                   brief_sha256=_hex(data['brief_sha256'], 64, 'brief_sha256'),
                   fixed_requirements_sha256=_hex(data['fixed_requirements_sha256'], 64, 'fixed_requirements'),
                   case_sha256=_hex(data['case_sha256'], 64, 'case_sha256'), value=data['value'],
                   unit=data['unit'], selected_mm=selected, permitted=normalize_permitted(data['permitted']),
                   reviewed_by=reviewed_by, recorded_at=_finite(data['recorded_at'], 'recorded_at'))


def _finite_only(name):
    raise ValueError(f'non-finite JSON constant {name}')


def _runtime_identity(runtime) -> dict | None:
    if runtime is None:
        return None
    if not isinstance(runtime, dict) or len(runtime) > 8:
        raise ValueError('runtime identity')
    for key, value in runtime.items():
        _opt_text(key, 'runtime key')
        if isinstance(value, str):
            _opt_text(value, 'runtime value')
        elif value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            raise ValueError('runtime identity')
    return dict(runtime)


@dataclass(frozen=True)
class Grade:
    """The worker's result for the sealed snapshot (the receipt fields settlement needs)."""
    status: str
    reason: str | None = None
    step_sha256: str | None = None
    receipt_sha256: str | None = None
    case_sha256: str | None = None
    measured_mm: float | None = None
    measurement: dict | None = None
    # Receiptless failures name the worker stage and the runtime that produced them.
    stage: str | None = None
    runtime: dict | None = None
    boundary: dict | None = None  # admission witness of a refused geometry, when one exists

    def __post_init__(self):
        # Bound the witness where it is written, so no stored record fails its own reader.
        if self.boundary is None:
            return
        try:
            if not isinstance(self.boundary, dict):
                raise TypeError('witness is not an object')
            data = _canonical(self.boundary)
            json.loads(data, parse_constant=_finite_only)
        except (TypeError, ValueError):
            object.__setattr__(self, 'boundary', {'unreadable': type(self.boundary).__name__})
            return
        if len(data) > 4096:
            data = data.encode('utf-8') if isinstance(data, str) else data
            object.__setattr__(self, 'boundary', {'omitted_bytes': len(data), 'sha256': _sha256(data)})

    @classmethod
    def failure(cls, reason, *, stage=None, runtime=None) -> 'Grade':
        return cls(status='grader_failure', reason=_text(reason), stage=stage,
                   runtime=None if runtime is None else dict(runtime))

    @classmethod
    def from_dict(cls, data) -> 'Grade':
        if isinstance(data, dict):  # records written before stage and runtime existed
            data = {'stage': None, 'runtime': None, 'boundary': None, **data}
        _exact_keys(data, [f.name for f in dataclasses.fields(cls)], 'grade')
        if data['status'] not in GRADE_STATUSES:
            raise ValueError('grade status')
        measured = data['measured_mm']
        runtime = _runtime_identity(data['runtime'])
        boundary = data['boundary']
        if boundary is not None and (not isinstance(boundary, dict) or len(_canonical(boundary)) > 4096):
            raise ValueError('grade boundary')
        return cls(status=data['status'], reason=_opt_text(data['reason'], 'reason'),
                   step_sha256=_hex(data['step_sha256'], 64, 'step_sha256', optional=True),
                   receipt_sha256=_hex(data['receipt_sha256'], 64, 'receipt_sha256', optional=True),
                   case_sha256=_hex(data['case_sha256'], 64, 'case_sha256', optional=True),
                   measured_mm=None if measured is None else _finite(measured, 'measured_mm'),
                   measurement=None if data['measurement'] is None else _measurement(data['measurement']),
                   stage=_opt_text(data['stage'], 'stage'), runtime=runtime,
                   boundary=None if boundary is None else dict(boundary))


@dataclass(frozen=True)
class Audit:
    """Outcome of the independent receipt and raw-artifact audit (CLI verify)."""
    ok: bool
    reason: str | None = None
    receipt_sha256: str | None = None
    step_sha256: str | None = None
    status: str | None = None
    # A refused audit names the stage and the runtime that refused it.
    stage: str | None = None
    runtime: dict | None = None
    program: dict | None = None  # {file: SHA-256} of the audit program that ran, when the grader names it

    @classmethod
    def from_dict(cls, data) -> 'Audit':
        if isinstance(data, dict):  # records written before stage, runtime and program existed
            data = {'stage': None, 'runtime': None, 'program': None, **data}
        _exact_keys(data, [f.name for f in dataclasses.fields(cls)], 'audit')
        program = data['program']
        if program is not None:
            if not isinstance(program, dict) or not 0 < len(program) <= 16:
                raise ValueError('audit program')
            for name, digest in program.items():
                _opt_text(name, 'audit program file')
                _hex(digest, 64, 'audit program')
        if not isinstance(data['ok'], bool) or data['status'] not in (None,) + VERDICTS:
            raise ValueError('audit')
        return cls(ok=data['ok'], reason=_opt_text(data['reason'], 'reason'),
                   receipt_sha256=_hex(data['receipt_sha256'], 64, 'receipt_sha256', optional=True),
                   step_sha256=_hex(data['step_sha256'], 64, 'step_sha256', optional=True), status=data['status'],
                   stage=_opt_text(data['stage'], 'stage'), runtime=_runtime_identity(data['runtime']),
                   program=None if program is None else dict(program))


@dataclass(frozen=True)
class ArchiveIdentity:
    location: str
    manifest_sha256: str
    files: int
    bytes: int

    @classmethod
    def from_dict(cls, data) -> 'ArchiveIdentity':
        _exact_keys(data, [f.name for f in dataclasses.fields(cls)], 'archive')
        for name in ('files', 'bytes'):
            if isinstance(data[name], bool) or not isinstance(data[name], int) or data[name] < 0:
                raise ValueError(name)
        return cls(location=_hex(data['location'], 32, 'location'),
                   manifest_sha256=_hex(data['manifest_sha256'], 64, 'manifest_sha256'),
                   files=data['files'], bytes=data['bytes'])


@dataclass(frozen=True)
class Attempt:
    attempt_id: str
    request_id: str
    program_id: str
    revision_id: str
    expected_parent: str | None
    brief_id: str
    selection_sha256: str
    case_sha256: str
    selected_mm: float
    state: str
    reason: str | None
    lease: str | None
    step_sha256: str | None
    step_bytes: int | None
    grade: Grade | None
    audit: Audit | None
    archive: ArchiveIdentity | None
    created_at: float
    updated_at: float
    schema_version: str = ATTEMPT_VERSION
    job_id: str | None = None

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data) -> 'Attempt':
        if isinstance(data, dict) and 'job_id' not in data:
            data = dict(data, job_id=None)
        _exact_keys(data, [f.name for f in dataclasses.fields(cls)], 'attempt')
        if data['schema_version'] != ATTEMPT_VERSION or data['state'] not in ACTIVE_STATES + FINAL_STATES:
            raise ValueError('attempt version or state')
        request_id = data['request_id']
        if not isinstance(request_id, str) or not request_id or _opt_text(request_id, 'request_id') is None:
            raise ValueError('request_id')
        size = data['step_bytes']
        if size is not None and (isinstance(size, bool) or not isinstance(size, int) or size < 0):
            raise ValueError('step_bytes')
        created, updated = _finite(data['created_at'], 'created_at'), _finite(data['updated_at'], 'updated_at')
        if updated < created:
            raise ValueError('updated_at precedes created_at')
        return cls(
            attempt_id=_hex(data['attempt_id'], 32, 'attempt_id'), request_id=request_id,
            program_id=_hex(data['program_id'], 32, 'program_id'),
            revision_id=_hex(data['revision_id'], 32, 'revision_id'),
            expected_parent=_hex(data['expected_parent'], 32, 'expected_parent', optional=True),
            brief_id=_hex(data['brief_id'], 32, 'brief_id'),
            selection_sha256=_hex(data['selection_sha256'], 64, 'selection_sha256'),
            case_sha256=_hex(data['case_sha256'], 64, 'case_sha256'),
            selected_mm=_finite(data['selected_mm'], 'selected_mm'), state=data['state'],
            reason=_opt_text(data['reason'], 'reason'), lease=_hex(data['lease'], 32, 'lease', optional=True),
            step_sha256=_hex(data['step_sha256'], 64, 'step_sha256', optional=True), step_bytes=size,
            grade=None if data['grade'] is None else Grade.from_dict(data['grade']),
            audit=None if data['audit'] is None else Audit.from_dict(data['audit']),
            archive=None if data['archive'] is None else ArchiveIdentity.from_dict(data['archive']),
            created_at=created, updated_at=updated, job_id=_hex(data['job_id'], 32, 'job_id', optional=True))

    def summary(self) -> dict:
        """The reviewable outcome: verdict, interval, margin, selected and measured thickness, identities."""
        grade, audit = self.grade, self.audit
        measured = None if grade is None else grade.measured_mm
        # A solved result without a passed audit, whether refused, missing or still to come, is unevaluated.
        unevaluated = grade is not None and grade.status in VERDICTS and (audit is None or not audit.ok)
        failed_stage = (audit.stage if audit is not None and not audit.ok
                        else None if grade is None else grade.stage)
        out = {'attempt_id': self.attempt_id, 'revision_id': self.revision_id, 'job_id': self.job_id,
               'expected_parent': self.expected_parent, 'state': self.state, 'reason': self.reason,
               'verdict': None if grade is None or unevaluated else grade.status,
               'grade_reason': None if grade is None else grade.reason,
               'selected_mm': self.selected_mm, 'measured_mm': measured,
               'thickness_difference_mm': None if measured is None else abs(measured - self.selected_mm),
               'agreement_rule': AGREEMENT_RULE, 'agreement_tolerance_mm': AGREEMENT_TOLERANCE_MM,
               'step_sha256': self.step_sha256, 'receipt_sha256': None if grade is None else grade.receipt_sha256,
               'audited': bool(self.audit is not None and self.audit.ok),
               'archive_manifest_sha256': None if self.archive is None else self.archive.manifest_sha256}
        if failed_stage is not None:
            out['failed_stage'] = failed_stage
        if grade is not None and grade.boundary is not None:
            out['boundary'] = dict(grade.boundary)
        if grade is not None and grade.measurement is not None and not unevaluated:
            m = grade.measurement
            out.update(displacement_mm=m['displacement_mm'], limit_mm=m['limit_mm'],
                       reference_displacement_mm=m['reference_displacement_mm'],
                       signed_margin_mm=m['signed_margin_mm'], numerical_uncertainty_mm=m['numerical_uncertainty_mm'],
                       displacement_interval_mm=list(m['displacement_interval_mm']))
        return out


@dataclass(frozen=True)
class WorkOrder:
    """What a worker may grade: one sealed STEP identity for one attempt, under one lease."""
    attempt_id: str
    lease: str
    program_id: str
    revision_id: str
    expected_parent: str | None
    case_sha256: str
    selected_mm: float
    step_sha256: str
    step_bytes: int


@dataclass(frozen=True)
class AttemptRefusal:
    reason: str
    detail: str | None = None


def grade_from_receipt(receipt) -> Grade:
    """Map a CLI receipt (mirum-cad-wide-beam-score/2) to a Grade. Unknown statuses are grader failures."""
    if not isinstance(receipt, dict):
        return Grade.failure('receipt_invalid')
    status = receipt.get('status')
    if status not in GRADE_STATUSES or status == 'delivery_mismatch':  # adapter-only, not a CLI status
        return Grade.failure('unknown_status')
    binding = receipt.get('binding') if isinstance(receipt.get('binding'), dict) else {}
    measured = None
    try:
        measured = _finite(receipt['geometry']['dimensions_mm'][2], 'thickness')
    except (KeyError, IndexError, TypeError, ValueError):
        measured = None
    measurement = None
    if status in VERDICTS:
        try:
            measurement = _measurement(receipt['measurement'])
        except (KeyError, TypeError, ValueError):
            return Grade.failure('measurement_invalid')
    reason = receipt.get('reason')

    def hex64(value):
        return value if _is_hex(value, 64) else None

    return Grade(status=status, reason=None if reason is None else _text(reason),
                 step_sha256=hex64(binding.get('step_sha256')), receipt_sha256=hex64(receipt.get('receipt_sha256')),
                 case_sha256=hex64(binding.get('case_sha256')), measured_mm=measured, measurement=measurement,
                 boundary=receipt['boundary'] if status in ('missing', 'invalid')
                 and isinstance(receipt.get('boundary'), dict) else None)


# ------------------------------------------------------------------ schema

_ACTIVE_SQL = "('admitted','dispatched','graded','complete')"
_JOURNAL_NO_DELETE = '''CREATE TRIGGER IF NOT EXISTS wide_beam_attempt_journal_no_delete
        BEFORE DELETE ON wide_beam_attempt_journal BEGIN SELECT RAISE(ABORT,'append-only'); END'''
_SCHEMA = (
    '''CREATE TABLE IF NOT EXISTS wide_beam_selections(
        revision_id TEXT PRIMARY KEY, program_id TEXT NOT NULL, record TEXT NOT NULL, created REAL NOT NULL)''',
    f'''CREATE TABLE IF NOT EXISTS wide_beam_attempts(
        id TEXT PRIMARY KEY, request_id TEXT NOT NULL, program_id TEXT NOT NULL, revision_id TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('admitted','dispatched','graded','complete','published','withheld',
            'failed','cancelled','stale','interrupted')),
        cancel INTEGER NOT NULL DEFAULT 0, receipt_sha256 TEXT, record TEXT NOT NULL,
        created REAL NOT NULL, updated REAL NOT NULL)''',
    f'''CREATE UNIQUE INDEX IF NOT EXISTS wide_beam_attempts_active_revision ON wide_beam_attempts(revision_id)
        WHERE state IN {_ACTIVE_SQL}''',
    f'''CREATE UNIQUE INDEX IF NOT EXISTS wide_beam_attempts_active_request ON wide_beam_attempts(request_id)
        WHERE state IN {_ACTIVE_SQL}''',
    '''CREATE UNIQUE INDEX IF NOT EXISTS wide_beam_attempts_receipt ON wide_beam_attempts(receipt_sha256)
        WHERE receipt_sha256 IS NOT NULL''',
    'CREATE INDEX IF NOT EXISTS wide_beam_attempts_by_revision ON wide_beam_attempts(revision_id, created)',
    '''CREATE TABLE IF NOT EXISTS wide_beam_attempt_journal(
        seq INTEGER PRIMARY KEY AUTOINCREMENT, program_id TEXT NOT NULL, revision_id TEXT NOT NULL,
        attempt_id TEXT, event TEXT NOT NULL, detail TEXT NOT NULL, created REAL NOT NULL)''',
    '''CREATE TRIGGER IF NOT EXISTS wide_beam_attempt_journal_no_update BEFORE UPDATE ON wide_beam_attempt_journal
        BEGIN SELECT RAISE(ABORT,'append-only'); END''',
    _JOURNAL_NO_DELETE,
)


def study_root(store_root) -> Path:
    return Path(store_root) / 'wide-beam-study'


def retire_program(db, program_id: str) -> None:
    """Remove one program's wide-beam rows inside RevisionStore.retire's transaction (no-op when the tables were
    never created). Archived evidence files are the operator's archive and are not touched here."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wide_beam_attempts'").fetchone() is None:
        return
    db.execute('DELETE FROM wide_beam_selections WHERE program_id=?', (program_id,))
    db.execute('DELETE FROM wide_beam_attempts WHERE program_id=?', (program_id,))
    db.execute('DROP TRIGGER wide_beam_attempt_journal_no_delete')
    db.execute('DELETE FROM wide_beam_attempt_journal WHERE program_id=?', (program_id,))
    db.execute(_JOURNAL_NO_DELETE)


def _final_for(revision) -> tuple[str, str | None]:
    """Attempt terminal state for a terminal revision."""
    state, reason = revision.state, revision.reason
    if state == 'published':
        return 'published', None
    if state == 'conflict':
        return 'stale', reason
    if state == 'cancelled':
        return 'cancelled', reason
    if state == 'failed' and reason in WITHHELD_PROBLEMS:
        return 'withheld', reason
    return 'failed', reason


def _selection_matches(selection: Selection, revision) -> bool:
    return (selection.revision_id == revision.revision_id and selection.program_id == revision.program_id
            and selection.expected_parent == revision.parent and selection.brief_sha256 == revision.brief_sha256
            and selection.fixed_requirements_sha256 == revision.fixed_requirements_sha256)


def bundle_step(bundle):
    for item in getattr(bundle, 'payloads', None) or ():
        if getattr(item, 'path', None) == 'model.step':
            return item
    return None


# ------------------------------------------------------------------ the store and service

class WideBeamAttempts:
    """Durable attempts for wide-beam revisions. Helpers taking ``db`` run inside the caller's transaction;
    the others open their own. No transaction spans an await or a solve."""

    def __init__(self, store, *, clock=time.time, grader=None, archive=None, work_root=None, create=True,
                 work_limit_bytes=None):
        self.store, self.clock = store, clock
        self.grader, self.archive = grader, archive
        self.work_root = None if work_root is None else Path(work_root)
        self.work_limit_bytes = work_limit_bytes  # scratch bytes one attempt may hold while it is graded
        self.revisions = RevisionStore(store, clock=clock)
        self._worker_lock = threading.Lock()
        self._workers: set[str] = set()
        self._stopping = set()
        self._archive_lock = threading.Lock()
        self.last_error: BaseException | None = None
        self._skip_altered = not create  # retained(): one altered row must not hide or strand the others
        if not create:
            return
        with store.transaction() as db:
            for statement in _SCHEMA:
                db.execute(statement)

    @classmethod
    def retained(cls, store, *, clock=time.time) -> WideBeamAttempts | None:
        """The attempts this store already holds, for a service whose study is disabled (handbook section 17).

        It keeps evidence readable and ends in-flight attempts. It has no grader or archive, so it cannot
        admit, grade or publish, and it never creates a table. None when the study never ran here."""
        with store.transaction() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wide_beam_attempts'"
                          ).fetchone() is None:
                return None
        root = getattr(store, 'root', None)
        return cls(store, clock=clock, work_root=None if root is None else study_root(root) / 'work', create=False)

    # -------------------------------------------------------------- rows and journal

    def _journal(self, db, program_id, revision_id, attempt_id, event, detail=None) -> None:
        if event not in JOURNAL_EVENTS:
            raise ValueError(f'unknown wide-beam journal event {event!r}')
        clean = {}
        for key, value in (detail or {}).items():
            clean[key] = _text(value) if isinstance(value, str) else value
        db.execute('INSERT INTO wide_beam_attempt_journal(program_id, revision_id, attempt_id, event, detail, created) '
                   'VALUES (?,?,?,?,?,?)', (program_id, revision_id, attempt_id, event, _canonical(clean), self.clock()))

    @staticmethod
    def _load(row) -> tuple[Attempt, bool]:
        try:
            attempt = Attempt.from_dict(json.loads(row['record']))
        except (ValueError, TypeError, KeyError) as exc:
            raise RuntimeError('Wide-beam attempt record is altered') from exc
        receipt = None if attempt.grade is None else attempt.grade.receipt_sha256
        if ((attempt.attempt_id, attempt.request_id, attempt.program_id, attempt.revision_id, attempt.state, receipt)
                != (row['id'], row['request_id'], row['program_id'], row['revision_id'], row['state'],
                    row['receipt_sha256'])):
            raise RuntimeError('Wide-beam attempt record is altered')
        return attempt, bool(row['cancel'])

    def _loaded(self, rows) -> list[tuple[Attempt, bool]]:
        out = []
        for row in rows:
            try:
                out.append(self._load(row))
            except RuntimeError as exc:
                if not self._skip_altered:
                    raise
                self.last_error = exc
        return out

    def _one(self, db, sql, args):
        row = db.execute(sql, args).fetchone()
        return None if row is None else next(iter(self._loaded([row])), None)

    def _get(self, db, attempt_id):
        return self._one(db, 'SELECT * FROM wide_beam_attempts WHERE id=?', (attempt_id,))

    def latest(self, db, revision_id):
        """(attempt, cancel flag) of the newest attempt of a revision, or None."""
        return self._one(db, 'SELECT * FROM wide_beam_attempts WHERE revision_id=? ORDER BY created DESC, rowid DESC '
                             'LIMIT 1', (revision_id,))

    def _active(self, db, revision_id):
        return self._loaded(db.execute(
            f'SELECT * FROM wide_beam_attempts WHERE revision_id=? AND state IN {_ACTIVE_SQL} ORDER BY created, rowid',
            (revision_id,)).fetchall())

    def _insert(self, db, attempt: Attempt) -> None:
        db.execute('INSERT INTO wide_beam_attempts(id, request_id, program_id, revision_id, state, cancel, '
                   'receipt_sha256, record, created, updated) VALUES (?,?,?,?,?,0,NULL,?,?,?)',
                   (attempt.attempt_id, attempt.request_id, attempt.program_id, attempt.revision_id, attempt.state,
                    _canonical(attempt.to_dict()), attempt.created_at, attempt.updated_at))

    def _write(self, db, attempt: Attempt, *, expected_state: str) -> None:
        receipt = None if attempt.grade is None else attempt.grade.receipt_sha256
        cur = db.execute('UPDATE wide_beam_attempts SET state=?, receipt_sha256=?, record=?, updated=? '
                         'WHERE id=? AND state=?', (attempt.state, receipt, _canonical(attempt.to_dict()),
                                                    attempt.updated_at, attempt.attempt_id, expected_state))
        if cur.rowcount != 1:
            raise RuntimeError('Wide-beam attempt changed inside its own transaction')

    def _evolve(self, attempt: Attempt, **changes) -> Attempt:
        new = dataclasses.replace(attempt, updated_at=max(self.clock(), attempt.updated_at), **changes)
        return Attempt.from_dict(new.to_dict())

    def _finalize(self, db, attempt: Attempt, state: str, reason: str | None) -> Attempt:
        new = self._evolve(attempt, state=state, reason=reason)
        self._write(db, new, expected_state=attempt.state)
        self._journal(db, attempt.program_id, attempt.revision_id, attempt.attempt_id, state, {'reason': reason})
        return new

    # -------------------------------------------------------------- review handoff

    def selection(self, db, revision_id) -> Selection | None:
        row = db.execute('SELECT * FROM wide_beam_selections WHERE revision_id=?', (revision_id,)).fetchone()
        if row is None:
            return None
        try:
            selection = Selection.from_dict(json.loads(row['record']))
        except (ValueError, TypeError, KeyError) as exc:
            raise RuntimeError('Wide-beam selection record is altered') from exc
        if selection.revision_id != row['revision_id'] or selection.program_id != row['program_id']:
            raise RuntimeError('Wide-beam selection record is altered')
        return selection

    def selection_for(self, revision_id) -> Selection | None:
        with self.store.transaction() as db:
            return self.selection(db, revision_id)

    def _owned_revision(self, db, revision_id, client):
        got = self.revisions.get(db, revision_id) if type(revision_id) is str else None
        if got is None:
            raise KeyError('Unknown revision')
        program = self.revisions.program(db, got[0].program_id)
        if program is None or program['client'] != client:
            raise KeyError('Unknown revision')
        return got

    def select(self, revision_id, *, client, value, unit, permitted, case_sha256, reviewed_by):
        """Freeze the reviewed thickness of a staged wide-beam revision. Identical repeats return the stored
        selection; any other change is refused (a new choice needs a new candidate revision)."""
        with self.store.transaction() as db:
            rev, cancel, _ = self._owned_revision(db, revision_id, client)
            if not is_wide_beam(rev):
                return AttemptRefusal('not_wide_beam')
            if rev.state != 'staged' or cancel:
                return AttemptRefusal('not_staged')
            try:
                selected_mm = to_mm(value, unit)
                if not _is_hex(case_sha256, 64):
                    raise SelectionError('case_invalid')
                if not isinstance(reviewed_by, str) or not reviewed_by or not reviewed_by.isascii() \
                        or len(reviewed_by) > _TEXT:
                    raise SelectionError('reviewer_invalid')
                authorized = normalize_permitted(permitted)
                if not DEPTH_RANGE_MM[0] <= selected_mm <= DEPTH_RANGE_MM[1]:
                    raise SelectionError('outside_qualified_range', f'{selected_mm!r} mm')
                if not permits(authorized, selected_mm):
                    raise SelectionError('outside_permitted', f'{selected_mm!r} mm')
            except SelectionError as exc:
                return AttemptRefusal(exc.reason, exc.detail)
            selection = Selection(
                revision_id=rev.revision_id, program_id=rev.program_id, expected_parent=rev.parent,
                brief_sha256=rev.brief_sha256, fixed_requirements_sha256=rev.fixed_requirements_sha256,
                case_sha256=case_sha256, value=str(value).strip(), unit=unit, selected_mm=selected_mm,
                permitted=authorized, reviewed_by=reviewed_by, recorded_at=self.clock())
            existing = self.selection(db, rev.revision_id)
            if existing is not None:
                return existing if existing.same_choice(selection) else AttemptRefusal('selection_conflict')
            db.execute('INSERT INTO wide_beam_selections(revision_id, program_id, record, created) VALUES (?,?,?,?)',
                       (rev.revision_id, rev.program_id, _canonical(selection.to_dict()), selection.recorded_at))
            self._journal(db, rev.program_id, rev.revision_id, None, 'selected',
                          {'selection_sha256': selection.sha256, 'value': selection.value, 'unit': unit,
                           'reviewed_by': reviewed_by})
            return selection

    # -------------------------------------------------------------- admission

    def admit(self, db, revision, *, request_id, brief_id):
        """Persist the attempt intent for a staged revision in the caller's transaction (before dispatch)."""
        if not is_wide_beam(revision):
            return AttemptRefusal('not_wide_beam')
        if (not isinstance(request_id, str) or not request_id or len(request_id) > _TEXT
                or not request_id.isascii() or not _is_hex(brief_id, 32)):
            return AttemptRefusal('request_invalid')
        got = self.revisions.get(db, revision.revision_id)
        if got is None or got[0].state != 'staged' or got[1]:
            return AttemptRefusal('not_staged')
        rev = got[0]
        selection = self.selection(db, rev.revision_id)
        if selection is None:
            return AttemptRefusal('selection_missing')
        if not _selection_matches(selection, rev):
            return AttemptRefusal('selection_mismatch')
        prior = self._one(db, 'SELECT * FROM wide_beam_attempts WHERE request_id=? ORDER BY created DESC, rowid DESC '
                              'LIMIT 1', (request_id,))
        if prior is not None:
            earlier = prior[0]
            if (earlier.revision_id, earlier.selection_sha256, earlier.brief_id) != (
                    rev.revision_id, selection.sha256, brief_id):
                return AttemptRefusal('idempotency_conflict')
            if earlier.state in ACTIVE_STATES:
                self._journal(db, rev.program_id, rev.revision_id, earlier.attempt_id, 'duplicate',
                              {'request_id': request_id})
                return earlier
            # A repeated run request reuses the revision key but starts a distinct attempt
            # after a transient refusal with no dispatch or sealed input.
            if earlier.reason != 'admission_refused' and not (
                    earlier.state == 'failed' and earlier.reason in ('unavailable', 'timeout')
                    and earlier.job_id is None and earlier.step_sha256 is None):
                return earlier
        if self._active(db, rev.revision_id):
            return AttemptRefusal('attempt_active')
        if isinstance(self.archive, DirectoryArchive):
            # Admission is serialized by the store. Active, not-yet-sealed attempts
            # each retain a full allocation, including their manifest, until settlement.
            reserving = {row[0] for row in db.execute(
                f"SELECT id FROM wide_beam_attempts WHERE state IN {_ACTIVE_SQL} AND state != 'complete'")}
            # Terminal state can precede the final write and cleanup on a cancelled worker.
            with self._worker_lock:
                reserving.update(self._workers)
            try:
                # The manifest is the final write. Sealed directories already count
                # toward used_bytes; unfinished workers still need a reservation.
                pending = sum(not (self.archive.root / aid / _MANIFEST).is_file() for aid in reserving)
                used = self.archive.used_bytes()
            except OSError:
                return AttemptRefusal('archive_unavailable')
            if used + (pending + 1) * self.archive.reservation_bytes > self.archive.max_bytes:
                return AttemptRefusal('archive_capacity')
        now = self.clock()
        attempt = Attempt(
            attempt_id=uuid.uuid4().hex, request_id=request_id, program_id=rev.program_id,
            revision_id=rev.revision_id, expected_parent=rev.parent, brief_id=brief_id,
            selection_sha256=selection.sha256, case_sha256=selection.case_sha256, selected_mm=selection.selected_mm,
            state='admitted', reason=None, lease=None, step_sha256=None, step_bytes=None, grade=None, audit=None,
            archive=None, created_at=now, updated_at=now)
        self._insert(db, attempt)
        self._journal(db, rev.program_id, rev.revision_id, attempt.attempt_id, 'admitted',
                      {'request_id': request_id, 'selection_sha256': selection.sha256})
        return attempt

    def refuse_settings(self, db, revision_id, outcome, detail) -> int:
        """Record an effective-settings refusal and fail the admitted, not-yet-dispatched attempt."""
        released = 0
        for attempt, _cancel in self._active(db, revision_id):
            if attempt.state == 'admitted':
                self._journal(db, attempt.program_id, attempt.revision_id, attempt.attempt_id, 'settings_refused',
                              detail)
                self._finalize(db, attempt, 'failed', outcome)
                released += 1
        return released

    def release_admission(self, db, revision_id, reason='admission_refused') -> int:
        """Fail the not-yet-dispatched attempt of a revision whose job admission did not happen."""
        released = 0
        for attempt, _cancel in self._active(db, revision_id):
            if attempt.state == 'admitted':
                self._finalize(db, attempt, 'failed', reason)
                released += 1
        return released

    def record_stage_failure(self, attempt_id, *, stage, error, runtime, reason='stage_failed') -> Attempt | None:
        """Journal an in-process stage failure and fail the attempt it left non-terminal.

        One transaction: the diagnostic (failed stage, error type and text, runtime identity)
        and the terminal attempt state commit together. A complete attempt keeps its
        evidence and settles through the normal gates; a cancelled or working one is not touched.
        An already terminal attempt (for example interrupted by a deadline) gains the diagnostic only.
        """
        with self.store.transaction() as db:
            got = self._get(db, attempt_id)
            if got is None:
                return None
            attempt, cancel = got
            reclassified = None
            if (reason == 'deadline' and attempt.state == 'interrupted' and not cancel
                    and attempt.reason in ('interrupted_dispatched', 'interrupted_graded')):
                reclassified = attempt.reason
                attempt = self._evolve(attempt, reason=attempt.reason.replace('interrupted_', 'deadline_', 1))
                self._write(db, attempt, expected_state='interrupted')
            detail = {'stage': stage, 'error_type': type(error).__name__, 'error': _text(error),
                      'attempt_state': attempt.state}
            if reclassified is not None:
                # The row's reason changed in this transaction: journal the transition alongside it.
                detail.update(previous_reason=reclassified, attempt_reason=attempt.reason)
            detail.update({'runtime_' + key: value for key, value in runtime.items()})
            self._journal(db, attempt.program_id, attempt.revision_id, attempt.attempt_id, 'stage_failed', detail)
            if attempt.state in ('admitted', 'dispatched', 'graded') and not cancel and not self.is_working(
                    attempt_id):
                return self._finalize(db, attempt, 'failed', reason)
            return attempt

    # -------------------------------------------------------------- effective settings

    @property
    def synthetic_grader(self) -> bool:
        """True only for a grader that explicitly declares itself synthetic (test fixtures). Any other grader
        must pass a recorded effective-settings probe before admission and publication."""
        return getattr(self.grader, 'synthetic', False) is True

    def settings_agree(self, check, attempt: Attempt, *, settled=False) -> bool:
        """The rows agree with each other and, when the grader can state them, with the reviewed values."""
        source, expected = getattr(self.grader, 'reviewed_settings', None), None
        if source is not None:
            if self.grader.case_sha256() == attempt.case_sha256:
                expected = source()
            elif not settled:
                return False
        return settings_rows_agree(check, expected, earlier=settled)

    def record_settings_check(self, db, attempt: Attempt, result: dict) -> None:
        """Journal the passing effective-settings check of an admitted attempt (caller's transaction)."""
        check = result.get('settings_check')
        digest = settings_check_sha256(check)
        if (digest is None or check.get('passed') is not True or check.get('mismatches') != []
                or not self.settings_agree(check, attempt)
                or result.get('reviewed_case_sha256') != attempt.case_sha256):
            raise ValueError('only a passing settings check for this case is recorded')
        self._journal(db, attempt.program_id, attempt.revision_id, attempt.attempt_id, 'settings_checked',
                      {'basis': 'probe', 'passed': True, 'reviewed_case_sha256': attempt.case_sha256,
                       'settings_check': check, 'settings_check_sha256': digest,
                       **{key: result[key] for key in ('adapter_version', 'solver_version')
                          if isinstance(result.get(key), str)}})

    def settings_check_for(self, db, attempt: Attempt, *, settled=False) -> dict | None:
        """The recorded passing settings check of this attempt and case, or None (absent or altered)."""
        row = db.execute("SELECT seq, detail FROM wide_beam_attempt_journal WHERE attempt_id=? "
                         "AND event='settings_checked' ORDER BY seq DESC LIMIT 1", (attempt.attempt_id,)).fetchone()
        if row is None:
            return None
        try:
            detail = _strict_loads(row['detail'])
        except ValueError:
            return None
        check = detail.get('settings_check') if isinstance(detail, dict) else None
        if (not isinstance(check, dict) or detail.get('basis') != 'probe' or detail.get('passed') is not True
                or check.get('passed') is not True or check.get('mismatches') != []
                or not self.settings_agree(check, attempt, settled=settled)
                or detail.get('reviewed_case_sha256') != attempt.case_sha256
                or detail.get('settings_check_sha256') != settings_check_sha256(check)):
            return None
        return dict(detail, journal_seq=row['seq'])

    def record_eligibility(self, db, attempt, evidence_hash):
        """Bind the checked decision to the publication transaction, not to a later report."""
        probe = self.settings_check_for(db, attempt)
        if probe is None:
            if self.synthetic_grader:
                return None
            raise EligibilityRefused('wide_beam_settings_unchecked')
        selection = self.selection(db, attempt.revision_id)
        if selection is None or selection.sha256 != attempt.selection_sha256:
            raise EligibilityRefused('wide_beam_selection_mismatch')
        grade = attempt.grade
        # The same selection, operands and tolerance publication_problem applied.
        selected, measured, tolerance = selection.selected_mm, grade.measured_mm, selection.agreement_tolerance_mm
        if measured is None or not thickness_agrees(selected, measured, tolerance):
            raise EligibilityRefused('wide_beam_delivery_mismatch')
        record = dict(schema_version=ELIGIBILITY_VERSION, job_id=attempt.job_id,
                      selection_sha256=attempt.selection_sha256, case_sha256=attempt.case_sha256,
                      step_sha256=attempt.step_sha256, receipt_sha256=grade.receipt_sha256,
                      audit_receipt_sha256=attempt.audit.receipt_sha256, verdict=grade.status,
                      archive_manifest_sha256=attempt.archive.manifest_sha256, evidence_hash=evidence_hash,
                      dimension=dict(rule=AGREEMENT_RULE, selected_mm=selected, measured_mm=measured,
                                     difference_mm=abs(selected - measured), tolerance_mm=tolerance,
                                     agrees=True),
                      settings={key: probe[key] for key in ('basis', 'passed', 'settings_check_sha256', 'journal_seq')})
        self._journal(db, attempt.program_id, attempt.revision_id, attempt.attempt_id, 'eligible', record)
        return eligibility_sha256(record)

    def _runtime(self) -> dict:
        try:
            from process_runner import process_owner
            owner = process_owner.get()
        except ImportError:
            owner = None
        return {'grader': type(self.grader).__name__, 'owner': owner, 'pid': os.getpid()}

    # -------------------------------------------------------------- worker handoff

    @contextmanager
    def _claim_transaction(self, attempt_id, register):
        # Acquire store first. Keep registration private until commit or rollback;
        # a concurrent retry cannot register before rollback cleanup finishes.
        locked = added = False
        try:
            with self.store.transaction() as db:
                def enroll():
                    nonlocal locked, added
                    if register:
                        self._worker_lock.acquire()
                        locked = True
                        if attempt_id in self._workers:
                            raise RuntimeError('worker already registered')
                        self._workers.add(attempt_id)
                        added = True
                yield db, enroll
        except BaseException:
            if added:
                self._workers.discard(attempt_id)
            raise
        finally:
            if locked:
                self._worker_lock.release()

    def claim(self, attempt_id, *, step_sha256, step_bytes, job_id=None, _register=False):
        """Seal the delivered STEP identity and lease the attempt to exactly one worker."""
        with self._claim_transaction(attempt_id, _register) as (db, enroll):
            got = self._get(db, attempt_id)
            if got is None:
                return AttemptRefusal('unknown_attempt')
            attempt, cancel = got
            if cancel:
                return AttemptRefusal('cancelled')
            if attempt.state != 'admitted':
                return AttemptRefusal('not_admitted')
            revision = self.revisions.get(db, attempt.revision_id)
            if revision is None or revision[0].state != 'running' or revision[1]:
                return AttemptRefusal('revision_not_running')
            rev = revision[0]
            if rev.brief_id != attempt.brief_id or (job_id is not None and job_id != rev.job_id):
                return AttemptRefusal('job_mismatch')
            new = self._evolve(attempt, state='dispatched', lease=uuid.uuid4().hex,
                               job_id=rev.job_id, step_sha256=_hex(step_sha256, 64, 'step_sha256'),
                               step_bytes=int(step_bytes))
            self._write(db, new, expected_state='admitted')
            self._journal(db, new.program_id, new.revision_id, new.attempt_id, 'dispatched',
                          {'job_id': rev.job_id, 'step_sha256': step_sha256, 'step_bytes': int(step_bytes)})
            # Always acquire store before worker lock. Register before the transaction
            # becomes visible so cancellation cannot miss the worker.
            enroll()
        return WorkOrder(attempt_id=new.attempt_id, lease=new.lease, program_id=new.program_id,
                         revision_id=new.revision_id, expected_parent=new.expected_parent,
                         case_sha256=new.case_sha256, selected_mm=new.selected_mm, step_sha256=new.step_sha256,
                         step_bytes=new.step_bytes)

    def _leased(self, db, order: WorkOrder, stage: str):
        """(attempt, None) for the lease holder of a live attempt, else (None, refusal)."""
        got = self._get(db, order.attempt_id)
        if got is None:
            return None, AttemptRefusal('unknown_attempt')
        attempt, cancel = got
        if attempt.lease is None or attempt.lease != order.lease:
            return None, AttemptRefusal('stale_lease')
        if cancel or attempt.state == 'cancelled':
            self._journal(db, attempt.program_id, attempt.revision_id, attempt.attempt_id, 'late_output_refused',
                          {'stage': stage})
            return None, AttemptRefusal('cancelled')
        return attempt, None

    def _unreused(self, db, attempt_id, grade: Grade) -> Grade:
        """A receipt already bound to another attempt is never evidence for this one."""
        if grade.receipt_sha256 is None:
            return grade
        row = db.execute('SELECT id FROM wide_beam_attempts WHERE receipt_sha256=? AND id!=?',
                         (grade.receipt_sha256, attempt_id)).fetchone()
        return grade if row is None else Grade.failure('receipt_reused')

    def record_grade(self, order: WorkOrder, grade: Grade):
        if not isinstance(grade, Grade):
            raise TypeError('record_grade takes a Grade')
        grade = Grade.from_dict(dataclasses.asdict(grade))
        with self.store.transaction() as db:
            attempt, refusal = self._leased(db, order, 'grade')
            if refusal is not None:
                return refusal
            grade = self._unreused(db, attempt.attempt_id, grade)
            if attempt.state != 'dispatched':
                if attempt.state in ('graded', 'complete'):
                    return attempt if attempt.grade == grade else AttemptRefusal('grade_conflict')
                return AttemptRefusal('not_dispatched')
            new = self._evolve(attempt, state='graded', grade=grade)
            self._write(db, new, expected_state='dispatched')
            self._journal(db, new.program_id, new.revision_id, new.attempt_id, 'graded',
                          {'status': grade.status, 'reason': grade.reason, 'receipt_sha256': grade.receipt_sha256})
            return new

    def record_completion(self, order: WorkOrder, audit: Audit | None, archive: ArchiveIdentity | None):
        with self.store.transaction() as db:
            attempt, refusal = self._leased(db, order, 'completion')
            if refusal is not None:
                return refusal
            if attempt.state == 'complete':
                return attempt if (attempt.audit, attempt.archive) == (audit, archive) else AttemptRefusal(
                    'completion_conflict')
            if attempt.state != 'graded':
                return AttemptRefusal('not_graded')
            if archive is not None and archive.location != attempt.attempt_id:
                return AttemptRefusal('archive_mismatch')
            new = self._evolve(attempt, state='complete', audit=audit, archive=archive)
            self._write(db, new, expected_state='graded')
            self._journal(db, new.program_id, new.revision_id, new.attempt_id, 'completed',
                          {'audited': bool(audit is not None and audit.ok),
                           'audit_reason': None if audit is None else audit.reason,
                           'archive_manifest_sha256': None if archive is None else archive.manifest_sha256,
                           **({} if audit is None or audit.program is None else {'audit_program': audit.program})})
            return new

    async def execute(self, attempt_id, step: bytes, *, job_id=None):
        """Driver: claim, grade the sealed bytes, audit a solved receipt, archive the evidence, complete.

        Returns the completed Attempt or an AttemptRefusal (already claimed, cancelled, stale lease). Scratch
        lives under ``work_root/<attempt>/<lease>`` and is removed on every exit path."""
        step = bytes(step)
        digest = _sha256(step)
        order = self.claim(attempt_id, step_sha256=digest, step_bytes=len(step), job_id=job_id,
                           _register=True)
        if isinstance(order, AttemptRefusal):
            return order
        try:
            # Submit synchronously: once accepted, cleanup belongs to _execute.
            work = asyncio.get_running_loop().run_in_executor(None, copy_context().run, self._execute, order, step)
        except BaseException:
            try:
                with self.store.transaction() as db:
                    got = self._get(db, attempt_id)
                    if got and got[0].lease == order.lease and got[0].state == 'dispatched':
                        self._finalize(db, got[0], 'interrupted', 'interrupted_dispatched')
            finally:
                self._release_worker(attempt_id)
            raise
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            try:
                try:
                    with self.store.transaction() as db:
                        got = self._get(db, attempt_id)
                        if (got is not None and got[0].lease == order.lease
                                and got[0].state in ('dispatched', 'graded') and not got[1]):
                            self._finalize(db, got[0], 'interrupted', 'interrupted_' + got[0].state)
                finally:
                    self.reap(order.revision_id, attempt_id=attempt_id)
            finally:
                while not work.done():
                    try:
                        await asyncio.wait({work})
                    except asyncio.CancelledError:
                        continue
                if work.cancelled():
                    # Executor shutdown can cancel queued work before its finally runs.
                    self._release_worker(attempt_id)
                elif (failure := work.exception()) is not None:
                    # Recorded separately: the cancellation (or a wait_for deadline) still propagates.
                    self.last_error = failure
            raise

    def _execute(self, order: WorkOrder, step: bytes):
        # Attempt-local resource stages (no-ops unless RevisionService installed an AttemptResources).
        try:
            from .wide_beam_resources import stage
        except ImportError:  # instrumentation must never block release of the worker
            from contextlib import nullcontext

            def stage(_name, *, worker=False):
                return nullcontext()
        scratch = None
        try:
            with stage('score', worker=True):
                grade, scratch = self._score(order, step)
            recorded = self.record_grade(order, grade)
            if isinstance(recorded, AttemptRefusal):
                return recorded
            audit = None
            if recorded.grade.status in VERDICTS and scratch is not None:
                with stage('audit', worker=True), self._work_limit(order.attempt_id, scratch) as over_limit:
                    audit = self._audit(scratch, recorded.grade)
                if over_limit.is_set():
                    audit = Audit(ok=False, reason='work_storage_limit', stage='audit', runtime=self._runtime())
                    shutil.rmtree(scratch / 'score', ignore_errors=True)  # too large to archive
            with self._worker_lock:
                stopped = order.attempt_id in self._stopping
            if stopped:
                return self.record_completion(order, audit, None)
            archive = None
            if scratch is not None and self.archive is not None and (scratch / 'score').is_dir():
                with stage('archive'):
                    archive = self._seal(order, scratch / 'score')
            try:
                result = self.record_completion(order, audit, archive)
            except BaseException:
                if archive is not None:
                    self._discard_unreferenced_archive(archive)
                raise
            if isinstance(result, AttemptRefusal) and archive is not None:
                self._discard_unreferenced_archive(archive)
            return result
        finally:
            with stage('cleanup'):
                self._release_worker(order.attempt_id)
                if scratch is not None:
                    shutil.rmtree(scratch.parent, ignore_errors=True)

    def _discard_unreferenced_archive(self, archive):
        try:
            with self.store.transaction() as db:
                got = self._get(db, archive.location)
            # Preserve the archive if completion committed before raising.
            if got is None or got[0].archive != archive:
                self.archive.discard(archive.location)
        except Exception as exc:
            self.last_error = exc  # Startup retries orphan cleanup if the store is unavailable.

    def _score(self, order: WorkOrder, step: bytes):
        if self.grader is None or self.work_root is None:
            return Grade.failure('worker_unavailable', stage='worker', runtime=self._runtime()), None
        if not step:
            return Grade(status='missing', reason='empty_or_absent_step'), None
        if len(step) > MAX_STEP_BYTES:
            return Grade(status='invalid', reason='step_size_limit'), None
        try:
            attempt_probe = getattr(self.grader, 'case_sha256_for_attempt', None)
            effective = (self.grader.case_sha256() if attempt_probe is None else attempt_probe(order.attempt_id))
        except Exception as exc:  # the worker cannot state what it would solve: never dispatch
            return Grade.failure(f'case_unavailable: {type(exc).__name__}', stage='case', runtime=self._runtime()), None
        if effective != order.case_sha256:
            return Grade.failure('case_mismatch', stage='case', runtime=self._runtime()), None
        scratch = self.work_root / order.attempt_id / order.lease
        try:
            scratch.mkdir(parents=True, exist_ok=False)
            snapshot = scratch / 'candidate-input.step'
            snapshot.write_bytes(step)
        except OSError as exc:
            return Grade.failure(f'scratch_unavailable: {type(exc).__name__}', stage='scratch', runtime=self._runtime()), scratch
        with self._work_limit(order.attempt_id, scratch) as over_limit:
            try:
                receipt = self.grader.score(order, snapshot, scratch / 'score')
            except Exception as exc:
                receipt = Grade.failure(f'{type(exc).__name__}: {exc}', stage='score', runtime=self._runtime())
        if over_limit.is_set():
            shutil.rmtree(scratch / 'score', ignore_errors=True)
            return Grade.failure('work_storage_limit', stage='score', runtime=self._runtime()), scratch
        if isinstance(receipt, Grade) and receipt.status not in VERDICTS:  # a verdict needs its receipt
            if receipt.status == 'grader_failure' and receipt.stage is None:
                receipt = dataclasses.replace(receipt, stage='score', runtime=self._runtime())
            return receipt, scratch
        grade = grade_from_receipt(receipt)
        if grade.status == 'grader_failure' and grade.stage is None:  # malformed, or a failure the receipt reports
            grade = dataclasses.replace(grade, stage='score', runtime=self._runtime())
        return grade, scratch

    @contextmanager
    def _work_limit(self, attempt_id, scratch: Path):
        """Stop the owned worker when its scratch folder outgrows ``work_limit_bytes``. Yields the event it sets.

        The folder is sampled, so a worker can pass the limit by what it writes within one interval."""
        over, done = threading.Event(), threading.Event()
        if self.work_limit_bytes is None:
            yield over
            return
        from .wide_beam_resources import _bytes

        def check():
            if over.is_set():
                return
            try:
                exceeded = _bytes(scratch) > self.work_limit_bytes
            except OSError as exc:  # a folder that cannot be measured is not within its limit
                self.last_error, exceeded = exc, True
            if exceeded:
                over.set()
                cancel = getattr(self.grader, 'cancel', None)
                if cancel is not None and not done.is_set():
                    cancel(attempt_id)

        def watch():
            while not over.is_set() and not done.wait(0.2):
                check()

        watcher = threading.Thread(target=watch, name='wide-beam-work-limit', daemon=True)
        watcher.start()
        try:
            yield over
        finally:
            done.set()
            watcher.join()
            check()  # what the worker wrote after the last sample

    def _audit(self, scratch: Path, grade: Grade) -> Audit:
        out = scratch / 'score'
        program = None
        try:
            identity = getattr(self.grader, 'auditor_identity', None)
            program = None if identity is None else identity()
            result = self.grader.verify(scratch / 'candidate-input.step', out / 'receipt.json', out)
        except Exception as exc:
            if str(exc).startswith('auditor_mismatch'):
                program = None  # refused before it ran
            return Audit(ok=False, reason=_text(f'{type(exc).__name__}: {exc}'), stage='audit', runtime=self._runtime(),
                         program=program)
        if not isinstance(result, dict):
            return Audit(ok=False, reason='audit_result_invalid', stage='audit', runtime=self._runtime(), program=program)
        status = result.get('status')
        if (status, result.get('receipt_sha256'), result.get('step_sha256')) != (
                grade.status, grade.receipt_sha256, grade.step_sha256):
            return Audit(ok=False, reason='audit_mismatch', stage='audit', runtime=self._runtime(), program=program)
        return Audit(ok=True, receipt_sha256=result.get('receipt_sha256') if _is_hex(result.get('receipt_sha256'), 64)
                     else None, step_sha256=result.get('step_sha256') if _is_hex(result.get('step_sha256'), 64)
                     else None, status=status if status in VERDICTS else None, program=program)

    def _seal(self, order: WorkOrder, directory: Path):
        try:
            with self._archive_lock:
                if isinstance(self.archive, DirectoryArchive):
                    self.archive.cancel_check = lambda location: location in self._stopping
                return self.archive.seal(order.attempt_id, directory)
        except (OSError, ValueError) as exc:
            self.last_error = exc
            return None

    def _release_worker(self, attempt_id) -> None:
        with self._worker_lock:
            self._workers.discard(attempt_id)
            self._stopping.discard(attempt_id)
            release = getattr(self.grader, 'release', None)
            if release is not None:
                release(attempt_id)

    # -------------------------------------------------------------- cancellation

    def cancel_revision(self, db, revision_id) -> bool:
        """Durable cancel flag on every active attempt of the revision (caller's transaction)."""
        found = self._active(db, revision_id)
        for attempt, cancel in found:
            if not cancel:
                db.execute('UPDATE wide_beam_attempts SET cancel=1, updated=? WHERE id=?',
                           (max(self.clock(), attempt.updated_at), attempt.attempt_id))
                self._journal(db, attempt.program_id, attempt.revision_id, attempt.attempt_id, 'cancel_requested')
        return bool(found)

    def is_working(self, attempt_id) -> bool:
        with self._worker_lock:
            return attempt_id in self._workers

    def reap(self, revision_id, *, attempt_id=None) -> None:
        """Terminate owned worker processes of the revision's attempts (after the cancel commit)."""
        cancel = getattr(self.grader, 'cancel', None)
        if attempt_id is None:
            with self.store.transaction() as db:
                ids = [row[0] for row in db.execute(
                    "SELECT id FROM wide_beam_attempts WHERE revision_id=? AND state IN "
                    "('dispatched','graded','cancelled','interrupted')", (revision_id,))]
        else:
            ids = [attempt_id]  # The lease holder already knows which worker to stop.
        with self._worker_lock:
            for attempt_id in ids:
                if attempt_id in self._workers:
                    self._stopping.add(attempt_id)
                    if cancel is not None:
                        cancel(attempt_id)

    # -------------------------------------------------------------- settlement

    def publication_problem(self, db, revision, bundle, *, settled=False) -> str | None:
        """None only when the revision may publish under the wide-beam gate (caller's settlement transaction)."""
        selection = self.selection(db, revision.revision_id)
        if selection is None:
            return 'wide_beam_selection_missing'
        if not _selection_matches(selection, revision):
            return 'wide_beam_selection_mismatch'
        got = self.latest(db, revision.revision_id)
        if got is None:
            return 'wide_beam_unevaluated'
        attempt, cancel = got
        if cancel or attempt.state == 'cancelled':
            return 'wide_beam_cancelled'
        if attempt.state == 'interrupted':
            if attempt.reason in ('deadline_dispatched', 'deadline_graded'):
                return 'wide_beam_deadline'
            return 'wide_beam_interrupted'
        if attempt.state == 'failed':
            return 'wide_beam_' + (attempt.reason or 'attempt_failed')
        if attempt.state != ('published' if settled else 'complete'):
            return 'wide_beam_unevaluated'
        if (attempt.selection_sha256 != selection.sha256 or attempt.expected_parent != revision.parent
                or attempt.brief_id != revision.brief_id or attempt.job_id != revision.job_id
                or attempt.case_sha256 != selection.case_sha256
                or attempt.selected_mm != selection.selected_mm):
            return 'wide_beam_attempt_mismatch'
        delivered = bundle_step(bundle)
        if delivered is None or (attempt.step_sha256, attempt.step_bytes) != (delivered.sha256, delivered.bytes):
            return 'wide_beam_step_mismatch'
        grade = attempt.grade
        if grade is None:
            return 'wide_beam_unevaluated'
        if grade.status not in VERDICTS:
            if grade.status == 'grader_failure' and grade.reason in _NAMED_FAILURES:
                return 'wide_beam_' + grade.reason
            return 'wide_beam_' + grade.status
        if grade.step_sha256 != attempt.step_sha256:
            return 'wide_beam_step_mismatch'
        if grade.case_sha256 != selection.case_sha256:
            return 'wide_beam_case_mismatch'
        if recomputed_status(grade.measurement) != grade.status:
            return 'wide_beam_measurement_inconsistent'
        measured = grade.measured_mm
        if (measured is None or not DEPTH_RANGE_MM[0] <= measured <= DEPTH_RANGE_MM[1]
                or not thickness_agrees(selection.selected_mm, measured, selection.agreement_tolerance_mm)):
            return 'wide_beam_delivery_mismatch'
        audit = attempt.audit
        if (audit is None or not audit.ok or audit.status != grade.status or audit.receipt_sha256 is None
                or audit.receipt_sha256 != grade.receipt_sha256 or audit.step_sha256 != grade.step_sha256):
            return 'wide_beam_audit_failed'
        if attempt.archive is None or self.archive is None:
            return 'wide_beam_archive_missing'
        if attempt.archive.location != attempt.attempt_id:
            return 'wide_beam_archive_invalid'
        problem = self.archive.check(attempt.archive)
        if problem is not None:
            return 'wide_beam_' + problem
        if (grade.status == 'pass' and not self.synthetic_grader
                and self.settings_check_for(db, attempt, settled=settled) is None):
            return 'wide_beam_settings_unchecked'
        return None if grade.status == 'pass' else 'wide_beam_' + grade.status

    def validate_archive(self, attempt) -> str | None:
        """Check the archive outside SQLite.

        Injected archives must implement ``matches_receipt(identity, grade) -> bool``
        for audited verdicts. It binds the sealed receipt and declared artifacts to
        the audited grade. An archive without this check cannot support publication.
        """
        identity = attempt.archive
        if self.archive is None or identity is None or identity.location != attempt.attempt_id:
            return 'archive_invalid'
        problem = self.archive.validate(identity)
        if problem is not None:
            return problem
        grade, audit = attempt.grade, attempt.audit
        if (grade is not None and grade.status in VERDICTS and audit is not None and audit.ok
                and audit.receipt_sha256 == grade.receipt_sha256):
            matches = getattr(self.archive, 'matches_receipt', None)
            if not callable(matches) or matches(identity, grade) is not True:
                return 'archive_invalid'
        return None

    def settled(self, db, revision) -> None:
        """Record the terminal attempt state of a terminal revision in the same transaction."""
        if revision.state in ('staged', 'running'):
            return
        state, reason = _final_for(revision)
        for attempt, _cancel in self._active(db, revision.revision_id):
            self._finalize(db, attempt, state, reason)

    # -------------------------------------------------------------- recovery

    def recover(self) -> None:
        """Startup reconciliation; never grades. Run before RevisionService settles running revisions."""
        pending = []
        with self.store.transaction() as db:
            rows = self._loaded(db.execute(
                f'SELECT * FROM wide_beam_attempts WHERE state IN {_ACTIVE_SQL} ORDER BY created, rowid').fetchall())
            for attempt, cancel in rows:
                got = self.revisions.get(db, attempt.revision_id)
                if got is None:
                    self._finalize(db, attempt, 'interrupted', 'revision_missing')
                elif cancel or got[1]:
                    self._finalize(db, attempt, 'cancelled', 'cancelled')
                elif got[0].state not in ('staged', 'running'):
                    self._finalize(db, attempt, *_final_for(got[0]))
                elif attempt.state != 'complete':
                    self._finalize(db, attempt, 'interrupted', 'interrupted_' + attempt.state)
                else:
                    # The grade had finished but the revision was never settled: say where the run stopped.
                    self._journal(db, attempt.program_id, attempt.revision_id, attempt.attempt_id,
                                  'recovery_started', {'interrupted_after': attempt.state})
                    if attempt.archive is not None and self.archive is not None:
                        pending.append(attempt)
        for attempt in pending:
            try:
                problem = self.validate_archive(attempt)  # full digests, outside any transaction
            except Exception:
                problem = 'archive_invalid'
            if problem is None:
                continue
            with self.store.transaction() as db:
                got = self._get(db, attempt.attempt_id)
                if got is not None and got[0] == attempt and not got[1]:
                    self._finalize(db, attempt, 'failed', problem)
        self._discard_orphans()
        if self.work_root is not None and self.work_root.is_dir():
            # The controller has reaped the old volume owner's processes before
            # this service starts. Work directories are never recovery input.
            with self._scratch_errors():
                for entry in self.work_root.iterdir():
                    if _is_hex(entry.name, 32) and entry.is_dir() and not entry.is_symlink():
                        with self._scratch_errors():
                            shutil.rmtree(entry)

    @contextmanager
    def _scratch_errors(self):
        """A disabled study records a scratch error; it must not stop the service. Enabled, it still raises."""
        try:
            yield
        except OSError as exc:
            if not self._skip_altered:
                raise
            self.last_error = exc

    def _discard_orphans(self) -> None:
        """Remove sealed archives that no attempt record references (sealed, then interrupted)."""
        if self.archive is None:
            return
        for location in self.archive.locations():
            with self.store.transaction() as db:
                got = self._get(db, location)
            if got is None or got[0].archive is None or got[0].archive.location != location:
                self.archive.discard(location)

    # -------------------------------------------------------------- reads

    def attempts_for(self, revision_id) -> tuple[Attempt, ...]:
        with self.store.transaction() as db:
            rows = db.execute('SELECT * FROM wide_beam_attempts WHERE revision_id=? ORDER BY created, rowid',
                              (revision_id,)).fetchall()
            return tuple(self._load(r)[0] for r in rows)

    def journal(self, revision_id) -> list[dict]:
        with self.store.transaction() as db:
            rows = db.execute('SELECT * FROM wide_beam_attempt_journal WHERE revision_id=? ORDER BY seq',
                              (revision_id,)).fetchall()
        return [{'seq': r['seq'], 'attempt_id': r['attempt_id'], 'event': r['event'],
                 'detail': json.loads(r['detail']), 'created': r['created']} for r in rows]

    def report(self, revision_id, *, client) -> dict:
        """Client-checked review/status read model: the selection, every attempt summary and the journal."""
        with self.store.transaction() as db:
            self._owned_revision(db, revision_id, client)
            selection = self.selection(db, revision_id)
        journal = self.journal(revision_id)
        for entry in journal:
            detail = entry['detail']
            if entry['event'] == 'stage_failed':
                entry['detail'] = {k: v for k, v in detail.items() if k not in _CLIENT_HIDDEN}
            elif entry['event'] == 'graded' and isinstance(detail, dict) and 'reason' in detail:
                entry['detail'] = dict(detail, reason=_client_grade_reason(detail.get('status'), detail['reason']))
            elif entry['event'] == 'completed' and isinstance(detail, dict) and 'audit_reason' in detail:
                entry['detail'] = dict(detail, audit_reason=_client_audit_reason(detail['audit_reason']))
        attempts = []
        for attempt in self.attempts_for(revision_id):
            summary = attempt.summary()
            summary['grade_reason'] = _client_grade_reason(summary['verdict'], summary['grade_reason'])
            attempts.append(summary)
        return {'selection': None if selection is None else dict(selection.to_dict(), sha256=selection.sha256),
                'attempts': attempts, 'journal': journal}


# ------------------------------------------------------------------ evidence archive

class DirectoryArchive:
    """Quota-bounded archive of one attempt's evidence directory, identified by a manifest digest.

    ``check`` is the cheap settlement-time presence check (manifest digest and file sizes); ``validate``
    re-hashes every file and runs outside transactions (recovery)."""

    def __init__(self, root, *, max_bytes=DEFAULT_ARCHIVE_BYTES, max_files=256, reservation_bytes=None):
        # Generic archives only check exhaustion. The native product sets a hard per-attempt cap.
        if reservation_bytes is not None and (type(reservation_bytes) is not int or reservation_bytes <= 0):
            raise ValueError('invalid archive reservation')
        self.reservation_bytes = reservation_bytes or 1
        self.attempt_limit = reservation_bytes or max_bytes
        self.root = Path(root)
        self.max_bytes, self.max_files = max_bytes, max_files
        self.cancel_check = lambda location: False

    def _dir(self, location) -> Path:
        if not _is_hex(location, 32):
            raise ValueError('archive location')
        return self.root / location

    def used_bytes(self) -> int:
        if not self.root.is_dir():
            return 0
        return sum(p.stat().st_size for p in self.root.rglob('*') if p.is_file() and not p.is_symlink())

    def seal(self, location, directory) -> ArchiveIdentity:
        source = Path(directory)
        files = sorted((p for p in source.iterdir() if p.is_file() and not p.is_symlink()), key=lambda p: p.name)
        if not files or len(files) > self.max_files or any(
                p.name.rstrip(' .').casefold() == _MANIFEST or ':' in p.name for p in files):
            raise ValueError('archive_files')
        total = sum(p.stat().st_size for p in files)
        used = self.used_bytes()
        if total > self.attempt_limit or used + total > self.max_bytes:
            raise ValueError('archive_capacity')
        self.root.mkdir(parents=True, exist_ok=True)
        target = self._dir(location)
        target.mkdir(exist_ok=False)
        try:
            entries = []
            copied = 0
            for path in files:
                digest, size = hashlib.sha256(), 0
                with path.open('rb') as src, (target / path.name).open('xb') as dst:
                    for chunk in iter(lambda: src.read(1 << 20), b''):
                        if self.cancel_check(location):
                            raise InterruptedError('archive cancelled')
                        digest.update(chunk)
                        size += len(chunk)
                        copied += len(chunk)
                        if copied > self.attempt_limit or used + copied > self.max_bytes:
                            raise ValueError('archive_capacity')
                        dst.write(chunk)
                    dst.flush()
                    os.fsync(dst.fileno())
                entries.append({'path': path.name, 'sha256': digest.hexdigest(), 'bytes': size})
            manifest = _canonical({'schema_version': ARCHIVE_VERSION, 'location': location,
                                   'files': entries}).encode()
            if copied + len(manifest) > self.attempt_limit or used + copied + len(manifest) > self.max_bytes:
                raise ValueError('archive_capacity')
            temporary = target / ('.manifest-' + uuid.uuid4().hex)
            with temporary.open('xb') as out:
                out.write(manifest)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, target / _MANIFEST)
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)
            raise
        return ArchiveIdentity(location=location, manifest_sha256=_sha256(manifest), files=len(entries),
                               bytes=sum(e['bytes'] for e in entries))

    def _entries(self, identity: ArchiveIdentity):
        try:
            target = self._dir(identity.location)
            if (target / _MANIFEST).is_dir():
                return None, 'archive_altered'
            manifest = (target / _MANIFEST).read_bytes()
        except (OSError, ValueError):
            return None, 'archive_missing'
        if _sha256(manifest) != identity.manifest_sha256:
            return None, 'archive_altered'
        try:
            entries = json.loads(manifest)['files']
            paths = [(target / e['path'], e) for e in entries if Path(e['path']).name == e['path']]
        except (ValueError, KeyError, TypeError):
            return None, 'archive_altered'
        if len(paths) != len(entries):
            return None, 'archive_altered'
        return paths, None

    def check(self, identity: ArchiveIdentity) -> str | None:
        paths, problem = self._entries(identity)
        if problem is not None:
            return problem
        try:
            for path, entry in paths:
                if path.is_symlink() or path.is_dir():
                    return 'archive_altered'
                if not path.is_file():
                    return 'archive_missing'
                if path.stat().st_size != entry['bytes']:
                    return 'archive_altered'
            folder = self._dir(identity.location)
            if folder.is_symlink() or {p.name for p in folder.iterdir()} != {_MANIFEST, *(p.name for p, _ in paths)}:
                return 'archive_altered'  # an unlisted member was never sealed
        except OSError:
            return 'archive_missing'
        return None

    def validate(self, identity: ArchiveIdentity) -> str | None:
        problem = self.check(identity)
        if problem is not None:
            return problem
        paths, _ = self._entries(identity)
        for path, entry in paths:
            digest = hashlib.sha256()
            with path.open('rb') as src:
                for chunk in iter(lambda: src.read(1 << 20), b''):
                    digest.update(chunk)
            if digest.hexdigest() != entry['sha256']:
                return 'archive_altered'
        return None

    def matches_receipt(self, identity: ArchiveIdentity, grade: Grade) -> bool:
        """Bind the sealed manifest to the receipt and the files the CLI audited."""
        paths, problem = self._entries(identity)
        if problem is not None:
            return False
        archived = {path.name: entry['sha256'] for path, entry in paths}
        try:
            if 'receipt.json' not in archived:
                return False
            data = (self._dir(identity.location) / 'receipt.json').read_bytes()
            if _sha256(data) != archived['receipt.json']:
                return False
            receipt = _strict_loads(data)
            if not isinstance(receipt, dict) or grade_from_receipt(receipt) != grade:
                return False
            receipt.pop('receipt_sha256', None)
            if _sha256(_canonical(receipt).encode()) != grade.receipt_sha256:
                return False
            # Same artifact declarations consumed by cad_evaluations.wide_beam.verify.
            expected = [{'path': 'candidate.step', 'sha256': grade.step_sha256}]
            if 'worker_log' in receipt:
                expected.append(receipt['worker_log'])
            levels = [*receipt.get('primary', ()), *receipt.get('reference', ()),
                      receipt.get('tensile_patch', {})]
            for level in levels:
                expected.extend(value for value in level.values() if isinstance(value, dict) and 'sha256' in value)
            return all(archived[entry['path']] == entry['sha256'] for entry in expected)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            return False

    def discard(self, location) -> None:
        shutil.rmtree(self._dir(location), ignore_errors=True)

    def locations(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(p.name for p in self.root.iterdir() if p.is_dir() and _is_hex(p.name, 32))


# ------------------------------------------------------------------ pinned CLI adapter

class CliGrader:
    """Adapter over ``python -m cad_evaluations.wide_beam`` (brief / score / verify) in the pinned environment.

    Each call carries a process token and the current durable owner. The caller supplies ``env``
    (PYTHONPATH with the repository root and backend) and ``cwd`` as for the CLI tests.
    Exit semantics follow the CLI: score exits 0 for every scientific status and 1 for grader_failure, with a
    receipt in both cases; verify exits 2 on an audit failure."""

    def __init__(self, *, command=None, env=None, cwd=None, timeout_s=960.0):
        self.command = list(command or [sys.executable, '-m', 'cad_evaluations.wide_beam'])
        self.env, self.cwd, self.timeout_s = env, cwd, timeout_s
        self._procs: dict[str, tuple[subprocess.Popen, str]] = {}
        self._cancelled: set[str] = set()
        self._lock = threading.Lock()


    def _run(self, key, args):
        from process_runner import (_minimal_env, _observe, _pidfds_available, _same_pid_namespace,
                                    _secret_free_env, process_owner)
        if os.name == 'posix' and (not _pidfds_available() or not _same_pid_namespace()):
            raise RuntimeError('Linux pidfds and a matching /proc PID namespace required')
        token = uuid.uuid4().hex
        # The child parses untrusted geometry: never hand it the parent's secrets, even from an explicit env.
        env = dict(_minimal_env() if self.env is None else _secret_free_env(self.env), MIRUM_PROCESS_TOKEN=token)
        if process_owner.get() is not None:
            env['MIRUM_ENGINEERING_OWNER'] = process_owner.get()
        with self._lock:
            if key in self._cancelled:
                raise RuntimeError('wide_beam_attempt_cancelled')
            process = subprocess.Popen([*self.command, *map(str, args)], stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, env=env, cwd=self.cwd, start_new_session=True)
            owned = process, token
            self._procs[key] = owned
        try:
            _observe(token, 'spawned')
            out, err = process.communicate(timeout=self.timeout_s)
        except subprocess.TimeoutExpired:
            self._kill(*owned)
            try:
                process.communicate(timeout=1)
            except subprocess.TimeoutExpired:
                self._abandon(process)
            raise TimeoutError('wide_beam_cli_timeout') from None
        finally:
            try:
                _observe(token, 'cleanup')
                _, remaining, complete = self._cleanup(*owned)
                if process.poll() is not None:
                    _observe(token, 'reaped')
            finally:
                with self._lock:
                    if self._procs.get(key) is owned:
                        del self._procs[key]
        if not complete or remaining or process.returncode is None:
            raise RuntimeError('wide_beam_cli_cleanup_unverified')
        return process.returncode, out.decode('utf-8', 'replace'), err.decode('utf-8', 'replace')

    def _cleanup(self, process, token):
        if os.name != 'posix':
            return [], None, False
        return self._kill(process, token)

    @staticmethod
    def _abandon(process) -> None:
        """Stop reading pipes still held open by an untagged descendant, then reap without a signal."""
        if os.name == 'posix':
            for pipe in (process.stdout, process.stderr):
                try:
                    if pipe is not None:
                        pipe.close()
                except OSError:
                    pass
        threading.Thread(target=process.wait, name='wide-beam-cli-reaper', daemon=True).start()

    @staticmethod
    def _kill(process, token, *, blocking=True):
        if os.name == 'posix':
            from process_runner import signal_process_tag_once, sweep_process_tag
            needle = b'MIRUM_PROCESS_TOKEN=' + token.encode('ascii')
            # Non-blocking callers (event loop, under the worker lock) signal once.
            # The worker thread that owns the call then runs the bounded sweep.
            if blocking:
                return sweep_process_tag(needle)
            signalled, _ = signal_process_tag_once(needle)
            return signalled, None, False
        else:
            try:
                process.kill()
            except (ProcessLookupError, PermissionError):
                pass

    def case_sha256(self) -> str:
        """The case digest the pinned grader will actually solve (effective, not copied from review)."""
        return self.case_sha256_for_attempt('brief')

    def case_sha256_for_attempt(self, attempt_id) -> str:
        """Run an uncached brief under the attempt's cancellation key."""
        code, out, err = self._run(attempt_id, ['brief'])
        if code != 0:
            raise RuntimeError(f'wide_beam_brief_exit_{code}: {_text(err)}')
        return _strict_loads(out)['case_sha256']

    def score(self, order, step, out):
        code, _stdout, err = self._run(order.attempt_id, ['score', step, out])
        receipt = Path(out) / 'receipt.json'
        if not receipt.is_file():
            raise RuntimeError(f'wide_beam_score_exit_{code}: {_text(err)}')
        return _strict_loads(receipt.read_text(encoding='utf-8'))

    def verify(self, step, receipt, artifacts):
        attempt_id = Path(artifacts).parents[1].name
        code, out, err = self._run(attempt_id, ['verify', step, receipt, '--artifacts', artifacts])
        if code != 0:
            detail = err.strip()
            raise ValueError(_text(f'wide_beam_verify_exit_{code}' + (f': {detail}' if detail else '')))
        return _strict_loads(out)

    def cancel(self, attempt_id) -> None:
        with self._lock:
            self._cancelled.add(attempt_id)
            owned = self._procs.get(attempt_id)
        if owned is not None:
            self._kill(*owned, blocking=False)

    def release(self, attempt_id) -> None:
        with self._lock:
            self._procs.pop(attempt_id, None)
            self._cancelled.discard(attempt_id)
