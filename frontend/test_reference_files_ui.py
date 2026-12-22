"""The attach-and-review panel: what it sends, what it shows, and that file text stays plain text."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import reference_files_ui as ui
from streamlit.testing.v1 import AppTest


def dimension(i, **more):
    return dict(id=i, file=1, label='length', kind='overall_length', basis='read', confirmed=False, value=100.0, unit='mm',
                value_mm=100.0, count=None, printed_text='100', required=False, **more)


REPORT = dict(files=[dict(index=1, role='reproduce')], conflicts=['Your text says 120 mm'], questions=['Which material?'],
              dimensions=[dimension('1.1'), {**dimension('1.2'), 'confirmed': True, 'required': True},
                          {**dimension('1.3'), 'basis': 'inferred', 'value_mm': None, 'unit': 'unknown'},
                          {**dimension('1.4'), 'kind': 'thickness'}, {**dimension('1.5'), 'unit': 'deg', 'value_mm': None, 'value': 45.0}])


def test_only_printed_sizes_that_can_count_are_offered_for_checking():
    assert list(ui.confirmable(REPORT)) == ['1.1']
    assert ui.confirmable({**REPORT, 'files': [dict(index=1, role='context')]}) == {}


def test_rows_say_where_each_size_comes_from():
    rows = ui.dimension_rows(REPORT)
    assert [r['Where it comes from'] for r in rows[:3]] == ['Printed on the drawing', 'Printed on the drawing', 'Estimated']
    assert rows[1]['Required'] == 'Yes' and rows[2]['Size'] == '100 (unit unknown)' and rows[4]['Size'] == '45 deg'


def test_outside_text_is_escaped():
    assert ui._md('<b>[x](http://a)</b>\n# hi') == '\\<b\\>\\[x\\]\\(http\\://a\\)\\</b\\> \\# hi'


def test_comparison_lines():
    same = dict(file=1, state='same', rows=[dict(name='volume', state='same')], note='Not overlaid.')
    off = dict(file=2, state='different', rows=[dict(name='volume', state='different', reference=10.0, result=12.5)])
    assert ui.comparison_lines([same, off]) == [
        'File 1: sizes, volume and hole count match your 3D file.', 'Not overlaid.', 'File 2: volume is 12.5, and 10 in your file.']
    assert ui.comparison_lines(None) == [] and 'could not be measured' in ui.comparison_lines([dict(file=1, state='unavailable')])[0]


@pytest.mark.parametrize('status,body,expected', [
    (200, dict(reference_id='a' * 43), dict), (422, dict(detail='DWG files use a closed format.'), 'DWG files use a closed format.'),
    (422, dict(detail=[dict(loc='x')]), 'The file could not be read.'), (429, dict(error='x'), 'Too many files'),
])
def test_upload_shows_the_backends_reason(monkeypatch, status, body, expected):
    sent = {}

    def post(self, url, **kwargs):
        sent.update(url=url, **kwargs)
        return SimpleNamespace(status_code=status, json=lambda: body)

    monkeypatch.setattr(ui.requests.Session, 'post', post)
    got = ui.upload('http://b', {'X-Mirum-Access-Token': 't'}, b'data', 'my part \u2028.step', 'in')
    assert isinstance(got, dict) if expected is dict else expected in got
    assert sent['url'] == 'http://b/references' and sent['params'] == {'units': 'in'} and sent['data'] == b'data'
    assert sent['headers']['X-Mirum-Access-Token'] == 't' and sent['headers']['X-Mirum-Filename'] == 'my%20part%20%E2%80%A8.step'


def test_the_review_returns_only_what_the_user_picks():
    def page():
        import json
        import streamlit as st
        from reference_files_ui import render_review
        st.session_state.out = render_review(json.loads(st.session_state.report))

    import json
    app = AppTest.from_function(page)
    app.session_state.report = json.dumps(REPORT)
    app.run()
    assert not app.exception and app.session_state.out == []
    assert '120 mm' in app.warning[0].value
    app.multiselect[0].select('1.1').run()
    assert app.session_state.out == ['1.1']


def test_the_uploader_sends_nothing_until_a_file_is_attached():
    def page():
        import streamlit as st
        from reference_files_ui import render_uploader
        st.session_state.out = render_uploader('http://127.0.0.1:9', lambda: {})

    app = AppTest.from_function(page).run()
    assert not app.exception and app.session_state.out == ((), True)
