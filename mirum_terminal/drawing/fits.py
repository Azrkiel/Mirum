"""Tolerances for single sizes, as the person gave them: which printed size each one means, and whether it can carry it.

A size has the name that it has on the drawing: ``Ø20``, ``R5``, ``30°`` or ``38``. When a number is printed more than
once the drawing alone does not say which is meant, so each gets a number too, ``10#1`` and ``10#2``. Nothing is guessed:
a tolerance that could go in two places, or in none, is refused with the choices.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

from .features import NEAR, Part
from .scheme import HIDDEN_COST, Dim, candidates, exact
from .scheme import number as printed

_REF = re.compile(r'(?:(Ø|ø|dia\.?\s*|D|R)\s*)?(\d+(?:[.,]\d+)?)\s*(°|deg)?\s*(?:mm)?\s*(?:#\s*(\d{1,3}))?', re.I)
_EVEN = re.compile(r'(?:±|\+\s*/?\s*-)\s*(\d+(?:\.\d+)?)')
_ONE = r'([+-]?\s*\d+(?:\.\d+)?)'
_PAIR = re.compile(rf'{_ONE}\s*(?:/|,|\s)\s*{_ONE}')
_CLASS = re.compile(r'(CD|EF|FG|JS|Z[ABC]|[A-HJKMNPR-VXYZ])(0?1|[02-9]|1[0-8])', re.I)
HOW = 'like Ø20=H7, 38=±0.05 or "8=+0.02/0"'


class FitError(ValueError):
    pass


@dataclass(frozen=True)
class Tolerance:
    text: str  # as it is printed
    low: float | None = None  # deviations; None for a fit class, which the shop looks up
    high: float | None = None

    @property
    def fit(self) -> str:
        """'hole' for a capital letter such as H7, 'shaft' for a small one such as g6, '' for plain deviations."""
        return '' if self.low is not None else 'hole' if self.text[0].isupper() else 'shaft'


@dataclass(frozen=True)
class Fit:
    mark: str  # Ø, R, ° or nothing when the person gave only a number
    value: float
    nth: int  # 0 when not given
    tolerance: Tolerance

    @property
    def name(self) -> str:
        value = f'{self.value:.4f}'.rstrip('0').rstrip('.')
        return (value + '°' if self.mark == '°' else self.mark + value) + (f'#{self.nth}' if self.nth else '')


@dataclass(frozen=True)
class Size:
    """One size as it is printed on the drawing."""
    name: str
    mark: str
    value: float
    key: tuple  # what it measures, whichever view shows it
    where: str
    takes: str  # 'hole', 'shaft' or 'both' when a fit class can go on it, '' when only deviations can
    count: int = 1

    def record(self) -> dict:
        return {'name': self.name, 'value': self.value, 'mark': self.mark, 'takes': self.takes, 'where': self.where}


def tolerance(text: str) -> Tolerance:
    text = ' '.join(text.replace('\u2212', '-').split())
    if m := _EVEN.fullmatch(text):
        value = float(m[1])
        if value:
            return Tolerance(f'±{_short(value)}', -value, value)
    elif m := _PAIR.fullmatch(text):
        parts = [p.replace(' ', '') for p in m.groups()]
        if all(p[0] in '+-' or not float(p) for p in parts):  # "0.02/0" does not say which way
            high, low = sorted((float(p) for p in parts), reverse=True)
            if high > low:
                if high == -low:
                    return Tolerance(f'±{_short(high)}', low, high)
                signs = '+' if high >= 0 else '', '+' if low > 0 else '' if low else '-'  # both ways, as shops read it
                return Tolerance(f'{signs[0]}{_short(high)}/{signs[1]}{_short(low)}', low, high)
    elif (m := _CLASS.fullmatch(text)) and (m[1].isupper() or m[1].islower()):
        return Tolerance(m[1] + m[2])
    raise FitError(f'"{text[:40]}" is not a tolerance. Write it {HOW}')


def _short(value: float) -> str:
    return f'{value:.4f}'.rstrip('0').rstrip('.') if value else '0'


def parse(text: str) -> Fit:
    """``"Ø20=H7"``: the size as the drawing prints it, and its tolerance."""
    size, eq, rest = text.partition('=')
    m = _REF.fullmatch(size.strip())
    if not eq or not m:
        raise FitError(f'Write a tolerance as size=tolerance, {HOW}, not "{text[:60]}"')
    mark = '°' if m[3] else 'R' if (m[1] or '').upper() == 'R' else 'Ø' if m[1] else ''
    if m[1] and m[3]:
        raise FitError(f'"{size.strip()[:20]}" is not a size')
    return Fit(mark, float(m[2].replace(',', '.')), int(m[4] or 0), tolerance(rest))


def check(name: str, mark: str, value: float, takes: str, held: Tolerance) -> None:
    """Whether a size can carry a tolerance, or ``FitError`` in plain words."""
    if held.low is not None:
        if held.high - held.low >= value or value + held.low <= 0:
            raise FitError(f'{held.text} is as large as the size {name} itself')
    elif not takes:
        what = 'an angle' if mark == '°' else 'a radius' if mark == 'R' else 'not the size of a hole, a shaft or a slot'
        raise FitError(f'{held.text} is a fit, and {name} is {what}. Give it as a plus and minus, such as ±0.05')
    elif takes not in ('both', held.fit):
        other = held.text.upper() if held.fit == 'shaft' else held.text.lower()
        is_, letter = ('a hole or a slot', 'a capital') if takes == 'hole' else ('an outside size', 'a small')
        raise FitError(f'{name} is {is_}, and its fit has {letter} letter: {other}, not {held.text}')


# ------------------------------------------------------------------ the sizes of a drawing

def key_of(dim: Dim, number) -> tuple:
    """What a number measures, in unknowns and not in coordinates: two holes that happen to be at the same height, seen
    from two sides, are two sizes."""
    if dim.kind in ('linear', 'ordinate'):
        return ('along', dim.axis, tuple(sorted(_either_way(row) for row in number.rows)),
                dim.about if isinstance(dim.about, str) and dim.about in ('pitch', 'walls') else '')
    return ('var', tuple(sorted({k for row in number.rows for k in row})))


def _either_way(row: dict) -> tuple:
    held = sorted((k, round(c, 6)) for k, c in row.items())
    return tuple((k, -c) for k, c in held) if held and held[0][1] < 0 else tuple(held)


def _slots(dim: Dim):
    """(number, mark, line, start, end) of every number that a dimension prints, in order."""
    if dim.kind not in ('callout', 'note'):
        mark = '°' if dim.suffix.startswith('°') else 'Ø' if dim.prefix.endswith('Ø') else ''
        if dim.numbers[0].rows:
            yield dim.numbers[0], mark, 0, 0, 0
        return
    line = at = 0
    for n in dim.numbers:
        find = re.compile(rf'(Ø|R)?(?<![\d.]){re.escape(n.text)}(?![\d.]|X )(°)?')
        while line < len(dim.lines) and not (m := find.search(dim.lines[line], at)):
            line, at = line + 1, 0
        if line == len(dim.lines):
            raise AssertionError(f'{n.text} is not printed in {dim.lines}')
        yield n, m[2] or m[1] or '', line, m.start(), m.end()
        at = m.end()


def _takes(part: Part, dim: Dim, number, mark: str) -> str:
    if mark in ('°', 'R') or isinstance(dim.about, str) and dim.about in ('pitch', 'corner', 'chamfer', 'round'):
        return ''
    held = {k for row in number.rows for k in row}
    if mark == 'Ø':
        inside = {s.var for r in part.rounds for s in r.steps}
        outside = {s.var for r in part.rounds for s in r.bosses}
        return 'hole' if held <= inside else 'shaft' if held <= outside else ''
    if dim.kind == 'callout':
        blade = next((b for b in part.blades if b is dim.about), None)
        if blade is None:
            return ''
        return ('shaft' if blade.fin else 'hole') if held == {blade.thick_var} else 'shaft'
    if dim.axis < 0 or dim.about == 'close':
        return ''
    low, high = (part.level(dim.axis, at) for at in sorted(dim.ends))
    if low is None or high is None or low.flat < 0 or high.flat < 0:
        return ''
    slot, solid = bool(low.up and high.down), bool(low.down and high.up)
    return 'both' if slot and solid else 'hole' if slot else 'shaft' if solid else ''


_PLACES = {'main': 'the main view', 'above': 'the view above the main one', 'below': 'the view below the main one',
           'right': 'the view on the right of the main one', 'left': 'the view on the left of the main one',
           'behind': 'the view from behind'}
_FIRST_ANGLE = {'above': 'below', 'below': 'above', 'right': 'left', 'left': 'right'}


def sizes(part: Part, blocks: list, dims: list, first_angle: bool = False) -> list:
    """Every size on a page, named so that no two have the same name."""
    views = {b.view.name: b for b in blocks}
    found = []
    for name in [*views, '']:
        for dim in sorted((d for d in dims if d.view == name), key=lambda d: (d.kind, d.axis, d.ends, d.lines)):
            for n, mark, *_ in _slots(dim):
                found.append((dim, n, mark, _where(views.get(name), dim, first_angle)))
    texts = [(mark, printed(n.value)) for _, n, mark, _ in found]
    out, seen = [], {}
    for (dim, n, mark, where), (_, text) in zip(found, texts):
        seen[mark, text] = seen.get((mark, text), 0) + 1
        name = text + '°' if mark == '°' else mark + text
        if texts.count((mark, text)) > 1 or (not mark and any(t == text and m for m, t in texts)):
            name += f'#{seen[mark, text]}'
        count = len(dim.about.members) if hasattr(dim.about, 'members') else 1
        out.append(Size(name, mark, n.value, key_of(dim, n), where, _takes(part, dim, n, mark), count))
    return out


def _where(block, dim: Dim, first_angle: bool) -> str:
    if block is None:
        return 'in the notes'
    view = block.view
    base = view.name.split(' ')[0]
    place = _PLACES.get(_FIRST_ANGLE.get(base, base) if first_angle else base, 'the drawing')
    if block.title:
        place = block.title.split('   ')[0].capitalize().replace('-a', '-A')
        place = re.sub(r'\b([a-h])(-[a-hA-H])?$', lambda m: m[0].upper(), place)
        place = place[0].lower() + place[1:]
    if dim.axis < 0:
        if not dim.targets or view.detail:
            return f'in {place}'
        (x, y), low = min((t[0] for t in dim.targets), key=lambda p: (round(p[1], 2), round(p[0], 2))), view.box
        spot = f'{_near(x - low[0])} from the left and {_near(y - low[1])} from the bottom of {place}'
        note = ', '.join(dim.lines)
        for sign, word in (('⌴ ', 'counterbore '), ('⌵ ', 'countersink '), ('↧', 'depth')):  # not every terminal has them
            note = note.replace(sign, word)
        return f'the note "{note}", {"the lowest one at " if len(dim.targets) > 1 else "at "}{spot}'
    across = dim.axis == view.h
    sign, start = (view.hs, view.box[0]) if across else (view.vs, view.box[1])
    a, b = sorted(sign * v - start for v in dim.ends)
    way, edge = ('left to right', 'left') if across else ('up and down', 'bottom')
    if view.detail:
        return f'{way} in {place}'
    return f'{way} in {place}, from {_near(a)} to {_near(b)} mm from its {edge}'


def _near(value: float) -> str:
    return f'{abs(value) if abs(value) < NEAR else value:.1f}'.removesuffix('.0')


# ------------------------------------------------------------------ putting them on

def find(fit: Fit, there: list, part: Part, views: list) -> Size:
    """The one size that is meant."""
    same = [s for s in there if abs(s.value - fit.value) < 6e-3 and fit.mark in ('', s.mark)]
    if fit.nth:
        one = [s for s in same if s.name.endswith(f'#{fit.nth}')]
        if len(one) == 1:
            check(one[0].name, one[0].mark, one[0].value, one[0].takes, fit.tolerance)
            return one[0]
        raise FitError(f'There is no {fit.name} on the drawing. ' + (_choices(same) if same else _listed(there)))
    if not same:  # not printed, but perhaps it can be instead of a size that it follows from
        other = {}
        for view in views:
            for dim in candidates(part, view) if not view.detail else ():
                if dim.kind == 'linear' and dim.cost < HIDDEN_COST and abs(dim.numbers[0].value - fit.value) < 6e-3 \
                        and fit.mark == '' and key_of(dim, dim.numbers[0])[-1] == '':
                    other[key_of(dim, dim.numbers[0])] = dim
        if len(other) == 1:
            (key, dim), = other.items()
            made = Size(fit.name, '', dim.numbers[0].value, key, '', _takes(part, dim, dim.numbers[0], ''))
            check(made.name, '', made.value, made.takes, fit.tolerance)
            return made
        raise FitError(f'There is no size {fit.name} on the drawing' + (
            ', and it could be measured in more than one place. Give the tolerance to sizes that are there. ' if other
            else '. ') + _listed(there))
    able, why = [], None
    for s in same:
        try:
            check(s.name, s.mark, s.value, s.takes, fit.tolerance)
            able.append(s)
        except FitError as exc:
            why = why or exc
    if not able:
        raise why
    if len(able) > 1:
        raise FitError(f'{fit.name} is on the drawing {len(able)} times. ' + _choices(able))
    return able[0]


def _choices(some: list) -> str:
    return 'Say which: ' + '; '.join(f'{s.name} ({s.where})' for s in some[:4]) + ('; and more' if len(some) > 4 else '')


def _listed(there: list) -> str:
    names = list(dict.fromkeys(s.name for s in there))
    return 'It has ' + ', '.join(names[:40]) + (' and more' if len(names) > 40 else '')


def put_on(dims: list, marks: dict) -> tuple:
    """(``dims`` with the tolerances of ``marks``, from key to ``Tolerance``, printed behind their sizes, the keys that
    were found). The dimensions given are left as they are."""
    out, done = [], set()
    for dim in dims:
        lines, moved = list(dim.lines), {}
        changed = dim
        for n, mark, line, start, end in _slots(dim):
            held = marks.get(key_of(dim, n))
            if held is None or key_of(dim, n) in done:
                continue
            done.add(key_of(dim, n))
            text = held.text + ('°' if mark == '°' else '')
            fine = replace(n, text=exact(n.value, held.high - held.low if held.low is not None else 0))
            if dim.kind in ('callout', 'note'):
                shift = moved.get(line, 0)
                old = lines[line][start + shift:end + shift]
                new = f'{old.replace(n.text, fine.text)} {text}'
                lines[line] = lines[line][:start + shift] + new + lines[line][end + shift:]
                moved[line] = shift + len(new) - len(old)
                changed = replace(changed, lines=tuple(lines), numbers=[fine if m is n else m for m in changed.numbers])
            else:
                changed = replace(dim, numbers=[fine, *dim.numbers[1:]], tolerance=held.text)
        out.append(changed)
    return out, done


def outstanding(marks: dict, done: set, names: dict) -> str:
    lost = [names[k] for k in marks if k not in done]
    kept = [names[k] for k in marks if k in done]
    return (f'{" and ".join(lost)} cannot have a tolerance of its own next to {", ".join(kept)}, because it follows from other '
            'sizes. Take one of them away' if kept else f'{" and ".join(lost)} cannot be shown with a tolerance. Give it as a note')


