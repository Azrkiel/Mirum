"""Uses the page of a chip in Chrome, as a person would.

    python chip_in_browser.py <folder for pictures> <chip.html> [<another> ...]

pytest does not collect it: it needs Playwright and a browser. MIRUM_CHROME is a browser to use instead of Chrome.
"""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

COLORS = '''() => { const c = document.getElementById('view'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data, seen = new Set();
  for (let k = 0; k < d.length; k += 404) seen.add(d[k] << 16 | d[k + 1] << 8 | d[k + 2]); return seen.size }'''


def use(browser, view, pictures):
    trouble, asked = [], []
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    page.on('pageerror', lambda e: trouble.append(str(e)))
    page.on('console', lambda m: trouble.append(m.text) if m.type == 'error' else None)
    page.on('request', lambda r: asked.append(r.url) if not r.url.startswith(('file:', 'blob:', 'data:')) else None)
    page.goto(view.resolve().as_uri())
    page.wait_for_selector('#layers label')
    name = view.parent.name
    page.wait_for_timeout(300)
    assert page.evaluate(COLORS) > 20, 'the chip is not drawn'
    page.screenshot(path=pictures / f'{name}.png')
    assert page.locator('li.ok').count() >= 5 and page.locator('li.bad').count() == 0

    # Closer, with every layer off there is only the ground, and one layer alone has few colors.
    page.click('#near')
    page.wait_for_timeout(200)
    page.screenshot(path=pictures / f'{name}-near.png')
    many = page.evaluate(COLORS)
    boxes = page.locator('#layers input')
    for k in range(boxes.count()):
        boxes.nth(k).set_checked(False)
    page.wait_for_timeout(200)
    assert page.evaluate(COLORS) < many / 2
    for k in range(boxes.count()):
        boxes.nth(k).set_checked(True)

    # A wire found by its name is lit, and the slowest way, too.
    page.click('#whole')
    net = page.locator('#names option').first.get_attribute('value')
    page.fill('#find', net)
    page.press('#find', 'Enter')
    page.wait_for_timeout(200)
    assert page.evaluate('() => picked.size') == 1
    page.click('#way')
    page.wait_for_timeout(200)
    assert page.evaluate('() => picked.size') >= 1
    page.screenshot(path=pictures / f'{name}-way.png')

    # What is under the pointer is named, and the page fits a phone.
    box = page.locator('#view').bounding_box()
    page.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    page.wait_for_timeout(100)
    assert page.locator('#said').inner_text().startswith(('wire', 'cell', 'filling'))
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
