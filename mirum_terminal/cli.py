"""The ``mirum`` command: a menu when run alone, and one command per job for scripts."""
from __future__ import annotations

import argparse
import contextlib
import os
import sys
import threading
import webbrowser
from collections import Counter
from dataclasses import replace
from itertools import count
from pathlib import Path

from . import __version__, assembly, build, reverie, shapes, update
from .chips import is_chip
from .electrical import device, finish
from .shapes import Shape, Size, SizeError, plain
from .signin import MESSAGES, NOTICE, USAGE_URL, Account, SignInError, Store, http_client, sign_in, sign_out

EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2


class Screen:
    """Plain lines, with colour only on a real terminal."""

    def __init__(self, out=None):
        self.out = out or sys.stdout
        self.color = self.out.isatty() and not os.environ.get('NO_COLOR')
        if self.color and os.name == 'nt':
            os.system('')  # turns on colour codes in the older Windows console
        self._open_line = 0

    def _paint(self, text: str, code: str) -> str:
        return f'\x1b[{code}m{text}\x1b[0m' if self.color else text

    def bold(self, text):
        return self._paint(text, '1')

    def dim(self, text):
        return self._paint(text, '2')

    def good(self, text):
        return self._paint(text, '32')

    def bad(self, text):
        return self._paint(text, '31')

    def line(self, text: str = '') -> None:
        self.settle()
        print(text, file=self.out, flush=True)

    def progress(self, text: str) -> None:
        """One line that rewrites itself on a terminal, ordinary lines in a file."""
        if not self.color:
            return self.line(f'  {text}')
        text = text[:100]
        self.out.write(f'\r  {self.dim(text)}{" " * max(0, self._open_line - len(text))}')
        self.out.flush()
        self._open_line = len(text)

    def settle(self) -> None:
        if self._open_line:
            self.out.write('\n')
            self._open_line = 0

    def ask(self, prompt: str, *, fresh: bool = False) -> str:
        """What the person types. ``fresh`` drops lines that were pasted before this question was shown."""
        self.settle()
        if fresh and sys.stdin.isatty():
            _drop_typed_ahead()
        try:
            return input(prompt).strip()
        except EOFError:
            return 'q'


def _drop_typed_ahead() -> None:
    if os.name == 'nt':
        import msvcrt
        while msvcrt.kbhit():
            msvcrt.getwch()
    else:
        import termios
        with contextlib.suppress(termios.error, OSError):
            termios.tcflush(sys.stdin, termios.TCIFLUSH)


# ------------------------------------------------------------------ building

def _show(value) -> str:
    return f'{value:g}' if isinstance(value, float) else str(value)


def show_sizes(screen: Screen, shape: Shape, values: dict) -> None:
    current = {**shape.defaults(), **values}
    width = max((len(s.label) for s in shape.sizes), default=0)
    for n, s in enumerate(shape.sizes, 1):
        choices = f'  ({" / ".join(map(str, s.choices))})' if s.choices else ''
        text = f'  {n:>2}  {s.label:<{width}}  {_show(current[s.key])} {s.unit}'.rstrip() + choices
        screen.line(screen.bold(text) if current[s.key] != s.default else text)


def make(screen: Screen, shape: Shape, values: dict, *, root: Path | None, view: bool, notes=(), wanted=None,
         told=(), given: dict | None = None, asks: bool = False, strict: bool = False, wires=None) -> bool:
    """Builds, reports and opens the 3D view. True when every check passed. Raises ``SizeError`` or ``BuildError``.
    ``wanted`` is what an added file says the part must measure (``files.Brief.checks``), and
    ``told`` the notes that were on the screen a moment ago. ``given`` is for the drawing, and ``asks`` offers to add
    what it lacks. ``strict`` refuses an assembly with parts that overlap, or a circuit board that does not fit in it, instead of saving it with a failed
    check. ``wires`` says where the wires of its circuit boards go (``describe.Drafted.wires``)."""
    spec = shape.spec(values)
    screen.line(f'\nMaking {shape.title}. This takes {shape.minutes}. Press Ctrl+C to stop.')
    current = {**shape.defaults(), **values}
    job = {'title': shape.title, 'notes': [*notes, *shape.notes]}
    if wanted:
        job['wanted'] = wanted
    if strict:
        job['strict'] = True
    if wires:
        job['wires'] = list(wires)
    if isinstance(spec, (bytes, assembly.Model)):
        design = {'source': spec.decode('utf-8')} if isinstance(spec, bytes) else {'model': spec.record()}
        job.update(design, name=shape.id, shape=shape.id,
                   sizes=[[s.label, f'{_show(current[s.key])} {s.unit}'.strip()] for s in shape.sizes])
    else:
        job.update(shape=shape.id, values=values)
    folder, result = build.run(job, name=shape.id, timeout_s=shape.timeout_s, root=root, say=screen.progress,
                               given=given)
    failed = tell(screen, folder, result, told)
    if view and any(name == 'view.html' for name, _ in result['files']):
        open_view(screen, folder)
    if result.get('draw'):
        finish_drawing(screen, folder, folder / result['draw'], result['draw_title'], given or {}, asks, result.get('sizes', ()), result.get('parts'))
    if isinstance(spec, assembly.Model) or isinstance(spec, bytes) and not reverie.has_components(spec):
        screen.line(screen.dim(f'  mirum edit "{folder}"  to change its {"parts" if isinstance(spec, assembly.Model) else "steps"}{", or e in the menu" if asks else ""}'))
    return not failed


def tell(screen: Screen, folder: Path, result: dict, told=()) -> list:
    """Says what came out of a build and where it is. The checks that failed."""
    screen.line()
    failed = [c for c in result['checks'] if not c['passed']]
    for c in result['checks']:
        screen.line(f'  {screen.good("ok") if c["passed"] else screen.bad("no")}  {c["name"]}')
    screen.line()
    for name, value in result['facts']:
        screen.line(f'  {name}: {value}')
    for note in result['notes']:
        if note not in told:
            screen.line(f'  {note}')
    if failed:
        screen.line(screen.bad(f'\n{len(failed)} of {len(result["checks"])} checks did not pass. '
                               'The files are there so you can look, but the part is not what was asked for.'))
    screen.line(f'\n{screen.bold("Saved in")} {folder}')
    for name, what in result['files']:
        screen.line(f'  {name}  {screen.dim(what)}')
    return failed


# ------------------------------------------------------------------ the 2D drawing

ASKED = (('material', 'Material (like 6061-T6 aluminum)'), ('tolerance', 'General tolerance (like ±0.1 mm)'),
         ('finish', 'Finish (like as machined, or black anodize)'),
         ('threads', 'Threads, as hole=thread (like 5=M6x1 for the 5 mm holes; put a comma between two)'))


def finish_drawing(screen: Screen, folder: Path, step: Path, title: str, given: dict, asks: bool, sizes=(), parts=None) -> None:
    """Says what the drawing leaves open, and takes it from the person when there is one to ask. ``parts``: of an assembly."""
    if parts is not None:
        return _finish_whole(screen, folder, step, title, given, asks, parts)
    missing = [name for name in ('material', 'tolerance', 'finish') if not given.get(name)]
    if missing:
        screen.line(f'\nThe drawing says NOT GIVEN for {_and(missing)}. A shop will ask, and only you can say.')
    if not asks:
        if missing:
            screen.line(screen.dim(f'  mirum drawing "{folder}" --material ... --tolerance ... --finish ... --thread 5=M6x1 '
                                   '--fit 20=H7'))
        return
    more = 'them, or threads and fits,' if missing else 'threads and fits'
    if screen.ask(f'Enter to finish, or d to add {more} to the drawing: ').lower() != 'd':
        return
    said = dict(given)
    for key, question in ASKED:
        while key not in said or not said[key]:
            reply = screen.ask(f'  {question}, or Enter to leave it out: ')
            if not reply:
                break
            try:
                said = given_checked({**said, key: [t.strip() for t in reply.split(',')] if key == 'threads' else reply})
            except SizeError as exc:
                screen.line(screen.bad(f'  {exc}'))
    said = _ask_fits(screen, said, sizes)
    while said != given:
        try:
            redraw(screen, step, title, said, into=folder)
            return
        except build.BuildError as exc:  # what was typed before it is not lost
            screen.line(screen.bad(f'  {exc}'))
            if not said.get('fits'):
                return
            screen.line('  Give the tolerances of single sizes again.')
            said = _ask_fits(screen, {**said, 'fits': []}, sizes)


