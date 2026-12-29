"""The rename from MEL to Reverie (2026-12-24) changed names only.

Golden replay: every design source in the repository (each .mir file and each source inside a fixture JSON file)
goes through the whole front end, and everything it produces is digested: the check result or the refusal with its
code, message, hint and span, the formatted text, the IR bytes, the source map, the certificate without its
trusted-base file hashes, the repair facts and the migrations. The golden digests were made from main at 6c6276a, the
last commit under the old name:

    git worktree add /tmp/main 6c6276a
    PYTHONPATH=/tmp/main:/tmp/main/backend python backend/tests/test_reverie_rename.py freeze

Both sides are compared in the old vocabulary. ``old_name`` maps Reverie to MEL; no output of 6c6276a contains the
word Reverie, so it cannot hide a difference between two old outputs. Frozen: never re-made to get a pass.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
FIXTURES = BACKEND / 'tests' / 'fixtures'
GOLDEN = FIXTURES / 'reverie_rename' / 'golden.json'
HEADER = 'language mirum "'


def old_name(text: str) -> str:
    return text.replace('Reverie', 'MEL').replace('reverie', 'mel')


def _strings(value):
    if isinstance(value, str):
        if HEADER in value:
            yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def design_files() -> list[str]:
    """The fixture files that hold a design source, when the golden digests are made."""
    return [p.relative_to(FIXTURES).as_posix() for p in sorted(FIXTURES.rglob('*'))
            if p != GOLDEN and (p.suffix == '.mir' or p.suffix == '.json'
                                and HEADER.encode() in p.read_bytes().replace(b'\\"', b'"'))]


def corpora(files: list[str]) -> dict[str, list[bytes]]:
    """Fixture folder -> its distinct design sources, sorted by content. Only the files listed in the golden record
    count (all of them are frozen elsewhere too), so a later fixture is no part of this comparison."""
    out: dict[str, set[bytes]] = {}
    for name in files:
        path = FIXTURES / name
        rel = Path(name).parts
        data = path.read_bytes()
        if path.suffix == '.mir':
            found = {data}
        else:
            found = {s.encode('utf-8', 'surrogatepass') for s in _strings(json.loads(data))}
        out.setdefault('/'.join(rel[:-1][:2]), set()).update(found)
    return {k: sorted(v) for k, v in sorted(out.items())}


def _diagnostic(exc) -> dict:
    d = getattr(exc, 'diagnostic', None)
    if d is None:
        return {'raises': type(exc).__name__}  # the text of a library's own error depends on its version
    s = d.span
    return {'code': d.code, 'category': d.category, 'message': d.message, 'hint': d.hint, 'field': d.field,
            'ir_code': d.ir_code, 'span': [s.start.offset, s.start.line, s.start.column, s.end.offset, s.end.line,
                                           s.end.column]}


def everything(source: bytes) -> dict:
    from engineering.language.formatter import format_source
    from engineering.language.migrate import migrate_v0_2_to_v0_3, migrate_v0_3_to_v0_4
    from engineering.language.repair import repair
    from engineering.language.semantic import compile_construction, compile_source
    from engineering.program import offline
    from engineering.program.certificate import certificate
    from engineering.program.hashing import canonical_json
    from engineering.program.interface import InterfaceFailure
    from engineering.program.source_map import source_map

    def attempt(fn):
        try:
            return fn()
        except InterfaceFailure as exc:
            return {'refused': exc.error.model_dump(mode='json')}
        except Exception as exc:  # noqa: BLE001 - what it raises is part of the behaviour compared
            return _diagnostic(exc)

    def construction():
        compiled = compile_construction(source)
        smap = source_map(source)
        cert = certificate(compiled, smap)
        cert.pop('trusted_base')  # the checker's own file hashes: they change with any edit to those files
        return {'ir': canonical_json(compiled.ir), 'map': smap, 'certificate': cert}

    def capability():
        c = compile_source(source, source_id='replay')
        return {'ir': canonical_json(c.ir), 'semantic': c.semantic_sha256, 'brief': c.brief_sha256}

    def facts():
        try:
            compile_construction(source)
        except ValueError as exc:
            if hasattr(exc, 'diagnostic'):
                return repair(source, exc.diagnostic)
        return None

    return {'check': attempt(lambda: offline.check_source(source, 'replay').model_dump(mode='json')),
            'plan': attempt(lambda: offline.plan_source(source, 'replay').model_dump(mode='json')),
            'format': attempt(lambda: format_source(source)),
            'construction': attempt(construction), 'capability': attempt(capability), 'repair': attempt(facts),
            'to_0_3': attempt(lambda: migrate_v0_2_to_v0_3(source)),
            'to_0_4': attempt(lambda: migrate_v0_3_to_v0_4(source))}


# What the language has gained since, as it reads now and as it read then. Everything else has to be what it was.
GAINED = (("mode must be one of ['ruled', 'smooth', 'fair']", "mode must be one of ['ruled', 'smooth']"),  # the held loft
          ('{"choices": ["ruled", "smooth", "fair"]}', '{"choices": ["ruled", "smooth"]}'))


def digest(sources: list[bytes], freezing: bool = False) -> dict:
    h, built = hashlib.sha256(), 0
    for source in sources:
        got = everything(source)
        built += 'ir' in got['construction'] or 'ir' in got['capability']
        text = json.dumps(got, sort_keys=True, default=repr, ensure_ascii=True)
        for now, then in GAINED:
            text = text.replace(now, then)
        if freezing and old_name(text) != text:
            raise SystemExit('the old output already holds the new name, so the comparison could hide a change')
        h.update(hashlib.sha256(source).digest() + hashlib.sha256(old_name(text).encode('ascii')).digest())
    return {'sources': len(sources), 'compile': built, 'sha256': h.hexdigest()}


_GOLDEN = json.loads(GOLDEN.read_text(encoding='ascii')) if GOLDEN.is_file() else {'files': [], 'corpora': {}}


@pytest.mark.parametrize('name', sorted(_GOLDEN['corpora']))
def test_every_design_gives_what_it_gave_before_the_rename(name):
    assert digest(corpora([f for f in _GOLDEN['files'] if '/'.join(f.split('/')[:-1][:2]) == name])[name]) \
        == _GOLDEN['corpora'][name]


def test_the_golden_replay_covers_every_corpus_and_both_outcomes():
    assert _GOLDEN['corpora'].keys() == corpora(_GOLDEN['files']).keys() and len(_GOLDEN['corpora']) == 18
    total, built = (sum(c[k] for c in _GOLDEN['corpora'].values()) for k in ('sources', 'compile'))
    assert total == _GOLDEN['sources'] == 2758 and 0 < built < total


# ------------------------------------------------------------------------------- names other things depend on

def test_recorded_identifiers_kept_the_old_name():
    from engineering.language import lower_construct as low, patch
    from engineering.program import source_map, versions
    assert [versions.REVERIE_COMPILER_VERSION, low.COMPILER_VERSION, low.COMPILER_VERSION_V0_3,
            low.COMPILER_VERSION_V0_4, low.COMPILER_VERSION_V0_5] == [
        f'mirum_mel_compiler_v0_{n}' for n in range(1, 6)]
    assert source_map.SOURCE_MAP_VERSION == 'mirum_mel_source_map_v0_1' and patch.PATCH_VERSION == 'mel_patch_v0_1'


def test_every_diagnostic_code_kept_its_prefix():
    from engineering.language import diagnostics as d
    from engineering.language.patch import EDIT_CODES
    codes = {**d.LEXICAL, **d.SYNTAX, **d.SEMANTIC, **d.CONSTRUCTION, **d.RESOURCE, **d.EXECUTION, **EDIT_CODES}
    assert codes and all(c.startswith('MEL-') for c in codes)


def test_the_old_error_name_is_the_same_class():
    from engineering.language import diagnostics as d
    assert d.MelError is d.ReverieError


def test_each_old_route_mirrors_its_new_one():
    """The old routes are the image of the new ones under the name change, and both belong to one operation."""
    from engineering.program import interface as api
    for spec in api.OPERATIONS:
        routes = {(r.method, r.path) for r in spec.routes}
        new = {r for r in routes if r[1].startswith('/reverie/')}
        assert {r for r in routes if r[1].startswith('/mel/')} == {(m, old_name(p)) for m, p in new}
        assert not spec.routes[0].path.startswith('/mel/')  # Mirum's own clients use the new one


if __name__ == '__main__':
    if sys.argv[1:] != ['freeze']:
        raise SystemExit('usage: test_reverie_rename.py freeze')
    names = design_files()
    made = {name: digest(sources, True) for name, sources in corpora(names).items()}
    GOLDEN.parent.mkdir(exist_ok=True)
    GOLDEN.write_text(json.dumps({'made_from': '6c6276a', 'sources': sum(c['sources'] for c in made.values()),
                                  'corpora': made, 'files': names}, indent=1) + '\n', encoding='ascii')
