"""Uses the page of a board in Chrome, as a person would.

    python board_in_browser.py <folder for pictures> <the lamp's board.html> [<board.html of a KiCad board>...]

pytest does not collect it: it needs Playwright and a browser. MIRUM_CHROME is a browser to use instead of Chrome.
"""
import os
import sys
from pathlib import Path

from circuit_in_browser import opened
from playwright.sync_api import sync_playwright


# The middle of every piece of track, as a place on the screen.
MIDDLES = '''() => [...document.querySelectorAll('.top .copper.track')].flatMap((path) => path.getAttribute('d').split('M').slice(1).map((piece) => {
  const [a, b] = piece.split('L').map((p) => p.split(' ').map(Number));
  const at = new DOMPoint((a[0] + b[0]) / 2, (a[1] + b[1]) / 2).matrixTransform(path.getScreenCTM());
  return [at.x, at.y];
}))'''


def box_of(page):
    return [float(v) for v in page.get_attribute('#board', 'viewBox').split()]


def lamp(browser, view, pictures, trouble, asked):
    page = opened(browser, view, trouble, asked)
    page.screenshot(path=pictures / 'lamp.png')
    assert page.inner_text('#verdict') == 'All 5 checks hold.' and page.locator('#checks li').count() == 5
    assert page.is_hidden('#faults-box') and page.locator('#nets tr').count() == 7
    # A net lights up from the table and from its copper, and copper says its net and voltage.
    page.locator('#nets tr', has_text='VCC').hover()
    assert page.locator('.copper.lit').count() and page.locator('#board.lighting').count() == 1
    places = page.evaluate(MIDDLES)
    assert len(places) > 5
    said = []
    for x, y in places:  # some lie under a part, which then says its own name
        page.mouse.move(x, y)
        said.append(page.inner_text('#tip') if page.is_visible('#tip') else '')
    assert sum(' V' in s for s in said) > len(places) / 2, said
    # A part says what it is.
    page.locator('[data-part=J1] .body').hover(force=True)
    assert page.inner_text('#tip strong') == 'J1'
    # The wheel looks closer and Fit goes back.
    whole = box_of(page)
    page.mouse.wheel(0, -300)
    page.wait_for_timeout(200)
    assert box_of(page)[2] < whole[2]
    page.click('#fit')
    assert all(abs(a - b) < 1e-6 for a, b in zip(box_of(page), whole))
    # From below, every part is gone, since they all stand on top; the holes stay.
    holes = page.locator('.hole').count()
    page.click('#side')
    assert page.get_attribute('#side', 'aria-pressed') == 'true' and page.locator('[data-part]').count() == 0 and page.locator('.hole').count() == holes
    page.screenshot(path=pictures / 'lamp-below.png')
    page.click('#side')
    page.locator('#layers input').first.uncheck()
    assert page.locator('.layer.top').count() == 0
    page.close()

    page = opened(browser, view, trouble, asked, width=390, height=844)
    assert page.evaluate('document.documentElement.scrollWidth') <= 390
    page.screenshot(path=pictures / 'lamp-phone.png', full_page=True)
    page.close()


def other(browser, view, pictures, trouble, asked):
    page = opened(browser, view, trouble, asked)
    first = page.locator('#faults button').first
    if first.count():
        whole = box_of(page)
        first.click()
        assert page.locator('.spot').count() == 1 and box_of(page)[2] < whole[2]
        page.screenshot(path=pictures / f'{view.parent.name}-fault.png')
        first.click()
        assert page.locator('.spot').count() == 0
    page.screenshot(path=pictures / f'{view.parent.name}.png')
    if page.is_visible('#map'):  # it has filled copper that carries a current
        assert page.locator('#fills tr').count() >= 1 and page.is_hidden('#legend')
        for what in ('below', 'amps_per_mm'):
            page.select_option('#map', what)
            assert page.is_visible('#legend') and page.locator('.heat path').count() > 5
            page.screenshot(path=pictures / f'{view.parent.name}-{what}.png')
        page.click('#side')
        assert 'bottom' in page.inner_text('#legend-title')
        page.select_option('#map', '')
        assert page.is_hidden('#legend') and page.locator('.heat').count() == 0
    page.close()


if __name__ == '__main__':
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    own, bad, outside = os.environ.get('MIRUM_CHROME'), [], []
    with sync_playwright() as p:
        chrome = p.chromium.launch(**({'executable_path': own} if own else {'channel': 'chrome'}), args=['--no-sandbox'])
        lamp(chrome, Path(sys.argv[2]), folder, bad, outside)
        for one in sys.argv[3:]:
            other(chrome, Path(one), folder, bad, outside)
        chrome.close()
    assert not bad and not outside, (bad, outside)
