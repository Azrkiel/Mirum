"""Uses the page of an engine in Chrome, as a person would.

    python engine_in_browser.py <folder for pictures> <engine.html> [<another> ...]

pytest does not collect it: it needs Playwright and a browser. MIRUM_CHROME is a browser to use instead of Chrome.
"""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

# How many colors the engine is drawn in; right after painting, while the picture is still in the buffer.
COLORS = '''() => { paint(); const w = gl.drawingBufferWidth, h = gl.drawingBufferHeight, d = new Uint8Array(w * h * 4), seen = new Set(); gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, d);
  for (let k = 0; k < d.length; k += 404) seen.add(d[k] << 16 | d[k + 1] << 8 | d[k + 2]); return seen.size }'''


def use(browser, view, pictures):
    trouble, asked = [], []
    page = browser.new_page(viewport={'width': 1400, 'height': 900})
    page.on('pageerror', lambda e: trouble.append(str(e)))
    page.on('console', lambda m: trouble.append(m.text) if m.type == 'error' else None)
    page.on('request', lambda r: asked.append(r.url) if not r.url.startswith(('file:', 'blob:', 'data:')) else None)
    page.goto(view.resolve().as_uri())
    page.wait_for_selector('html[data-ready=yes]')
    name = view.parent.name
    assert page.evaluate(COLORS) > 100, 'the engine is not drawn'

    # It turns by itself, and stops when told.
    before = page.evaluate('turned')
    page.wait_for_timeout(500)
    assert page.evaluate('turned') != before
    page.click('#run')
    held = page.evaluate('turned')
    page.wait_for_timeout(300)
    assert page.evaluate('turned') == held and page.locator('#run').inner_text() == 'Run'
    page.screenshot(path=pictures / f'{name}.png')

    # Without its bores and its gas there is less to see; dragging turns it.
    page.evaluate('() => { turned = 60; paint(); }')
    many = page.evaluate(COLORS)
    page.uncheck('#walls')
    page.uncheck('#gas')
    assert page.evaluate(COLORS) != many
    page.screenshot(path=pictures / f'{name}-bare.png')
    box, way = page.locator('#view').bounding_box(), page.evaluate('angle[0]')
    page.mouse.move(box['x'] + 300, box['y'] + 300)
    page.mouse.down()
    page.mouse.move(box['x'] + 500, box['y'] + 340)
    page.mouse.up()
    assert page.evaluate('angle[0]') > way + 1
    page.check('#walls')
    page.check('#gas')

    # The crankshaft's twist is drawn, without and with its damper where it has one.
    twist = page.evaluate('data.twist')
    assert page.locator('#twist polyline').count() == (0 if twist is None else 2 if twist['held'] else 1)

    # A tuner moves the maps: a later spark gives less, and going back gives what was there.
    first, curve = page.locator('#tuned').inner_text(), page.locator('#power polyline').nth(1).get_attribute('points')
    assert 'as with the first maps' in first
    page.fill('#spark', '-12')
    assert '-' in page.locator('#tuned').inner_text().split(',')[-1] and page.locator('#power polyline').nth(1).get_attribute('points') != curve
    page.locator('#spark').scroll_into_view_if_needed()
    page.screenshot(path=pictures / f'{name}-tuned.png')
    page.fill('#spark', '0')
    assert page.locator('#tuned').inner_text() == first
    page.locator('#power svg').hover()
    assert 'rpm' in page.locator('#power .tip').inner_text()
    assert page.locator('#checks li').count() > 30

    page.set_viewport_size({'width': 390, 'height': 800})
    page.wait_for_timeout(200)
    assert page.evaluate('() => document.documentElement.scrollWidth <= innerWidth')
    page.screenshot(path=pictures / f'{name}-phone.png')
    page.close()
    assert not trouble and not asked, (trouble, asked)
    print(name, 'ok')


def main():
    pictures = Path(sys.argv[1])
    pictures.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        chrome = os.environ.get('MIRUM_CHROME')
        browser = p.chromium.launch(**({'executable_path': chrome} if chrome else {'channel': 'chrome'}), args=['--no-sandbox'])
        for view in sys.argv[2:]:
            use(browser, Path(view), pictures)
        browser.close()


if __name__ == '__main__':
    main()
