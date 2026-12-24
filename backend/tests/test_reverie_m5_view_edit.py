"""Reverie roadmap M5: view edits write literals only, never expressions, component bodies or requirements."""
from __future__ import annotations

from engineering.language.formatter import format_source
from engineering.language.view_edit import view_edit

SRC = format_source(b'''language mirum "0.4";
component boss(base: solid, r: length, h: length) {
  sketch c { plane = "XY"; offset = 10 mm; profile = [["circle", 20 mm, 20 mm, r]]; }
  extrude pin { profile = c; distance = h; }
  boolean body { operation = "union"; target = base; tool = pin; }
}
design v {
  let wall = 10 mm;
  let height = wall;
  let twice = wall * 2;
  let limit = 2 kg;
  sketch s { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", 80 mm, "horizontal"], ["line", "vertical", "dv", 40 mm], ["line", "horizontal", "u", 0 mm], ["close"]]; }
  extrude plate { profile = s; distance = height; }
  extrude other { profile = s; distance = twice; }
  use boss k { base = plate; r = 8 mm; h = 16 mm; }
  require {
    mass_max = limit;
  }
}
''').encode()


def ok(target, value):
    r = view_edit(SRC, target, value)
    assert r['ok'], r
    return r


def code(target, value='1 mm'):
    r = view_edit(SRC, target, value)
    assert not r['ok']
    return r['error']['code'], r.get('offers')


def test_a_literal_is_set_where_it_stands():
    r = ok('s.offset', '2 mm')
    assert r['patch']['ops'] == [{'op': 'set', 'path': 's.offset', 'value': '2 mm'}]
    assert b'offset = 2 mm;' in r['source']


def test_a_list_element():
    r = ok('s.profile[1]', '["line", "du", 90 mm, "horizontal"]')
    assert b'90 mm' in r['source']


def test_a_bare_reference_writes_the_let_it_ends_in():
    r = ok('plate.distance', '12 mm')
    assert r['patch']['ops'][0]['path'] == 'wall'  # through height to wall
    assert b'let wall = 12 mm;' in r['source'] and b'distance = height;' in r['source']
    assert 'plate.distance' in r['reach']['fields']


def test_an_expression_is_never_overwritten():
    assert code('other.distance') == ('MEL-E006', ['wall'])  # through twice, whose value is an expression
    assert code('twice') == ('MEL-E006', ['wall'])
    assert code('plate.profile') == ('MEL-E006', [])  # a reference to a sketch, not a let


def test_component_bodies_are_refused_and_call_arguments_apply():
    assert code('k.pin.distance') == ('MEL-E007', ['k.base', 'k.h', 'k.r'])
    assert code('k.body') == ('MEL-E007', ['k.base', 'k.h', 'k.r'])
    r = ok('k.r', '7 mm')
    assert b'r = 7 mm;' in r['source']


def test_other_refusals():
    assert code('nope.x')[0] == 'MEL-E003'
    assert code('plate.nope')[0] == 'MEL-E003'
    assert code('Bad Target')[0] == 'MEL-E001'
    assert code('s.profile[9]')[0] == 'MEL-E003'


def test_requirements_stay_protected():
    assert code('limit', '3 kg')[0] == 'MEL-E004'