def _finish_whole(screen: Screen, folder: Path, design: Path, title: str, given: dict, asks: bool, parts: list) -> None:
    """The same for an assembly, where every part has its own material."""
    bare = [p for p in parts if not p['material'] and not p['board']]
    missing = [f'the material of {len(bare)} part{"s" * (len(bare) > 1)}'] * bool(bare) + [f'the {k}' for k in ('tolerance', 'finish') if not given.get(k)]
    if missing:
        screen.line(f'\nThe drawing says NOT GIVEN for {_and(missing)}. A shop will ask, and only you can say.')
    if not missing:
        return
    if not asks:
        how = f' --material ... --material "{bare[0]["name"]}=..."' if bare else ''
        how += ''.join(f' --{k} ...' for k in ('tolerance', 'finish') if not given.get(k))
        screen.line(screen.dim(f'  mirum drawing "{folder}"{how}'))
        return
    if screen.ask('Enter to finish, or d to add them to the drawing: ').lower() != 'd':
        return
    said, last = {**given, 'own': list(given.get('own', ()))}, ''
    for p in bare:
        while reply := screen.ask(f'  Material of {p["number"]} {p["name"]}{", or = for the same as before" if last else " (like 6061-T6 aluminum)"}, or Enter to leave it out: '):
            text = last if reply == '=' else reply
            try:
                given_checked({**build.GIVEN, 'material': text})
            except SizeError as exc:
                screen.line(screen.bad(f'  {exc}'))
                continue
            if text:
                said['own'].append(['material', str(p['number']), text])
                last = text
                break
    for key, question in ASKED[1:3]:
        while not said.get(key) and (reply := screen.ask(f'  {question}, or Enter to leave it out: ')):
            try:
                said = given_checked({**said, key: reply})
            except SizeError as exc:
                screen.line(screen.bad(f'  {exc}'))
    if said != {**given, 'own': list(given.get('own', ()))}:
        try:
            redraw(screen, design, title, said, into=folder)
        except build.BuildError as exc:
            screen.line(screen.bad(f'  {exc}'))


def _ask_fits(screen: Screen, said: dict, sizes) -> dict:
    """``said`` with tolerances for single sizes, picked from the list of those on the drawing."""
    from .drawing.fits import FitError, check, parse, tolerance
    if not sizes or screen.ask('  Does a single size need its own tolerance, like a hole for a bearing? '
                               'y to pick it, or Enter to leave it out: ').lower() not in ('y', 'yes'):
        return said
    for n, s in enumerate(sizes, 1):
        screen.line(f'  {n:>3}  {s["name"]:<8} {screen.dim(s["where"])}')
    held = {f.partition('=')[0]: f for f in said.get('fits', ())}
    while reply := screen.ask('  A number from the list and the tolerance (like "3 H7", "3 ±0.05" or "3 +0.02/0"), '
                              'or Enter to finish: '):
        number, _, rest = reply.partition(' ')
        try:
            if not number.isdecimal() or not 1 <= int(number) <= len(sizes):
                raise FitError(f'Type a number from 1 to {len(sizes)}, a space and the tolerance')
            size, wanted = sizes[int(number) - 1], tolerance(rest)
            check(size['name'], size['mark'], size['value'], size['takes'], wanted)
            held[size['name']] = f'{size["name"]}={wanted.text}'
            parse(held[size['name']])
            screen.line(f'  {screen.good(size["name"] + " " + wanted.text)}  {size["where"]}')
        except FitError as exc:
            screen.line(screen.bad(f'  {exc}'))
    return {**said, 'fits': list(held.values())}


def _and(names: list) -> str:
    return ' and '.join([', '.join(names[:-1]), names[-1]] if len(names) > 1 else names)


def given_checked(given: dict) -> dict:
    """``given`` when a drawing can carry it, or ``SizeError``."""
    from .drawing import CannotDraw, Given
    from .drawing import fits
    from .drawing.threads import ThreadError, parse
    try:
        Given(given.get('material', ''), given.get('finish', ''), given.get('tolerance', ''),
              tuple(parse(t) for t in given.get('threads', ())), tuple(given.get('notes', ())),
              tuple(fits.parse(t) for t in given.get('fits', ())))
        for what, _, text in given.get('own', ()):
            Given(**{what: text})
    except (CannotDraw, ThreadError, fits.FitError) as exc:
        raise SizeError(str(exc)) from None
    return given


def redraw(screen: Screen, step: Path, title: str, given: dict, *, into: Path | None = None, root: Path | None = None,
           sizes: bool = False) -> tuple[Path, dict]:
    folder, result = build.draw(step, title=title, given=given, into=into, root=root, say=screen.progress)
    for note in [*result['notes'], *result.get('fitted', ())]:
        screen.line(f'  {note}')
    if sizes:
        screen.line('\nThe sizes on the drawing, as --fit takes them:')
        for s in result.get('sizes', ()):
            screen.line(f'  {s["name"]:<8} {screen.dim(s["where"])}')
    screen.line(f'\n{screen.bold("Saved in")} {folder}')
    for name, what in result['files']:
        screen.line(f'  {name}  {screen.dim(what)}')
    return folder, result


def _assembly_in(path: Path) -> Path | None:
    """The design of the assembly that Mirum made in this folder, or of which this is the STEP file or the design."""
    folder = path if path.is_dir() else path.parent
    if not assembly.parts_in(folder) or path != folder and path.suffix.lower() not in ('.step', '.stp', '.mir'):
        return None
    found = [p for p in (sorted(folder.glob('*.mir')) if path == folder else [path.with_suffix('.mir')]) if p.is_file() and p.with_suffix('.step').is_file()]
    return found[0] if len(found) == 1 and assembly.is_assembly(found[0].read_bytes()) else None


def draw_file(screen: Screen, path: Path, given: dict, *, title: str | None, root: Path | None, sizes: bool = False) -> None:
    """``mirum drawing``: of a part or an assembly Mirum made, in its own folder, or of any STEP file, in a new one."""
    from . import preview
    path = path.expanduser().resolve()
    into = path if path.is_dir() else None
    if design := _assembly_in(path):
        page = design.parent / 'view.html'
        title = title or page.is_file() and (preview.read_view(page) or {}).get('title') or assembly.label(design.stem.replace('-', '_'))
        if sizes:
            raise SizeError(f'The sizes that --fit takes are those of one part. Add the file of one in {design.parent / assembly.PARTS}')
        _, result = redraw(screen, design, title, given, into=None if root else design.parent, root=root)
        return finish_drawing(screen, design.parent, design, title, given, asks=False, parts=result['parts'])
    if into:
        if found := assembly.parts_in(into):
            raise SizeError(f'{into} holds an assembly, but not everything that Mirum made with it, so only its parts can be drawn. Choose one of: ' + ', '.join(found))
        found = sorted(p for p in into.iterdir() if p.suffix.lower() in ('.step', '.stp'))
        found = [p for p in found if p.name == 'tray.step'] or found  # the one part of an equipment bay that is machined
        if len(found) != 1:
            raise SizeError(f'There are {len(found)} STEP files in {into}. Give the file itself' if found else
                            f'There is no STEP file in {into}, and a drawing needs one')
        path = found[0]
        page = into / 'view.html'
        title = title or path.name == 'tray.step' and 'Equipment bay tray' or (page.is_file() and (preview.read_view(page) or {}).get('title')) or None
    if not path.is_file() or path.suffix.lower() not in ('.step', '.stp'):
        raise SizeError(f'{path} is not a STEP file. A drawing needs exact edges, which a mesh does not have')
    title = title or path.stem.replace('-', ' ').replace('_', ' ').capitalize()
    folder, _ = redraw(screen, path, title, given, into=into, root=root, sizes=sizes)
    if into:
        finish_drawing(screen, folder, path, title, given, asks=False)


