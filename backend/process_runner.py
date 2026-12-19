"""Bounded POSIX CAD subprocess ownership, ported from Text-2-CAD.

Lifecycle/resource controls, not an OS sandbox. Keep secrets out of env.
"""
import asyncio
import os
import pathlib
import secrets
import signal
import sys
import time
import logging
from contextvars import ContextVar

# Children get only these variables when no explicit env is passed. Anything
# matching a secret-looking pattern is dropped even if it would otherwise match.
_ENV_ALLOW = frozenset({
    'PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'TMP', 'TEMP', 'PYTHONPATH', 'PYTHONHASHSEED',
    'SYSTEMROOT', 'WINDIR', 'USERPROFILE'})
_ENV_DENY = ('KEY', 'TOKEN', 'SECRET', 'PASSWORD', 'PASSWD', 'PASS', 'AUTH', 'DSN', 'PRIVATE', 'CRED',
             'SIG', 'COOKIE', 'SESSION', 'GOOGLE_', 'GEMINI_')
_ENV_DENY_SUFFIX = ('_URL', '_URI')  # may embed credentials


def _minimal_env() -> dict:
    """Allowlisted, secret-free copy of the parent environment."""
    out = {}
    for name, value in os.environ.items():
        upper = name.upper()
        if name not in _ENV_ALLOW and not upper.startswith('MIRUM_'):
            continue
        if any(bad in upper for bad in _ENV_DENY) or upper.endswith(_ENV_DENY_SUFFIX):
            continue
        out[name] = value
    return out


def _secret_free_env(env) -> dict:
    """Copy of a caller-supplied env without names matching the secret patterns (allowlist not applied)."""
    out = {}
    for name, value in env.items():
        upper = str(name).upper()
        if any(bad in upper for bad in _ENV_DENY) or upper.endswith(_ENV_DENY_SUFFIX):
            continue
        out[name] = value
    return out


process_owner =ContextVar('mirum_process_owner', default=None)
process_observer = ContextVar('mirum_process_observer', default=None)


def _observe(token, event):
    observer = process_observer.get()
    if observer is not None:
        try:
            observer(token, event)
        except Exception:
            # Metrics are optional. Never bypass process cleanup, leak tokens, or mask the real outcome.
            logging.getLogger(__name__).warning('process observation unavailable at %s', event)


UNVERIFIABLE = 'unverifiable'
# Every cleanup result here covers processes that still carry their tag in the
# initial environment. A descendant started with a fresh environment is not
# found, so "nothing remaining" never means "no lingering solver".
CLEANUP_SCOPE = 'tagged_processes_only'


def recover_process_owner(owner):
    """Reap only descendants tagged by a former exclusive volume owner.

    Returns None after a complete scan found no remaining tagged process, or
    UNVERIFIABLE when a process that might carry the owner tag could not be
    inspected. Untagged descendants are outside this check (CLEANUP_SCOPE).
    """
    needle = b'MIRUM_ENGINEERING_OWNER=' + owner.encode('ascii')
    _, pids, complete = sweep_process_tag(needle)
    if pids:
        raise RuntimeError('Former engineering volume owner still has live processes')
    if not complete:
        logging.getLogger(__name__).warning('process owner recovery unverifiable: incomplete /proc scan')
        return UNVERIFIABLE

_KILL_ROUNDS = 5      # bounded rescans for token-bearing processes after the first kill
_KILL_PAUSE = 0.01    # seconds between rescans; yields to the event loop
_PROC = pathlib.Path('/proc')


def _pidfds_available():
    try:
        fd = os.pidfd_open(os.getpid())
        try:
            signal.pidfd_send_signal(fd, 0)
        finally:
            os.close(fd)
    except (AttributeError, OSError):
        return False
    return True


