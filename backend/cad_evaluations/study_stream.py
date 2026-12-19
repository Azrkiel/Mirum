"""Bind exactly one clean terminal event to the dispatch that produced it."""
import asyncio
import json
import logging
import re
import sqlite3

import anyio

_log = logging.getLogger(__name__)
_UNBOUND = 'data: {"step":"complete","status":"error","message":"Study delivery was not bound."}\n\n'
_BUDGET = 'data: {"step":"complete","status":"error","message":"Study generation budget exceeded."}\n\n'


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('duplicate key')
        obj[key] = value
    return obj


def _no_constant(name):
    raise ValueError('non-finite constant')


def _event(frame):
    """Decode one SSE data frame to an object, or None if it is not one. Duplicate keys and
    NaN/Infinity are rejected, so a frame has exactly one reading."""
    if not isinstance(frame, str) or not frame.startswith('data: '):
        return None
    try:
        ev = json.loads(frame[6:], object_pairs_hook=_unique, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        return None
    return ev if isinstance(ev, dict) else None


def _completion(ev):
    """Return (run_id, step_sha256) for a clean, certified, downloadable completion, else None."""
    cert, downloads = ev.get('geometry_certificate'), ev.get('downloads')
    artifacts = cert.get('artifacts') if isinstance(cert, dict) else None
    digest = artifacts.get('step_sha256') if isinstance(artifacts, dict) else None
    run = ev.get('run_id')
    if (ev.get('status') == 'done' and isinstance(cert, dict) and cert.get('passed') is True
            and isinstance(downloads, dict) and downloads.get('step') is True
            and isinstance(run, str) and re.fullmatch('[0-9a-f]{32}', run)
            and isinstance(digest, str) and re.fullmatch('[0-9a-f]{64}', digest)):
        return run, digest
    return None


async def bind_stream(stream, attempt, ledger, budget_s=None):
    """Forward progress frames; observe a single clean completion within the budget.

    Every other outcome records exactly one failure receipt and, unless the client has gone,
    ends with an error frame that is sent only after the source is closed and the receipt is
    committed. Reasons: budget_limit (the budget expired, including a response closed or
    cancelled after it) and generation_failed (the pipeline raised, emitted a malformed, error
    or ambiguous frame, ended without a bound completion, or the response was closed or
    cancelled first). The slot is already dispatched and the client controls disconnect timing,
    so a disconnect is never recorded as a non-model outcome. Ledger I/O runs off the event
    loop; the source is always closed.
    """
    loop = asyncio.get_running_loop()
    deadline = None if budget_s is None else loop.time() + budget_s
    complete = None
    observed = False
    reason = None  # undecided until the stream reaches an outcome
    receipt = None  # the settlement task, created once; settled only when it has finished
    requests = asyncio.Queue(maxsize=1)

    async def produce():
        # One pipeline task owns all frames, context variables and finalization.
        try:
            source = stream.__aiter__()
            while True:
                reply = await requests.get()
                try:
                    frame = await source.__anext__()
                except StopAsyncIteration:
                    return
                reply.set_result(frame)
        finally:
            with anyio.CancelScope(shield=True):
                await stream.aclose()

    producer = asyncio.create_task(produce())

    def outcome():
        if reason is not None:
            return reason
        if deadline is not None and loop.time() >= deadline:
            return 'budget_limit'
        return 'generation_failed'

    async def commit():
        """Close the source, then commit the outcome. Never raises."""
        try:
            if not producer.done():
                producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)
            if not observed:
                final = outcome()
                try:
                    await asyncio.to_thread(ledger.fail, attempt, final)
                except (ValueError, OSError, sqlite3.Error):
                    _log.warning('study failure receipt was not recorded')
        except Exception as exc:  # any other ledger defect must not skip closing or the frame
            _log.error('study settlement failed: %s', type(exc).__name__)

    async def settle():
        """Run commit() exactly once, before any terminal frame. It runs in its own task, so a
        cancellation of this response (anyio or native) cannot interrupt the receipt midway."""
        nonlocal receipt
        if receipt is None:
            receipt = asyncio.ensure_future(commit())
        with anyio.CancelScope(shield=True):
            await asyncio.shield(receipt)

    relay = None  # a pipeline error frame, forwarded only after the receipt is committed
    try:
        while True:
            reply = loop.create_future()
            requests.put_nowait(reply)
            remaining = None if deadline is None else max(0, deadline - loop.time())
            done, _ = await asyncio.wait((reply, producer), timeout=remaining,
                                         return_when=asyncio.FIRST_COMPLETED)
            if not done:
                reason, complete = 'budget_limit', None
                break
            if producer in done:
                try:
                    producer.result()  # clean exhaustion, including aclose, required before binding
                except Exception as exc:
                    _log.warning('study pipeline raised %s', type(exc).__name__)
                    complete = None
                break
            frame = reply.result()
            ev = _event(frame)
            if complete is not None or ev is None:
                complete = None
                break
            if ev.get('status') == 'error' or ev.get('step') == 'error':
                relay, complete = frame, None
                break
            if ev.get('step') == 'complete':
                complete = (frame, ev)
            else:
                yield frame
        if complete is not None:
            frame, ev = complete
            bound = _completion(ev)
            if bound is not None:
                if deadline is not None and loop.time() > deadline:
                    reason = 'budget_limit'
                else:
                    try:
                        await asyncio.to_thread(ledger.observe, attempt, *bound)
                        observed = True
                    except TimeoutError:
                        reason = 'budget_limit'
                    except (ValueError, OSError, sqlite3.Error):
                        _log.warning('study completion was not bound')
            if observed:
                await settle()
                yield frame
                return
        reason = reason or 'generation_failed'
        await settle()
        if relay is not None:
            yield relay
        yield _BUDGET if reason == 'budget_limit' else _UNBOUND
    finally:
        # Reached without settlement only when the response was closed or cancelled first.
        # If settlement already started, its task finishes on its own even if we were cancelled.
        if receipt is None:
            await settle()