def solidworks_file(screen: Screen, path: Path, *, root: Path | None, cores: int | None = None) -> None:
    """``mirum solidworks``: the script for a part Mirum made from a Reverie design, in its own folder, or of a design file. For an engine that Mirum saved, a folder that makes all of it."""
    from . import engines, solidworks
    path = path.expanduser().resolve()
    if engines.is_engine(path):
        folder, macro, made = engines.solidworks(path, root=root, cores=cores, say=screen.progress)
        screen.settle()
        screen.line(f'\n  {len(made.parts)} parts in {sum(count for count, _, _ in made.parts.values()):,} steps, and {made.pieces():,} pieces to put together')
        for part, lines in made.left_out.items():
            for line in lines:
                screen.line(f'  {part}: {screen.dim(line)}')
        screen.line(f'\n{screen.bold("Saved in")} {folder}')
        screen.line(f'In {solidworks.OLDEST} or newer, close all files, open Tools > Macro > Run and choose {macro.name}. Keep the folder steps beside it. If SolidWorks stops, run it again: it goes on where it was.')
        return
    if path.is_dir():
        found = sorted(path.glob('*.mir'))
        if len(found) != 1:
            raise SizeError(f'There are {len(found)} design files (.mir) in {path}. Give the file itself' if found else
                            f'There is no design file (.mir) in {path}. Only parts made from a Reverie design have steps')
        path = found[0]
    shape = reverie.from_file(path, screen.progress)
    if isinstance(shape.spec({}), assembly.Model):
        raise SizeError(f'{path.name} is an assembly. SolidWorks opens its .step file as one, with every part in place. To get one '
                        f'part with its steps, run "mirum solidworks" with a design in {path.parent / assembly.PARTS}')
    file, made = build.script(shape.spec({}), name=shape.id, into=root or path.parent, say=screen.progress)
    for line in made['left_out']:
        screen.line(screen.bad(f'  {line}'))
    for line in made['tips']:
        screen.line(f'  {line}')
    screen.line(f'\n{screen.bold("Saved")} {file}')
    screen.line(f'In {solidworks.OLDEST} or newer, open Tools > Macro > Run and choose it.')


def open_view(screen: Screen, folder: Path) -> None:
    page = folder / 'view.html'
    if (folder / 'board.html').is_file():
        page = folder / 'board.html'
    elif (folder / 'chip.html').is_file():
        page = folder / 'chip.html'
    elif (folder / 'engine.html').is_file():
        page = folder / 'engine.html'
    elif not page.is_file() and (folder / 'circuit.html').is_file():
        page = folder / 'circuit.html'
    if not page.is_file():
        raise SizeError(f'There is no 3D view in {folder}')
    if not webbrowser.open(page.as_uri()):
        screen.line(f'Open {page} in a browser to see it{" in 3D" if page.name == "view.html" else ""}.')


# ------------------------------------------------------------------ the steps

def edit_steps(screen: Screen, what: str | None, *, root: Path | None = None, given: dict | None = None, view: bool = True) -> None:
    """Opens a part's steps in the browser, until the person is finished with them."""
    from . import editor
    root = (root or build.default_root()).expanduser().resolve()
    if what is None and (what := _pick_part(screen, editor.recent(root))) is None:
        return
    session = editor.Session(editor.open_design(what, root), root, given)
    with editor.serving(session, lambda folder: open_view(screen, folder)) as page:
        screen.line(f'\n{screen.bold(session.opened.title)} is open in your browser. Leave this window open while you change it.')
        if not view or not webbrowser.open(page.address):
            screen.line(f'Open this address in a browser on this computer: {page.address}')
        try:
            if sys.stdin.isatty():
                screen.ask('Press Enter here when you are finished: ')
                if session.unsaved and screen.ask('Your changes are not saved. s to save them, or Enter to drop them: ').lower() == 's':
                    screen.progress('Saving')
                    saved = session.save()
                    screen.line(screen.bad(saved['refused']) if 'refused' in saved else '')
                elif session.unsaved:
                    session.saved = session.source  # dropped, as asked
            else:
                threading.Event().wait()
        finally:
            if session.folder:
                screen.line(f'{screen.bold("Saved in")} {session.folder}')
            if session.unsaved:  # stopped, or it could not be saved: the work is not lost
                screen.line(f'Your changes were not saved. The design is kept in {_keep_unsaved(session, root)}')


