"""Tolerances of single sizes: that each lands on the size that was meant, once, and that nothing is guessed.

The sizes of a page and their names are two sets, and naming has to be a bijection between them: every size has one name,
and a name leads back to that size. Putting a tolerance on every size at once shows that each goes where its name says.
"""
import re
from collections import Counter

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis_profiles import examples

from mirum_terminal import drawing
from mirum_terminal.drawing import fits, sheet, threads

cq = pytest.importorskip('cadquery')
from test_drawing import PARTS, drawn, rank, slab, system, texts  # noqa: E402

EVERY = pytest.mark.parametrize('name', PARTS)


def redrawn(body, *given_fits, **more):
    return drawing.draw(body.val().wrapped, title='p', model='p.step', date='2030-01-02', given=drawing.Given(
        fits=tuple(fits.parse(f) for f in given_fits), **more))


@EVERY
def test_every_size_has_one_name_and_every_name_one_size(name):
    d = drawn(name)
    names = [s.name for s in d.sizes]
    assert len(names) == len(set(names)) == sum(len([n for n in dim.numbers if n.rows]) if dim.kind in ('callout', 'note')
                                                else 1 for dim in d.dims)
    assert len({s.key for s in d.sizes}) == len(names)
    for s in d.sizes:
        assert fits.find(fits.parse(f'{s.name}=±0.001'), d.sizes, d.part, d.views) is s


@EVERY
def test_a_tolerance_on_every_size_lands_on_each_of_them(name):
    """All at once, each with its own number, so that one in the wrong place cannot hide."""
    before = drawn(name)
    given_ = {s.name: f'±{0.2 + k / 1000:.3f}'.rstrip('0') for k, s in enumerate(before.sizes)}
    d = redrawn(PARTS[name](), *(f'{n}={t}' for n, t in given_.items()))
    known, dims, n = system(d)
    assert d.complete and rank(known + sum(dims, []), n) == n
    assert all(rank(known + sum(dims[:k] + dims[k + 1:], []), n) < n for k in range(len(dims)))
    said = ' | '.join(texts(d))
    for s in before.sizes:
        number = s.name.split('#')[0]
        want = f'{number} {given_[s.name]}' + ('°' if s.mark == '°' else '')
        assert len(re.findall(rf'(?<![\d.Ø]){re.escape(want)}(?![\d])' if not s.mark else rf'{re.escape(want)}(?!\d)', said)) == 1, want
        assert (s.name, given_[s.name]) in [(size.name, held.text) for size, held in d.fitted]
    where = {fits.key_of(dim, m): dim for dim in d.dims for m in dim.numbers}
    for s in before.sizes:  # and it is on the dimension that measures this size, not one that looks like it
        dim = where[s.key]
        assert given_[s.name] in (dim.tolerance if dim.kind not in ('callout', 'note') else ' '.join(dim.lines))


def test_only_the_size_that_was_named_changes():
    d = redrawn(PARTS['plate'](), 'Ø20=H7')
    before, after = Counter(texts(drawn('plate'))), Counter(texts(d))
    assert after - before == Counter(['Ø20 H7 THRU', 'P', 'p.step']) and 'Ø20 THRU' in before - after
    assert len(d.fitted) == 1 and drawn('plate').fitted == []


@pytest.mark.parametrize('given_, says', [
    ('10=±0.1', r'10 is on the drawing 2 times\. Say which: 10#1 \(.*\); 10#2 \('),
    ('10#3=±0.1', r'no 10#3 on the drawing.*10#1'),
    ('13=±0.1', r'no size 13 on the drawing\. It has .*Ø20'),
    ('Ø10=H7', r'no size Ø10'), ('R20=±0.1', r'no size R20'),
    ('Ø20=g6', r'Ø20 is a hole or a slot.*G6, not g6'), ('80=H7', r'80 is an outside size.*h7, not H7'),
    ('60=H7', r'60 is not the size of a hole'), ('Ø6=±7', r'as large as the size'), ('6#1=0/-6', 'as large')])
def test_what_does_not_fit_is_said_and_not_guessed(given_, says):
    d = drawn('plate')
    with pytest.raises(fits.FitError, match=says):
        fits.find(fits.parse(given_), d.sizes, d.part, d.views)


def test_a_number_alone_is_enough_when_only_one_size_can_carry_it():
    d = drawn('plate')
    assert fits.find(fits.parse('20=H7'), d.sizes, d.part, d.views).name == 'Ø20'
    assert fits.find(fits.parse('6=H7'), d.sizes, d.part, d.views).name == 'Ø6'
    assert fits.find(fits.parse('6=h9'), d.sizes, d.part, d.views).name == '6#1'  # the plate is 6 mm thick
    with pytest.raises(fits.FitError, match='2 times'):
        fits.find(fits.parse('6=±0.1'), d.sizes, d.part, d.views)