def _same_pid_namespace():
    # A procfs mounted from an ancestor namespace uses a different PID for
    # pidfd_open. NSpid lists every PID from the procfs mount down to ours.
    try:
        status = (_PROC / 'self' / 'status').read_bytes()
    except OSError:
        return False
    own = str(os.getpid()).encode('ascii')
    return any(line.split() == [b'NSpid:', own] for line in status.splitlines())


def _unrestricted_proc():
    try:
        mounts = (_PROC / 'self' / 'mountinfo').read_text(encoding='ascii').splitlines()
    except (OSError, ValueError):
        return False
    found = False
    for line in mounts:
        fields = line.split()
        if len(fields) < 10 or '-' not in fields:
            return False
        root, target, options = fields[3:6]
        if target.startswith('/proc/') and target.split('/')[2] in ('self', 'thread-self'):
            return False
        if target.startswith('/proc/') and target.split('/')[2].isdecimal():
            return False
        if target != '/proc':
            continue
        after = fields[fields.index('-') + 1:]
        if len(after) != 3:
            return False  # malformed: fail closed as unverifiable, never raise into cleanup
        fstype, _, super_options = after
        hidepid = [opt for opt in (options + ',' + super_options).split(',') if opt.startswith('hidepid=')]
        if fstype != 'proc' or root != '/' or any(opt not in ('hidepid=0', 'hidepid=off') for opt in hidepid):
            return False
        found = True
    return found


def _signal_tagged_pid(pid, needle):
    # Open a stable handle, then recheck ownership. If the PID was reused after
    # enumeration, the check protects its new holder. If it is reused after
    # pidfd_open, the handle still names only the original process.
    try:
        fd = os.pidfd_open(pid)
        try:
            if needle not in (_PROC / str(pid) / 'environ').read_bytes().split(b'\0'):
                return False
            signal.pidfd_send_signal(fd, signal.SIGKILL)
            return True
        finally:
            os.close(fd)
    except (AttributeError, OSError):
        return False


def signal_process_tag_once(needle):
    """One non-sleeping scan and pidfd signal pass for callers that must not block.

    The owner of the process finishes with sweep_process_tag. Returns the
    signalled PIDs and whether the scan was complete.
    """
    pids, complete = _scan_tagged_pids(needle)
    return sorted(pid for pid in pids if _signal_tagged_pid(pid, needle)), complete


def sweep_process_tag(needle):
    """Return signalled PIDs, remaining visible matches, and final scan completeness.

    Completeness covers tagged processes only (CLEANUP_SCOPE).
    """
    signalled = set()
    for _ in range(_KILL_ROUNDS):
        pids, complete = _scan_tagged_pids(needle)
        if not pids:
            return sorted(signalled), pids, complete
        for pid in pids:
            if _signal_tagged_pid(pid, needle):
                signalled.add(pid)
        time.sleep(_KILL_PAUSE)
    pids, complete = _scan_tagged_pids(needle)
    return sorted(signalled), pids, complete


def _token_pids(token: str) -> 'list[int] | None':
    """Linux only: live pids whose initial environment still carries this call's token.

    None means ownership could not be checked for every relevant process.
    """
    pids, complete = _scan_token_pids(token)
    return pids if complete else None


def _scan_token_pids(token):
    return _scan_tagged_pids(b"MIRUM_PROCESS_TOKEN=" + token.encode("ascii"))


def _may_share_worker_uid(entry):
    # Workers inherit our credentials. Linux may deny environ reads for
    # unrelated users, and /proc/<pid> ownership can change for a nondumpable
    # process. The status UIDs distinguish those cases.
    geteuid = getattr(os, 'geteuid', None)
    if geteuid is not None:
        uid = str(geteuid()).encode('ascii')
        try:
            for line in (entry / 'status').read_bytes().splitlines():
                if line.startswith(b'Uid:'):
                    return uid in line.split()[1:]
        except (FileNotFoundError, ProcessLookupError):
            return False
        except OSError:
            pass
    return True


