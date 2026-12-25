"""Uses the Slice tab of a saved 3D view in Chrome, as a person would. CI runs it on every part it built.

    python slice_in_browser.py <folder for pictures> <view.html>...

pytest does not collect it: it needs Playwright and a browser. MIRUM_CHROME is a browser to use instead of Chrome.
"""
import os
import re
import sys
import zipfile
from pathlib import Path

from playwright.sync_api import sync_playwright


def number(text):
    """The number in '1,200 N', '84 g' or '1.3 kg' (in grams)."""
    value, unit = re.fullmatch(r'([\d,.]+) (N|g|kg)', text).groups()
    return float(value.replace(',', '')) * (1000 if unit == 'kg' else 1)


def use(browser, view, pictures):
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    page.set_default_timeout(90_000)
    trouble, asked = [], []
    page.on('pageerror', lambda e: trouble.append(str(e)))
    page.on('console', lambda m: trouble.append(m.text) if m.type == 'error' else None)
    page.on('request', lambda r: asked.append(r.url) if not r.url.startswith(('file:', 'blob:', 'data:')) else None)
    page.goto(view.resolve().as_uri())
    page.wait_for_selector('body[data-ready=yes]')
    page.click('#tab-slice')

    def answer():
        page.wait_for_selector('body[data-sliced=yes]')
        return number(page.inner_text('#weight')), number(page.inner_text('#force'))

    page.select_option('#material', 'pla')
    light, force = answer()
    assert force > 0
    page.wait_for_selector('#mark span')  # the weakest point, drawn with the next picture
    page.screenshot(path=pictures / f'{view.parent.name}.png')
    page.fill('#density', '60')
    heavy, stronger = answer()
    assert heavy > light and stronger >= force, (light, heavy, force, stronger)
    with page.expect_download() as saved:
        page.click('#save')
    path = pictures / saved.value.suggested_filename
    saved.value.save_as(path)
    with zipfile.ZipFile(path) as z:
        assert 'value="60%"' in z.read('Metadata/model_settings.config').decode()
    page.select_option('#material', 'xps')  # foam is cut, not printed: its infill cannot be set
    answer()
    assert all(page.is_disabled(x) for x in ('#pattern', '#density', '#save')) and page.is_visible('#locked')
    for other in range(1, page.locator('#which option').count()):  # a glider has several parts
        page.select_option('#which', index=other)
        assert answer()[1] > 0
    assert not trouble and not asked, (trouble, asked)
    print(f'{view.parent.name}: {light:g} g and {force:g} N at 20% infill, {heavy:g} g and {stronger:g} N at 60%')
    page.close()


if __name__ == '__main__':
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    own = os.environ.get('MIRUM_CHROME')
    with sync_playwright() as p:
        chrome = p.chromium.launch(**({'executable_path': own} if own else {'channel': 'chrome'}),
                                   args=['--no-sandbox', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'])
        for view in sys.argv[2:]:
            use(chrome, Path(view), folder)
        chrome.close()