def _keep_unsaved(session, root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for n in count(1):
        kept = root / f'{session.opened.name}-unsaved{f"-{n}" if n > 1 else ""}.mir'
        with contextlib.suppress(FileExistsError), open(kept, 'xb') as handle:  # never over earlier work or through a link
            handle.write(session.kept)
            return kept


def _pick_part(screen: Screen, folders: list) -> str | None:
    if not folders:
        raise SizeError('You have no parts with steps yet. Make one, or try "mirum edit motor-housing"')
    if not sys.stdin.isatty():
        raise SizeError('Say which part: a folder that Mirum made, a .mir file or a ready-made shape')
    screen.line()
    for n, folder in enumerate(folders, 1):
        screen.line(f'  {n}  {folder.name}')
    while reply := screen.ask('\nWhich part? Type its number, or Enter to go back: '):
        if reply.lower() in ('b', 'q'):
            break
        if reply.isdecimal() and 1 <= int(reply) <= len(folders):
            return str(folders[int(reply) - 1])
        screen.line(screen.bad(f'  Type a number from 1 to {len(folders)}'))
    return None


# ------------------------------------------------------------------ ChatGPT

def login(screen: Screen, store: Store, *, other_account: bool = False) -> None:
    screen.line(NOTICE)
    screen.line('\nContinue with ChatGPT in your browser. Waiting for you there...')
    with http_client() as http:
        account = sign_in(store, http, other_account=other_account, say=screen.line)
    from chatgpt_connection.provider import PLAN_SCOPE
    screen.line(screen.good(f'Signed in{f" as {account.email}" if account.email else ""}.'))
    if PLAN_SCOPE not in account.scopes:
        screen.line(MESSAGES['plan_disabled'])


def status_text(store: Store) -> str:
    held = store.load()
    if held is None or held.reauth_required:
        return 'ChatGPT: not signed in'
    return f'ChatGPT: {held.email or "signed in"}'


def pick_model(screen: Screen, store: Store, account: Account, wanted: str | None) -> str:
    offered = account.models()
    if not offered:
        raise SignInError('model_unavailable')
    if wanted is not None and wanted not in offered:
        raise SignInError('model_unavailable')
    saved = store.setting('model')
    model = wanted or (saved if saved in offered else next(iter(offered)))
    screen.line(f'Using your ChatGPT plan with {offered[model]}. Manage usage: {USAGE_URL}')
    return model


# ------------------------------------------------------------------ added files

def _roles(screen: Screen, opened, own: str, given, sure: bool) -> list | None:
    """What each file is for. It has no silent default when there is a description too: a wrong guess changes the part."""
    if given:
        if len(given) not in (1, len(opened)):
            raise SizeError('Give --as once, or once for each file in order')
        return list(given) * (1 if len(given) == len(opened) else len(opened))
    if not own:
        return ['make'] * len(opened)
    if sure:
        raise SizeError('Say what the file is for: --as make (make this part), --as change (change it as described) '
                        'or --as fit (the new part has to fit it)')
    out = []
    for one in opened:
        screen.line(f'\nWhat is {screen.bold(one.name)} for?')
        screen.line('  1  It shows the part to make')
        screen.line('  2  Start from it, and change it as I described')
        screen.line('  3  The new part has to fit it')
        while (reply := screen.ask('Type 1, 2 or 3 (Enter for 1, b to go back): ').lower()) not in ('', '1', '2', '3'):
            if reply in ('b', 'q'):
                return None
        out.append({'2': 'change', '3': 'fit'}.get(reply, 'make'))
    return out


def _unit(screen: Screen, question: str, choices) -> str | None:
    """The unit, or None when the person does not know it."""
    while True:
        reply = screen.ask(f'\n{question} ({", ".join(choices)}, or Enter if you do not know): ').lower()
        if reply in ('', 'q'):
            return None
        if reply in choices:
            return reply


def _clock(seconds: float) -> str:
    return f'{int(seconds) // 60}:{int(seconds) % 60:02}'


def _about(screen: Screen, file) -> None:
    """What Mirum itself found in a file, before any size that ChatGPT read."""
    r = file.read.reference
    screen.line(f'\n{screen.bold(file.name)}  {screen.dim(file.read.opened.label)}')
    if file.read.times:
        at = ', '.join(dict.fromkeys(_clock(t) for t in file.read.times))
        screen.line(f'  ChatGPT gets {len(file.read.times)} still picture{"s" * (len(file.read.times) > 1)} from it, '
                    f'taken at {at}. The sound is not used.')
    if r.measured is not None:
        m = r.measured
        size = ' x '.join(f'{x:,.6g}' for x in m['extents_mm'])
        counts = Counter(f'{h["diameter_mm"]:.5g}' for h in m.get('holes', ()))
        holes = ''.join(f', {n} round hole{"s" * (n > 1)} of {d} mm' for d, n in sorted(counts.items(), key=lambda c: float(c[0])))
        screen.line(f'  Measured {size} mm{holes}' if r.units else
                    f'  {size} in a unit the file does not name, so its sizes are only a guide')
        if not m['closed']:
            screen.line('  Its surface is not closed, so its volume is not known')
    elif r.page_count > len(r.pages):
        screen.line(f'  Only the first {len(r.pages)} of {r.page_count} pages are used')


def _sizes(screen: Screen, file, sure: bool) -> set | None:
    """Shows the sizes ChatGPT read, for the person to compare with the file. The ids they confirmed, None to go back."""
    from reference_inputs.reading import ENVELOPE_KINDS
    while True:
        rows = file.reading().dimensions
        if not rows:
            screen.line('  No sizes could be read in it')
            return set()
        screen.line('  Sizes ChatGPT read in it:')
        for n, d in enumerate(rows, 1):
            size = f'{d.count} x ' if d.count else ''
            size += f'{d.value:g} {d.unit if d.unit != "unknown" else "(unit not known)"}'
            source = f'printed "{d.printed_text}"' if d.basis == 'read' and d.printed_text else ''
            source += ', and in the text of the file' if source and d.confirmed else ''
            source = source or (d.why if d.confirmed else f'a guess: {d.why}')
            label = d.label if len(d.label) <= 48 else d.label[:45].rsplit(' ', 1)[0] + ' ...'
            kind = d.kind.replace('_', ' ')  # what may become a fixed size, so it is shown when the label says it another way
            if d.kind in ENVELOPE_KINDS | {'hole_diameter'} and not all(w in label.lower() for w in kind.split()):
                label += f' ({kind})'
            screen.line(f'  {n:>2}  {size:<12}  {label}  {screen.dim(source)}')
        unchecked = {d.id for d in rows if d.basis == 'read' and not d.confirmed}
        if sure:
            return set()
        enter = 'Enter if the printed sizes are right' if unchecked else 'Enter to go on'
        skip = ', s if you cannot check them' if unchecked else ''
        lead = f'Compare them with the file. {enter}, a number to correct one (like "2 45")'
        if not any(d.basis == 'read' for d in rows):
            lead = f'These are guesses. {enter}, or give a size you know (like "2 45")'
        reply = screen.ask(f'\n{lead}{skip}, b to go back: ', fresh=True)  # Enter confirms, so a pasted empty line must not
        if reply.lower() in ('b', 'q'):
            return None
        if not reply or reply.lower() == 's':
            return set() if reply else unchecked
        number, _, new = reply.partition(' ')
        if not number.isdecimal() or not 1 <= int(number) <= len(rows):
            screen.line(screen.bad(f'  Type a number from 1 to {len(rows)}, or just Enter'))
            continue
        d = rows[int(number) - 1]
        unit = d.unit if d.unit != 'unknown' else 'mm'
        new = new.strip() or screen.ask(f'  {d.label} ({unit}): ')
        try:
            value = Size(d.id, d.label, unit, 0.0).parse(new) if new else 0
            if not 0 < value < 1e7:
                raise SizeError(f'{d.label}: use a number above 0')
            file.corrected[d.id] = value
        except SizeError as exc:
            screen.line(screen.bad(f'  {exc}'))


def read_files(screen: Screen, ask, paths, own: str, *, roles, units: str | None, sure: bool):
    """(what the files say, [(question, answer)] for what the person added), or None to go back. ``ask`` is one ChatGPT request."""
    from . import files, reader
    opened = [reader.open_file(p) for p in paths]
    chosen = _roles(screen, opened, own, roles, sure)
    if chosen is None:
        return None
    brief, said = files.Brief([]), []
    for index, (one, role) in enumerate(zip(opened, chosen), 1):
        unit = units
        if one.unitless and unit is None and not sure:
            unit = _unit(screen, f'{one.name} does not say its unit. What is it in?', files.UNITS)
        screen.progress(f'Reading {one.name}')
        file = files.File(index, reader.read(one, unit, say=screen.progress), files.ROLES[role])
        if not one.is_3d:
            screen.progress(f'ChatGPT is reading {one.name}')
            file.raw = files.transcribe(ask, file.read)
        _about(screen, file)
        brief.files.append(file)
        if one.is_3d:
            continue
        if any(d.unit == 'unknown' for d in file.reading().dimensions):
            file.units = units or (None if sure else _unit(
                screen, f'{one.name} does not say its unit. What are its sizes in?', ('mm', 'in')))
        checked = _sizes(screen, file, sure)
        if checked is None:
            return None
        brief.checked |= checked
        if not sure and role != 'fit' and not file.reading().dimensions and not any(c.isdigit() for c in own):
            length = screen.ask('\nHow long is the part, in mm? (Enter to let ChatGPT guess): ')
            if length and length.lower() != 'q':
                said.append(('', f'The part is {length} mm long.' if length.replace('.', '').isdecimal() else length))
    merged = brief.context().merge(None, brief.checked)
    for conflict in merged.conflicts:
        screen.line(f'  {conflict}')
    for question in merged.questions:
        if question.startswith('Which ') and not sure:  # two files disagree; worded by Mirum, not by a file
            answer = screen.ask(f'\n{question}\n> ')
            if answer and answer.lower() != 'q':
                said.append((question, answer))
    return brief, said


def _standing(shape, places):
    """An assembly with its joints somewhere else."""
    from . import assembly, placing
    from .steps import EditError
    if not places:
        return shape

    def make_(values):
        model = shape.make_spec(values)
        if not isinstance(model, assembly.Model):
            raise SizeError('--at is for an assembly with a hinge or a slide')
        have = {j['name'] for j in placing.Placing(model, model.root).record()['joints']}
        for text in places:
            name, equals, where = text.partition('=')
            if not equals or name.strip() not in have:
                raise SizeError(f'--at takes {" or ".join(f"{n}=NUMBER" for n in sorted(have))}' if have else 'This assembly has no hinge or slide, so leave out --at')
            try:
                model = placing.change(model, model.root, {'do': 'joint', 'name': name.strip(), 'field': 'at', 'text': where.strip(), 'own': True}).model
            except EditError as exc:
                raise SizeError(f'{name.strip()}: {exc}') from None
        return model
    make_(shape.defaults())  # said now, before anything is built
    return replace(shape, make_spec=make_)


def describe(screen: Screen, store: Store, said, *, model: str | None, sure: bool, root: Path | None,
             view: bool, roles=(), units: str | None = None, given: dict | None = None) -> bool:
    """True when a part was made and every check passed. ``said`` is the typed line, or the words of the command; the
    paths of files in it are read and left out of what ChatGPT gets."""
    from . import attach
    from . import describe as words
    text, paths = attach.find([said] if isinstance(said, str) else said)
    if (roles or units) and not paths:
        raise SizeError('--as and --units are about a file. Put the path of one in the description.')
    with http_client() as http:
        account = Account(store, http)
        chosen = pick_model(screen, store, account, model)
        brief, about, pictures, bought = None, '', (), {}

        def ask(prompt, instructions, images=()):
            return account.ask(chosen, prompt, instructions, *([images] if images else []))

        def draw(prompt, instructions):
            return ask(prompt, instructions, pictures)
        own = attach.own_words(text)  # only what the person wrote: a question can hold words from a file
        if paths:
            found = read_files(screen, ask, paths, own, roles=roles, units=units, sure=sure)
            if found is None:
                return False
            brief, added = found
            if not own:
                text = f'Make the part shown in {text}.'
            text = '\n'.join([text, *(f'{question} {answer}'.strip() for question, answer in added)])
            own = '\n'.join([own, *(answer for _, answer in added)])
            bought = brief.bought(screen.progress)
            about, pictures = brief.text() + words.bought_text(list(bought)), brief.pictures()
        screen.progress('ChatGPT is working it out')
        questions = 0
        while True:
            try:
                drafted = words.draft(draw, text, files=about, bought=bought, say=screen.progress)
                break
            except words.Question as question:
                questions += 1
                if sure or questions > words.MAX_QUESTIONS:
                    raise SizeError(f'ChatGPT asks: {question} Add the answer to your description.') from None
                answer = screen.ask(f'\nChatGPT asks: {question}\n> ')
                if answer.lower() in ('', 'q'):
                    return False
                text, own = f'{text}\n{question} {answer}', f'{own}\n{answer}'
            except words.CannotDescribe as reason:
                raise SizeError(f'ChatGPT could not model this: {reason}') from None
        while True:
            if drafted.board:
                return _described_board(screen, words, draw, text, drafted, sure=sure, root=root, view=view, files=about, said=_said(brief, text), given=given)
            shape, values = drafted.shape, dict(drafted.values)
            screen.line(f'\n{screen.bold(shape.title)}')
            told = [f'Assumed: {a}' for a in drafted.assumed]
            changed = brief.changed(drafted.changed, own) if brief else {}
            for d in brief.required() if changed else ():
                if d.id in changed:
                    told.append(f'Not from the file: {d.label} {d.value_mm:g} mm, because you wrote "{changed[d.id]}"')
            told += [f'{assembly.label(n)} is {f.name}, placed as it is' for f in (brief.files if brief else ()) if drafted.model and (n := f'bought_{f.index}') in drafted.model.sources]
            told += _boards_in(screen, drafted.model, drafted.wires) if drafted.model else []
            for line in told:
                screen.line(f'  {line}')
            if not sure:
                edited = edit_sizes(screen, shape, values)
                if edited is None:
                    return False
                values = edited
            notes = [f'ChatGPT wrote this design from: "{_said(brief, text)}"', *told,
                     'Mirum checked the solid, not whether it is what you meant. Look at it before you use it.']
            resized = values != dict(drafted.values)
            if brief and resized:
                notes.append('You changed sizes, so the part was not compared with the file.')
            again = drafted.reply is not None and not resized and drafted.asked <= drafted.repairs
            try:
                return make(screen, shape, values, root=root, view=view, notes=notes,
                            wanted=brief.checks(changed) if brief and not resized else None, told=told,
                            given=given, asks=not sure, strict=again and drafted.model is not None, wires=drafted.wires)
            except build.BuildError as exc:
                if not again:
                    raise
                overlaps = exc.reason.startswith((assembly.OVERLAP, assembly.MISFIT))
                screen.progress(f'{exc.reason if overlaps else f"The CAD kernel could not build it ({exc.reason})"}. Asking ChatGPT to fix it')
                try:
                    drafted = words.repair(draw, text, drafted, exc.reason, files=about, bought=bought, say=screen.progress)
                except SizeError:
                    if not overlaps:
                        raise
                    # better than nothing: built as it is, with the overlap or the misfit marked
                    drafted = replace(drafted, asked=drafted.repairs + 1)


def _said(brief, text: str) -> str:
    """What the person asked for, with the names of the files in it."""
    for n, file in enumerate(brief.files if brief else (), 1):
        text = text.replace(f'[file {n}]', file.name)
    return ' '.join(text.split())[:300]


def _boards_in(screen: Screen, model, wires=None) -> list:
    """Shows the circuit boards of an assembly, so that the person can check them before anything is built. The notes to keep."""
    from .circuits import board as boards
    from .circuits import described
    kept = []
    for name, one in model.boards:
        record = one.record()
        compiled = boards.compile_source(record['source'].encode())
        screen.line(f'  Circuit board {assembly.label(name)}:')
        for line in described.listing(compiled):
            screen.line('    ' + line.replace('\n', '\n    '))
        for c in record['checks']:
            screen.line(f'    {({"passed": screen.good("ok"), "failed": screen.bad("no")}).get(c["verdict"], screen.bad("? "))}  {c["text"]}  {screen.dim(c["says"])}')
        kept += [f'{assembly.label(name)}: {note}' for note in [*record['notes'], *described.untested(compiled)]]
    if model.boards and wires is None:
        kept.append('ChatGPT did not say where the wires go. So what does not fit is told as a note, and fails no check.')
    many = len({w['board'] for w in wires or ()}) > 1
    for w in wires or ():
        screen.line(f'  Wires: {assembly.label(w["board"]) + ", " if many else ""}{w["plug"]} to {"the outside" if w["to"] == "outside" else assembly.label(w["to"])}')
    return kept


def _described_board(screen: Screen, words, draw, text: str, drafted, *, sure: bool, root: Path | None, view: bool, files: str, said: str, given) -> bool:
    """Tries the board that ChatGPT wrote, shows it, and builds it once the person agrees. True when nothing speaks against it.
    It is tried first, because that takes seconds and shows what the circuit does. A solid takes longer."""
    from .circuits import board as boards
    from .circuits import described
    engine = boards.Engine(boards.find_engine(screen.progress))

    def attempt(source):
        screen.progress('Laying the tracks and simulating the circuit. Press Ctrl+C to stop')
        return boards.attempt(boards.from_reverie(source, engine), engine)
    kept = None  # the last one that could be made, with whatever is wrong with it
    while True:
        try:
            tried = attempt(drafted.source)
            kept, wrong = (drafted, tried), boards.trouble(tried)
        except (SizeError, build.BuildError) as exc:
            wrong = [str(exc).rstrip('.')]
        if not wrong:
            break
        if drafted.asked <= words.MAX_REPAIRS:
            screen.progress(f'Mirum tried the board, and it is not right yet: {wrong[0]}{f", and {len(wrong) - 1} more" if len(wrong) > 1 else ""}. Asking ChatGPT to fix it')
            try:
                drafted = words.repair(draw, text, drafted, '. '.join(wrong), files=files, say=screen.progress)
                if drafted.board:
                    continue
                wrong = ['ChatGPT answered with something else than a board']
            except SizeError as exc:
                wrong = [str(exc).rstrip('.')]
        if kept is None:
            raise SizeError(f'ChatGPT could not write a board that Mirum can make. The last problem: {". ".join(wrong)}. Try describing it in simpler pieces.')
        break  # better than nothing: shown as it is, with what does not hold
    drafted, tried = kept
    shape, values = drafted.shape, {}
    told = [f'Assumed: {a}' for a in drafted.assumed]
    untested = described.untested(tried.it.compiled)
    screen.line(f'\n{screen.bold(shape.title)}')
    for line in [*told, '', *described.listing(tried.it.compiled)]:
        screen.line(f'  {line}'.rstrip())
    while not sure:
        screen.line()
        for note in [*tried.it.notes, *untested]:
            screen.line(f'  {note}')
        boards.tell_checks(screen, tried.report, boards.verdicts(tried.report, tried.checks), tried.shown)
        if boards.trouble(tried):
            screen.line(screen.bad('\n  Not everything holds yet. You can change values, or go back and describe it differently.'))
        edited = edit_sizes(screen, shape, values)
        if edited is None:
            return False
        if edited == values:
            break
        try:
            tried = attempt(shape.spec(edited))
            values = edited
            screen.line('\n  With your values:')
        except (SizeError, build.BuildError) as exc:
            screen.settle()
            screen.line(screen.bad(f'  {exc}'))
    notes = [f'ChatGPT wrote this board from: "{said}"', *told]
    if files:
        notes.append('Mirum did not compare the board with the files you added.')
    notes.append('Nobody has built this board. Compare the parts with their datasheets before you order them.')
    folder, good = boards.finish(tried, title=shape.title, told=[*notes, *untested], root=root, given=given, screen=screen)
    if boards.trouble(tried):
        screen.line(screen.bad('\nNot everything holds. The files are there so you can look, but this board does not do what was asked for.'))
    elif not good:
        screen.line(screen.bad('\nNothing failed, but not everything could be decided. The lines with a question mark say what.'))
    for note in untested:
        screen.line(f'\n{note}')
    screen.line(screen.dim(f'  mirum board "{folder / tried.it.name}.mir"  makes it again after you change that file'))
    if view:
        open_view(screen, folder)
    return good


# ------------------------------------------------------------------ the menu

def edit_sizes(screen: Screen, shape: Shape, values: dict) -> dict | None:
    """The sizes to build, or None to go back."""
    values = dict(values)
    while True:
        screen.line()
        show_sizes(screen, shape, values)
        reply = screen.ask('\nEnter to build, a number to change a size (like "2 45"), b to go back: ')
        if reply.lower() in ('b', 'q'):
            return None
        if not reply:
            try:
                shape.spec(values)
                return values
            except SizeError as exc:
                screen.line(screen.bad(f'  {exc}'))
                continue
        number, _, new = reply.partition(' ')
        if not number.isdecimal() or not 1 <= int(number) <= len(shape.sizes):
            screen.line(screen.bad(f'  Type a number from 1 to {len(shape.sizes)}, or just Enter'))
            continue
        size = shape.sizes[int(number) - 1]
        new = new.strip() or screen.ask(f'  {size.label} ({size.unit or "number"}): ')
        if not new:
            continue
        try:
            values[size.key] = size.parse(new)
        except SizeError as exc:
            screen.line(screen.bad(f'  {exc}'))


def _component(screen: Screen) -> Shape | None:
    """The electrical component that they pick, or None."""
    offered = [s for _, found in shapes.components() for s in found]
    n = 0
    for group, found in shapes.components():
        screen.line(f'\n  {screen.bold(group)}')
        for s in found:
            n += 1
            screen.line(f'  {n:>3}  {s.title}  {screen.dim(s.about)}')
    reply = screen.ask('\nWhich one? (Enter to go back) ')
    if reply.isdecimal() and 1 <= int(reply) <= n:
        return offered[int(reply) - 1]
    if reply:
        screen.line(screen.bad('  Type one of the numbers above'))
    return None


def menu(screen: Screen, store: Store) -> int:
    from . import attach
    offered = shapes.catalog()
    notice = update.Notice(store.folder)
    notice.start()
    if os.name == 'nt':
        update.tidy(notice.mine)
    while True:
        screen.line(f'\n{screen.bold("Mirum")} {__version__}   {screen.dim(status_text(store))}\n')
        if news := notice.text():
            screen.line(f'{screen.good(news)}\n')
        for n, s in enumerate(offered, 1):
            screen.line(f'  {n}  {screen.bold(s.title)}')
            screen.line(f'     {screen.dim(f"{s.about}. {s.gives}, {s.minutes}.")}')
        screen.line('\n  d  Describe a part or a circuit board in your own words, or add a drawing, picture, 3D file or video of it.')
        screen.line(f'     {screen.dim("Uses your ChatGPT plan. You can also drag the file in here now.")}')
        screen.line('  e  Edit the steps of a part you made: its sketches, holes, fillets and the rest')
        screen.line('  c  Electrical components: batteries, screens, fans, motors, resistors, capacitors, switches, sockets and more')
        screen.line('  s  Sign in with ChatGPT   o  Sign out   q  Quit')
        typed = screen.ask('\nWhat do you want to make? ')
        reply = typed.lower()
        try:
            if reply == 'q':
                return EXIT_OK
            if reply == 's':
                login(screen, store)
            elif reply == 'o':
                logout(screen, store)
            elif reply == 'e':
                edit_steps(screen, None)
            elif reply == 'd' or not reply.isdecimal() and attach.find([typed])[1]:
                held = store.load()
                if held is None or held.reauth_required:
                    login(screen, store)
                text = typed if reply != 'd' else screen.ask(
                    '\nDescribe the part, with the sizes that matter, or what a circuit should do. To add a drawing, picture, 3D file or video, '
                    'drag it in or type its path:\n> ')
                if text and text.lower() != 'q':
                    describe(screen, store, text, model=None, sure=False, root=None, view=True)
            elif reply == 'c' or reply.isdecimal() and 1 <= int(reply) <= len(offered):
                shape = _component(screen) if reply == 'c' else offered[int(reply) - 1]
                if shape is None:
                    continue
                screen.line(f'\n{screen.bold(shape.title)}: {shape.about.lower()}.')
                values = edit_sizes(screen, shape, {})
                if values is not None:
                    make(screen, shape, values, root=None, view=True, asks=True)
            elif reply:
                screen.line(screen.bad('  Type one of the numbers or letters above'))
        except (SizeError, build.BuildError, SignInError) as exc:
            screen.line(screen.bad(str(exc)))
        except KeyboardInterrupt:
            screen.line('Stopped.')


def logout(screen: Screen, store: Store) -> None:
    with http_client() as http:
        confirmed = sign_out(store, http)
    screen.line('Signed out.' if confirmed else
                'Signed out on this computer, but ChatGPT did not confirm it. You can also remove Mirum in '
                'ChatGPT Settings.')


# ------------------------------------------------------------------ commands

def _pairs(shape: Shape, given) -> dict:
    by_key = {s.key: s for s in shape.sizes}
    out = {}
    for item in given or ():
        key, eq, value = item.partition('=')
        if not eq:
            raise SizeError(f'Write sizes as name=value, not "{item}"')
        if key.strip() not in by_key:
            raise SizeError(f'{shape.title} has no size called {key.strip()}. '
                            f'Run "mirum sizes {shape.id}" to see them.')
        out[key.strip()] = by_key[key.strip()].parse(value)
    return out


class _Said(argparse.Action):
    """Something about the drawing, or about one part of an assembly when it starts with that part's name or number and "="."""

    def __call__(self, parser, given, text, option=None):
        part, equals, rest = text.partition('=')
        if equals and part.strip() and rest.strip():
            given.own = [*getattr(given, 'own', ()), [self.dest, part.strip(), rest.strip()]]
        else:
            setattr(given, self.dest, text)


def race(screen: Screen, args) -> bool:
    from . import racing
    if not 0.2 <= args.minutes <= 24 * 60:
        raise SizeError('--minutes: from 0.2 to 1440')
    if args.beat is not None and not 0.1 <= args.beat <= 10:
        raise SizeError('--beat: a time in seconds, like 0.95')
    if args.car:
        folder, result = racing.make(racing.read(args.car), root=args.out, beat=args.beat, say=screen.progress)
    else:
        screen.line(f'\nSearching for {args.minutes:g} minutes, from random cars, within the {args.season} rules. Press Ctrl+C to stop.')
        found = racing.search(args.season, args.minutes, cores=args.cores, seed=args.seed, say=screen.progress, log=args.log)
        screen.line()
        for way in dict.fromkeys(d['name'] for d in found):
            screen.line(f'  Wheels {way}: {min(d["value"] for d in found if d["name"] == way):.3f} s')
        folder, result = racing.make_best(found, root=args.out, beat=args.beat, say=screen.progress, line=screen.line)
    failed = tell(screen, folder, result)
    if not args.no_view and any(name == 'view.html' for name, _ in result['files']):
        open_view(screen, folder)
    return not failed


def _for_drawings(p: argparse.ArgumentParser) -> None:
    about = p.add_argument_group('for the 2D drawing', 'What only you can say. The drawing says NOT GIVEN for the rest.')
    for name, text in (('material', 'like "6061-T6 aluminum"'), ('tolerance', 'the general tolerance, like "+/-0.1 mm"'),
                       ('finish', 'like "as machined"')):
        about.add_argument(f'--{name}', action=_Said, default='', metavar=name.upper(), help=text + (
            '. For one part of an assembly, "PART=MATERIAL" with its name or number; repeat for more, also for the two below'
            if name == 'material' else ''))
    about.add_argument('--thread', dest='threads', action='append', default=[], metavar='HOLE=THREAD',
                       help='like 5=M6x1 or "5=M6x1 deep 12" for the 5 mm holes; repeat for more')
    about.add_argument('--fit', dest='fits', action='append', default=[], metavar='SIZE=TOLERANCE',
                       help='the tolerance of one size, like Ø20=H7, 38=±0.05 or 8=+0.02/0; repeat for more')
    about.add_argument('--note', dest='notes', action='append', default=[], help='a line for the notes; repeat for more')
    about.add_argument('--paper', choices=['letter', 'a4'], default='letter', help='letter, or a4; a bigger part gets a bigger sheet')
    p.set_defaults(own=[])
    about.add_argument('--first-angle', action='store_true', help='fold the views out as is usual in Europe')


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='mirum', description='Design parts from your terminal. Run it alone for the menu.')
    p.add_argument('--version', action='version', version=update.version_text(__version__))
    sub = p.add_subparsers(dest='command', metavar='command')
    building = argparse.ArgumentParser(add_help=False)
    building.add_argument('--out', type=Path, metavar='FOLDER', help='where to save (a new folder is made inside it)')
    building.add_argument('--no-view', action='store_true', help='do not open the 3D view')
    sized = argparse.ArgumentParser(add_help=False)
    sized.add_argument('--set', action='append', metavar='NAME=VALUE', help='change one size; repeat for more')
    _for_drawings(building)
    listed = sub.add_parser('list', help='the ready-made shapes, or the electrical components')
    listed.add_argument('what', nargs='?', choices=['shapes', 'components'], default='shapes')
    sizes = sub.add_parser('sizes', help='the sizes of a shape')
    sizes.add_argument('shape')
    one = sub.add_parser('make', parents=[building, sized], help='build a ready-made shape')
    one.add_argument('shape')
    told = sub.add_parser('describe', parents=[building],
                          help='build a part or a circuit board from a description, a drawing, a picture, a 3D file or a video, with your '
                               'ChatGPT plan')
    told.add_argument('text', nargs='+', help='what to make; the path of a file in it adds that file (up to 2)')
    told.add_argument('--as', dest='roles', action='append', choices=['make', 'change', 'fit'],
                      help='what the file is for: make this part, change it as described, or fit it; repeat for a '
                           'second file')
    told.add_argument('--units', choices=['mm', 'cm', 'm', 'in', 'ft'], help='the unit, for a file that does not say it')
    told.add_argument('--model', help='a model from "mirum models"')
    told.add_argument('--yes', action='store_true', help='build at once, without showing the sizes first')
    file = sub.add_parser('build', parents=[building, sized], help='build a Reverie design file (.mir)')
    file.add_argument('file', type=Path)
    file.add_argument('--at', action='append', default=[], metavar='JOINT=WHERE', help='build an assembly with a hinge or slide at another place, like lid_hinge=45; repeat for more')
    file.add_argument('--answers', type=Path, metavar='FILE', help='a table (.json) that answers what the design asks for; without it, Mirum has the densities of common materials')
    weighed = sub.add_parser('compare', help='what differs between two parts that Mirum made from Reverie designs, and what could have done it')
    weighed.add_argument('first', type=Path, help='the folder of a part, or its run.json')
    weighed.add_argument('second', type=Path, help='the folder of the other one')
    weighed.add_argument('--accept', default='0.0001%', metavar='PERCENT', help='how far a result may move, like 0.1%% (0.0001%%)')
    steps = sub.add_parser('edit', parents=[building], help='change the steps of a part in your browser: sketches, extrudes, holes, fillets')
    steps.add_argument('part', nargs='?', help='the folder of a part that Mirum made, a .mir file, or a ready-made shape; leave it out to pick one')
    paper = sub.add_parser('drawing', help='a 2D drawing to machine from, of a finished part or a STEP file')
    paper.add_argument('path', type=Path, help='the folder of a part that Mirum made, or a STEP file')
    paper.add_argument('--sizes', action='store_true', help='also list the sizes on it, with what --fit calls them')
    paper.add_argument('--title', help='the name on the drawing')
    paper.add_argument('--out', type=Path, metavar='FOLDER', help='where to save the drawing of a STEP file')
    _for_drawings(paper)
    steps = sub.add_parser('solidworks', help='a script that rebuilds a part or a whole engine in SolidWorks, with steps you can edit')
    steps.add_argument('path', type=Path, help='the folder of a part that Mirum made, or a Reverie design file (.mir); or an engine that mirum engine saved (engine.json, or its folder), to get every part of it put together')
    steps.add_argument('--cores', type=int, help='how many cores to use for an engine')
    steps.add_argument('--out', type=Path, metavar='FOLDER', help='where to save it, instead of beside the design')
    wired = sub.add_parser('circuit', help='simulate a circuit: a KiCad project, a schematic (.kicad_sch) or a SPICE deck (.cir)')
    wired.add_argument('path', type=Path, help='the folder of a KiCad project, or the file')
    wired.add_argument('--run', metavar='ANALYSIS', help='like ".tran 1u 10m", ".ac dec 20 10 1meg", ".dc V1 0 5 0.1", ".noise V(out) V1 dec 10 10 100k" or ".op", '
                                                         'instead of the one that the circuit asks for')
    wired.add_argument('--models', type=Path, action='append', default=[], metavar='FOLDER',
                       help='another folder that model files may come from; repeat for more')
    wired.add_argument('--out', type=Path, metavar='FOLDER', help='where to save (a new folder is made inside it)')
    wired.add_argument('--no-view', action='store_true', help='do not open the page')
    laid = sub.add_parser('board', help='make a circuit board from Reverie (.mir), or check one that KiCad saved (.kicad_pcb)')
    laid.add_argument('path', type=Path, help='a board in Reverie, a .kicad_pcb file, or the folder of a KiCad project')
    laid.add_argument('--models', type=Path, action='append', default=[], metavar='FOLDER', help='another folder with model files that the circuit may read')
    laid.add_argument('--no-solid', action='store_true', help='leave out the solid (STEP) and its 3D view')
    laid.add_argument('--out', type=Path, metavar='FOLDER', help='where to save it')
    laid.add_argument('--no-view', action='store_true', help='do not open the page')
    raced = sub.add_parser('race', help='search for the fastest CO2 race car that the rules allow, and build it')
    raced.add_argument('car', nargs='?', type=Path, help='a race car that Mirum saved, to score and build it again instead of searching')
    raced.add_argument('--season', choices=['2025', '2026', '2027'], default='2025', help='whose rules (TSA high school)')
    raced.add_argument('--minutes', type=float, default=20.0, help='how long to search; more finds faster cars')
    raced.add_argument('--beat', type=float, metavar='SECONDS', help='a time over 20 m to compare with; the search does not use it')
    raced.add_argument('--log', type=Path, metavar='FOLDER', help='keep every car of the search in this folder, the losers too')
    raced.add_argument('--cores', type=int, help='how many cores to use')
    raced.add_argument('--seed', type=int, default=1, help='another number starts from other random cars')
    raced.add_argument('--out', type=Path, metavar='FOLDER', help='where to save (a new folder is made inside it)')
    raced.add_argument('--no-view', action='store_true', help='do not open the 3D view')
    cast = sub.add_parser('chip', help='make a chip from Reverie (.mir): its gates, its layout and its speed')
    cast.add_argument('path', type=Path, help='a chip in Reverie 0.9')
    cast.add_argument('--out', type=Path, metavar='FOLDER', help='where to save it')
    cast.add_argument('--no-view', action='store_true', help='do not open the page')
    grown = sub.add_parser('engine', help='grow a car engine from random ones, or judge and tune one that Mirum saved')
    grown.add_argument('engine', nargs='?', type=Path, help='an engine.json that Mirum saved and you changed, or its folder, to judge instead of searching')
    grown.add_argument('--tune', type=Path, metavar='FILE', help='run it with these maps (a tune.json) instead of the ones that Mirum finds')
    grown.add_argument('--power', type=float, default=600.0, metavar='KW', help='the least power, in kW (600)')
    grown.add_argument('--most', type=float, default=1500.0, metavar='KW', help='the most power that the car can use, in kW (1500)')
    grown.add_argument('--fuel', choices=['petrol', 'e85', 'any'], default='petrol')
    grown.add_argument('--air', choices=['any', 'natural', 'turbo'], default='any', help='with turbochargers, without, or whatever turns out best')
    grown.add_argument('--engines', choices=['1', '2', 'any'], default='any', help='one engine in the car, two that share the work, or whatever turns out best')
    grown.add_argument('--goal', choices=['all', 'power-to-weight', 'economy'], default='all', help='what to be best at: power for weight, power curve, fuel and life together (all), only the first, or mostly fuel')
    grown.add_argument('--weights', metavar='LIST', help='your own mix in place of --goal, like weight=40,curve=15,fuel=10,use=15,life=20')
    grown.add_argument('--duty', choices=['sports', 'race', 'road', 'aircraft'], default='sports', help='what the engine does all day, for its fuel and its life')
    grown.add_argument('--effort', choices=['quick', 'normal', 'deep'], default='normal', help='how long to search: minutes, up to an hour, or a night')
    grown.add_argument('--log', type=Path, metavar='FOLDER', help='keep every engine of the search in this folder, the losers too, with all that is needed to go on with it later')
    grown.add_argument('--go-on', action='store_true', help='take up the search in --log again instead of starting a new one')
    grown.add_argument('--cores', type=int, help='how many cores to use')
    grown.add_argument('--seed', type=int, default=1, help='another number starts from other random engines')
    grown.add_argument('--no-solid', action='store_true', help='leave out the moving parts as solids (STEP)')
    grown.add_argument('--out', type=Path, metavar='FOLDER', help='where to save (a new folder is made inside it)')
    grown.add_argument('--no-view', action='store_true', help='do not open the page on which it runs')
    whole = sub.add_parser('car', help='grow a whole petrol or hybrid car from random ones, or judge and build one that Mirum saved')
    whole.add_argument('car', nargs='?', type=Path, help='a car.json that Mirum saved and you changed, or its folder, to judge and build instead of searching')
    whole.add_argument('--engine', type=Path, nargs='+', metavar='FILE', help='an engine.json that mirum engine saved, or several to pick from, instead of growing engines first; with a given car: put this engine in it')
    whole.add_argument('--drive', choices=['petrol', 'hybrid', 'any'], default='petrol', help='petrol only, with electric motors on the front wheels, or whatever turns out best')
    whole.add_argument('--fan', choices=['yes', 'no', 'any'], default='any', help='with fans that press the car down, without, or whatever turns out best')
    whole.add_argument('--effort', choices=['quick', 'normal', 'deep'], default='normal', help='how long to search: some twenty minutes, an hour or two, or a night')
    whole.add_argument('--air', action='store_true', help='solve the air of the given car again in 3D (needs OpenFOAM)')
    whole.add_argument('--no-air', action='store_true', help='leave out the 3D air that corrects the finalists of a search (it runs where OpenFOAM is installed)')
    whole.add_argument('--log', type=Path, metavar='FOLDER', help='keep every car of the search in this folder, the losers too, with all that is needed to go on with it later')
    whole.add_argument('--go-on', action='store_true', help='take up the search in --log again instead of starting a new one; give it the same engines')
    whole.add_argument('--near', type=Path, nargs='+', metavar='PATH', help='begin near these saved cars, or near the best of an earlier search (its --log folder), as well as from random ones')
    whole.add_argument('--cores', type=int, help='how many cores to use')
    whole.add_argument('--seed', type=int, default=1, help='another number starts from other random cars')
    whole.add_argument('--no-solid', action='store_true', help='only the numbers: leave out the parts as solids and the 3D view')
    whole.add_argument('--out', type=Path, metavar='FOLDER', help='where to save (a new folder is made inside it)')
    whole.add_argument('--no-view', action='store_true', help='do not open the 3D view')
    seen = sub.add_parser('view', help='open the 3D view of a finished part, or the page of a circuit')
    seen.add_argument('folder', type=Path)
    signed = sub.add_parser('login', help='sign in with ChatGPT')
    signed.add_argument('--other-account', action='store_true', help='use a different ChatGPT account than last time')
    sub.add_parser('logout', help='sign out')
    sub.add_parser('status', help='who is signed in')
    models = sub.add_parser('models', help='the models your ChatGPT plan offers')
    models.add_argument('--use', metavar='MODEL', help='use this one from now on')
    newer = sub.add_parser('update', help='install the newest version of Mirum')
    newer.add_argument('--check', action='store_true', help='only say whether there is one, and what changed')
    newer.add_argument('--yes', action='store_true', help='do not ask before replacing a copy of another branch')
    newer.add_argument('--notice', choices=['on', 'off'],
                       help='whether the menu says that a newer version is out (it asks GitHub once a day)')
    return p


