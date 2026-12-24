"""Reverie roadmap M4: structured patches (mel_patch_v0_1): apply by span, protected text, deriving a patch back."""
from __future__ import annotations

import pytest

from engineering.language.formatter import format_source
from engineering.language.patch import apply_patch, derive_patch, parse_patch, PatchError, sha256

SRC = b'''language mirum "0.3";
design b {
  backend = "occt";
  // the wall
  let wall = 6 mm;
  let w = 40 mm;
  let dens = 2700 kg_per_m3;
  sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, w / 2]]; }
  extrude body { profile = s; distance = wall; } // trailing
  require {
    mass_max = 2 kg;
    density = dens;
  }
}
'''
HEAD = format_source(SRC).encode()


def P(*ops, base=None):
    return {'schema': 'mel_patch_v0_1', 'base_source_sha256': base or sha256(HEAD), 'ops': list(ops)}


@pytest.mark.parametrize('op,fields', [
    ({'op': 'set', 'path': 'wall', 'value': '8 mm'}, ['body.distance']),
    ({'op': 'set', 'path': 'body.distance', 'value': 'wall * 2'}, ['body.distance']),
    ({'op': 'set', 'path': 's.profile[0]', 'value': '["circle", 0 mm, 0 mm, 5 mm]'}, ['s.profile']),
    ({'op': 'rename', 'from': 'wall', 'to': 'thickness'}, ['body.distance']),
    ({'op': 'insert', 'after': 'body', 'text': 'extrude b2 { profile = s; distance = 1 mm; }'}, []),
])
def test_applies_keeps_comments_and_derives_back(op, fields):
    r = apply_patch(HEAD, P(op))
    assert r['ok'], r
    assert r['ops'] == [{'op': op['op'], 'fields': fields}]
    out = r['source']
    assert format_source(out).encode() == out and b'// the wall' in out and b'// trailing' in out
    d = derive_patch(HEAD, out)
    assert d is not None and apply_patch(HEAD, d)['source'] == out


@pytest.mark.parametrize('op', [
    {'op': 'set', 'path': 'backend', 'value': '"native"'},
    {'op': 'set', 'path': 'dens', 'value': '1000 kg_per_m3'},
    {'op': 'remove', 'name': 'dens'},
    {'op': 'rename', 'from': 'dens', 'to': 'rho'},
    {'op': 'insert', 'after': '^', 'text': 'require { mass_max = 1 kg; }'},
    {'op': 'insert', 'after': 'w', 'text': 'exports = ["step"];'},
])
def test_protected_text_is_refused(op):
    r = apply_patch(HEAD, P(op))
    assert not r['ok'] and r['error']['code'] == 'MEL-E004'


def test_other_refusals():
    assert apply_patch(HEAD, P({'op': 'set', 'path': 'nope.x', 'value': '1 mm'}))['error']['code'] == 'MEL-E003'
    assert apply_patch(HEAD, P({'op': 'remove', 'name': 'w'}, base='0' * 64))['error']['code'] == 'MEL-E002'
    # a value may not smuggle in another item
    r = apply_patch(HEAD, P({'op': 'set', 'path': 'wall', 'value': '6 mm; let x = 1 mm'}))
    assert not r['ok'] and r['error']['code'] in ('MEL-E001', 'MEL-P004', 'MEL-P005')
    with pytest.raises(PatchError):
        parse_patch({'schema': 'mel_patch_v0_1', 'base_source_sha256': sha256(HEAD), 'ops': [{'op': 'drop'}]})


def test_a_patch_that_breaks_compilation_still_applies_but_reports_the_op():
    # removing w leaves the sketch reading an undefined name: the patch applies (it parses), compile reports it
    r = apply_patch(HEAD, P({'op': 'remove', 'name': 'w'}))
    assert r['ok'] and b'let w =' not in r['source']


PART = b'''language mirum "0.4";
part bolt
  export head_face = head.end_cap;
  ensures measured volume(out) <= 2000 mm * 1 mm * 1 mm;
{
  sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 4 mm]]; }
  extrude shank { profile = s; distance = 30 mm; }
  sketch h { plane = "XY"; offset = 30 mm; profile = [["circle", 0 mm, 0 mm, 7 mm]]; }
  extrude head { profile = h; distance = 5 mm; }
  boolean out { operation = "union"; target = shank; tool = head; }
}
'''


def test_rename_follows_a_parts_header_references():
    """Found by the M4 gate (rename-155): a part's exports and ensures name its own steps."""
    head = format_source(PART).encode()
    patch = {'schema': 'mel_patch_v0_1', 'base_source_sha256': sha256(head),
             'ops': [{'op': 'rename', 'from': 'out', 'to': 'whole'}, {'op': 'rename', 'from': 'head', 'to': 'cap'}]}
    r = apply_patch(head, patch)
    assert r['ok'] and b'volume(whole)' in r['source'] and b'export head_face = cap.end_cap;' in r['source']
    assert b'boolean whole' in r['source'] and b'extrude cap' in r['source']
    assert r['ops'][0]['fields'] == ['header.ensures_measured']
