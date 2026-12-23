"""The ``mirum`` command: a menu when run alone, and one command per job for scripts."""
from __future__ import annotations

import argparse
import os
import sys
import webbrowser
from pathlib import Path

from . import __version__, build, mel, shapes
from .shapes import Shape, SizeError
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

    def ask(self, prompt: str) -> str:
        self.settle()
        try:
            return input(prompt).strip()
        except EOFError:
            return 'q'


# ------------------------------------------------------------------ building

def _show(value) -> str:
    return f'{value:g}' if isinstance(value, float) else str(value)


def show_sizes(screen: Screen, shape: Shape, values: dict) -> None:
    current = {**shape.defaults(), **values}
    width = max(len(s.label) for s in shape.sizes)
    for n, s in enumerate(shape.sizes, 1):
        choices = f'  ({" / ".join(map(str, s.choices))})' if s.choices else ''
        text = f'  {n:>2}  {s.label:<{width}}  {_show(current[s.key])} {s.unit}'.rstrip() + choices
        screen.line(screen.bold(text) if current[s.key] != s.default else text)


def make(screen: Screen, shape: Shape, values: dict, *, root: Path | None, view: bool, notes=()) -> bool:
    """Builds, reports and opens the 3D view. True when every check passed. Raises ``SizeError`` or ``BuildError``."""
    spec = shape.spec(values)
    screen.line(f'\nMaking {shape.title}. This takes {shape.minutes}. Press Ctrl+C to stop.')
    current = {**shape.defaults(), **values}
    job = {'title': shape.title, 'notes': list(notes)}
    if isinstance(spec, bytes):
        job.update(source=spec.decode('utf-8'), name=shape.id, shape=shape.id,
                   sizes=[[s.label, f'{_show(current[s.key])} {s.unit}'.strip()] for s in shape.sizes])
    else:
        job.update(shape=shape.id, values=values)
    folder, result = build.run(job, name=shape.id, timeout_s=shape.timeout_s, root=root, say=screen.progress)
    screen.line()
    failed = [c for c in result['checks'] if not c['passed']]
    for c in result['checks']:
        screen.line(f'  {screen.good("ok") if c["passed"] else screen.bad("no")}  {c["name"]}')
    screen.line()
    for name, value in result['facts']:
        screen.line(f'  {name}: {value}')
    for note in result['notes']:
        screen.line(f'  {note}')
    if failed:
        screen.line(screen.bad(f'\n{len(failed)} of {len(result["checks"])} checks did not pass. '
                               'The files are there so you can look, but the part is not what was asked for.'))
    screen.line(f'\n{screen.bold("Saved in")} {folder}')
    for name, what in result['files']:
        screen.line(f'  {name}  {screen.dim(what)}')
    if view and any(name == 'view.html' for name, _ in result['files']):
        open_view(screen, folder)
    return not failed


def open_view(screen: Screen, folder: Path) -> None:
    page = folder / 'view.html'
    if not page.is_file():
        raise SizeError(f'There is no 3D view in {folder}')
    if not webbrowser.open(page.as_uri()):
        screen.line(f'Open {page} in a browser to see it in 3D.')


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


def describe(screen: Screen, store: Store, text: str, *, model: str | None, sure: bool, root: Path | None,
             view: bool) -> bool:
    """True when a part was made and every check passed."""
    from . import describe as words
    with http_client() as http:
        account = Account(store, http)
        chosen = pick_model(screen, store, account, model)

        def ask(prompt, instructions):
            return account.ask(chosen, prompt, instructions)
        screen.progress('ChatGPT is working out the part')
        questions = 0
        while True:
            try:
                drafted = words.draft(ask, text, say=screen.progress)
                break
            except words.Question as question:
                questions += 1
                if sure or questions > words.MAX_QUESTIONS:
                    raise SizeError(f'ChatGPT asks: {question} Add the answer to your description.') from None
                answer = screen.ask(f'\nChatGPT asks: {question}\n> ')
                if answer.lower() in ('', 'q'):
                    return False
                text = f'{text}\n{question} {answer}'
            except words.CannotDescribe as reason:
                raise SizeError(f'ChatGPT could not model this: {reason}') from None
        while True:
            shape, values = drafted.shape, dict(drafted.values)
            screen.line(f'\n{screen.bold(shape.title)}')
            for a in drafted.assumed:
                screen.line(f'  Assumed: {a}')
            if not sure:
                edited = edit_sizes(screen, shape, values)
                if edited is None:
                    return False
                values = edited
            notes = [f'ChatGPT wrote this design from: "{" ".join(text.split())[:300]}"',
                     *(f'Assumed: {a}' for a in drafted.assumed),
                     'Mirum checked the solid, not whether it is what you meant. Look at it before you use it.']
            try:
                return make(screen, shape, values, root=root, view=view, notes=notes)
            except build.BuildError as exc:
                changed = values != dict(drafted.values)
                if drafted.source is None or changed or drafted.asked > words.MAX_REPAIRS:
                    raise
                screen.progress(f'The CAD kernel could not build it ({exc}). Asking ChatGPT to fix it')
                drafted = words.repair(ask, text, drafted, str(exc), say=screen.progress)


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


