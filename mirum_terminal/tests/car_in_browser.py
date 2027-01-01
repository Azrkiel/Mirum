"""Uses the 3D view of a whole car in Chrome, as a person would.

    python car_in_browser.py <folder for pictures> <view.html> [<another> ...]

pytest does not collect it: it needs Playwright and a browser. MIRUM_CHROME is a browser to use instead of Chrome.
"""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright


def use(browser, view, pictures):
    trouble, asked = [], []
    page = browser.new_page(viewport={'width': 1500, 'height': 950})
    page.on('pageerror', lambda e: trouble.append(str(e)))
    page.on('console', lambda m: trouble.append(m.text) if m.type == 'error' else None)
    page.on('request', lambda r: asked.append(r.url) if not r.url.startswith(('file:', 'blob:', 'data:')) else None)
    page.goto(view.resolve().as_uri())
    page.wait_for_timeout(4000)
    assert page.locator('#trouble').is_hidden(), page.locator('#trouble').inner_text()
    whole = page.locator('#view').screenshot(path=pictures / f'{view.parent.name}.png')
    assert 'km/h' in page.locator('#facts').inner_text() and 'prediction' in page.locator('#notes').inner_text()

    # Without its shell the car shows what is inside it.
    for name in ('Body', 'Glass and lamps'):
        page.locator('#parts label', has=page.get_by_text(name, exact=True)).locator('input').uncheck()
    for _ in range(25):  # a machine without a graphics card needs seconds to draw so many parts again
        page.wait_for_timeout(800)
        bare = page.locator('#view').screenshot(path=pictures / f'{view.parent.name}-bare.png')
        if bare != whole:
            break
    assert bare != whole
    assert not trouble and not asked, (trouble, asked)
    page.close()


def main(pictures, *views):
    pictures = Path(pictures)
    pictures.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        chrome = os.environ.get('MIRUM_CHROME')
        browser = p.chromium.launch(**({'executable_path': chrome} if chrome else {'channel': 'chrome'}), args=['--use-gl=swiftshader', '--enable-webgl', '--ignore-gpu-blocklist'])
        for view in views:
            use(browser, Path(view), pictures)
        browser.close()


if __name__ == '__main__':
    main(*sys.argv[1:])
