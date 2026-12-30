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

# Default children inherit only host paths, locale and runtime directories.
_ENV_ALLOW = frozenset({
    'PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'TMP', 'TEMP', 'PYTHONPATH', 'PYTHONHASHSEED',
    'SYSTEMROOT', 'WINDIR', 'USERPROFILE'})
_RUNTIME_DIRS = {'MIRUM_WORK_DIR', 'MIRUM_PARTS_DIR', 'MIRUM_TELEMETRY_DIR'}
_EXPLICIT_ENV = _ENV_ALLOW | _RUNTIME_DIRS | {
    'PYTHONDONTWRITEBYTECODE', 'MIRUM_WIDE_BEAM_ATTEMPT',
    'OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'CCX_NPROC_EQUATION_SOLVER',
    'CCX_NPROC_STIFFNESS', 'CCX_NPROC_RESULTS',
    # Per-worker allocator, plot cache and independent solver overrides.
    'MALLOC_ARENA_MAX', 'MPLCONFIGDIR', 'MIRUM_XFOIL_BIN', 'MIRUM_AVL_BIN',
}


def _minimal_env() -> dict:
    return {name: os.environ[name] for name in _ENV_ALLOW | _RUNTIME_DIRS if name in os.environ}


def _secret_free_env(env, *, workspace=False) -> dict:
    """Forward worker controls, never caller-supplied process ownership."""
    child = {name: value for name, value in env.items() if name in _EXPLICIT_ENV}
    # Preserve explicit per-run workspace labels, not copied ambient tokens.
    if workspace and 'MIRUM_RUN_ID' in env:
        child['MIRUM_RUN_ID'] = env['MIRUM_RUN_ID']
        label = env.get('MIRUM_WORKSPACE_TOKEN')
        if label and label != os.environ.get('MIRUM_WORKSPACE_TOKEN'):
            child['MIRUM_WORKSPACE_TOKEN'] = label
    return child


# The memory limit of a child counts reserved address space, and libraries reserve some for every processor: OpenBLAS about 40 MB
# a thread, glibc up to 128 MB for each of 8 arenas a processor. Without these, the same child that fits on a computer with
# 4 processors cannot even import NumPy, or stops for ever in OCCT's thread pool, on one with 32. What a caller sets stays, and a
# program that is not Python gets exactly the environment that it is given.
_PER_PROCESSOR = {'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1', 'MALLOC_ARENA_MAX': '2'}

process_owner = ContextVar('mirum_process_owner', default=None)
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
    if not pids and not complete and ProcessRunner._scan_can_settle():
        settle = time.monotonic() + _EXIT_SETTLE  # an exiting process hides its environment for a moment
        while not pids and not complete and time.monotonic() < settle:
            time.sleep(_KILL_PAUSE)
            _, pids, complete = sweep_process_tag(needle)
    if pids:
        raise RuntimeError('Former engineering volume owner still has live processes')
    if not complete:
        logging.getLogger(__name__).warning('process owner recovery unverifiable: incomplete /proc scan')
        return UNVERIFIABLE

_KILL_ROUNDS = 5      # bounded rescans for token-bearing processes after the first kill
_KILL_PAUSE = 0.01    # seconds between rescans; yields to the event loop
_EXIT_SETTLE = 1.0    # upper bound, per reap, on waiting for an exiting process whose environment is unreadable
_CPU_PAUSE = 0.2      # seconds between aggregate CPU samples when a call has a CPU limit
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


