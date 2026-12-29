"""Screens: small OLED and TFT modules, and larger panels."""
from __future__ import annotations

from .component import FRONT, Component, Drawing, family, size
from .draft import box, middle, strip

# Name -> board (x, y), glass (x, y, thickness), picture (x, y), its middle above that of the board, screw holes apart (x, y), pins, volts, amps, points, light
SCREENS = {
    'oled-0.96': ((27.3, 27.8), (26.7, 19.26, 1.45), (21.74, 10.86), 0.6, (23.5, 23.8), 4, 3.3, 0.020, '128 x 64', 'OLED'),
    'oled-1.3': ((35.4, 33.5), (34.5, 23.0, 1.45), (29.42, 14.7), 0.8, (30.4, 28.5), 4, 3.3, 0.030, '128 x 64', 'OLED'),
    'tft-1.8': ((56.0, 34.0), (46.7, 34.0, 2.5), (35.04, 28.03), 0.0, (50.0, 29.0), 8, 3.3, 0.050, '160 x 128', 'TFT'),
    'tft-2.8': ((86.0, 50.0), (69.2, 50.0, 2.6), (57.6, 43.2), 0.0, (76.0, 44.0), 14, 3.3, 0.120, '320 x 240', 'TFT'),
    'tft-3.5': ((98.0, 56.0), (84.7, 55.5, 2.8), (73.4, 48.9), 0.0, (92.0, 50.0), 14, 5.0, 0.180, '480 x 320', 'TFT'),
    'tft-7.0': ((165.0, 107.0), (165.0, 100.0, 5.0), (154.08, 85.92), 1.5, (156.9, 98.9), 8, 5.0, 0.500, '1024 x 600', 'TFT'),
}


@family('screen', 'Screen', 'A screen module: glass, frame, picture area, flat cable, board and pins', 'Screens', size('size', 'oled-0.96', 'Size', choices=tuple(SCREENS)))
def screen(d: Drawing, size: str) -> Component:
    (w, h), (gw, gh, thick), (pw, ph), up, (sx, sy), pins, volts, amps, points, light = SCREENS[size]
    oled, t = light == 'OLED', 1.6 if w > 60 else 1.2
    board = d.piece('board', '#1f4f8f' if oled else '#a32a2a' if w < 90 else '#1d5c38')
    board.add(board.prism('XY', 0, t, middle(0, 0, w, h, 1.5)))
    wide = 2.2 if w < 40 else 3.2
    hole = board.rod('Z', -sx / 2, -sy / 2, wide / 2, -1, t + 1)
    other = board.rod('Z', -sx / 2, sy / 2, wide / 2, -1, t + 1)
    board.cut(board.row_of(hole, 2, 'X', sx), board.row_of(other, 2, 'X', sx))
    y = up
    low = t + 0.15  # tape under the glass
    # The glass keeps clear of the screws where it covers them.
    glass = d.piece('glass', '#2a2f36' if oled else '#3b3f45')
    clear = [(cx, cy) for cx in (-sx / 2, sx / 2) for cy in (-sy / 2, sy / 2) if abs(cx) < gw / 2 + wide and abs(cy - y) < gh / 2 + wide]
    glass.add(glass.prism('XY', low, low + thick, middle(0, y, gw, gh, 0.3)))
    for cx, cy in clear:
        if abs(cx) - wide < pw / 2 and abs(cy - y) - wide < ph / 2:
            continue
        glass.cut(glass.rod('Z', cx, cy, wide / 2 + 1.0, low - 1, low + thick + 1))
    tape = d.piece('tape', '#e7e4da')
    tape.add(tape.prism('XY', t, low, middle(0, y, pw * 0.9, ph * 0.8)))
    picture = d.piece('picture', '#07090c')
    glass.cut(glass.prism('XY', low + thick - 0.12, low + thick + 1, middle(0, y, pw, ph)))
    picture.add(picture.prism('XY', low + thick - 0.12, low + thick - 0.02, middle(0, y, pw, ph)))
    # The flat cable goes from the glass around the lower edge of the board to its back.
    flat = min(pw * 0.42, 40)
    edge = -h / 2
    around = 0.0
    if y - gh / 2 > edge + 0.4 and pins <= 4 or h > gh + 2:
        around = 1.46  # that it reaches beyond the board
        flex = d.piece('cable', '#c77f2e')
        z = low + 0.35
        start = y - gh / 2
        view = strip([(start, z), (edge - 1.4, z), (edge - 1.4, -0.35), (edge + 5, -0.35)], 0.12, 0.45)
        flex.add(flex.prism('YZ', -flat / 2, flat / 2, view))
        flex.add(flex.prism('YZ', -flat / 2, flat / 2, box(edge + 4, -0.41, edge + 5, 0.0)))
    pitch = 2.54
    row = h / 2 - 1.7
    base = d.piece('strip', '#1b1c1f')
    x0 = -(pins - 1) * pitch / 2
    base.add(base.prism('XY', -2.5, 0, middle(0, row, pins * pitch, 2.5)))
    names = {4: ('gnd', 'vcc', 'scl', 'sda'), 8: ('gnd', 'vcc', 'scl', 'sda', 'res', 'dc', 'cs', 'light')}.get(pins, ('vcc', 'gnd', 'cs', 'reset', 'dc', 'sdi', 'sck', 'light', 'sdo', 't_clk', 't_cs', 't_din', 't_do', 't_irq'))
    for k, name in enumerate(names[:pins]):
        x = x0 + k * pitch
        pin = d.piece(f'pin_{name}', '#c8a04a')
        for body in (base, board):
            body.cut(body.prism('XY', -3, t + 1, middle(x, row, 0.64, 0.64)))
        if row + 0.4 > y - gh / 2 and row - 0.4 < y + gh / 2 and abs(x) < gw / 2:
            top = t  # under the glass the pin ends flush
        else:
            top = t + 0.8
        pin.add(pin.prism('XY', -8.5, top, middle(x, row, 0.64, 0.64)))
        d.terminal(name, pin, (x, row, -8.5), (0, 0, -1))
    d.point('picture_middle', picture, (0, y, low + thick - 0.02))
    for k, (sgx, sgy) in enumerate(((-1, -1), (1, -1), (1, 1), (-1, 1)), 1):
        d.point(f'mount_{k}', board, (sgx * sx / 2, sgy * sy / 2, 0))
    return d.done('screen', lambda use: f'B1 vcc gnd I={{max(0, min(V(vcc, gnd) / {volts * 0.8:g}, 1)) * {amps * 0.35:.6g} + max(0, min(V(vcc, gnd) / {volts * 0.8:g}, 1)) * {amps * 0.65:.6g} * {use["bright"]:g}}}\nR1 vcc gnd 1Meg', ('vcc', 'gnd'),
                  uses={'bright': (1.0, 0.0, 1.0)}, limits={'supply': (0, volts * 1.1 if volts > 4 else 5.5 if oled else 3.6), 'amps': amps * 1.3}, rated={'volts': volts, 'amps': amps}, title=f'{light} screen {size.split("-")[1]} inch', size=(w, h + around, t + thick + 8.65),
                  facts=(('Picture', f'{pw:g} x {ph:g} mm, {points} points'), ('Voltage', f'{volts:g} V'), ('Current', f'about {amps * 1000:.3g} mA with everything lit')), typical=('current', 'outside sizes, which differ between makers by a few millimetres'),
                  basis=(('Sizes: modules with the usual controllers SSD1306, SH1106, ST7735, ILI9341, ILI9488 and 7 inch panels', ''),))


_ = FRONT
