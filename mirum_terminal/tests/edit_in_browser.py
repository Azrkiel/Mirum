"""Changes the steps of a part in the editor, in Chrome, as a person would. CI runs it on the installed command.

    python edit_in_browser.py <folder for pictures> <the mirum command>

pytest does not collect it: it needs Playwright and a browser. MIRUM_CHROME is a browser to use instead of Chrome.
"""
import os
import re
import signal
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import sync_playwright


@contextmanager
def editing(mirum, part, out, chrome, trouble, size=(1440, 900)):
    process = subprocess.Popen([mirum, 'edit', str(part), '--no-view', '--out', str(out)], stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        said = ''
        while not (found := re.search(r'http://\S+', said)):
            line = process.stdout.readline()
            assert line, said
            said += line
        page = chrome.new_page(viewport={'width': size[0], 'height': size[1]})
        page.set_default_timeout(30_000)
        home = found[0]
        page.on('pageerror', lambda e: trouble.append(str(e)))
        page.on('console', lambda m: trouble.append(m.text) if m.type == 'error' else None)
        page.on('request', lambda r: trouble.append(r.url) if not r.url.startswith((home, 'blob:', 'data:')) else None)
        page.goto(home)
        built(page)
        yield page
        page.close()
    finally:
        process.send_signal(signal.SIGINT)
        editing.said = process.communicate(timeout=60)[0]


def built(page):
    page.wait_for_timeout(120)  # the change is on its way
    page.wait_for_selector('body[data-ready=yes]')
    page.wait_for_timeout(120)  # and drawn


def volume(page):
    return page.evaluate('model.volume')


def click_at(page, x, y, z):
    """Clicks a point of the part, given in its own millimetres."""
    px, py, _ = page.evaluate('(p) => toScreen(p)', [x, y, z])
    box = page.locator('#view').bounding_box()
    page.mouse.move(box['x'] + px, box['y'] + py)
    page.mouse.click(box['x'] + px, box['y'] + py)


def fill(page, box, text):
    page.fill(box, text)
    page.press(box, 'Enter')
    built(page)


def manifold(page, shot):
    whole = volume(page)
    assert page.locator('#tree > li').count() == 9 and page.locator('#sizes .size').count() == 15
    shot('1-steps')

    # A face opens the step that made it, and a size in the panel changes every step that uses it.
    click_at(page, 24.6, 29.7, 57)
    assert page.input_value('[data-key=name]') == 'Seated'
    shot('2-a-step')
    fill(page, '[id="seat.distance"]', '20')
    assert page.input_value('#size-port_seat_depth') == '20 mm' and volume(page) < whole
    page.keyboard.press('Escape')

    # A change that cannot be built is marked, and undone.
    page.click('[data-step=block]')
    fill(page, '[id="block.radius"]', '60')
    assert 'could not be built' in page.inner_text('#wrong') and page.is_disabled('#save')
    shot('3-not-built')
    page.click('#wrong-undo')
    built(page)
    assert page.is_hidden('#wrong') and page.input_value('[id="block.radius"]') == '6 mm'
    page.fill('[id="block.radius"]', '6 kg')  # and one that makes no sense is refused where it was typed
    page.press('[id="block.radius"]', 'Enter')
    page.wait_for_selector('.card [role=alert]:has-text("length")')
    page.press('[id="block.radius"]', 'Escape')

    # A hole where it was clicked, straight through, then repeated.
    before = volume(page)
    page.click('[data-add=hole]')
    click_at(page, 126, 0, 45)
    built(page)
    assert page.input_value('[data-key=name]') == 'Hole 1' and volume(page) < before
    assert page.input_value('[data-key="hole_1_sketch.0.u"]') == '126 mm'
    fill(page, '#size-hole_1_diameter', '8')
    one = volume(page)
    page.click('[data-add=pattern]')
    built(page)
    assert volume(page) < one
    fill(page, '[id="hole_1_pattern.count"]', '4')
    fill(page, '[id="hole_1_pattern.spacing"]', '15 mm')
    shot('4-a-new-hole')

    # Edges are picked on the part.
    before = volume(page)
    page.click('[data-add=chamfer]')
    built(page)
    page.wait_for_function('picking && picking.single && picking.single.size > 0')
    click_at(page, 126, 0, 60)
    page.wait_for_selector('#ask-text:has-text("1 picked")')
    shot('5-picking-edges')
    page.click('#ask-done')
    built(page)
    assert page.input_value('[data-key=name]') == 'Chamfer 1' and volume(page) < before and page.is_hidden('#wrong')

    # Back in time, and forward again; then a step is dragged to another place, which gives the same part.
    page.hover('[data-step=block]')
    page.click('.step:has([data-step=block]) .back')
    built(page)
    assert abs(volume(page) - (252 * 80 * 60 - (4 - 3.141592653589793) * 36 * 60)) < 1
    shot('6-earlier')
    page.click('#back-end')
    built(page)
    now = volume(page)
    page.drag_and_drop('.step:has([data-step=manifold])', '.step:has([data-step=with_pressure])', target_position={'x': 60, 'y': 3})
    built(page)
    order = [e.get_attribute('data-step') for e in page.locator('#tree > li > .step > .open').all()]
    assert order[2] == 'manifold' and abs(volume(page) - now) < 1e-3 * now, order

    # The outline of a sketch, by its numbers.
    page.click('[data-step=raw_block]')
    page.locator('.point button:has-text("Split")').nth(2).click()
    built(page)
    assert page.locator('.point').count() == 6
    shot('7-a-sketch')
    page.click('#undo')
    built(page)

    # The same design as code, both ways.
    page.click('#tab-code')
    code = page.input_value('#code')
    assert 'chamfer chamfer_1 {' in code
    page.fill('#code', code.replace('let block_height = 60 mm;', 'let block_height = oops;'))
    page.click('#code-apply')
    page.wait_for_selector('#code-said:has-text("line")')
    page.fill('#code', code.replace('let block_height = 60 mm;', 'let block_height = 70 mm;'))
    shot('8-the-code')
    page.click('#code-apply')
    built(page)
    page.click('#tab-steps')
    assert page.input_value('#size-block_height') == '70 mm'

    page.click('#save')
    page.wait_for_selector('#saved[open]', timeout=180_000)
    shot('9-saved')
    folder = Path(page.locator('#saved-text p').first.inner_text())
    script, = folder.glob('*-solidworks.swb')
    assert f'open Tools > Macro > Run there and choose {script.name}.' in page.inner_text('#saved-text')
    page.click('#saved-close')
    assert page.inner_text('#state') == '' and page.is_disabled('#redo')
    return folder, volume(page)


def housing(page, shot):
    """Fewer fins, by the pattern's own number, then steps that go around an axis."""
    before = volume(page)
    page.click('.step:has([data-step=finned]) .fold')
    page.click('[data-step=fins]')
    shot('1-steps')
    fill(page, '[id="fins.count"]', '18')
    assert volume(page) < before and page.input_value('#size-fin_count') == '18'
    shot('2-fewer-fins')
    fewer = volume(page)
    page.click('[data-step=body]')
    fill(page, '[id="body.angle"]', '180')
    assert volume(page) < fewer
    page.click('#undo')
    built(page)
    assert abs(volume(page) - fewer) < 1e-6 * fewer


def measured(page):
    page.wait_for_selector('body[data-measured=yes]')
    page.wait_for_timeout(120)


def laptop(page, shot):
    """An assembly: move a part into another, see it said, take it back, change one part and find it changed everywhere."""
    measured(page)
    parts = page.evaluate('model.made_by.length')
    assert parts == 89 and page.inner_text('#save') == 'Save assembly' and page.is_hidden('#add') and page.is_hidden('#overlap')
    assert page.locator('#tree > li').count() == 17 and page.locator('#designs > li').count() == 19
    shot('1-parts')
    where = page.evaluate("""() => { let best = null; // a pixel that shows the upper half
      for (let x = 40; x < canvas.clientWidth && !best; x += 12) for (let y = 40; y < canvas.clientHeight; y += 12) {
        const hit = faceUnder(x, y); if (hit && model.made_by[hit.face][0] === "upper_half") { best = [x, y]; break; } }
      return best; }""")
    box = page.locator('#view').bounding_box()
    page.mouse.click(box['x'] + where[0], box['y'] + where[1])
    assert page.input_value('[data-key=name]') == 'Upper half'
    shot('2-one-part')

    fill(page, '#at-move-1', '224 mm')  # further back before it is opened, so it stands lower
    measured(page)
    assert 'take up the same space' in page.inner_text('#overlap') and page.locator('#tree .broken').count() >= 2
    shot('3-overlapping')
    page.click('#undo')
    built(page)
    measured(page)
    assert page.is_hidden('#overlap')

    # One more part, repeated, then taken away again.
    page.click('#new-part')
    built(page)
    assert page.input_value('[data-key=name]') == 'Part 1'
    page.click('#repeat')
    built(page)
    fill(page, '#at-row-0-3', '3')
    assert page.evaluate('model.made_by.length') == parts + 3
    page.click('#panel button:has-text("Delete")')
    built(page)
    assert page.evaluate('model.made_by.length') == parts and page.locator('#designs > li').count() == 19

    # A key is one design placed 64 times. It opens with its own steps.
    page.click('[data-design=key]')
    built(page)
    assert 'changes all 64 of them' in page.inner_text('#up') and page.is_visible('#add') and page.locator('#tree > li').count() > 0
    page.click('[data-add=fillet]')
    built(page)
    page.wait_for_function('picking && picking.single && picking.single.size > 0')
    page.select_option('#ask-group', index=1)
    page.click('#ask-done')
    built(page)
    shot('4-a-key')
    page.click('#up button')
    built(page)
    measured(page)
    assert page.evaluate('model.made_by.length') == parts and page.is_hidden('#wrong')
    page.click('#save')
    page.wait_for_selector('#saved[open]', timeout=300_000)
    shot('5-saved')
    assert page.inner_text('#saved-title') == 'Saved as a new assembly', page.inner_text('#saved-text')
    return Path(page.locator('#saved-text p').first.inner_text())


def lamp(page, shot):
    """A circuit board in a case: what is known about it, another board from a file, and a new point on the case."""
    high = int(re.search(r'let height = (\d+) mm;', Path('examples/assemblies/lamp-case/case.mir').read_text())[1])
    measured(page)
    assert page.locator('#designs > li').count() == 4 and page.is_hidden('#overlap')
    page.click('[data-design=lamp]')
    assert page.inner_text('#board h3') == 'This board holds' and page.locator('#board .verdicts li:not(.no)').count() == 5
    shot('1-board')
    page.click('#board-again')
    built(page)
    assert page.inner_text('#said') == 'Nothing changed in its file' and page.is_disabled('#undo')

    page.click('#add-file')
    page.wait_for_selector('#ask-file[open]')
    assert page.locator('#file-list button').count() >= 3
    page.fill('#file-path', 'nowhere.mir')
    page.press('#file-path', 'Enter')
    page.wait_for_selector('#file-said.bad')
    assert 'no file or folder' in page.inner_text('#file-said')
    shot('2-add')
    page.fill('#file-path', str(Path('examples/boards/plane/plane.kicad_pcb').resolve()))
    page.click('#file-add')
    page.wait_for_selector('#ask-file', state='hidden')
    built(page)
    assert page.evaluate('chosen') == 'plane' and page.locator('#designs > li').count() == 5 and page.is_visible('#board')
    shot('3-two-boards')
    page.click('#undo')
    built(page)

    # A new board for the inside of the case, and a change of its text.
    for name in ('screw_1', 'screw_2', 'lamp_board'):
        page.click(f'#tree [data-step={name}]')
        page.click('#panel button:has-text("Delete")')
        built(page)
    page.click('#tree [data-step=case_body]')
    page.click('#make-board')
    page.wait_for_selector('#ask-board[open]')
    assert page.locator('#board-points input:checked').count() == 2
    shot('4-fit')
    page.click('#board-make')
    page.wait_for_selector('#ask-board', state='hidden')
    built(page)
    measured(page)
    assert page.evaluate('chosen') == 'case_board' and '40 x 24 x 1.6 mm' in page.inner_text('#board') and page.is_hidden('#overlap')
    page.click('#board-text')
    page.fill('#text-code', page.input_value('#text-code').replace('thickness = 1.6 mm', 'thickness = 1.2 mm'))
    page.click('#text-apply')
    page.wait_for_selector('#ask-source', state='hidden')
    built(page)
    assert '40 x 24 x 1.2 mm' in page.inner_text('#board')
    shot('5-new-board')
    while page.is_enabled('#undo'):
        page.click('#undo')
        built(page)

    page.click('[data-design=case]')
    built(page)
    assert page.locator('#points .point').count() == 3
    page.click('#new-point')
    click_at(page, 1, 15, high)  # the rim of the case, whose middle is over its floor
    built(page)
    assert page.locator('#points .point').count() == 4 and page.is_hidden('#ask'), page.inner_text('#ask-text')
    shot('6-point')
    fill(page, '[data-key=point-point_1]', 'Rim middle')
    fill(page, '[data-key=point-rim_middle-2]', 'height - 1 mm')
    worth = page.inner_text('#points .point:last-child .axis:last-child')
    assert f'= {high - 1} mm' in worth, worth
    page.click('#up button')
    built(page)
    page.click('#save')
    page.wait_for_selector('#saved[open]', timeout=300_000)
    assert page.inner_text('#saved-title') == 'Saved as a new assembly', page.inner_text('#saved-text')
    return Path(page.locator('#saved-text p').first.inner_text())


CHEST = '''language mirum "0.7";
assembly chest {
  use part block_shape = block;
  place base = block_shape;
  place cover = block_shape { attach = [bottom, base.top]; }
  place drawer = block_shape { move = [40 mm, 0 mm, 0 mm]; }
  place stop = block_shape { move = [70 mm, 0 mm, 0 mm]; }
  joint pull = slide { moves = [drawer]; axis = "X"; from = 0 mm; to = 30 mm; }
  check no_interference;
  check moves(pull);
}

language mirum "0.5";
part block
  export top = [0 mm, 5 mm, 10 mm];
  export bottom = [0 mm, 5 mm, 0 mm];
{
  sketch outline { plane = "XY"; offset = 0 mm; profile = [["start", -5 mm, -5 mm], ["line", "u", 5 mm, "horizontal"], ["line", "vertical", "v", 5 mm], ["line", "u", -5 mm, "horizontal"], ["close"]]; }
  extrude body { profile = outline; distance = 10 mm; }
}
'''


def bought(page, shot, file):
    """A STEP file as a bought part: added, given a point, a maker and a number, and put aside."""
    page.click('#add-file')
    page.wait_for_selector('#ask-file[open]')
    page.fill('#file-path', str(file))
    page.click('#file-add')
    page.wait_for_selector('#ask-file', state='hidden')
    built(page)
    name = page.evaluate('chosen')
    assert page.inner_text('#open-part') == 'Its points'
    fill(page, '#at-move-0', '200 mm')
    page.click('#open-part')
    built(page)
    assert page.is_hidden('#add') and page.inner_text('#tree-title') == 'Bought part' and page.locator('#points .point').count() == 0
    page.click('#new-point')
    x, y, z = page.evaluate('[(model.low[0] + model.high[0]) / 2, (model.low[1] + model.high[1]) / 2, model.high[2]]')
    click_at(page, x, y, z)
    built(page)
    assert page.locator('#points .point').count() == 1 and page.is_hidden('#ask'), page.inner_text('#ask-text')
    fill(page, '#bought-maker', 'Some maker')
    fill(page, '#bought-number', '17HS4401')
    assert 'number = "17HS4401";' in page.input_value('#code')
    shot('3-bought')
    page.click('#up button')
    built(page)
    return name


def chest(page, shot, file):
    """A drawer that runs into something, seen and put right, a cover that becomes a hinge, and a part from a STEP file."""
    def looked():
        page.wait_for_selector('body[data-ways=yes]')
        page.wait_for_timeout(120)

    def low(name, axis):
        return page.evaluate('''([name, axis]) => { let low = Infinity; const face = model.made_by.findIndex((m) => m[0] === name);
          for (let k = 0; k < model.owner.length; k++) if (model.owner[k] === face) low = Math.min(low, model.points[3 * k + axis]);
          return low; }''', [name, axis])
    looked()
    page.click('[data-step=drawer]')
    assert page.inner_text('.way') == 'Drawer hits Stop from 20 mm to 30 mm' and page.locator('#panel .strip > div').count() == 1
    shot('1-in-the-way')
    assert abs(low('drawer', 0) - 35) < 1e-3
    page.locator('#joint-slider').focus()
    page.keyboard.press('End')
    built(page)
    assert abs(low('drawer', 0) - 65) < 1e-3 and page.inner_text('.card output') == '30 mm'
    page.click('#undo')
    built(page)
    fill(page, '#joint-to', '18')
    looked()
    assert page.inner_text('.way') == 'Nothing is in its way.' and page.locator('#panel .strip > div').count() == 0

    page.click('[data-step=cover]')
    page.click('#panel button:has-text("Make it a hinge")')
    built(page)
    assert page.input_value('[data-key=joint-name]') == 'Cover hinge' and page.input_value('#at-joint-through') == 'base.top'
    fill(page, '#joint-from', '-90')
    fill(page, '#joint-to', '0')
    looked()
    shot('2-a-hinge')
    bought(page, shot, file)
    page.click('#save')
    page.wait_for_selector('#saved[open]', timeout=300_000)
    return Path(page.locator('#saved-text p').first.inner_text())


def main():
    pictures, mirum = Path(sys.argv[1]), sys.argv[2]
    pictures.mkdir(parents=True, exist_ok=True)
    own, trouble = os.environ.get('MIRUM_CHROME'), []
    with sync_playwright() as p, tempfile.TemporaryDirectory() as out:
        chrome = p.chromium.launch(**({'executable_path': own} if own else {'channel': 'chrome'}),
                                   args=['--no-sandbox', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'])

        def shots(page, name):
            return lambda what: page.screenshot(path=pictures / f'{name}-{what}.png')
        with editing(mirum, 'valve-manifold', out, chrome, trouble) as page:
            folder, size = manifold(page, shots(page, 'edit'))
        assert 'not saved' not in editing.said and str(folder) in editing.said, editing.said
        assert {'valve-manifold.step', 'valve-manifold.mir', 'valve-manifold-drawing.pdf', 'view.html'} <= {f.name for f in folder.iterdir()}
        assert 'chamfer chamfer_1' in (folder / 'valve-manifold.mir').read_text()

        # The saved part opens again with everything in it, also in a narrow window. What is not saved is kept.
        with editing(mirum, folder, out, chrome, trouble, size=(420, 900)) as page:
            assert abs(volume(page) - size) < 1e-6 * size and page.inner_text('#title') == 'Hydraulic valve manifold'
            assert page.evaluate('document.documentElement.scrollWidth') <= 420
            page.screenshot(path=pictures / 'edit-narrow.png', full_page=True)
            page.click('[data-step=chamfer_1]')
            page.click('#panel button:has-text("Delete")')
            built(page)
            assert volume(page) > size
        kept = Path(out) / 'valve-manifold-unsaved.mir'
        assert str(kept) in editing.said and 'chamfer_1' not in kept.read_text()

        with editing(mirum, 'motor-housing', out, chrome, trouble) as page:
            housing(page, shots(page, 'housing'))

        with editing(mirum, 'laptop-enclosure', out, chrome, trouble) as page:
            whole = laptop(page, shots(page, 'laptop'))
        assert (whole / 'parts' / 'key.step').is_file() and 'fillet_1' in (whole / 'parts' / 'key.mir').read_text()

        with editing(mirum, 'examples/assemblies/lamp-case/lamp-case.mir', out, chrome, trouble) as page:
            case = lamp(page, shots(page, 'lamp'))
        assert (case / 'boards' / 'lamp' / 'board.json').is_file() and 'rim_middle' in (case / 'parts' / 'case.mir').read_text()
        with editing(mirum, case, out, chrome, trouble) as page:  # and it opens again
            assert page.evaluate('state.model.designs.find((d) => d.name === "lamp").board.good')

        moving = Path(out) / 'chest.mir'
        moving.write_text(CHEST)
        with editing(mirum, moving, out, chrome, trouble) as page:
            opened = chest(page, shots(page, 'chest'), whole / 'parts' / 'key.step')
        assert (opened / 'parts' / 'key.step').read_bytes() == (whole / 'parts' / 'key.step').read_bytes()
        assert 'yes,Some maker,17HS4401' in (opened / 'parts-list.csv').read_text()

        page = chrome.new_page()  # the steps are also listed in the saved 3D view
        page.goto((folder / 'view.html').as_uri())
        page.wait_for_selector('body[data-ready=yes]')
        assert 'Chamfer 1' in page.inner_text('#steps')

        page.goto((whole / 'view.html').as_uri())  # an assembly in the saved view, closed and pulled apart
        page.wait_for_selector('body[data-ready=yes]')
        assert page.inner_text('#tab-part') == 'Assembly'
        page.screenshot(path=pictures / 'laptop-view.png')
        page.fill('#apart', page.get_attribute('#apart', 'max'))
        page.wait_for_timeout(500)
        page.screenshot(path=pictures / 'laptop-view-apart.png')
        page.fill('#apart', '0')
        page.fill('#move-lid_hinge', '0')  # closed
        assert page.inner_text('#move-lid_hinge-out') == '0 deg' and page.locator('#moves .strip:visible').count() == 0
        page.wait_for_timeout(500)
        page.screenshot(path=pictures / 'laptop-view-closed.png')

        page.goto((opened / 'view.html').as_uri())  # both joints have a slider
        page.wait_for_selector('body[data-ready=yes]')
        assert page.locator('#moves input').count() == 2 and page.inner_text('#move-pull-out') == '0 mm'
        page.fill('#move-pull', '18')
        page.fill('#move-cover_hinge', '-90')
        assert page.inner_text('#move-cover_hinge-out') == '-90 deg'
        page.wait_for_timeout(500)
        page.screenshot(path=pictures / 'chest-view-open.png')

        page.goto((case / 'view.html').as_uri())  # nobody slices what lies on a circuit board
        page.wait_for_selector('body[data-ready=yes]')
        assert 'circuit board' in page.inner_text('#parts') and page.locator('#which option').count() == 3
        page.screenshot(path=pictures / 'lamp-view.png')
        chrome.close()
    refused = [t for t in trouble if 'status of 4' not in t]
    assert not refused, refused
    print('The editor works.')


if __name__ == '__main__':
    main()
