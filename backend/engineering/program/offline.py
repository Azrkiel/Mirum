"""F08 pure Reverie operations shared by the server facade and the CLI --offline path (D3).

validate_source, format_source and plan_source take raw source BYTES and a source_id label, run the
same language entry points the compiler uses (so invalid UTF-8, BOM, NUL and size diagnostics stay
reachable) and return an interface response model or raise InterfaceFailure(InterfaceError). Nothing
here writes, probes, opens a path or calls a provider.

PURE: imports only the stdlib, the language package, planning (offline, no probe), hashing and
interface. Never the store, sqlite3, a web framework, an HTTP client, a native kernel, jobs or
transactions (a subprocess test pins this).
"""
from __future__ import annotations

import hashlib

from engineering.language.diagnostics import ReverieError, Position, Span, make
from engineering.language.formatter import format_source as _format_source
from engineering.language.semantic import _valid_source_id, compile_source

from . import interface as api
from .planning import PlanRefusal, plan_program

__all__ = ['validate_source', 'format_source', 'plan_source', 'check_source']

_ZERO = Span(Position(0, 1, 1), Position(0, 1, 1))


def _fail(err) -> api.InterfaceFailure:
    return api.InterfaceFailure(err)


def _reverie_failure(exc: ReverieError, source_id) -> api.InterfaceFailure:
    code = exc.diagnostic.code
    # A rejected label is never echoed back in a span.
    return _fail(api.from_reverie(exc, source_id=None if code == 'MEL-S016' else source_id))


def _check_input(source, source_id) -> None:
    if type(source) is not bytes:
        raise _fail(api.invalid_request('invalid_field', field='source'))
    if source_id is not None and not _valid_source_id(source_id):
        raise _reverie_failure(make('MEL-S016', _ZERO, field_name='source_id'), None)


def _compile(source: bytes, source_id):
    _check_input(source, source_id)
    try:
        return compile_source(source, source_id=source_id)
    except ReverieError as exc:
        raise _reverie_failure(exc, source_id) from None


def validate_source(source: bytes, source_id: str | None = None) -> api.ValidateResult:
    compiled = _compile(source, source_id)
    return api.ValidateResult(
        source_id=source_id, source_sha256=compiled.source_sha256, semantic_sha256=compiled.semantic_sha256,
        language_version=compiled.language_version, compiler_version=compiled.compiler_version)


def format_source(source: bytes, source_id: str | None = None) -> api.FormatResult:
    _check_input(source, source_id)
    try:
        text = _format_source(source)
    except ReverieError as exc:
        raise _reverie_failure(exc, source_id) from None
    encoded = text.encode('utf-8')
    return api.FormatResult(source_id=source_id, formatted_source=text,
                            formatted_sha256=hashlib.sha256(encoded).hexdigest(), unchanged=encoded == source)


def plan_source(source: bytes, source_id: str | None = None) -> api.PlanResult:
    compiled = _compile(source, source_id)
    plan = plan_program(compiled, mode='native')
    if isinstance(plan, PlanRefusal):
        raise _fail(api.from_plan_refusal(plan.outcome, plan.reasons, diagnostic_code=plan.diagnostic_code))
    return api.PlanResult(source_id=source_id, semantic_sha256=compiled.semantic_sha256, mode='native',
                          backend=plan.backend, candidate_count=len(plan.plans))


# Construction designs have one backend in Reverie 0.2 (LANGUAGE-0.2.md section 10).
_CONSTRUCT_BACKEND = 'occt'


def check_source(source: bytes, source_id: str | None = None) -> api.CheckResult:
    """Reverie speed S1: run every compile-time check and call no kernel.

    A construction design (Reverie 0.2 with a step) runs ``compile_construction`` (lexical, syntax, names,
    units, caps and work units, sketch solving, selectors, requirements, IR) and then the backend's pure
    ``supports()``: exactly the checks a full build runs before it starts the OCCT worker, so a refusal here
    has the same code, span and field as the full build's. A capability design runs ``compile_source`` and
    the offline planner, exactly as ``plan`` does. Nothing is written, probed or built."""
    from engineering.language.lexer import decode
    from engineering.language.parser import V0_2, V0_3, V0_4, V0_5, parse_construction, sniff_version
    from engineering.language.syntax import Field
    _check_input(source, source_id)
    try:
        decode(source)
        construction = False
        if sniff_version(source) in (V0_2, V0_3, V0_4, V0_5):
            program = parse_construction(source)
            construction = not (program.items and all(isinstance(i, Field) for i in program.items))
    except ReverieError as exc:
        raise _reverie_failure(exc, source_id) from None
    if not construction:
        compiled = _compile(source, source_id)
        plan = plan_program(compiled, mode='native')
        if isinstance(plan, PlanRefusal):
            raise _fail(api.from_plan_refusal(plan.outcome, plan.reasons, diagnostic_code=plan.diagnostic_code))
        return api.CheckResult(source_id=source_id, source_sha256=compiled.source_sha256,
                               design_kind='capability', language_version=compiled.language_version,
                               compiler_version=compiled.compiler_version,
                               semantic_sha256=compiled.semantic_sha256, backend=plan.backend,
                               checks=('compile', 'plan'))
    from engineering.language.semantic import compile_construction
    from .adapters.occt import construct_supports
    try:
        compiled = compile_construction(source, source_id=source_id)
    except ReverieError as exc:
        code = exc.diagnostic.code
        raise _fail(api.from_construct(exc, source_id=None if code == 'MEL-S016' else source_id)) from None
    support = construct_supports(compiled.ir, _CONSTRUCT_BACKEND)
    if not support.supported:
        raise _fail(api.from_construct(support.diagnostics[0], source_id=source_id))
    return api.CheckResult(source_id=source_id, source_sha256=compiled.source_sha256,
                           design_kind='construction', language_version=compiled.language_version,
                           compiler_version=compiled.compiler_version,
                           ir_sha256=compiled.ir_sha256,
                           fixed_requirements_sha256=compiled.fixed_requirements_sha256,
                           backend=_CONSTRUCT_BACKEND, checks=('compile', 'supports'))
