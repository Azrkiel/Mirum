"""Uses the page of a board in Chrome, as a person would.

    python board_in_browser.py <folder for pictures> <the lamp's board.html> [<board.html of a KiCad board>...]

pytest does not collect it: it needs Playwright and a browser. MIRUM_CHROME is a browser to use instead of Chrome.
"""
import os
import sys
from pathlib import Path

from circuit_in_browser import opened
from playwright.sync_api import sync_playwright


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
    page.locator('.top .copper.track').first.hover(force=True)
    page.wait_for_selector('#tip:not([hidden])')
    assert ' V' in page.inner_text('#tip')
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
