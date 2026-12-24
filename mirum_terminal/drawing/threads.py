"""Threads that the person asked for. No shape shows one, so a drawing has them only when they are given."""
from __future__ import annotations

import re
from dataclasses import dataclass

# Coarse pitches of the common metric sizes, for "M6" without a pitch.
COARSE = {1.6: .35, 2: .4, 2.5: .45, 3: .5, 4: .7, 5: .8, 6: 1, 8: 1.25, 10: 1.5, 12: 1.75, 14: 2, 16: 2, 18: 2.5, 20: 2.5,
          22: 2.5, 24: 3, 27: 3, 30: 3.5, 33: 3.5, 36: 4}
_METRIC = re.compile(r'M(\d{1,2}(?:\.\d)?)(?:\s*[xX×]\s*(\d(?:\.\d{1,2})?))?')
_INCH = re.compile(r'(?:#(\d{1,2})|(\d)/(\d{1,2})|1)-(\d{1,2})(?: ?(UNC|UNF|UNEF|UNS|UN))?', re.I)
_DEEP = re.compile(r'\s+(?:deep|depth)\s+(\d+(?:\.\d+)?)(?:\s*mm)?$', re.I)


class ThreadError(ValueError):
    pass


@dataclass(frozen=True)
class Thread:
    hole: float  # diameter of the holes it goes in
    name: str
    major: float
    pitch: float
    deep: float = 0.0  # 0: through, or as deep as the shop can cut it

    @property
    def text(self) -> str:
        return self.name + (f' ↧ {self.deep:g}' if self.deep else '')

    def check(self) -> None:
        """A thread is cut into a hole of about its major diameter less its pitch. Any other hole is a mistake."""
        low, high = self.major - 1.1 * self.pitch, self.major - 0.85 * self.pitch
        if not low <= self.hole <= high:
            raise ThreadError(f'{self.name} is cut into a hole of about Ø{self.major - self.pitch:.2f} mm, not Ø{self.hole:g}. '
                              'Change the hole in the part, or the thread')


def parse(text: str) -> Thread:
    """``"5=M6x1"`` or ``"5=M6x1 deep 12"``: the diameter of the holes in mm, and the thread that goes in them."""
    hole, eq, name = text.partition('=')
    name = ' '.join(name.split())
    try:
        size = float(hole.strip().lstrip('Øø').removesuffix('mm'))
    except ValueError:
        size = 0.0
    deep = _DEEP.search(name)
    name = name[:deep.start()] if deep else name
    metric, inch = _METRIC.fullmatch(name), _INCH.fullmatch(name)
    if not eq or not 0 < size < 1000 or not (metric or inch):
        raise ThreadError(f'Write a thread as hole=thread, like 5=M6x1 or "5=M6x1 deep 12" or 5.1=1/4-20, not "{text[:60]}"')
    if metric:
        major = float(metric[1])
        pitch = float(metric[2]) if metric[2] else COARSE.get(major)
        if not pitch:
            raise ThreadError(f'Say the pitch of {name}, like {name}x1')
        name = f'M{major:g}×{pitch:g}'
    else:
        number, top, bottom, per_inch, series = inch.groups()
        if number is None and bottom == '0' or per_inch in ('0', '00'):
            raise ThreadError(f'"{name}" is not a thread')
        major = 25.4 * (0.06 + 0.013 * int(number) if number else int(top) / int(bottom) if top else 1.0)
        pitch, name = 25.4 / int(per_inch), name.upper()
    thread = Thread(size, name, major, pitch, float(deep[1]) if deep else 0.0)
    thread.check()
    return thread