class _CpuMeter:
    """CPU used by one call's processes, from repeated /proc samples.

    Exited processes keep their last sampled value. What a parent collected from children beyond the samples is
    added once. A process that starts and ends between two samples counts only through a parent that waited for it."""

    def __init__(self, token):
        self.token = token
        self.seen = {}  # (pid, start time): [parent pid, own ticks, ticks of waited-for children]
        self.gone = set()
        self.incomplete_since = None
        self.collected = {}  # ticks of sampled children that a process has collected, by process

    @staticmethod
    def _only_exited_hidden(pids, exited):
        """True only when an exited process hides its environment and no running process of ours does.

        An exited process uses no more CPU, so it explains an incomplete scan without leaving CPU unmeasured."""
        try:
            if not _same_pid_namespace() or not _unrestricted_proc():
                return False
        except Exception:
            return False
        explained = False
        for pid in pids:
            if pid == os.getpid():
                continue
            try:
                (_PROC / str(pid) / 'environ').read_bytes()
            except (FileNotFoundError, ProcessLookupError):
                continue
            except OSError:
                if pid in exited:
                    explained = True
                elif _may_share_worker_uid(_PROC / str(pid)):
                    return False
        return explained

    def seconds(self):
        table, unreadable, exited = {}, {}, set()
        for entry in _PROC.iterdir():
            if entry.name.isdecimal():
                try:
                    fields = (entry / 'stat').read_text().rsplit(')', 1)[1].split()
                    if fields[0] in 'ZX':
                        exited.add(int(entry.name))
                    table[int(entry.name)] = (fields[19], int(fields[1]), int(fields[11]) + int(fields[12]),
                                              int(fields[13]) + int(fields[14]))
                except (FileNotFoundError, ProcessLookupError):
                    continue  # exited during enumeration
                except (OSError, IndexError, ValueError) as exc:
                    unreadable[int(entry.name)] = exc
        live = {pid for pid, row in table.items() if (pid, row[0]) in self.seen}
        tagged, complete = _scan_token_pids(self.token)
        now = time.monotonic()
        if complete or self._only_exited_hidden({*table, *unreadable}, exited):
            self.incomplete_since = None
        elif self.incomplete_since is None:
            self.incomplete_since = now  # an exiting process hides its environment for a moment
        elif now - self.incomplete_since > _EXIT_SETTLE:
            raise OSError('the processes of this call cannot all be seen')
        for pid in {*tagged, *(key[0] for key in self.seen if key not in self.gone)}:
            if pid in unreadable:
                raise OSError(f'CPU of process {pid} is unreadable') from unreadable[pid]
        live.update(pid for pid in tagged if pid in table)
        # An exited child nobody waited for has no readable environment: find it through its parent.
        added = True
        while added:
            added = {pid for pid, row in table.items() if pid not in live and row[1] in live}
            live |= added
        for pid in live:
            start, parent, own, waited = table[pid]
            self.seen[pid, start] = [parent, own, waited]
        for key, (parent, own, waited) in self.seen.items():
            if key in self.gone or (key[0] in table and table[key[0]][0] == key[1]):
                continue
            self.gone.add(key)
            if parent in table:  # a parent that is gone too never collected it
                owner = parent, table[parent][0]
                self.collected[owner] = self.collected.get(owner, 0) + own + waited
        ticks = sum(own + max(0, waited - self.collected.get(key, 0))
                    for key, (_parent, own, waited) in self.seen.items())
        return ticks / os.sysconf('SC_CLK_TCK')


