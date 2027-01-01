"""ProgramIR v0.2 for Reverie 0.2 construction designs (LANGUAGE-0.2.md section 13).

Records: ``ProgramIRV0_2`` (``mirum_program_ir_v0_2``), its construction graph
(``mirum_construction_graph_v0_2``) and ``CheckPlanV0_2`` (``mirum_check_plan_v0_2``). ProgramIR v0_1,
CheckPlan v0_1 and every earlier registry are unchanged.

Canonical bytes: ``canonical_ir_bytes`` is the UTF-8 of the canonical JSON (sorted keys, no spaces, ASCII,
floats as Python ``repr``, the shortest string that round-trips binary64, -0.0 written 0.0). It uses no
platform-dependent formatting, so the same record gives the same bytes on Linux and Windows.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Annotated, Literal, Union

from pydantic import Field, StringConstraints, model_validator

from .errors import IRModel, ProgramError, SourceSpan, Str240

__all__ = ['DimensionV2', 'CANONICAL_UNIT_V2', 'QuantityV2', 'TextV2', 'RefV2', 'ListV2', 'ValueV2',
           'StepV2', 'ConstructionGraphV0_2', 'NameV2', 'PredicateV2', 'LetReadV2', 'CheckPlanV0_2',
           'ProgramIRV0_2', 'canonical_json_v2', 'canonical_ir_bytes', 'load_program_v0_2_json',
           'fixed_requirements_sha256', 'ir_sha256', 'MAX_STEPS', 'MAX_IR_BYTES']

PROGRAM_IR_VERSION_V0_2 = 'mirum_program_ir_v0_2'
CONSTRUCTION_GRAPH_VERSION_V0_2 = 'mirum_construction_graph_v0_2'
CHECK_PLAN_VERSION_V0_2 = 'mirum_check_plan_v0_2'
MAX_STEPS = 2000
MAX_IR_BYTES = 16 * 1024 * 1024

DimensionV2 = Literal['length', 'angle', 'mass', 'density', 'temperature', 'dimensionless', 'volume']  # volume: R3
CANONICAL_UNIT_V2: dict[str, str] = {
    'length': 'mm', 'angle': 'deg', 'mass': 'kg', 'density': 'kg_per_mm3', 'temperature': 'K',
    'dimensionless': '1', 'volume': 'mm3',
}
StepId = Annotated[str, StringConstraints(pattern=r'^[A-Za-z_][A-Za-z0-9_]{0,63}$')]
Target = Annotated[str, StringConstraints(pattern=r'^[A-Za-z_][A-Za-z0-9_]{0,63}(\.[A-Za-z_][A-Za-z0-9_]{0,63})?$')]


class QuantityV2(IRModel):
    kind: Literal['quantity']
    dimension: DimensionV2
    value: float
    unit: str

    @model_validator(mode='after')
    def _check(self):
        if not math.isfinite(self.value):
            raise ProgramError('IR007', 'quantity value is not finite', 'value')
        if self.unit != CANONICAL_UNIT_V2[self.dimension]:
            raise ProgramError('IR006', f'unit {self.unit!r} is not canonical for {self.dimension}', 'unit')
        return self


class TextV2(IRModel):
    kind: Literal['text']
    text: Annotated[str, StringConstraints(max_length=4096)]


class RefV2(IRModel):
    kind: Literal['ref']
    target: Target


class ListV2(IRModel):
    kind: Literal['list']
    items: tuple['ValueV2', ...]


ValueV2 = Annotated[Union[QuantityV2, TextV2, RefV2, ListV2], Field(discriminator='kind')]
ListV2.model_rebuild()

Operation = Literal['construct.sketch', 'construct.extrude', 'construct.revolve', 'construct.boolean',
                    'construct.fillet', 'construct.chamfer', 'construct.shell', 'construct.pattern',
                    'construct.sweep', 'construct.loft',
                    'part.import',  # Reverie 0.4 (U2): an imported part, registry v0_9 only
                    'construct.move', 'construct.coil', 'construct.pipe', 'construct.group']  # Reverie 0.10, registry v0_11


class StepV2(IRModel):
    id: StepId
    operation: Operation
    operation_version: Literal['0.2.0', '0.10.0']  # 0.10.0: Reverie 0.10
    args: dict[Annotated[str, StringConstraints(pattern=r'^[a-z][a-z0-9_]{0,63}$')], ValueV2]
    inputs: tuple[StepId, ...] = ()
    produces: Literal['sketch_closed', 'sketch_open', 'solid', 'solid_set']
    span: SourceSpan | None = None


class ConstructionGraphV0_2(IRModel):
    schema_version: Literal['mirum_construction_graph_v0_2']
    steps: Annotated[tuple[StepV2, ...], Field(min_length=1, max_length=MAX_STEPS)]

    @model_validator(mode='after')
    def _dag(self):
        seen: set[str] = set()
        for i, s in enumerate(self.steps):
            if s.id in seen:
                raise ProgramError('IR011', f'duplicate step id {s.id!r}', f'steps.{i}.id', s.span)
            for j, ref in enumerate(s.inputs):
                if ref not in seen:
                    raise ProgramError('IR004', f'step {s.id!r} input {ref!r} is not an earlier step',
                                       f'steps.{i}.inputs.{j}', s.span)
            seen.add(s.id)
        return self


class NameV2(IRModel):
    id: StepId
    target: Target
    span: SourceSpan | None = None


class LetReadV2(IRModel):
    name: StepId
    value: ValueV2


class PredicateV2(IRModel):
    # Reverie 0.4 (R3): a component's measured ensures is ``ensures.<instance>.<n>``, on the instance's own steps
    id: Annotated[str, StringConstraints(pattern=r'^(require\.[a-z][a-z0-9_]{0,63}|ensures\.[a-z][a-z0-9_]{0,63}\.[1-9][0-9]{0,3})$')]
    kind: Literal['mass_le', 'envelope_le', 'clearance_ge', 'min_wall_ge', 'safety_factor_ge',
                  'temperature_range', 'volume_le', 'volume_ge', 'extent_x_le', 'extent_y_le', 'extent_z_le']
    subjects: tuple[StepId, ...]
    limit: ValueV2
    inputs: dict[Annotated[str, StringConstraints(pattern=r'^[a-z][a-z0-9_]{0,63}$')], ValueV2] = {}
    comparison: Literal['le', 'ge', 'within']
    evaluation: Literal['measured', 'registered_analysis']
    reads: tuple[StepId, ...] = ()
    span: SourceSpan | None = None


class CheckPlanV0_2(IRModel):
    schema_version: Literal['mirum_check_plan_v0_2']
    predicates: tuple[PredicateV2, ...] = ()
    reads: tuple[LetReadV2, ...] = ()
    fixed_requirements_sha256: Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]

    @model_validator(mode='after')
    def _hash(self):
        if fixed_requirements_sha256(self.predicates, self.reads) != self.fixed_requirements_sha256:
            raise ProgramError('IR010', 'fixed_requirements_sha256 does not match the predicates',
                               'fixed_requirements_sha256')
        return self


class ProvenanceV2(IRModel):
    kind: Literal['language']
    source_sha256: Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]
    source_id: Str240 | None = None


class ProgramIRV0_2(IRModel):
    schema_version: Literal['mirum_program_ir_v0_2']
    language_version: Literal['0.2', '0.3', '0.4', '0.5', '0.10', '0.11']  # 0.3 (Reverie R1) adds arithmetic, 0.4 (M3) components; the IR
    compiler_version: Literal['mirum_mel_compiler_v0_2', 'mirum_mel_compiler_v0_3',  # records folded, expanded
                              'mirum_mel_compiler_v0_4', 'mirum_mel_compiler_v0_5', 'mirum_mel_compiler_v0_10',
                              'mirum_mel_compiler_v0_11']  # values only
    # Reverie 0.4 (U2): v0_9 is v0_8 plus part.import; a unit uses it only when it imports a part, so every other
    # record (0.2 to 0.4) keeps v0_8 and its bytes
    registry_version: Literal['mirum_operation_registry_v0_8', 'mirum_operation_registry_v0_9', 'mirum_operation_registry_v0_11']
    design: Annotated[str, StringConstraints(pattern=r'^[a-z][a-z0-9_]{0,63}$')]
    construction: ConstructionGraphV0_2
    names: tuple[NameV2, ...] = ()
    output: StepId
    check_plan: CheckPlanV0_2
    provenance: ProvenanceV2
    span: SourceSpan | None = None

    @model_validator(mode='after')
    def _output(self):
        ids = {s.id: s for s in self.construction.steps}
        if self.construction.steps[-1].id != self.output or ids[self.output].produces != 'solid':
            raise ProgramError('IR010', 'output must be the last step and produce a solid', 'output')
        imports = [s for s in self.construction.steps if s.operation == 'part.import']
        later = self.language_version in ('0.10', '0.11')  # Reverie 0.10 has one registry, with imports and without, and 0.11 keeps it
        if (self.registry_version == 'mirum_operation_registry_v0_11') != later or (
                not later and any(s.operation_version != '0.2.0' for s in self.construction.steps)):
            raise ProgramError('IR010', 'registry v0_11 and its operations are used exactly by Reverie 0.10 and 0.11', 'registry_version')
        if not later and bool(imports) != (self.registry_version == 'mirum_operation_registry_v0_9'):
            raise ProgramError('IR010', 'registry v0_9 is used exactly when a unit imports a part',
                               'registry_version')
        for s in imports:
            if self.language_version not in ('0.4', '0.5', '0.10', '0.11') or sorted(s.args) != ['content_sha256', 'interface_sha256', 'part'] \
                    or any(s.args[k].kind != 'text' for k in s.args) or s.inputs or s.produces != 'solid':
                raise ProgramError('IR010', f'part.import step {s.id!r} is malformed', 'construction')
        return self


# ---------------------------------------------------------------- canonical bytes and hashes

def _clean(value):
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ProgramError('IR007', 'non-finite number cannot be serialized')
        return 0.0 if value == 0 else value
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value


def canonical_json_v2(value) -> str:
    if isinstance(value, IRModel):
        value = value.model_dump(mode='json', exclude_none=True)
    return json.dumps(_clean(value), sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)


def canonical_ir_bytes(ir: ProgramIRV0_2) -> bytes:
    return canonical_json_v2(ir).encode('ascii')


def ir_sha256(ir: ProgramIRV0_2) -> str:
    return hashlib.sha256(canonical_ir_bytes(ir)).hexdigest()


def fixed_requirements_sha256(predicates, reads) -> str:
    """SHA-256 over the predicates without spans and every let value they read (LANGUAGE-0.2.md s. 9)."""
    def dump(m):
        return m.model_dump(mode='json', exclude_none=True) if isinstance(m, IRModel) else m
    payload = {
        'schema': CHECK_PLAN_VERSION_V0_2,
        # the design's own requirements only: a component's measured ensures (R3) is not a requirement
        'predicates': [{k: v for k, v in dump(p).items() if k != 'span'} for p in predicates
                       if dump(p)['id'].startswith('require.')],
        'reads': [dump(r) for r in reads],
    }
    return hashlib.sha256(canonical_json_v2(payload).encode('ascii')).hexdigest()


def _no_duplicates(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ProgramError('IR003', f'duplicate key {k!r}')
        out[k] = v
    return out


def _reject_constant(name):
    raise ProgramError('IR007', f'non-finite JSON constant {name}')


def load_program_v0_2_json(data: bytes | str) -> ProgramIRV0_2:
    """Strict loader: byte cap, duplicate keys and non-finite constants rejected."""
    raw = data.encode('utf-8') if isinstance(data, str) else bytes(data)
    if len(raw) > MAX_IR_BYTES:
        raise ProgramError('IR012', 'program record is larger than 16 MiB')
    obj = json.loads(raw.decode('utf-8'), object_pairs_hook=_no_duplicates, parse_constant=_reject_constant)
    if not isinstance(obj, dict) or obj.get('schema_version') != PROGRAM_IR_VERSION_V0_2:
        raise ProgramError('IR001', 'not a mirum_program_ir_v0_2 record', 'schema_version')
    return ProgramIRV0_2.model_validate(obj, strict=False)
