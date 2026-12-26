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


def use(browser, view, pictures, whole):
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
    page.click('#compare-open')  # every wall, infill and material for the same push
    if whole:
        page.wait_for_selector('body[data-compared=yes]', timeout=300_000)
        cells = [[number(b.inner_text().split('\n')[0]) for b in row.locator('button').all()] for row in page.locator('#grid tbody tr').all()]
        assert all(a <= b for row in cells for a, b in zip(row, row[1:])), cells  # more infill never breaks sooner
        assert all(a <= b for one, two in zip(cells, cells[1:]) for a, b in zip(one, two)), cells  # nor do thicker walls
        assert page.locator('#materials tbody tr').count() == page.locator('#material option').count()
        page.screenshot(path=pictures / f'{view.parent.name}-compare.png')
        page.locator('#grid tbody tr').last.locator('button').first.click()
        assert abs(answer()[1] - cells[-1][0]) < 1e-9
        page.fill('#density', '60')
        stronger = answer()[1]
    page.click('#compare-close')
    with page.expect_download() as saved:
        page.click('#save')
    path = pictures / saved.value.suggested_filename
    saved.value.save_as(path)
    with zipfile.ZipFile(path) as z:
        assert 'value="60%"' in z.read('Metadata/model_settings.config').decode()
    page.select_option('#material', 'xps')  # foam is cut, not printed: its infill cannot be set
    answer()
    assert all(page.is_disabled(x) for x in ('#pattern', '#density', '#save')) and page.is_visible('#locked')
    page.click('#tab-test')  # a bar of the material, broken in the model and by the person
    page.select_option('#material', 'pla')
    page.wait_for_selector('body[data-tested=yes]')
    bar = number(page.inner_text('#force'))
    assert page.locator('#tests button').count() == 4 and 'MPa' in page.inner_text('#weight')
    page.screenshot(path=pictures / f'{view.parent.name}-bar.png')
    page.select_option('#own-unit', '1')
    page.fill('#own-force', str(bar / 2))
    page.click('#own-add')
    assert page.locator('#own-list li').count() == 1
    page.click('#tab-slice')
    halved = answer()[1]
    assert 'Uses the bars you broke' in page.inner_text('#cautions') and .4 * stronger < halved < .6 * stronger, (stronger, halved)
    page.click('#tab-test')
    page.click('#own-list button')
    page.click('#tab-slice')
    answer()
    for other in range(1, min(page.locator('#which option').count(), 9)):  # a glider has several parts, an assembly many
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
        for n, view in enumerate(sys.argv[2:]):
            use(chrome, Path(view), folder, whole=n == 0)  # the whole comparison takes a minute, so on one part
        chrome.close()