def _scan_tagged_pids(needle: bytes) -> tuple[list[int], bool]:
    """Return visible matches and whether the scan could rule out hidden matches."""
    if not _same_pid_namespace():
        return [], False
    try:
        entries = list(_PROC.iterdir())
    except OSError:
        return [], False
    own = os.getpid()
    found = []
    try:
        complete = _unrestricted_proc()
    except Exception:  # any unexpected mount table shape is unverifiable, not a cleanup failure
        complete = False
    for entry in entries:
        if not entry.name.isdecimal() or int(entry.name) == own:
            continue
        try:
            environment = (entry / "environ").read_bytes()
        except (FileNotFoundError, ProcessLookupError):
            continue  # exited during enumeration
        except PermissionError:
            if _may_share_worker_uid(entry):
                complete = False
            continue
        except OSError:
            complete = False
            continue
        if needle in environment.split(b"\0"):
            found.append(int(entry.name))
    return found, complete


class ProcessRunner:
    """Own a bounded set of Linux sessions. This is lifecycle control, not isolation.

    Each call gets a fresh MIRUM_PROCESS_TOKEN in its child environment. After a
    timeout, an output overflow, or cancellation, the runner SIGKILLs processes
    carrying that token using pidfds. Pipe drain
    after the kill is bounded by drain_timeout, and transports are closed if EOF
    cannot arrive. A descendant that scrubs its environment escapes the token scan.
    """

    def __init__(self, max_processes=3, timeout=30, output_limit=1048576, drain_timeout=1.0, memory_mb=1536):
        if type(memory_mb) is not int or memory_mb<=0:raise ValueError("memory_mb must be a positive integer")
        self.memory_mb=memory_mb
        self.timeout = timeout
        self.output_limit = output_limit
        self.drain_timeout = drain_timeout
        self._slots = asyncio.Semaphore(max_processes)
        self._tasks = set()
        self._closers = set()
        self._closed = False

    @staticmethod
    def _close_transports(process):
        """Close pipes even if an unowned descendant holds them open."""
        transport = getattr(process, "_transport", None)
        if transport is not None:
            for fd in (0, 1, 2):
                pipe = transport.get_pipe_transport(fd)
                if pipe is not None:
                    pipe.close()
            # Closing a live subprocess transport can itself send a numeric PID signal.
            if process.returncode is not None:
                transport.close()

    @staticmethod
    async def _finish(task):
        """Wait until an owned cleanup or spawn settles, then replay any cancellation.

        asyncio.wait yields, so a task that is already done or cancelled returns or
        raises at once without spinning. Repeated cancellation of the caller is
        absorbed until the task settles, then re-raised.
        """
        cancelled = False
        while not task.done():
            try:
                await asyncio.wait({task})
            except asyncio.CancelledError:
                cancelled = True
        if cancelled or task.cancelled():
            raise asyncio.CancelledError
        return task.result()

    async def _drain(self, process, communication):
        """Bounded wait for pipe EOF. If EOF cannot arrive, close the transports and stop waiting."""
        done, _ = await asyncio.wait({communication}, timeout=self.drain_timeout)
        if not done:
            self._close_transports(process)
            done, _ = await asyncio.wait({communication}, timeout=self.drain_timeout)
        if not done:
            communication.cancel()
            await asyncio.wait({communication}, timeout=self.drain_timeout)

    async def _reap(self, process, token, communication=None):
        """Kill this call's processes, bound the pipe drain, then reap the direct child."""
        _observe(token, 'cleanup')
        needle = b'MIRUM_PROCESS_TOKEN=' + token.encode('ascii')
        for _ in range(_KILL_ROUNDS):
            pids, _ = _scan_tagged_pids(needle)
            if not pids:
                break  # The observer reports whether the cleanup scan is verifiable.
            for pid in pids:
                _signal_tagged_pid(pid, needle)
            await asyncio.sleep(_KILL_PAUSE)
        process.stdin.close()
        if communication is None:
            self._close_transports(process)
        else:
            await self._drain(process, communication)
        try:
            await asyncio.wait_for(process.wait(), self.drain_timeout)
        except asyncio.TimeoutError:
            pass
        self._close_when_exited(process)
        _observe(token, 'reaped')

    def _close_when_exited(self, process):
        """Close the subprocess transport once the child has exited.

        Closing it earlier can signal by numeric PID, so a child that outlives the
        bounded wait is closed by a background waiter, never signalled here.
        """
        transport = getattr(process, "_transport", None)
        if transport is None:
            return
        if process.returncode is not None:
            transport.close()
            return

        async def close_after_exit():
            await process.wait()
            if process.returncode is not None:
                transport.close()

        closer = asyncio.ensure_future(close_after_exit())
        self._closers.add(closer)
        closer.add_done_callback(self._closers.discard)

    async def run(self, command, *, input=b"", cwd=None, env=None):
        if self._closed:
            return dict(code="WORKER_CLOSED", message="Worker is closed", returncode=None,
                        stdout="", stderr="")
        if os.name != "posix" or not _pidfds_available() or not _same_pid_namespace():
            return dict(code="PROCESS_TREE_UNAVAILABLE", returncode=None, stdout="", stderr="",
                        message="Linux pidfds and a matching /proc PID namespace required")
        task = asyncio.current_task()
        self._tasks.add(task)
        token = secrets.token_hex(16)
        child_env = dict(_minimal_env() if env is None else env, MIRUM_PROCESS_TOKEN=token)
        if process_owner.get():
            child_env['MIRUM_ENGINEERING_OWNER'] = process_owner.get()
        try:
            async with self._slots:
                limited_command=[sys.executable,'-I',os.path.join(os.path.dirname(__file__),'_memory_entry.py'),
                                 str(self.memory_mb*1024*1024),*command]
                spawn = asyncio.create_task(asyncio.create_subprocess_exec(
                    *limited_command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE, start_new_session=True, cwd=cwd, env=child_env))
                try:
                    process = await asyncio.shield(spawn)
                except asyncio.CancelledError:
                    async def abort_spawn():
                        try:
                            started = await spawn
                        except Exception:
                            return  # the spawn failed, so there is nothing to reap
                        await self._reap(started, token)
                    await self._finish(asyncio.create_task(abort_spawn()))
                    raise
                _observe(token, 'spawned')
                overflow = asyncio.Event()
                buffers = [bytearray(), bytearray()]
                retained = 0

                async def drain(stream, buffer):
                    nonlocal retained
                    while True:
                        block = await stream.read(16384)
                        if not block:
                            break
                        room = max(0, self.output_limit - retained)
                        buffer.extend(block[:room])
                        retained += min(room, len(block))
                        if len(block) > room:
                            overflow.set()

                async def feed():
                    try:
                        process.stdin.write(input)
                        await process.stdin.drain()
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    finally:
                        process.stdin.close()

                async def exchange():
                    await asyncio.gather(feed(), drain(process.stdout, buffers[0]),
                                         drain(process.stderr, buffers[1]), process.wait())

                communication = asyncio.create_task(exchange())
                exceeded = asyncio.create_task(overflow.wait())
                code = None
                try:
                    done, _ = await asyncio.wait([communication, exceeded], timeout=self.timeout,
                                                 return_when=asyncio.FIRST_COMPLETED)
                    if overflow.is_set():
                        code = "OUTPUT_LIMIT"
                    elif not done:
                        code = "TIMEOUT"
                finally:
                    exceeded.cancel()
                    async def cleanup():
                        await self._reap(process, token, communication)
                        await asyncio.gather(exceeded, return_exceptions=True)
                    await self._finish(asyncio.create_task(cleanup()))
                return dict(returncode=process.returncode, stdout=buffers[0].decode(errors="ignore"),
                            stderr=buffers[1].decode(errors="ignore"), code=code)
        finally:
            self._tasks.discard(task)

    async def close(self):
        self._closed = True
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