def test_a_size_that_followed_from_others_takes_the_place_of_one_of_them():
    body = slab(100, 50, 10).cut(cq.Workplane().center(30, 20).circle(4).extrude(10))
    assert '30' in [s.name for s in redrawn(body).sizes]
    d = redrawn(body, '70=±0.02')
    known, dims, n = system(d)
    assert d.complete and rank(known + sum(dims, []), n) == n
    assert '70 ±0.02' in texts(d) and '30' not in texts(d)
    with pytest.raises(drawing.CannotDraw, match='follows from other sizes'):
        redrawn(body, '70=±0.02', '30=±0.02', '100=±0.02')


def test_a_size_with_a_tolerance_is_not_rounded():
    body = slab(100, 50, 10).cut(cq.Workplane().center(33.3333, 20).circle(4).extrude(10))
    assert '33.33' in texts(redrawn(body)) and '33.3333 ±0.001' in texts(redrawn(body, '33.33=±0.001'))
    assert '33.333 ±0.01' in texts(redrawn(body, '33.33=±0.01')) and '33.33 ±0.1' in texts(redrawn(body, '33.33=±0.1'))


def test_a_thread_and_a_fit_do_not_share_a_hole():
    with pytest.raises(drawing.CannotDraw, match='thread already'):
        redrawn(PARTS['plate'](), 'Ø6=H7', threads=(threads.parse('6=M7x1'),))
    with pytest.raises(drawing.CannotDraw, match='same size'):
        redrawn(PARTS['plate'](), 'Ø20=H7', '20=H8')


def test_the_tolerance_is_in_both_files(tmp_path):
    import ezdxf
    import pypdfium2
    d = redrawn(PARTS['shaft'](), 'Ø25=k6', '8=P9', '130=0/-0.2')
    drawing.write(d, tmp_path, 'shaft')
    pdf = pypdfium2.PdfDocument(tmp_path / 'shaft.pdf')
    text = pdf[0].get_textpage().get_text_range()
    pdf.close()
    cad = [t.dxf.text for t in ezdxf.readfile(tmp_path / 'shaft.dxf').modelspace().query('TEXT')]
    for want in ('Ø25 k6', '8 P9', '130 +0/-0.2'):
        assert text.count(want) == 1 and sum(want in t for t in cad) == 1


# ------------------------------------------------------------------ how it is written

DEVIATION = st.integers(-900, 900).map(lambda n: n / 1000)


@settings(max_examples=examples(300))
@given(DEVIATION, DEVIATION, st.sampled_from(['/', ' / ', ' ', ', ']))
def test_deviations_are_read_as_written(a, b, between):
    if a == b:
        with pytest.raises(fits.FitError):
            fits.tolerance(f'{a:+}{between}{b:+}')
        return
    held = fits.tolerance(f'{a:+}{between}{b:+}')
    assert (held.low, held.high) == (min(a, b), max(a, b))
    again = fits.tolerance(held.text)  # what is printed reads back as the same
    assert (again.low, again.high, again.text) == (held.low, held.high, held.text)
    assert sheet.printable(held.text) == held.text


@pytest.mark.parametrize('text, says', [
    ('±0.05', '±0.05'), ('+/-0.05', '±0.05'), ('+-0.050', '±0.05'), ('+0.1/-0.1', '±0.1'), ('+0.021/0', '+0.021/-0'),
    ('0/-0.2', '+0/-0.2'), ('-0.01/-0.03', '-0.01/-0.03'), ('+0.03 +0.01', '+0.03/+0.01'), ('H7', 'H7'), ('js6', 'js6'),
    ('\u22120.1/+0.2', '+0.2/-0.1')])
def test_the_usual_ways_to_write_a_tolerance(text, says):
    assert fits.tolerance(text).text == says


@pytest.mark.parametrize('text', [
    '20', '20=', '=H7', '20=0.1', '20=±0', '20=0.02/0', '20=H7/g6', '20=I7', '20=H19', '20=Js6', '20=tight', 'x=H7', '20#=H7',
    'Ø20°=±1', '20=+0.1', '20=±0.1mm!', ''])
def test_anything_else_is_refused(text):
    with pytest.raises(fits.FitError):
        fits.parse(text)


@pytest.mark.parametrize('text, mark, value, nth', [
    ('Ø20=H7', 'Ø', 20, 0), ('ø20 = H7', 'Ø', 20, 0), ('D20=H7', 'Ø', 20, 0), ('dia 20 mm=H7', 'Ø', 20, 0), ('R2.5=±0.1', 'R', 2.5, 0),
    ('38 #2=±0.1', '', 38, 2), ('30°=±1', '°', 30, 0), ('30 deg=±1', '°', 30, 0), ('6,5=±0.1', '', 6.5, 0)])
def test_a_size_can_be_typed_on_any_keyboard(text, mark, value, nth):
    found = fits.parse(text)
    assert (found.mark, found.value, found.nth) == (mark, value, nth)