def _start_time(pid):
    """Kernel start time, which tells a process from a later one with the same pid. None when it is gone."""
    try:
        return (_PROC / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def _collect_exited(processes):
    """Reap killed descendants that were re-parented to this process. Return those still in the process table.

    Without an init process as PID 1 nobody else collects them. Only a zombie whose parent is this process is waited for."""
    left = set()
    for pid, start in processes:
        try:
            fields = (_PROC / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()
            if fields[19] != start:
                continue  # the pid now belongs to another process
            if fields[0] == 'Z' and int(fields[1]) == os.getpid():
                handle = os.pidfd_open(pid)
                try:
                    # The start time is read again with the handle open, so the handle is this process.
                    if _start_time(pid) == start and os.waitid(os.P_PIDFD, handle, os.WEXITED | os.WNOHANG):
                        continue
                finally:
                    os.close(handle)
        except (FileNotFoundError, ProcessLookupError):
            continue
        except (OSError, IndexError, ValueError):
            pass
        left.add((pid, start))
    return left


class ProcessRunner:
    """Own a bounded set of Linux sessions. This is lifecycle control, not isolation.

    Each call gets a fresh MIRUM_PROCESS_TOKEN in its child environment. After a
    timeout, an output overflow, or cancellation, the runner SIGKILLs processes
    carrying that token using pidfds. Pipe drain
    after the kill is bounded by drain_timeout, and transports are closed if EOF
    cannot arrive. A descendant that scrubs its environment escapes the token scan.
    """

    def __init__(self, max_processes=3, timeout=30, output_limit=1048576, drain_timeout=1.0, memory_mb=1536,
                 cpu_seconds=None):
        if type(memory_mb) is not int or memory_mb<=0:raise ValueError("memory_mb must be a positive integer")
        self.memory_mb=memory_mb
        self.cpu_seconds = cpu_seconds  # aggregate over the call's processes, sampled; None means no CPU limit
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

    @staticmethod
    def _scan_can_settle():
        """False when /proc itself hides processes, so that waiting cannot make a scan complete."""
        try:
            return _same_pid_namespace() and _unrestricted_proc()
        except Exception:
            return False

    async def _reap(self, process, token, communication=None):
        """Kill this call's processes, bound the pipe drain, then reap the direct child."""
        _observe(token, 'cleanup')
        needle = b'MIRUM_PROCESS_TOKEN=' + token.encode('ascii')
        rounds, settle, killed = 0, None, set()
        while True:
            pids, complete = _scan_tagged_pids(needle)
            if pids:
                if rounds == _KILL_ROUNDS:
                    break
                rounds += 1
                killed.update((pid, _start_time(pid)) for pid in pids)
                for pid in pids:
                    _signal_tagged_pid(pid, needle)
                settle = None
            elif complete:
                break
            elif settle is None:
                if not self._scan_can_settle():
                    break  # The observer reports whether the cleanup scan is verifiable.
                settle = time.monotonic() + _EXIT_SETTLE
            elif time.monotonic() >= settle:
                break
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
        left = _collect_exited({item for item in killed if item[0] != getattr(process, 'pid', None) and item[1]})
        limit = time.monotonic() + _EXIT_SETTLE
        while left and time.monotonic() < limit:
            await asyncio.sleep(_KILL_PAUSE)
            left = _collect_exited(left)
        if left:
            logging.getLogger(__name__).warning('killed processes not collected: %d', len(left))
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
        child_env = _minimal_env() if env is None else _secret_free_env(env, workspace=True)
        child_env['MIRUM_PROCESS_TOKEN'] = token
        if os.path.basename(command[0]).startswith('python'):
            child_env = {**_PER_PROCESSOR, **child_env}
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
                watched = [communication, exceeded]

                async def over_cpu():
                    meter = _CpuMeter(token)
                    while await asyncio.to_thread(meter.seconds) <= self.cpu_seconds:
                        await asyncio.sleep(_CPU_PAUSE)

                cpu = None if self.cpu_seconds is None else asyncio.create_task(over_cpu())
                if cpu is not None:
                    watched.append(cpu)
                code = None
                try:
                    done, _ = await asyncio.wait(watched, timeout=self.timeout,
                                                 return_when=asyncio.FIRST_COMPLETED)
                    if overflow.is_set():
                        code = "OUTPUT_LIMIT"
                    elif not done:
                        code = "TIMEOUT"
                    elif cpu in done:
                        code = "CPU_LIMIT" if cpu.exception() is None else "CPU_UNMEASURED"
                finally:
                    exceeded.cancel()
                    if cpu is not None:
                        cpu.cancel()
                    async def cleanup():
                        await self._reap(process, token, communication)
                        await asyncio.gather(*watched[1:], return_exceptions=True)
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

