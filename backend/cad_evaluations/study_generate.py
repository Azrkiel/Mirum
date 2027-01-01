"""Use Mirum's local freeform product boundary, never execute candidate scripts here."""
import asyncio
import json
import re

import aiohttp

try:
    from asyncio import timeout as deadline
except ImportError:  # Python 3.10 native image; installed with aiohttp
    from async_timeout import timeout as deadline

from .cases import MAX_STEP_BYTES


async def _body(response, limit):
    data = bytearray()
    async for chunk in response.content.iter_chunked(65536):
        if len(data) + len(chunk) > limit:
            raise ValueError('response exceeds study budget')
        data.extend(chunk)
    return bytes(data)


async def generate(brief, port, timeout_s):
    if brief['track'] != 'design':  # BuildRequest cannot carry a starter STEP.
        return 'unsupported', None
    if type(port) is not int or not 0 < port < 65536 or not 1 <= timeout_s <= 300:
        raise ValueError('invalid local endpoint or timeout')
    origin = f'http://127.0.0.1:{port}'
    payload = {'prompt': 'Build this single part and deliver STEP. ' + json.dumps(brief, ensure_ascii=False),
               'run_aero': False, 'run_struct': False}
    try:
        async with deadline(timeout_s), aiohttp.ClientSession(trust_env=False, auto_decompress=False) as client:
            async with client.post(origin+'/generate', json=payload, allow_redirects=False) as res:
                if res.status != 200 or res.content_type != 'text/event-stream':
                    return 'submit_failed', None
                stream = await _body(res, 16*1024*1024)
            final = None
            for line in stream.splitlines():
                if not line.startswith(b'data:'):
                    continue
                event = json.loads(line[5:])
                if not isinstance(event, dict) or final is not None:
                    return 'submit_failed', None
                if event.get('status') == 'error' or event.get('step') == 'error':
                    return 'refused', None
                if event.get('step') == 'complete':
                    final = event
            if not final or final.get('status') != 'done':
                return 'submit_failed', None
            run_id = final.get('run_id')
            if not isinstance(run_id, str) or not re.fullmatch('[0-9a-f]{32}', run_id):
                return 'refused', None
            downloads = final.get('downloads')
            if not isinstance(downloads, dict) or downloads.get('step') is not True:
                return 'refused', None
            async with client.get(f'{origin}/download/{run_id}/step', allow_redirects=False) as res:
                if res.status != 200:
                    return 'submit_failed', None
                data = await _body(res, MAX_STEP_BYTES)
                return ('submitted', data) if data else ('submit_failed', None)
    except TimeoutError:
        return 'timeout', None
    except (aiohttp.ClientError, OSError, ValueError, RecursionError):
        return 'submit_failed', None