def run(args, screen: Screen, store: Store) -> int:
    command = args.command
    given = given_checked({key: getattr(args, key) for key in build.GIVEN}) if hasattr(args, 'material') else None
    if getattr(args, 'answers', None):
        reverie.read_answers(args.answers)
    if command is None:
        if not sys.stdin.isatty():
            parser().print_help(screen.out)
            return EXIT_USAGE
        return menu(screen, store)
    if command == 'list':
        if args.what == 'components':
            for n, (group, found) in enumerate(shapes.components()):
                screen.line(('\n' if n else '') + screen.bold(group))
                for s in found:
                    screen.line(f'{s.id:<22} {s.about}')
            return EXIT_OK
        for s in shapes.catalog():
            screen.line(f'{s.id:<22} {s.about} ({s.gives})')
    elif command == 'sizes':
        shape = shapes.get(args.shape)
        for s in shape.sizes:
            screen.line(f'{s.key:<28} {_show(s.default):>10} {s.unit:<7} {s.label}'
                        + (f' ({" / ".join(map(str, s.choices))})' if s.choices else ''))
    elif command == 'make':
        shape = shapes.get(args.shape)
        good = make(screen, shape, _pairs(shape, args.set), root=args.out, view=not args.no_view, given=given)
        return EXIT_OK if good else EXIT_FAILED
    elif command == 'chip' or command == 'build' and is_chip(args.file):
        from .chips.chip import chip
        folder, good = chip(args.path if command == 'chip' else args.file, root=args.out, screen=screen)
        if not args.no_view:
            open_view(screen, folder)
        return EXIT_OK if good else EXIT_FAILED
    elif command == 'build' and device.is_device(args.file):
        folder, result = finish.make(args.file, root=args.out, say=screen.progress, given=given)
        failed = tell(screen, folder, result)
        if not args.no_view:
            open_view(screen, folder)
        return EXIT_FAILED if failed else EXIT_OK
    elif command == 'compare':
        from .comparing import compare
        return EXIT_OK if compare(screen, args.first, args.second, args.accept) else EXIT_FAILED
    elif command == 'build':
        shape = _standing(reverie.from_file(args.file, screen.progress), args.at)
        good = make(screen, shape, _pairs(shape, args.set), root=args.out, view=not args.no_view, given=given)
        return EXIT_OK if good else EXIT_FAILED
    elif command == 'describe':
        if not args.yes and not sys.stdin.isatty():
            raise SizeError('Add --yes to build without showing the sizes first')
        good = describe(screen, store, args.text, model=args.model, sure=args.yes, root=args.out,
                        view=not args.no_view, roles=args.roles or (), units=args.units, given=given)
        return EXIT_OK if good else EXIT_FAILED
    elif command == 'edit':
        edit_steps(screen, args.part, root=args.out, given=given, view=not args.no_view)
    elif command == 'drawing':
        draw_file(screen, args.path, given, title=args.title, root=args.out, sizes=args.sizes)
    elif command == 'solidworks':
        solidworks_file(screen, args.path, root=args.out, cores=args.cores)
    elif command == 'circuit':
        from .circuits.simulate import simulate
        folder, good = simulate(args.path, analysis=args.run, models=args.models, root=args.out, screen=screen)
        if not args.no_view:
            open_view(screen, folder)
        return EXIT_OK if good else EXIT_FAILED
    elif command == 'board':
        from .circuits.board import board
        folder, good = board(args.path, models=args.models, root=args.out, with_solid=not args.no_solid, screen=screen)
        if not args.no_view:
            open_view(screen, folder)
        return EXIT_OK if good else EXIT_FAILED
    elif command == 'engine':
        from .engines import engine
        folder, good = engine(screen, args)
        if not args.no_view:
            open_view(screen, folder)
        return EXIT_OK if good else EXIT_FAILED
    elif command == 'car':
        from .cars import car
        folder, good = car(screen, args)
        if not args.no_view and not args.no_solid:
            open_view(screen, folder)
        return EXIT_OK if good else EXIT_FAILED
    elif command == 'race':
        return EXIT_OK if race(screen, args) else EXIT_FAILED
    elif command == 'view':
        open_view(screen, args.folder.resolve())
    elif command == 'login':
        login(screen, store, other_account=args.other_account)
    elif command == 'logout':
        logout(screen, store)
    elif command == 'status':
        screen.line(status_text(store))
    elif command == 'models':
        with http_client() as http:
            offered = Account(store, http).models()
        if args.use is not None:
            if args.use not in offered:
                raise SignInError('model_unavailable')
            store.setting('model', args.use)
        chosen = store.setting('model')
        for slug, name in offered.items():
            screen.line(f'{"*" if slug == chosen else " "} {slug:<28} {name}')
    elif command == 'update':
        done = update.command(screen, store.folder, check=args.check, sure=args.yes, notice=args.notice)
        return EXIT_OK if done else EXIT_FAILED
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):  # an older Windows code page must not stop a build over one character
            stream.reconfigure(errors='replace')
    args = parser().parse_args(argv)
    screen = Screen()
    try:
        return run(args, screen, Store())
    except (SizeError, build.BuildError, SignInError, update.UpdateError) as exc:
        screen.settle()
        print(exc, file=sys.stderr)
        return EXIT_FAILED
    except KeyboardInterrupt:
        screen.line('Stopped.')
        return EXIT_FAILED
