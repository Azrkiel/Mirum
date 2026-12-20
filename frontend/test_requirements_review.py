"""J1: pure helpers for the requirements review panel and the intent result."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))

import requirements_review as R  # noqa: E402


def _record():
    from schemas import DesignRequirements
    from verification.requirements_record import build_record
    req = DesignRequirements(primary_function='plate', material_class='steel',
                             key_dimensions={'length_mm': 100, 'width_mm': 60, 'thickness_mm': 5,
                                             'fillet_radius_mm': 2})
    return build_record(req, 'four 6 mm holes, under 400 g').model_dump(mode='json')


def test_record_lines_and_unmeasurable():
    rec = _record()
    assert R.record_lines(rec) == ['Length: 100 mm', 'Thickness: 5 mm', 'Width: 60 mm',
                                   '4 hole(s), 6 mm diameter', 'Mass at most 400 g (steel)']
    assert R.unmeasurable_lines(rec) == ['fillet radius mm cannot be measured on the delivered model yet']
    assert R.needs_review({'requirements_record': rec})


def test_nothing_stated_needs_no_review_and_bad_input_renders_nothing():
    from verification.requirements_record import build_record
    assert not R.needs_review({'requirements_record': build_record(None, '').model_dump(mode='json')})
    for bad in (None, [], {'dimensions': [{'kind': 'length'}]}, 'x'):
        assert R.record_lines(bad) == [] and not R.needs_review({'requirements_record': bad})


def test_intent_lines():
    intent = dict(state='failed', hints=['unit_slip_25_4'],
                  checks=dict(reader_occt_xde=dict(state='passed'), envelope=dict(state='failed'),
                              reader_freecad=dict(state='unavailable')))
    assert R.intent_lines(intent) == ['overall dimensions: failed', 'FreeCAD 1.0 re-read: unavailable',
                                      'Overall dimensions looks like an inch and millimetre mix-up (factor 25.4)']
    assert R.intent_lines(None) == [] and R.intent_lines(dict(checks='x')) == []
