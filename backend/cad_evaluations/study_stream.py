"""Bind exactly one clean terminal event to the dispatch that produced it."""
import json
import re


async def bind_stream(stream, attempt, ledger):
    complete = None
    observed = False
    try:
        async for frame in stream:
            if complete is not None or not frame.startswith('data: '):
                break
            ev = json.loads(frame[6:])
            if ev.get('status') == 'error' or ev.get('step') == 'error':
                yield frame
                break
            if ev.get('step') == 'complete':
                complete = (frame, ev)
            else:
                yield frame
        else:
            if complete is not None:
                frame, ev = complete
                cert = ev.get('geometry_certificate') or {}
                digest = (cert.get('artifacts') or {}).get('step_sha256')
                run = ev.get('run_id')
                if (ev.get('status') == 'done' and cert.get('passed') is True
                        and (ev.get('downloads') or {}).get('step') is True
                        and isinstance(run, str) and re.fullmatch('[0-9a-f]{32}', run)
                        and isinstance(digest, str) and re.fullmatch('[0-9a-f]{64}', digest)):
                    ledger.observe(attempt, run, digest)
                    observed = True
                    yield frame
                    return
        yield 'data: {"step":"complete","status":"error","message":"Study delivery was not bound."}\n\n'
    finally:
        if not observed:
            ledger.fail(attempt, 'generation_failed')
        await stream.aclose()
