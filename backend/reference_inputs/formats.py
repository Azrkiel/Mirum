"""What an uploaded file is, decided from its bytes only.

The file name and the declared content type are never trusted: they pick no parser. Formats that
cannot be read are named in the refusal, with the export that would work instead.
"""
from __future__ import annotations

import io
import re
import zipfile

FORMATS = {
    # format: (family, label)
    'png': ('image', 'PNG picture'), 'jpeg': ('image', 'JPEG picture'), 'webp': ('image', 'WebP picture'),
    'bmp': ('image', 'BMP picture'),
    'pdf': ('drawing', 'PDF drawing'), 'dxf': ('drawing', 'DXF drawing'),
    'step': ('solid', 'STEP model'), 'iges': ('solid', 'IGES model'),
    'stl': ('mesh', 'STL mesh'), 'obj': ('mesh', 'OBJ mesh'), '3mf': ('mesh', '3MF mesh'),
    'video': ('video', 'video, as still frames in order'),  # only the terminal app reads these; ``detect`` never returns it
}
# Formats that carry no unit of length at all: the user has to say it.
UNITLESS = frozenset({'stl', 'obj'})
MAX_ZIP_ENTRIES = 2000
MAX_PAGE_BYTES = 7 * 1024**2  # all pages of one file; two files stay under the 20 MB of pictures one request may carry
MM_PER_UNIT = {'mm': 1.0, 'cm': 10.0, 'm': 1000.0, 'in': 25.4, 'ft': 304.8}


class ReferenceError(ValueError):
    """A refusal whose text is safe to show: it never quotes file contents."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def _is_binary_stl(data: bytes) -> bool:
    return len(data) >= 84 and len(data) == 84 + 50 * int.from_bytes(data[80:84], 'little') and len(data) > 84


def _is_text_dxf(text: bytes) -> bool:
    """Comments (999, then a line), then 0 and SECTION. A line scan, because this runs in the API on raw bytes:
    a pattern with nested repeats over newlines can take forever on a few dozen of them."""
    lines = [line.strip() for line in text.splitlines()]
    at = 0
    while at + 1 < len(lines) and lines[at] == b'999':
        at += 2
    return lines[at:at + 2] == [b'0', b'SECTION']


def _known_but_unsupported(data: bytes) -> str | None:
    if re.match(rb'AC10\d\d', data[:6]):
        return 'DWG files use a closed format. Export the drawing as DXF or PDF and upload that.'
    if data[4:8] == b'ftyp' and data[8:12] in (b'heic', b'heix', b'mif1', b'msf1', b'avif'):
        return 'HEIC and AVIF pictures are not supported. Save the picture as JPEG or PNG and upload that.'
    if data[:4] == b'glTF':
        return 'GLB is a viewing format. Upload the STEP, STL or 3MF version of the part.'
    if data[:8] == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':
        return 'Native CAD files such as SLDPRT are closed formats. Export the part as STEP and upload that.'
    if data[:4] in (b'II*\0', b'MM\0*', b'II+\0', b'MM\0+'):  # known decoder faults, fixed only in a Pillow we cannot use yet
        return 'TIFF is not supported. Save the picture as PNG, or the scan as PDF, and upload that.'
    if data[:3] == b'GIF':
        return 'GIF is not supported. Save the picture as PNG and upload that.'
    head = data[:512].lstrip().lower()
    if head.startswith(b'<svg') or (head.startswith(b'<?xml') and b'<svg' in data[:4096].lower()):
        return 'SVG is not supported. Export the drawing as PDF or DXF and upload that.'
    if head.startswith(b'ply'):
        return 'PLY is not supported. Export the mesh as STL or 3MF and upload that.'
    return None


def detect(data: bytes) -> str:
    """The format key of ``data``, or ReferenceError. Total: any byte string gives one of the two."""
    if not data:
        raise ReferenceError('The file is empty.')
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'png'
    if data[:3] == b'\xff\xd8\xff':
        return 'jpeg'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp'
    if data[:2] == b'BM' and len(data) > 54 and int.from_bytes(data[2:6], 'little') == len(data):
        return 'bmp'
    if data[:5] == b'%PDF-':
        return 'pdf'
    if data[:4] == b'PK\x03\x04':
        if data.count(b'PK\x01\x02') > MAX_ZIP_ENTRIES:  # counted before the slow listing
            raise ReferenceError('The 3MF file holds too many parts. Export it as a single model or as STEP.')
        try:
            names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        except (zipfile.BadZipFile, ValueError, OSError, NotImplementedError):
            names = []
        if '[Content_Types].xml' in names and any(n.lower().endswith('.model') for n in names):
            return '3mf'
        raise ReferenceError('Compressed folders are not supported. Upload the drawing, picture or 3D file itself.')
    if (refusal := _known_but_unsupported(data)) is not None:
        raise ReferenceError(refusal)
    text = data[:4096].lstrip(b'\xef\xbb\xbf \t\r\n')
    if text.startswith(b'ISO-10303-21'):
        return 'step'
    if data[:22] == b'AutoCAD Binary DXF\r\n\x1a\0':
        return 'dxf'
    if _is_text_dxf(text):
        return 'dxf'
    first = data[:82].split(b'\n', 1)[0].rstrip(b'\r')
    if len(first) >= 73 and first[72:73] == b'S' and first[73:80].strip().isdigit():
        return 'iges'
    if _is_binary_stl(data):
        return 'stl'
    if text[:5].lower() == b'solid' and re.search(rb'\bfacet\s+normal\b', data[:65536], re.I):
        return 'stl'
    if b'\0' not in data[:4096] and re.search(rb'(?m)^v\s+-?[\d.]', data[:1 << 20]) \
            and re.search(rb'(?m)^f\s+-?\d', data[:1 << 20] + b'\n' + data[-(1 << 20):]):
        return 'obj'
    raise ReferenceError('This file type is not supported. Upload a PNG, JPEG, WebP or BMP picture, '
                         'a PDF or DXF drawing, or a STEP, IGES, STL, OBJ or 3MF model.')


def display_name(raw: str | None) -> str:
    """A short label for the user's own screen. Never a path, never sent to a model."""
    name = re.split(r'[\\/]', raw or '')[-1]
    name = re.sub(r'[^\w .()+-]', '_', name).strip(' .')[:80]
    return name or 'file'
