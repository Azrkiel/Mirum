"""Reverie roadmap M4, gate item 5: patch, patch_preview and patch_derive give the same result through Python, CLI,
HTTP and MCP; MCP stages a patch only with the requirements guard, as propose does.

The program head is the staged beam revision (no native kernel runs here): ``service.current`` is pointed at it,
which is all the patch operations read of a head. Runs on Linux in CI (the app needs the posix SQLiteStore).
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from engineering.language.patch import sha256
from engineering.program import cli as K
from engineering.program import client as C
from engineering.program import interface as api
from engineering.program import mcp as M
from engineering.program.interface import InterfaceFailure
from tests.test_program_interface_api import ALICE, BEAM, V1, _http_app, hdr, make_program, stage_http

F08 = Path(__file__).resolve().parent / 'fixtures' / 'program' / 'f08'
BEAM_5_10 = (F08 / 'beam_5_10.mir').read_bytes()
URL = 'http://m4.test'


def P(*ops, base=None):
    return {'schema': 'mel_patch_v0_1', 'base_source_sha256': base or sha256(BEAM), 'ops': list(ops)}


OK = P({'op': 'set', 'path': 'candidate_heights', 'value': '[5 mm, 10 mm]'})
FAILS = P({'op': 'set', 'path': 'candidate_heights', 'value': '[5 mm, 5 mm]'})
REFUSED = {
    'MEL-E001': {'schema': 'mel_patch_v0_1', 'base_source_sha256': sha256(BEAM), 'ops': [{'op': 'drop'}]},
    'MEL-E002': P({'op': 'set', 'path': 'mode', 'value': '"bounded_thickness"'}, base='0' * 64),
    'MEL-E003': P({'op': 'set', 'path': 'no_such_field', 'value': '1 mm'}),
    'MEL-E004': P({'op': 'set', 'path': 'length', 'value': '300 mm'}),
}


@pytest.fixture
def w(tmp_path, monkeypatch):
    with _http_app(tmp_path, monkeypatch) as world:
        world.pid = make_program(world)
        head = stage_http(world, world.pid)
        world.head = head
        view = world.face.service.view(head['revision_id'], client=ALICE)
        real = world.face.service.current

        def current(program_id, *, client):
            return view if program_id == world.pid and client == ALICE else real(program_id, client=client)
        monkeypatch.setattr(world.face.service, 'current', current)

        def transport(method, url, headers, body):
            assert url.startswith(URL)
            r = world.c.request(method, url[len(URL):], content=body, headers={**headers, **hdr()})
            return r.status_code, dict(r.headers), r.content
        world.client = C.ProgramClient(URL, transport=transport)
        world.transport = transport
        world.mcp = M.McpServer(world.client)
        yield world


def py(w, name, *args, **kw):
    method = getattr(w.face, name)

    async def go():
        return await method(*args, client=ALICE, **kw)
    try:
        return w.c.portal.call(go).model_dump(mode='json'), None
    except InterfaceFailure as exc:
        return None, exc.error.model_dump(mode='json')


def http_json(w, path, data):
    r = w.c.post(V1 + path, content=json.dumps(data).encode(), headers=hdr(**{'Content-Type': 'application/json'}))
    return (r.json(), None) if r.status_code in (200, 201) else (None, r.json())


def via_client(w, name, *args, **kw):
    try:
        return getattr(w.client, name)(*args, **kw).model_dump(mode='json'), None
    except C.ClientError as exc:
        return None, exc.error.model_dump(mode='json')


def via_cli(w, argv, tmp_path, patch=None):
    if patch is not None:
        path = tmp_path / 'patch.json'
        path.write_text(json.dumps(patch), encoding='utf-8')
        argv = [*argv, str(path)]
    out, err = io.StringIO(), io.StringIO()
    code = K.main(argv, transport=w.transport, environ={'MIRUM_API_URL': URL}, stdout=out, stderr=err)
    if code in (0, 2) and out.getvalue():
        return json.loads(out.getvalue()), None
    return None, json.loads(err.getvalue())


def via_mcp(w, name, arguments):
    resp = w.mcp.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                         'params': {'name': name, 'arguments': arguments}})
    result = resp['result']
    return (None, result['structuredContent']) if result['isError'] else (result['structuredContent'], None)


def previews(w, patch, tmp_path):
    return {
        'python': py(w, 'patch_preview', api.PatchPreviewRequest(program_id=w.pid, patch=patch)),
        'http': http_json(w, f'/programs/{w.pid}/patch/preview', {'patch': patch}),
        'client': via_client(w, 'patch_preview', w.pid, patch),
        'cli': via_cli(w, ['patch-preview', w.pid], tmp_path, patch),
        'mcp': via_mcp(w, 'patch_preview', {'program_id': w.pid, 'patch': patch}),
    }


def test_preview_is_the_same_in_every_transport(w, tmp_path):
    got = previews(w, OK, tmp_path)
    first = got['python'][0]
    assert first is not None and first['check'] is not None and first['error'] is None
    assert first['base_source_sha256'] == sha256(BEAM) == w.head['source_sha256']
    assert first['reach'] == [{'api_version': 'mirum_program_api_v0_1', 'op': 'set', 'fields': ['candidate_heights']}]
    assert b'candidate_heights = [5 mm, 10 mm];' in first['patched_source'].encode()
    for name, (result, err) in got.items():
        assert err is None and result == first, name


def test_a_patch_whose_result_fails_reports_the_failure_and_its_repair_facts(w, tmp_path):
    got = previews(w, FAILS, tmp_path)
    first = got['python'][0]
    assert first['check'] is None and first['error']['kind'] == 'invalid_source'
    assert first['repair'] is not None and first['repair']['path'] == 'candidate_heights'
    assert first['error_op'] == 0
    for name, (result, err) in got.items():
        assert err is None and result == first, name


@pytest.mark.parametrize('code', sorted(REFUSED))
def test_refusals_are_the_same_envelope_in_every_transport(w, tmp_path, code):
    got = previews(w, REFUSED[code], tmp_path)
    first = got['python'][1]
    assert first is not None and first['code'] == code
    for name, (result, err) in got.items():
        assert result is None and err == first, name


def test_derive_is_the_same_in_every_transport(w, tmp_path):
    src = tmp_path / 'beam_5_10.mir'
    src.write_bytes(BEAM_5_10)
    got = {
        'python': py(w, 'patch_derive', BEAM_5_10, api.PatchDeriveRequest(program_id=w.pid)),
        'http': (lambda r: (r.json(), None) if r.status_code == 200 else (None, r.json()))(
            w.c.post(f'{V1}/programs/{w.pid}/patch/derive', content=BEAM_5_10,
                     headers=hdr(**{'Content-Type': api.REVERIE_MEDIA_TYPE}))),
        'client': via_client(w, 'patch_derive', w.pid, BEAM_5_10),
        'cli': via_cli(w, ['patch-derive', w.pid, str(src)], tmp_path),
        'mcp': via_mcp(w, 'patch_derive', {'program_id': w.pid, 'source': BEAM_5_10.decode()}),
    }
    first = got['python'][0]
    assert first['derived_patch']['ops'] == [
        {'op': 'set', 'path': 'candidate_heights', 'value': '[5 mm, 10 mm]'}]
    for name, (result, err) in got.items():
        assert err is None and result == first, name


def _cancel(w, rid):
    assert w.c.post(f'{V1}/revisions/{rid}/cancel', headers=hdr()).status_code == 200


def test_patch_stages_the_same_source_in_every_transport(w, tmp_path):
    want = previews(w, OK, tmp_path)['python'][0]['source_sha256']
    guard = w.head['fixed_requirements_sha256']
    staged = {  # each is cancelled at once: a client may hold four staged revisions
        'python': lambda: py(w, 'patch', api.PatchRequest(program_id=w.pid, patch=OK)),
        'http': lambda: http_json(w, f'/programs/{w.pid}/patch', {'patch': OK}),
        'client': lambda: via_client(w, 'patch', w.pid, OK, require_requirements_sha256=guard),
        'cli': lambda: via_cli(w, ['patch', w.pid], tmp_path, OK),
        'mcp': lambda: via_mcp(w, 'propose_patch', {'program_id': w.pid, 'patch': OK}),
    }
    for name, run in staged.items():
        result, err = run()
        assert err is None, (name, err)
        assert result['revision']['state'] == 'staged' and result['revision']['source_sha256'] == want, name
        assert result['revision']['fixed_requirements_sha256'] == guard, name
        _cancel(w, result['revision']['revision_id'])


def test_patch_refusals_stage_nothing(w, tmp_path):
    before = len(w.client.history(w.pid).revisions)
    for code, patch in REFUSED.items():
        result, err = via_client(w, 'patch', w.pid, patch)
        assert result is None and err['code'] == code
        result, err = via_mcp(w, 'propose_patch', {'program_id': w.pid, 'patch': patch})
        assert result is None and err['code'] == code
    assert len(w.client.history(w.pid).revisions) == before


def test_mcp_patch_needs_the_requirements_guard(w):
    request = api.ProposePatchRequest(program_id=w.pid, patch=OK)
    for guard in (None, 'c' * 64):
        _, err = py(w, 'propose_patch', request, require_requirements_sha256=guard)
        assert (err['kind'], err['code']) == ('refused', 'requirements_changed')
    other = make_program(w)  # no head: the MCP server refuses before any stage call
    _, err = via_mcp(w, 'propose_patch', {'program_id': other, 'patch': OK})
    assert err['code'] == 'requirements_changed'
    assert 'patch' not in M.tool_names() and 'propose_patch' in M.tool_names()


def test_patch_on_a_program_without_a_head_is_e002(w):
    other = make_program(w)
    for name in ('patch', 'patch_preview'):
        model = api.PatchRequest if name == 'patch' else api.PatchPreviewRequest
        _, err = py(w, name, model(program_id=other, patch=OK))
        assert err['code'] == 'MEL-E002'


def test_error_table_matches_the_patch_layer():
    from engineering.language.patch import EDIT_CODES, EDIT_HINTS
    for code, message in EDIT_CODES.items():
        entry = api.ERROR_TABLE[code]
        assert (entry.message, entry.hint) == (message, EDIT_HINTS[code])
