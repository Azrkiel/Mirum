"""Reverie roadmap M4: structured patches against a program head, offline (no store, no service, no kernel).

``patched_source`` applies a ``mel_patch_v0_1`` record to the head's source bytes and returns the formatted
result for staging; ``preview`` also checks the result exactly as the ``check`` operation does and, when the
patched source fails, returns that failure with its repair facts and the op that introduced it; ``derive``
shows a whole source as the patch it amounts to. Refusals leave as InterfaceFailure with the fixed MEL-E codes
of the interface error table, so every transport reports them the same way.
"""
from __future__ import annotations

from engineering.language.diagnostics import ReverieError
from engineering.language.patch import PatchError, apply_patch_strict, derive_patch, sha256

from . import interface as api
from .interface import InterfaceFailure

__all__ = ['patched_source', 'preview', 'derive', 'no_head']


def _fail(err: api.InterfaceError) -> InterfaceFailure:
    return InterfaceFailure(err)


def no_head() -> InterfaceFailure:
    """A program with no head has no source to patch: the patch was made for another source."""
    return _fail(api.error('MEL-E002'))


def _apply(head: bytes, record, source_id):
    try:
        return apply_patch_strict(head, record)
    except PatchError as exc:
        ops = () if exc.op is None else (f'patch_op.{exc.op}',)
        raise _fail(api.error(exc.code, operation_ids=ops)) from None
    except ReverieError as exc:  # an inserted item or a value that does not parse
        err = api.from_construct(exc, source_id=source_id)
        op = getattr(exc, 'patch_op', None)
        if op is not None:
            err = err.model_copy(update={'operation_ids': (f'patch_op.{op}',)})
        raise _fail(err) from None


def patched_source(head: bytes, record, source_id: str | None = None) -> bytes:
    """The formatted patched source, or InterfaceFailure (MEL-E001..E005, or the Reverie error of a patch whose
    text does not parse). The result is staged like any other source, so it still meets every check."""
    return _apply(head, record, source_id)[0]


def _diagnostic(source: bytes):
    """The language Diagnostic the patched source fails with, for its repair facts (None if not a ReverieError)."""
    from engineering.language.parser import V0_2, V0_3, V0_4, V0_5, sniff_version
    from engineering.language.semantic import compile_construction, compile_source
    try:
        if sniff_version(source) in (V0_2, V0_3, V0_4, V0_5):
            compile_construction(source)
        else:
            compile_source(source)
    except ReverieError as exc:
        return exc.diagnostic
    except Exception:  # noqa: BLE001 - repair facts are best effort; the check's own envelope stands
        return None
    return None


def _op_of(head_ops: list, source: bytes, diagnostic) -> int | None:
    """The op that introduced the failing span: the last op whose reach names the diagnostic's item."""
    from engineering.language.repair import repair
    facts = repair(source, diagnostic)
    item = None if facts['path'] is None else facts['path'].split('.')[0]
    if item is None:
        return None
    for i in range(len(head_ops) - 1, -1, -1):
        names = {f.split('.')[0] for f in head_ops[i]['reach']['fields']} | head_ops[i]['names']
        if item in names:
            return i
    return None


def preview(program_id: str, head_revision_id: str, head: bytes, record,
            source_id: str | None = None) -> api.PatchPreview:
    from engineering.language.patch import parse_patch
    from engineering.language.repair import repair

    from .offline import check_source
    out, reaches = _apply(head, record, source_id)
    check = error = facts = op = None
    try:
        check = check_source(out, source_id)
    except InterfaceFailure as exc:
        error = exc.error
        diag = _diagnostic(out)
        if diag is not None:
            r = repair(out, diag)
            facts = api.RepairFacts(path=r['path'], rule=None if r['rule'] is None else api._ascii240(r['rule']),
                                    allowed=r['allowed'], fix=r['fix'])
            ops = parse_patch(record)['ops']
            named = [{'reach': reaches[i], 'names': {v for k, v in o.items() if k in ('name', 'from', 'to', 'after')}
                      | ({o['path'].split('.')[0].split('[')[0]} if 'path' in o else set())}
                     for i, o in enumerate(ops)]
            op = _op_of(named, out, diag)
    return api.PatchPreview(
        program_id=program_id, head_revision_id=head_revision_id, base_source_sha256=sha256(head),
        source_sha256=sha256(out), patched_source=out.decode('utf-8'),
        reach=tuple(api.PatchReach(op=r['op'], fields=tuple(r['fields'])) for r in reaches),
        check=check, error=error, repair=facts, error_op=op)


def derive(program_id: str, head_revision_id: str, head: bytes, source: bytes) -> api.PatchDerived:
    return api.PatchDerived(program_id=program_id, head_revision_id=head_revision_id,
                            base_source_sha256=sha256(head), source_sha256=sha256(source),
                            derived_patch=derive_patch(head, source))


def view_edit(program_id: str, head_revision_id: str, head: bytes, target: str, value: str,
              source_id: str | None = None) -> api.ViewEditResult:
    """Reverie roadmap M5: the patch a view edit amounts to, or the refusal and what may be edited instead."""
    from engineering.language.view_edit import view_edit as edit
    r = edit(head, target, value)
    common = dict(program_id=program_id, head_revision_id=head_revision_id, base_source_sha256=sha256(head))
    if r['ok']:
        return api.ViewEditResult(**common, ok=True, patch=r['patch'], source_sha256=r['source_sha256'],
                                  patched_source=r['source'].decode('utf-8'),
                                  reach=api.PatchReach(op=r['reach']['op'], fields=tuple(r['reach']['fields'])))
    code = r['error']['code']
    if code in api.ERROR_TABLE:
        err = api.error(code)
    else:  # the head or the new value does not parse: the Reverie diagnostic's own envelope
        from engineering.language.diagnostics import make
        err = api.from_construct(make(code, _span_of(r['error'])), source_id=source_id)
    return api.ViewEditResult(**common, ok=False, error=err, offers=tuple(r['offers']))


def _span_of(error: dict):
    from engineering.language.diagnostics import Position, Span
    s = error.get('span') or {'line': 1, 'column': 1, 'end_line': 1, 'end_column': 1}
    return Span(Position(0, s['line'], s['column']), Position(0, s['end_line'], s['end_column']))
