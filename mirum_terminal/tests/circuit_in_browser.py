"""Uses the page of a circuit in Chrome, as a person would.

    python circuit_in_browser.py <folder for pictures> <the amplifier's circuit.html> <the counter's circuit.html> [<circuit.html of a deck>...]

pytest does not collect it: it needs Playwright and a browser. MIRUM_CHROME is a browser to use instead of Chrome.
"""
import csv
import json
import os
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

SLIDER_MS = 200  # the longest that a slider may take to answer
FACTOR = {'m': 1e-3, 'µ': 1e-6, 'n': 1e-9, 'k': 1e3, 'M': 1e6}


def number(text):
    value, _, unit = text.partition(' ')
    return float(value) * (FACTOR.get(unit[0], 1) if len(unit) > 1 else 1)


def opened(browser, view, trouble, asked, **size):
    page = browser.new_page(viewport=size or {'width': 1280, 'height': 900})
    page.set_default_timeout(30_000)
    page.on('pageerror', lambda e: trouble.append(str(e)))
    page.on('console', lambda m: trouble.append(m.text) if m.type == 'error' else None)
    page.on('request', lambda r: asked.append(r.url) if not r.url.startswith(('file:', 'blob:', 'data:')) else None)
    page.goto(view.resolve().as_uri())
    done(page)
    return page


def done(page):
    # The page forbids code from texts, so what it waits for is a selector and not a script.
    page.wait_for_selector('body[data-ready=yes]:not([data-busy])')


def measured(page, name):
    """The row of a signal under "Measured"."""
    row = page.locator('#measures tbody tr').filter(has=page.locator('th', has_text=name)).first
    return [number(t) for t in row.locator('td').all_inner_texts()]


def amplifier(browser, view, pictures, trouble, asked):
    page = opened(browser, view, trouble, asked)
    page.screenshot(path=pictures / 'amplifier.png')
    tags = page.locator('.tag.volts').all_text_contents()
    assert {'2.07 V', '1.42 V', '5.35 V', '12 V'} <= set(tags), tags
    low, high, swing, *_ = measured(page, 'V(/out)')
    assert abs(swing - (high - low)) < 0.01 and 4 < swing < 4.3

    # A wire gives its voltage, a part its current and power, a line of text a formula.
    page.locator('li button').first.click()
    done(page)
    page.locator('polyline.grab').first.click(force=True)
    done(page)
    page.locator('[data-part=R4] rect.grab').click(force=True)
    page.locator('#menu button', has_text='I(R4)').click()
    done(page)
    page.fill('#signal', 'V(/out) * I(R5)')
    page.press('#signal', 'Enter')
    done(page)
    names = page.locator('#signals .name').all_inner_texts()
    assert 'I(R4)' in names and 'V(/out) * I(R5)' in names and page.locator('#plots > svg').count() == 3, names
    page.fill('#signal', 'V(/nothing)')
    page.press('#signal', 'Enter')
    page.wait_for_selector('#trouble:not([hidden])')
    assert 'nothing' in page.inner_text('#trouble') and 'V(/nothing)' not in page.locator('#signals .name').all_inner_texts()

    # A slider answers while it moves, and the page then does the whole run.
    page.locator('[data-part=R3] rect.grab').click(force=True)
    page.locator('#menu button', has_text='Change R3').click()
    slide, before, took = page.locator('.knob[data-part=R3] input[type=range]'), measured(page, 'V(/collector)')[3], []
    for _ in range(8):
        slide.evaluate("(e) => { e.value = +e.value - 40; e.dispatchEvent(new Event('input')); }")
        done(page)
        took.append(int(page.evaluate('document.body.dataset.took')))
    slide.dispatch_event('change')
    done(page)
    print('a slider answers in', took, 'ms')
    assert max(took) <= SLIDER_MS, took
    assert measured(page, 'V(/collector)')[3] > before + 1  # a smaller resistor takes less of the 12 V
    value = page.input_value('.knob[data-part=R3] input[type=text]')
    assert float(value.split()[0]) * 1000 % 100 == 0, value  # a value of E24
    page.fill('.knob[data-part=R3] input[type=text]', '4k7')
    page.press('.knob[data-part=R3] input[type=text]', 'Enter')
    done(page)
    assert abs(measured(page, 'V(/collector)')[3] - before) < 0.01

    # Several values at once.
    page.fill('#several', '1k, 2k2, 4k7')
    page.click('#several-go')
    done(page)
    assert page.locator('#measures tbody tr').filter(has_text='V(/collector)').count() == 3
    page.screenshot(path=pictures / 'amplifier-several.png')
    page.click('#several-go')
    done(page)

    # Two cursors a period apart, then a closer look.
    box = page.locator('#plots > svg').first.bounding_box()
    page.mouse.click(box['x'] + 200, box['y'] + 60)
    page.click('#cursor-b')
    page.mouse.click(box['x'] + 400, box['y'] + 60)
    assert 'apart' in page.inner_text('#between') and 'Hz' in page.inner_text('#between')
    page.mouse.move(box['x'] + 250, box['y'] + 60)
    page.mouse.down()
    page.mouse.move(box['x'] + 350, box['y'] + 70, steps=4)
    page.mouse.up()
    page.mouse.move(box['x'] + 300, box['y'] + 60)
    page.wait_for_selector('#tip:not([hidden])')
    page.screenshot(path=pictures / 'amplifier-closer.png')
    page.click('#whole')

    # Over frequency.
    page.fill('#analysis', '.ac dec 10 10 10meg')
    page.press('#analysis', 'Enter')
    done(page)
    assert page.locator('.axis-title').all_text_contents()[:2] == ['Size (dB)', 'Angle (°)']
    page.screenshot(path=pictures / 'amplifier-frequency.png')
    page.fill('#analysis', 'tran 1u')
    page.press('#analysis', 'Enter')
    assert page.get_attribute('#analysis', 'aria-invalid') == 'true'

    saved = {}
    for name in ('csv', 'png', 'setup'):
        with page.expect_download() as file:
            page.click(f'#save-{name}')
        saved[name] = pictures / file.value.suggested_filename
        file.value.save_as(saved[name])
    rows = list(csv.reader(saved['csv'].open(encoding='utf-8', newline='')))
    assert rows[0][0] == 'frequency (Hz)' and len(rows) > 50 and all(len(r) == len(rows[0]) for r in rows)
    assert saved['png'].read_bytes()[:8] == b'\x89PNG\r\n\x1a\n' and saved['png'].stat().st_size > 20_000
    setup = json.loads(saved['setup'].read_text(encoding='utf-8'))
    assert setup['analysis'] == '.ac dec 10 10 10meg' and setup['values'] == {'R3': 4700} and 'I(R4)' in setup['signals']

    # Noise names the parts that make it, on an axis of powers of ten.
    page.fill('#analysis', '.noise V(/out) V1 dec 10 10 10meg')
    page.press('#analysis', 'Enter')
    done(page)
    assert page.is_visible('#noise') and page.locator('.axis-title').first.text_content().startswith('Noise at the output'), page.inner_text('#trouble')
    assert page.locator('#noises tr').count() > 5
    page.screenshot(path=pictures / 'amplifier-noise.png')

    # What stands in tables alone, and what is drawn over the frequency. Each takes the place of the last.
    for analysis, box, says, title in [
            ('.tf V(/base) V2', '#transfer', 'Resistance at V2', None),
            ('.sens V(/collector)', '#slopes', 'R3', None),
            ('.sens V(/out) ac dec 10 10 10meg', '#slopes', 'at most', 'How far 1 % more of a value moves'),
            ('.disto dec 10 100 1meg', '#notes-box', 'too large for .disto', 'Second harmonic'),
            ('.disto dec 10 100 1meg 0.9', '#notes-box', 'too large for .disto', 'Sum of the two')]:
        page.fill('#analysis', analysis)
        page.press('#analysis', 'Enter')
        done(page)
        assert page.is_hidden('#trouble') and says in page.inner_text(box), (analysis, page.inner_text('#trouble'), page.inner_text(box))
        assert [page.is_visible(b) for b in ('#transfer', '#slopes', '#noise')] == [b == box for b in ('#transfer', '#slopes', '#noise')], analysis
        assert page.is_visible('#plots') == bool(title) and (not title or page.locator('.axis-title').first.text_content().startswith(title)), analysis
        page.screenshot(path=pictures / f'amplifier{re.sub("[^a-z0-9]+", "-", analysis.lower())}.png')
    page.close()

    page = opened(browser, view, trouble, asked, width=390, height=844)
    assert page.evaluate('document.documentElement.scrollWidth') <= 390
    page.screenshot(path=pictures / 'amplifier-phone.png', full_page=True)
    page.close()


