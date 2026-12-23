"""POST /references: one raw file in, a short-lived id and what was found in it out."""
from __future__ import annotations

import asyncio
import ipaddress
from typing import Literal
from urllib.parse import unquote

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from client_key import client_key

from .formats import ReferenceError, display_name
from .store import MAX_UPLOAD_BYTES, ingest

UPLOAD_TIMEOUT_S = 60
_NO_STORE = {'Cache-Control': 'no-store'}


async def bounded_body(request: Request, limit: int = MAX_UPLOAD_BYTES) -> bytes:
    """The request body, refused as soon as it is, or says it is, larger than ``limit``."""
    too_large = ReferenceError(f'The file is larger than {limit // 1024**2} MB.', status=413)
    announced = request.headers.get('content-length', '')
    if announced.isascii() and announced.isdecimal() and (len(announced.lstrip('0')) > 12 or int(announced) > limit):
        raise too_large
    contents = bytearray()
    async for chunk in request.stream():
        if len(contents) + len(chunk) > limit:
            raise too_large
        contents.extend(chunk)
    return bytes(contents)


def visitor(key: str) -> str:
    """Who counts as one visitor: an IPv6 household or host owns a whole /64, so its addresses count together."""
    try:
        address = ipaddress.ip_address(key)
    except ValueError:
        return key
    return key if address.version == 4 else str(ipaddress.ip_network((address, 64), strict=False))


def attach_reference_routes(app, limiter) -> None:
    uploading: set[str] = set()  # clients with an upload in progress; touched only on the event loop

    @app.exception_handler(ReferenceError)
    async def refused(_request: Request, exc: ReferenceError):
        return JSONResponse(status_code=exc.status, content={'detail': str(exc)}, headers=_NO_STORE)

    @app.post('/references')
    @limiter.limit('10/minute')
    async def upload_reference(request: Request, units: Literal['mm', 'cm', 'm', 'in', 'ft'] | None = None):
        """Read a picture, drawing or 3D file. The body is the file itself; no model is called here.

        The name travels in ``X-Mirum-Filename`` (percent-encoded) so it stays out of access logs; it is
        only shown back to the user. The type is decided from the bytes.
        """
        name = display_name(unquote(request.headers.get('X-Mirum-Filename', ''))[:400])
        client = visitor(client_key(request))
        if client in uploading:  # so one visitor cannot hold every reading slot, or many buffered bodies
            raise ReferenceError('Your last file is still being read. Try again in a few seconds.', status=503)
        uploading.add(client)
        try:
            try:
                data = await asyncio.wait_for(bounded_body(request), timeout=UPLOAD_TIMEOUT_S)
            except asyncio.TimeoutError:
                raise HTTPException(408, 'The upload took too long.', headers=_NO_STORE) from None
            reference = await ingest(data, name, units, client=client)
        finally:
            uploading.discard(client)
        return JSONResponse(reference.summary(), headers=_NO_STORE)
