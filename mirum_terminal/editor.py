"""``mirum edit``: a design's steps in a browser window, where each one can be opened, changed and moved.

The page is served to this computer only: on 127.0.0.1, under an address that nobody can guess, to requests that come
from the page itself. An edit is data that ``steps.py`` checks and compiles. It never becomes code or a path. Only
``Session.add`` takes the place of a file, which the person at the page picks or types, and reads a design from it. The
changed part is built by ``edit_worker.py`` to look at, and by the ordinary build when it is saved.
"""
from __future__ import annotations

import contextlib
import hmac
import json
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import traceback
from dataclasses import dataclass, field
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import adding, assembly, build, placing, preview, reverie, shapes, steps, use_backend
from .assembly import Model
from .shapes import SizeError, plain, slug

PAGE = Path(__file__).with_name('editor.html')
WORKER = Path(__file__).with_name('edit_worker.py')
LOOK_S = 180  # one picture; the housing takes about a second
SAVE_S = 300
MOST_BYTES = 512 * 1024  # of one request; a design is at most 64 KB
HISTORY = 500


class Engine:
    """The CAD kernel in a process of its own that stays alive between pictures."""

    def __init__(self):
        self._lock = threading.Lock()
        self._process = None
        self._stage = None
        self._stopped = False

    def _start(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        self.close()
        self._stage = Path(tempfile.mkdtemp(prefix='mirum-edit-'))
        with open(self._stage / 'log.txt', 'wb') as errors:
            self._process = subprocess.Popen([sys.executable, '-I', str(WORKER)], stdin=subprocess.PIPE,
                                             stdout=subprocess.PIPE, stderr=errors, cwd=self._stage, env=build._environment())

    def picture(self, ir: dict, *, choices: bool = False, timeout_s: int = LOOK_S) -> dict:
        """{'model': ...} or {'failed': {'step', 'message', 'code'}}."""
        return self.ask({'ir': ir, 'choices': choices}, timeout_s)

    def assembly(self, model: Model, unit: str, *, measure: bool = False, ways: bool = False) -> dict:
        """The same for one assembly of ``model``, or with ``measure`` {'measured': ...}: which parts overlap, or with
        ``ways`` too, what the joints hit on their way."""
        return self.ask({'model': model.record(), 'unit': unit, 'measure': measure, 'ways': ways}, LOOK_S)

    def ask(self, job: dict, timeout_s: int) -> dict:
        with self._lock:
            self._stopped = False
            self._start()
            process, late = self._process, threading.Event()

            def stop():
                late.set()
                build._kill(process)
            timer = threading.Timer(timeout_s, stop)
            timer.start()
            answer = b''
            try:
                process.stdin.write(json.dumps({**job, 'timeout_s': timeout_s}).encode() + b'\n')
                process.stdin.flush()
                answer = process.stdout.readline()
            except OSError:
                pass
            finally:
                timer.cancel()
            if answer:
                return json.loads(answer)
            message = ('you stopped it' if self._stopped else f'it took longer than {timeout_s // 60} minutes' if late.is_set()
                       else 'the CAD kernel stopped, perhaps out of memory')
            return {'failed': {'step': None, 'message': message, 'code': 'stopped'}}

    def stop(self) -> None:
        """Gives up on the picture that is being made. The next one starts a new process."""
        self._stopped = True
        if self._process is not None:
            build._kill(self._process)

    def close(self) -> None:
        if self._process is not None:
            with contextlib.suppress(OSError):
                self._process.stdin.close()
            build._kill(self._process)
            self._process.wait()
            self._process.stdout.close()
            self._process = None
        if self._stage is not None:
            shutil.rmtree(self._stage, ignore_errors=True)
            self._stage = None


# ------------------------------------------------------------------ what is being edited

@dataclass(frozen=True)
class Opened:
    source: bytes | Model
    title: str
    name: str  # of the files it is saved as
    notes: tuple = ()
    shape: str | None = None  # the ready-made shape it started as


def _read(path: Path) -> tuple:
    """(the design in a file, or the model when it is an assembly; what to say about it)."""
    source = assembly._read(path)
    if assembly.is_board(source):
        raise SizeError(f'{plain(path.name, 80)} is a circuit board, which is changed in its text. Run "mirum board" with it to see it, '
                        'or open an assembly and add the board to it')
    from .chips import is_chip
    from .electrical.device import is_device
    if is_chip(path):
        raise SizeError(f'{plain(path.name, 80)} is a chip, which is changed in its text. Run "mirum chip" with it to see it')
    if is_device(path):
        raise SizeError(f'{plain(path.name, 80)} says how an assembly is wired, which is changed in its text. Open the assembly that it names, or run "mirum build" with it')
    return assembly.load(path) if len(assembly.split(source)) > 1 or assembly.is_assembly(source) else (source, ())


def recent(root: Path, most: int = 9) -> list:
    """The folders of the parts made last that have steps."""
    try:
        found = {p.parent: p.stat().st_mtime for p in root.glob('*/*.mir')
                 if not p.parent.name.startswith('.') and not any((p.parent / f).is_file() for f in ('board.html', 'chip.html'))}
    except OSError:
        return []
    return sorted(found, key=found.get, reverse=True)[:most]


def _folder(folder: Path) -> Opened:
    found = sorted(folder.glob('*.mir'))
    if board := next((p for p in found if assembly.is_board(assembly._read(p))), None):
        found = [board]  # its solid is made from it
    if len(found) != 1:
        raise SizeError(f'There are {len(found)} designs in {folder}. Give the .mir file itself' if found else
                        f'The part in {folder} has no steps to edit. Parts that you describe have them, and so do the motor '
                        'housing and the valve manifold')
    about = preview.about(folder / 'view.html')
    name = slug(found[0].stem)
    notes = tuple(n for n in about.get('notes', ()) if isinstance(n, str) and n.startswith(('ChatGPT wrote this design', 'Assumed: ')))
    title = plain(about.get('title') or '', 60) or found[0].stem.replace('-', ' ').capitalize()
    reverie.answers_beside(found[0])
    source, more = _read(found[0])
    return Opened(source, title, name, (*notes, *more), name if name in {s.id for s in shapes.catalog()} else None)


def open_design(what: str, root: Path) -> Opened:
    """The design that ``what`` names: a part's folder, a .mir file or a ready-made shape."""
    path = Path(what).expanduser()
    if path.is_dir():
        opened = _folder(path.resolve())
    elif path.is_file():
        if path.suffix.lower() in adding.STEP:
            raise SizeError(f'{plain(path.name, 80)} has no steps to edit. To use it as a bought part, open an assembly with "mirum edit" and add it '
                            'there from its file')
        if path.suffix.lower() != '.mir':
            raise SizeError(f'{plain(path.name, 80)} has no steps. Give the folder of a part that Mirum made, or its .mir file')
        reverie.answers_beside(path)
        source, notes = _read(path)
        opened = Opened(source, plain(path.stem.replace('-', ' ').replace('_', ' '), 60).capitalize() or 'Part', slug(path.stem), notes)
    elif shape := next((s for s in shapes.catalog() if s.id == what), None):
        spec = shape.spec({})
        if not isinstance(spec, (bytes, Model)):
            raise SizeError(f'{shape.title} is shaped by fixed code from its sizes, so it has no steps to edit. '
                            f'Change its sizes instead: mirum make {shape.id} --set NAME=VALUE')
        opened = Opened(spec, shape.title, shape.id, shape=shape.id)
    elif Path(what).name == what and (root / what).is_dir():
        opened = _folder(root / what)
    else:
        raise SizeError(f'There is no part, .mir file or ready-made shape called "{plain(what, 80)}". '
                        'Run "mirum edit" alone to pick one of your parts')
    if isinstance(opened.source, Model):
        assembly.compile_model(opened.source)
        return opened
    source = steps.newest(opened.source)
    steps.Design(source)  # says what is wrong with it before a window opens
    return Opened(source, opened.title, opened.name, opened.notes, opened.shape)


# What the kernel says, for a person who did not write the design. Anything else is passed on as it is.
_PLAIN = {'fillet': 'It could not be rounded that much. Try a smaller radius, or fewer edges.',
          'chamfer': 'That much could not be cut off. Try a smaller distance, or fewer edges.',
          'shell': 'It could not be hollowed out like that. Try a thinner wall, or another open face.'}


def _reason(failed: dict, kind: str | None) -> str:
    message = failed['message']
    if failed['code'] == 'MEL-X004' and 'solids' in message:
        count = int(''.join(c for c in message.split('solids')[0] if c.isdigit()) or 0)
        return 'Nothing is left of the part.' if count == 0 else f'It leaves the part in {count} separate pieces. Make them touch.'
    if failed['code'] == 'MEL-X003':
        return f'It uses {message.split(" ")[0]}, which is not on the part any more at this step. Pick it again.'
    if failed['code'] in ('MEL-X002', 'MEL-X004') and kind in _PLAIN:
        return _PLAIN[kind]
    return f'{message[:1].upper()}{message[1:]}.'


def _under(board: Model, post: list, origin: list) -> str:
    """What a board calls the lower side of its hole over ``post``."""
    want = [post[0] - origin[0], post[1] - origin[1], 0]
    for e in assembly.compile_model(board).unit(board.root).interface['exports']:
        if e['name'].startswith('under_') and max(abs(float(Fraction(v)) - w) for v, w in zip(e['point'], want)) < 1e-4:
            return e['name']
    raise SizeError('The board has no hole over the first point')


@dataclass
class Session:
    opened: Opened
    root: Path
    given: dict | None = None
    engine: Engine = field(default_factory=Engine)

    def __post_init__(self):
        self.unit = self.opened.source.root if isinstance(self.opened.source, Model) else None  # what of a model is open
        self.past = [(self.opened.source, '', self.unit)]  # every version, with what was done to get it, and where
        self.at = 0
        self.saved = self.opened.source
        self.number = 0  # goes up with every change, so that an answer about an older design is known as one
        self.progress = ''
        self.folder: Path | None = None  # where it was saved last
        self._lock = threading.RLock()
        self._saving = threading.Lock()

    @property
    def source(self) -> bytes | Model:
        return self.past[self.at][0]

    @property
    def kept(self) -> bytes:
        """Everything there is to lose, as one file that Mirum opens again."""
        return assembly.one_file(self.source) if isinstance(self.source, Model) else self.source

    @property
    def unsaved(self) -> bool:
        return self.source != self.saved

    def trouble(self, text: str) -> None:
        with contextlib.suppress(OSError):
            self.root.mkdir(parents=True, exist_ok=True)
            kept = self.root / 'last-error.txt'
            kept.unlink(missing_ok=True)  # a link with that name is replaced, not written through
            kept.write_text(text, encoding='utf-8')

    def state(self, show: str | None = None, also: tuple = ()) -> dict:
        with self._lock:
            out = {'title': self.opened.title, 'number': self.number, 'unsaved': self.unsaved, 'show': show,
                   'undo': self.past[self.at][1] if self.at else None,
                   'redo': self.past[self.at + 1][1] if self.at + 1 < len(self.past) else None,
                   'also': [assembly.label(n) for n in also], 'model': None, 'assembly': None}
            if not isinstance(self.source, Model):
                return {**out, 'design': steps.Design(self.source).record()}
            model, unit = self.source, self.unit
            out['model'] = {**self._model(model, unit), 'whole': self.kept.decode('utf-8')}
            if model.kind(unit) == 'assembly':
                out['assembly'] = placing.Placing(model, unit).record()
                return {**out, 'design': {'sizes': out['assembly']['sizes'], 'source': out['assembly']['source'], 'tree': [], 'unused': [], 'steps': {}}}
            return {**out, 'design': (steps.Solid if model.kind(unit) == 'solid' else steps.Design)(model.sources[unit]).record()}

    @staticmethod
    def _model(model: Model, unit: str) -> dict:
        """The designs of the model, which one is open, and which sizes it shares with the others."""
        compiled = assembly.compile_model(model)
        count = dict(assembly.parts_list(compiled))
        same, own = assembly._shared(model)
        boards = {n: b.record() for n, b in model.boards}
        shown = [n for n, _ in model.units if n in boards or n not in model.on_board]
        return {'root': model.root, 'open': unit, 'things': sum(n for _, n in assembly.parts_list(compiled, unit)), 'designs': [
                    {'name': n, 'label': assembly.label(n), 'count': count.get(n), 'assembly': n not in count, 'bought': n in compiled.bought,
                     'board': boards[n] | {'good': dict(model.boards)[n].good} if n in boards else None} for n in shown],
                'shared': {key: [assembly.label(n) for n in at if n != unit] for key, at in same.items() if unit in at and len(at) > 1}}

    def edit(self, asked: dict) -> dict:
        """The state after an edit, or {'refused': why}, which changes nothing."""
        with self._lock:
            if asked.get('number') != self.number:  # another window changed it first
                return {'refused': 'The design changed in another window. Look at it again, then repeat this.', 'state': self.state()}
            do, show, also = asked.get('do'), None, ()
            if do == 'open':
                if not isinstance(self.source, Model) or asked.get('design') not in self.source.sources:
                    return {'refused': 'That part is not in the assembly any more'}
                if asked['design'] in self.source.on_board:
                    return {'refused': 'A circuit board is made from its own file. Change that, and make the board again'}
                self.unit = asked['design']
            elif do in ('undo', 'redo'):
                to = self.at + (1 if do == 'redo' else -1)
                if not 0 <= to < len(self.past):
                    return {'state': self.state()}
                where = self.past[max(self.at, to)][2]
                self.at = to
                if self.unit is not None:  # shows what was changed, where that is still there
                    self.unit = where if where in self.source.sources else self.source.root
            else:
                try:
                    if isinstance(self.source, Model):
                        change = placing.change(self.source, self.unit, asked)
                        new, also = change.model, change.also
                    else:
                        change = steps.change(self.source, asked)
                        new = change.source
                except steps.EditError as exc:
                    return {'refused': str(exc), 'at': exc.at}
                show = change.show
                if new == self.source:
                    return {'state': self.state(show)}
                self.past[self.at + 1:] = [(new, change.what, self.unit)]
                del self.past[:-HISTORY]
                self.at = len(self.past) - 1
            self.number += 1
            return {'state': self.state(show, also)}

    def add(self, asked: dict) -> dict:
        """Places what is in a file or a folder: another part, an assembly or a circuit board. With ``board`` instead, that board
        is made once more from its file. A board can take the circuit engine a while, so the design stays open meanwhile."""
        with self._lock:
            number, model = self.number, self.source
        if asked.get('number') != number:
            return self.edit(asked)  # which says why not
        if not isinstance(model, Model):
            return {'refused': 'Only an assembly takes other parts'}
        try:
            say = lambda text: setattr(self, 'progress', text)  # noqa: E731
            if (board := asked.get('board')) is not None:
                if board not in dict(model.boards):
                    return {'refused': 'That board is not in the assembly any more'}
                from .circuits import mount
                text = asked.get('text')
                if text is not None and not isinstance(text, str):
                    return {'refused': 'Mirum could not read that code'}
                found = mount.again(dict(model.boards)[board], say) if text is None else mount.from_text(text.replace('\r\n', '\n').encode('utf-8', 'replace'), say)[0]
                edit = {'do': 'make again', 'board': board, 'found': found}
            else:
                edit = {'do': 'add', 'spot': asked.get('spot'), 'found': adding.find(asked.get('path'), self.root, say)}
        finally:
            self.progress = ''
        return self.edit({**edit, 'number': number})

    def fit_board(self, asked: dict) -> dict:
        """A new circuit board for a part of the assembly: the inside of that part less a gap, with a screw hole over each of its
        ``points``. It stands on them at once."""
        from .circuits import mount, pocket
        with self._lock:
            number, model, unit = self.number, self.source, self.unit
        if asked.get('number') != number:
            return self.edit(asked)
        if not isinstance(model, Model) or model.kind(unit) != 'assembly':
            return {'refused': 'Only an assembly takes a board'}
        try:
            place = placing.Placing(model, unit)
            name, points = asked['name'], asked['points']
            case = place.design_of(name)
            sizes = {k: float(asked[k]) for k in ('gap', 'thickness', 'drill')}
        except (KeyError, TypeError, ValueError, AttributeError):
            return {'refused': 'Type the gap, the thickness and the size of the holes as numbers in mm'}
        for key, low, high, what in (('gap', 0, 50, 'gap'), ('thickness', .2, 10, 'thickness'), ('drill', .5, 20, 'size of the holes')):
            if not low <= sizes[key] <= high:
                return {'refused': f'The {what} is between {low:g} and {high} mm'}
        if model.kind(case) != 'part':
            return {'refused': 'Choose one part to make a board for, not an assembly'}
        there = {e['name']: [float(Fraction(v)) for v in e['point']] for e in place.compiled.unit(case).interface['exports'] if e['kind'] == 'point'}
        if not isinstance(points, list) or not 1 <= len(points) <= 32 or not all(isinstance(p, str) and p in there for p in points) or len(set(points)) != len(points):
            return {'refused': 'Choose the points that the board lies on'}
        try:
            self.progress = 'Measuring the inside'
            posts = [there[p] for p in points]
            found = self.engine.ask({'model': model.record(), 'unit': case, 'pocket': {'posts': posts, 'gap': sizes['gap'], 'thickness': sizes['thickness']}}, LOOK_S)
            if 'failed' in found:
                return {'refused': _reason(found['failed'], None)}
            if 'refused' in (found := found['pocket']):
                return {'refused': f'{found["refused"]}.'}
            called = steps._name_text(asked.get('called') or f'{case} board', set())
            made, _ = mount.from_text(pocket.source(called, assembly.label(name), found, posts, **sizes), lambda text: setattr(self, 'progress', text))
        finally:
            self.progress = ''
        reply = self.edit({'do': 'add', 'found': made, 'stands': {'on': name, 'mine': _under(made, posts[0], found['origin']), 'to': points[0]}, 'number': number})
        if 'refused' not in reply and found['away'] > 1e-6:
            reply['said'] = f'A board has straight sides, so at a round wall it stays up to {found["away"]:.2f} mm further away than the gap.'
        return reply

    def measure(self, asked: dict) -> dict:
        """Which parts of the open assembly overlap, or with ``ways`` what its joints hit. Not done yet: ask again."""
        with self._lock:
            number, model, unit = self.number, self.source, self.unit
        if asked.get('number') != number or not isinstance(model, Model) or model.kind(unit) != 'assembly':
            return {'number': number, 'measured': None}
        return {'number': number, 'measured': self.engine.assembly(model, unit, measure=True, ways=asked.get('ways') is True).get('measured')}

    def look(self, asked: dict) -> dict:
        """A picture of the part, or of its body right after the step ``at``. When a step cannot be built, the body
        before that step, with what is wrong."""
        from engineering.program.ir_v0_2 import canonical_json_v2
        with self._lock:
            number, source, bought = self.number, self.source, False
            if isinstance(source, Model):
                if source.kind(self.unit) == 'assembly':
                    model, unit = source, self.unit
                    source = None
                else:
                    source, bought = source.sources[self.unit], source.kind(self.unit) == 'solid'
        if source is None:
            answer = self.engine.assembly(model, unit)
            failed = answer.get('failed')
            return {'number': number, 'at': None, 'model': answer.get('model'),
                    'failed': failed and {'step': None, 'design': failed.get('design'), 'why': _reason(failed, None)}}
        if bought:
            answer = self.engine.ask({'solid': steps.Solid(source).compiled.file_sha256}, LOOK_S)
            failed = answer.get('failed')
            return {'number': number, 'at': None, 'model': answer.get('model'), 'failed': failed and {'step': None, 'why': _reason(failed, None)}}
        design = steps.Design(source)
        at = asked.get('at')
        if not isinstance(at, str) or at not in design.steps or design.steps[at].kind == 'sketch':
            at = None
        failed, tried = None, set()
        while True:
            source = design.source if at is None else design.upto(at)
            ir = json.loads(canonical_json_v2(reverie.compile_design(source).ir))
            answer = self.engine.picture(ir, choices=asked.get('choices') is True)
            if 'model' in answer:
                return {'number': number, 'at': at, 'failed': failed, **answer}
            if failed is None:
                step = answer['failed']['step']
                kind = design.steps[step].kind if step in design.steps else None
                failed = {'step': step, 'why': _reason(answer['failed'], kind)}
            step = answer['failed']['step']
            before = None
            while step in design.steps and before is None:  # up the tree to the first step that changes an earlier body
                before = next(iter(design.takes(step, 'target')), None)
                step = design.parent(design.home(step)) if before is None else step
            if before is None or before in tried:
                return {'number': number, 'at': None, 'failed': failed, 'model': None}
            tried.add(before)
            at = before

    def save(self) -> dict:
        """Builds the finished part as ``mirum build`` does, in a new folder. The one it came from stays as it is."""
        if not self._saving.acquire(blocking=False):
            return {'refused': 'It is being saved already'}
        try:
            with self._lock:
                source = self.source
            job = {'title': self.opened.title, 'notes': list(self.opened.notes), 'name': self.opened.name, 'shape': self.opened.shape}
            if isinstance(source, Model):
                job.update(model=source.record(), sizes=[[s.label, f'{steps.number(s.default)} {s.unit}'.strip()] for s in assembly.sizes(source)])
            else:
                job.update(source=source.decode('utf-8'), sizes=[[s['label'], s['worth']] for s in steps.Design(source).record()['sizes'] if s['plain']])
            try:
                folder, result = build.run(job, name=self.opened.name, timeout_s=SAVE_S, root=self.root, given=self.given,
                                           say=lambda text: setattr(self, 'progress', text))
            except build.BuildError as exc:
                return {'refused': str(exc)}
            self.saved, self.folder = source, folder
            return {'folder': str(folder), 'files': [f[0] for f in result['files']], 'notes': result['notes'],
                    'wrong': [c['name'] for c in result['checks'] if not c['passed']], 'state': self.state()}
        finally:
            self.progress = ''
            self._saving.release()


# ------------------------------------------------------------------ the page

class _Handler(BaseHTTPRequestHandler):
    server_version, sys_version = 'Mirum', ''
    protocol_version = 'HTTP/1.1'
    timeout = 60  # of one read, so that an idle connection does not hold a thread

    def log_message(self, *_):
        pass

    def _send(self, status: int, body: bytes, kind: str, extra=()) -> None:
        self.send_response(status)
        for name, value in (('Content-Type', kind), ('Content-Length', str(len(body))), ('Cache-Control', 'no-store'),
                            ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'),
                            ('Cross-Origin-Resource-Policy', 'same-origin'), *extra):
            self.send_header(name, value)
        self.end_headers()
        with contextlib.suppress(OSError):  # the page was closed meanwhile
            self.wfile.write(body)

    def _json(self, record, status: int = 200) -> None:
        self._send(status, json.dumps(record, allow_nan=False).encode(), 'application/json')

    def _asked(self) -> str | None:
        """What is asked for, or None when it is not this page asking. The name in ``Host`` stops a web site that points
        its own name at this computer, and ``Origin`` one that sends requests here."""
        host = f'127.0.0.1:{self.server.server_address[1]}'
        _, token, *rest = self.path.split('?')[0].split('/')
        good = (self.headers.get('Host') == host and hmac.compare_digest(token.encode(), self.server.token.encode())
                and self.headers.get('Origin') in (None, f'http://{host}') and len(rest) == 1)
        if good and (self.command == 'GET' or self.headers.get('X-Mirum') == 'edit'):
            return rest[0]
        self.close_connection = True
        self._send(404, b'Not here', 'text/plain')
        return None

    def do_GET(self):
        asked = self._asked()
        if asked is None:
            return
        session = self.server.session
        if asked == '':
            nonce = secrets.token_urlsafe(16)
            page = PAGE.read_text(encoding='utf-8').replace('<script>', f'<script nonce="{nonce}">')
            policy = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; connect-src 'self'; img-src data:; "
                      "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self._send(200, page.encode(), 'text/html; charset=utf-8', [('Content-Security-Policy', policy)])
        elif asked == 'state':
            self._json(session.state())
        elif asked == 'progress':
            self._json({'progress': session.progress})
        elif asked == 'offers':
            self._json({'offers': adding.offers(session.root), 'folder': str(session.root)})
        else:
            self._send(404, b'Not here', 'text/plain')

    def do_POST(self):
        asked = self._asked()
        if asked is None:
            return
        length = self.headers.get('Content-Length', '')
        if not length.isdecimal() or int(length) > MOST_BYTES:
            self.close_connection = True
            return self._json({'refused': 'That is too much at once'}, 413)
        try:
            body = json.loads(self.rfile.read(int(length)) or b'{}')
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self._json({'refused': 'Mirum could not read that'}, 400)
        session = self.server.session
        does = {'edit': session.edit, 'add': session.add, 'fit': session.fit_board, 'look': session.look, 'measure': session.measure, 'save': lambda _: session.save(),
                'stop': lambda _: session.engine.stop() or {}, 'open': lambda _: self.server.show(session.folder)}.get(asked)
        if does is None:
            return self._json({'refused': 'Mirum does not know that'}, 404)
        try:
            self._json(does(body))
        except SizeError as exc:
            self._json({'refused': str(exc)})
        except Exception:  # noqa: BLE001 - one line for the person, the traceback to a file; the editor goes on
            session.trouble(traceback.format_exc())
            self._json({'refused': f'Something in Mirum went wrong. Details are in {session.root / "last-error.txt"}'}, 500)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, session: Session, show=lambda folder: None):
        super().__init__(('127.0.0.1', 0), _Handler)
        self.session, self.token = session, secrets.token_urlsafe(24)
        self._show = show

    @property
    def address(self) -> str:
        return f'http://127.0.0.1:{self.server_address[1]}/{self.token}/'

    def show(self, folder) -> dict:
        """Opens the saved part's own 3D view, where it can be sliced."""
        if folder is None:
            return {'refused': 'Save the part first'}
        self._show(folder)
        return {}

    def handle_error(self, request, client_address):
        pass  # a page that was closed halfway is no news for the terminal


@contextlib.contextmanager
def serving(session: Session, show=lambda folder: None):
    """The page's address, for as long as the block runs."""
    use_backend()
    server = Server(session, show)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        session.engine.close()