def counter(browser, view, pictures, trouble, asked):
    page = opened(browser, view, trouble, asked)
    titles = lambda: page.locator('#plots .axis-title').all_text_contents()
    assert titles() == ['Voltage (V)', 'Digital nets']
    page.screenshot(path=pictures / 'counter.png')
    # Under the pointer every digital net says its level, and the cursors and the closer look hold for them too.
    lanes = page.locator('#plots > svg').last
    box = lanes.bounding_box()
    page.mouse.move(box['x'] + 500, box['y'] + 60)
    page.wait_for_selector('#tip:not([hidden])')
    said = page.locator('#tip div').all_inner_texts()
    assert len(said) == 6 and all('high' in s or 'low' in s for s in said), said
    page.mouse.click(box['x'] + 500, box['y'] + 60)
    assert page.locator('#plots .cursor.a').count() == 2 and page.locator('#harmonics tr').count() == 12
    page.select_option('#face', 'spectrum')
    assert titles() == ['Spectrum (dB)']
    page.screenshot(path=pictures / 'counter-spectrum.png')
    page.fill('#analysis', '.pz out 0 slow 0 vol pz')
    page.press('#analysis', 'Enter')
    done(page)
    assert page.is_visible('#roots') and page.is_hidden('#plots') and page.is_hidden('#harmonics') and page.is_hidden('#face') and 'kHz' in page.inner_text('#places'), page.inner_text('#trouble')
    page.close()


def deck(browser, view, pictures, trouble, asked):
    page = opened(browser, view, trouble, asked)
    assert page.is_hidden('#sheet') and page.is_visible('#resting') and page.locator('#plots .curve').count()
    page.screenshot(path=pictures / f'{view.parent.name}.png')
    page.close()


if __name__ == '__main__':
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    own, bad, outside = os.environ.get('MIRUM_CHROME'), [], []
    with sync_playwright() as p:
        chrome = p.chromium.launch(**({'executable_path': own} if own else {'channel': 'chrome'}), args=['--no-sandbox'])
        amplifier(chrome, Path(sys.argv[2]), folder, bad, outside)
        counter(chrome, Path(sys.argv[3]), folder, bad, outside)
        for one in sys.argv[4:]:
            deck(chrome, Path(one), folder, bad, outside)
        chrome.close()
    assert not bad and not outside, (bad, outside)
