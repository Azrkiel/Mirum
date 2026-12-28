"""Reads one added file in its own process: ``python -I read_worker.py`` with one JSON job on stdin.

A drawing, picture or 3D file goes to the reader the Docker version uses (``backend/reference_inputs/worker.py``); a
video becomes a few still frames. What leaves this process is pictures drawn again from pixels, and numbers. The
limits are the same as there: time, memory, and an environment without secrets. It is not an OS sandbox.
"""
from __future__ import annotations

import os
import signal
import sys
from pathlib import Path

if __package__ in (None, ''):  # run as a script: -I keeps this folder and the current one off sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mirum_terminal import use_backend, video, worker  # noqa: E402

MEMORY_LIMIT = 3 * 1024**3
MOST_S = 240  # longer than Mirum itself waits


def read(job: dict, say) -> dict:
    use_backend()
    if 'solid' in job:
        return solid(job, say)
    from reference_inputs import worker as shared
    from reference_inputs.formats import ReferenceError
    shared.limit_files()
    out = Path(job['out'])
    try:
        if job['format'] != video.LABEL:
            return shared.read(Path(job['source']).read_bytes(), job['format'], job['units'], out)
        say('Taking still frames from the video')
        found, seconds = video.frames(job['source'], job['container'])
        pages = [shared.save_picture(picture, out, n, photo=True) for n, (_, picture) in enumerate(found, 1)]
        return {'pages': pages, 'page_count': len(pages), 'times': [round(at, 2) for at, _ in found], 'seconds': seconds}
    except (ReferenceError, video.VideoError) as exc:
        raise worker.BuildFailed(str(exc)) from None


def solid(job: dict, say) -> dict:
    """What is in the STEP file of a bought part."""
    from engineering.program import solid_build
    say('Reading the file')
    try:
        return solid_build.read(Path(job['solid']), job['sha256'])[1]
    except solid_build.Refused as exc:
        raise worker.BuildFailed(str(exc)) from None


if __name__ == '__main__':
    if hasattr(signal, 'alarm'):  # the kernel can go on for ever over a bad file, and hears nothing meanwhile when Mirum itself is gone
        signal.alarm(MOST_S)
    code = worker.serve(read, memory=MEMORY_LIMIT, too_big='The file needs too much memory to read. Add a simpler one.')
    sys.stderr.flush()
    os._exit(code)
