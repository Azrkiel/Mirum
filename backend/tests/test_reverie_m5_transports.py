"""Reverie roadmap M5, gate item 5: view_edit gives the same result through Python, CLI, HTTP and MCP.

The program head is the staged beam revision, with its stored source read as a construction design (no kernel
runs; view_edit only reads the head's source). Runs on Linux in CI (the app needs the posix SQLiteStore).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from engineering.program import interface as api
from tests.test_reverie_m4_transports import ALICE, http_json, py, via_cli, via_client, via_mcp
from tests.test_reverie_m4_transports import w as m4_world  # noqa: F401  (the fixture)
from tests.test_reverie_m5_view_edit import SRC


@pytest.fixture
def w(m4_world, monkeypatch):  # noqa: F811
    real = m4_world.face.service.source
    head = m4_world.head['revision_id']

    def source(revision_id, *, client):
        if revision_id == head and client == ALICE:
            return SimpleNamespace(source=SRC.decode())
        return real(revision_id, client=client)
    monkeypatch.setattr(m4_world.face.service, 'source', source)
    return m4_world


def everywhere(w, tmp_path, target, value):
    return {
        'python': py(w, 'view_edit', api.ViewEditRequest(program_id=w.pid, target=target, value=value)),
        'http': http_json(w, f'/programs/{w.pid}/view-edit', {'target': target, 'value': value}),
        'client': via_client(w, 'view_edit', w.pid, target, value),
        'cli': via_cli(w, ['view-edit', w.pid, target, value], tmp_path),
        'mcp': via_mcp(w, 'view_edit', {'program_id': w.pid, 'target': target, 'value': value}),
    }


@pytest.mark.parametrize('target,value,want', [
    ('plate.distance', '12 mm', (True, None)),          # a bare reference: the let is written
    ('s.offset', '2 mm', (True, None)),                 # a literal
    ('other.distance', '3 mm', (False, 'MEL-E006')),    # an expression
    ('k.pin.distance', '3 mm', (False, 'MEL-E007')),    # a component body
    ('k.r', '7 mm', (True, None)),                      # a call argument
    ('limit', '3 kg', (False, 'MEL-E004')),             # read by the requirements
])
def test_view_edit_is_the_same_in_every_transport(w, tmp_path, target, value, want):
    got = everywhere(w, tmp_path, target, value)
    first, err = got['python']
    assert err is None
    assert (first['ok'], None if first['ok'] else first['error']['code']) == want
    for name, (result, e) in got.items():
        assert e is None and result == first, name