def menu(screen: Screen, store: Store) -> int:
    offered = shapes.catalog()
    while True:
        screen.line(f'\n{screen.bold("Mirum")} {__version__}   {screen.dim(status_text(store))}\n')
        for n, s in enumerate(offered, 1):
            screen.line(f'  {n}  {screen.bold(s.title)}')
            screen.line(f'     {screen.dim(f"{s.about}. {s.gives}, {s.minutes}.")}')
        screen.line('\n  d  Describe a part in your own words, with your ChatGPT plan')
        screen.line('  s  Sign in with ChatGPT   o  Sign out   q  Quit')
        reply = screen.ask('\nWhat do you want to make? ').lower()
        try:
            if reply == 'q':
                return EXIT_OK
            if reply == 's':
                login(screen, store)
            elif reply == 'o':
                logout(screen, store)
            elif reply == 'd':
                held = store.load()
                if held is None or held.reauth_required:
                    login(screen, store)
                text = screen.ask('\nDescribe the part, with the sizes that matter:\n> ')
                if text and text.lower() != 'q':
                    describe(screen, store, text, model=None, sure=False, root=None, view=True)
            elif reply.isdecimal() and 1 <= int(reply) <= len(offered):
                shape = offered[int(reply) - 1]
                screen.line(f'\n{screen.bold(shape.title)}: {shape.about.lower()}.')
                values = edit_sizes(screen, shape, {})
                if values is not None:
                    make(screen, shape, values, root=None, view=True)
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


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='mirum', description='Design parts from your terminal. Run it alone for the menu.')
    p.add_argument('--version', action='version', version=f'mirum {__version__}')
    sub = p.add_subparsers(dest='command', metavar='command')
    building = argparse.ArgumentParser(add_help=False)
    building.add_argument('--out', type=Path, metavar='FOLDER', help='where to save (a new folder is made inside it)')
    building.add_argument('--no-view', action='store_true', help='do not open the 3D view')
    sized = argparse.ArgumentParser(add_help=False)
    sized.add_argument('--set', action='append', metavar='NAME=VALUE', help='change one size; repeat for more')
    sub.add_parser('list', help='the ready-made shapes')
    sizes = sub.add_parser('sizes', help='the sizes of a shape')
    sizes.add_argument('shape')
    one = sub.add_parser('make', parents=[building, sized], help='build a ready-made shape')
    one.add_argument('shape')
    told = sub.add_parser('describe', parents=[building], help='build a part from a description, with your ChatGPT plan')
    told.add_argument('text', nargs='+')
    told.add_argument('--model', help='a model from "mirum models"')
    told.add_argument('--yes', action='store_true', help='build at once, without showing the sizes first')
    file = sub.add_parser('build', parents=[building, sized], help='build a MEL design file (.mir)')
    file.add_argument('file', type=Path)
    seen = sub.add_parser('view', help='open the 3D view of a finished part')
    seen.add_argument('folder', type=Path)
    signed = sub.add_parser('login', help='sign in with ChatGPT')
    signed.add_argument('--other-account', action='store_true', help='use a different ChatGPT account than last time')
    sub.add_parser('logout', help='sign out')
    sub.add_parser('status', help='who is signed in')
    models = sub.add_parser('models', help='the models your ChatGPT plan offers')
    models.add_argument('--use', metavar='MODEL', help='use this one from now on')
    return p


def run(args, screen: Screen, store: Store) -> int:
    command = args.command
    if command is None:
        if not sys.stdin.isatty():
            parser().print_help(screen.out)
            return EXIT_USAGE
        return menu(screen, store)
    if command == 'list':
        for s in shapes.catalog():
            screen.line(f'{s.id:<22} {s.about} ({s.gives})')
    elif command == 'sizes':
        shape = shapes.get(args.shape)
        for s in shape.sizes:
            screen.line(f'{s.key:<28} {_show(s.default):>10} {s.unit:<7} {s.label}'
                        + (f' ({" / ".join(map(str, s.choices))})' if s.choices else ''))
    elif command == 'make':
        shape = shapes.get(args.shape)
        good = make(screen, shape, _pairs(shape, args.set), root=args.out, view=not args.no_view)
        return EXIT_OK if good else EXIT_FAILED
    elif command == 'build':
        shape = mel.from_file(args.file)
        good = make(screen, shape, _pairs(shape, args.set), root=args.out, view=not args.no_view)
        return EXIT_OK if good else EXIT_FAILED
    elif command == 'describe':
        if not args.yes and not sys.stdin.isatty():
            raise SizeError('Add --yes to build without showing the sizes first')
        good = describe(screen, store, ' '.join(args.text), model=args.model, sure=args.yes, root=args.out,
                        view=not args.no_view)
        return EXIT_OK if good else EXIT_FAILED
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
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):  # an older Windows code page must not stop a build over one character
            stream.reconfigure(errors='replace')
    args = parser().parse_args(argv)
    screen = Screen()
    try:
        return run(args, screen, Store())
    except (SizeError, build.BuildError, SignInError) as exc:
        screen.settle()
        print(exc, file=sys.stderr)
        return EXIT_FAILED
    except KeyboardInterrupt:
        screen.line('Stopped.')
        return EXIT_FAILED
