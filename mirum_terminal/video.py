"""Still frames from a video, picked by code: the ChatGPT sign-in takes pictures but no video.

``detect`` is pure and runs in the app. ``frames`` decodes, so it only runs in the reader process
(``read_worker.py``). PyAV brings its own FFmpeg libraries, so nobody has to install FFmpeg.
"""
from __future__ import annotations

import time

LABEL = 'video'
KINDS = {'mov': 'MP4 or MOV', 'matroska': 'WebM or MKV', 'avi': 'AVI'}
MAX_BYTES = 1024**3
MAX_SECONDS = 600
MAX_FRAMES = 8
MAX_SIDE = 1536  # one picture is then about 1,300 of the 2,500 patches that a request keeps
MAX_PIXELS = 7680 * 4320
# Only the formats that phones, screen recorders and editors write. Everything else FFmpeg can read stays closed.
CODECS = frozenset({'h264', 'hevc', 'vp8', 'vp9', 'av1', 'mpeg4', 'mjpeg', 'prores'})
_DECODERS = 'h264,hevc,vp8,vp9,av1,libdav1d,mpeg4,mjpeg,prores'
_NO_VIDEO_BRANDS = (b'heic', b'heix', b'heim', b'heis', b'hevc', b'hevx', b'mif1', b'msf1', b'avif', b'avis', b'crx ',
                    b'M4A ', b'M4B ')
WINDOW_S = 1.0  # neighbours in this much time are compared for sharpness: a moving hand blurs half a second at once
WINDOW_FRAMES = 12  # how many of them at most
ALIKE = 3  # grey difference (of 255) that some 40-pixel tile must reach before a still counts as a new view


class VideoError(ValueError):
    """A refusal in words for the person who added the video."""


def detect(head: bytes) -> str | None:
    """The container of a file that starts with ``head``, from its bytes only, or None when it is no video."""
    if head[4:8] == b'ftyp':
        return None if head[8:12] in _NO_VIDEO_BRANDS else 'mov'
    if head[4:8] in (b'moov', b'mdat', b'wide', b'free', b'skip') and head[:1] == b'\0':  # QuickTime without a brand
        return 'mov'
    if head[:4] == b'\x1aE\xdf\xa3':
        return 'matroska'
    if head[:4] == b'RIFF' and head[8:12] == b'AVI ':
        return 'avi'
    return None


def moments(seconds: float) -> list[float]:
    """Where to look: the middle of equal stretches, about two a second and never more than ``MAX_FRAMES``."""
    count = min(MAX_FRAMES, max(1, round(seconds * 2)))
    return [seconds * (i + 0.5) / count for i in range(count)]


def _grey(frame):
    import numpy as np
    width = 320
    height = min(640, max(2, round(frame.height * width / frame.width)))  # an odd shape must not cost memory
    return frame.reformat(width=width, height=height, format='gray').to_ndarray().astype(np.float32)


def _sharpness(grey) -> float:
    """Higher is sharper: the variance of the picture's second differences."""
    return float((4 * grey[1:-1, 1:-1] - grey[:-2, 1:-1] - grey[2:, 1:-1] - grey[1:-1, :-2] - grey[1:-1, 2:]).var())


def _alike(a, b) -> bool:
    """Tile by tile, because a small part that turns on a still table changes little of the whole picture."""
    import numpy as np
    if a.shape != b.shape:
        return False
    gap = np.abs(a - b)
    rows, columns = max(1, gap.shape[0] // 40), max(1, gap.shape[1] // 40)
    return all(tile.mean() < ALIKE for row in np.array_split(gap, rows) for tile in np.array_split(row, columns, axis=1))


def _still(frame):
    """An upright RGB picture, small enough to send."""
    from PIL import Image
    scale = min(1.0, MAX_SIDE / max(frame.width, frame.height))
    size = max(2, round(frame.width * scale)), max(2, round(frame.height * scale))
    picture = frame.reformat(width=size[0], height=size[1], format='rgb24').to_image()
    turn = round(frame.rotation / 90) % 4  # phones store the sensor's picture and how far to turn it
    if turn:
        picture = picture.transpose((Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_180,
                                     Image.Transpose.ROTATE_270)[turn - 1])
    return picture


def _check(frame) -> None:
    if frame.width * frame.height > MAX_PIXELS:
        raise VideoError('The video has too many pixels. Save it at 4K or smaller.')
    if min(frame.width, frame.height) < 32:
        raise VideoError('The video is too small to read.')


def _by_seeking(container, stream, seconds: float, start: float, stop: float) -> list:
    found = []
    step = float(1 / stream.average_rate) if stream.average_rate else 1 / 30
    looks = moments(seconds)
    window = min(WINDOW_S, 0.8 * seconds / len(looks))  # short of the next one's, so no moment is seen twice
    stride = max(1, round(window / step / WINDOW_FRAMES))
    for middle in looks:
        at = middle - window / 2
        container.seek(int((start + at) * 1_000_000), backward=True)
        best = None
        seen = 0
        for frame in container.decode(stream):
            _check(frame)
            if frame.time is not None and frame.time < start + at - step / 2 and time.monotonic() < stop:
                continue  # from the key frame before it
            seen += 1
            if best and frame.time is not None and frame.time > start + at + window:
                break
            if best and (seen - 1) % stride and time.monotonic() < stop:
                continue
            grey = _grey(frame)
            if best is None or _sharpness(grey) > best[0]:
                best = _sharpness(grey), max(0.0, (frame.time or 0) - start), frame, grey
            if seen >= WINDOW_FRAMES * stride or time.monotonic() > stop:
                break
        if best:
            found.append((best[1], _still(best[2]), best[3]))
        if time.monotonic() > stop:
            break
    return found


def _in_order(container, stream, stop: float) -> list:
    """For a video that does not say how long it is, as browsers record them: keep evenly spread frames while
    reading, and thin them out each time there are too many."""
    kept, stride, number = [], 1, 0
    first = None
    for frame in container.decode(stream):
        _check(frame)
        first = frame.time if first is None else first
        at = (frame.time or 0) - (first or 0)
        if at > MAX_SECONDS:
            raise VideoError(f'The video is longer than {MAX_SECONDS // 60} minutes. Cut it to the part that matters.')
        if number % stride == 0:
            kept.append((at, _still(frame), _grey(frame)))
            if len(kept) >= 4 * MAX_FRAMES:
                kept, stride = kept[::2], stride * 2
        number += 1
        if time.monotonic() > stop:
            break
    count = min(MAX_FRAMES, len(kept))
    return [max(kept[len(kept) * i // count:len(kept) * (i + 1) // count], key=lambda k: _sharpness(k[2]))
            for i in range(count)]


def frames(path: str, kind: str, budget_s: float = 60) -> tuple[list, float | None]:
    """([(seconds from the start, picture)], length in seconds or None). At most ``MAX_FRAMES``, stills that repeat
    the one before left out. ``VideoError`` when the file is not a video this can read."""
    import av
    stop = time.monotonic() + budget_s
    try:
        # A file object and one fixed container format: FFmpeg gets no address to open, in the file or outside it.
        with open(path, 'rb') as handle, av.open(handle, format=kind, options={
                'protocol_whitelist': 'none', 'codec_whitelist': _DECODERS}) as container:
            tracks = [s for s in container.streams.video if not s.disposition & av.stream.Disposition.attached_pic]
            if not tracks:
                raise VideoError('The file has sound but no picture.')
            stream = tracks[0]
            context = stream.codec_context
            if context is None or context.codec.canonical_name not in CODECS:
                raise VideoError('The video uses a format that cannot be read. Save it as an ordinary MP4 (H.264).')
            context.thread_type, context.thread_count = 'AUTO', 4  # each thread holds its own frames in memory
            seconds = container.duration / 1_000_000 if container.duration else None
            if seconds and seconds > MAX_SECONDS:
                raise VideoError(f'The video is longer than {MAX_SECONDS // 60} minutes. Cut it to the part that matters.')
            if seconds and seconds > 0:
                found = _by_seeking(container, stream, seconds, (container.start_time or 0) / 1_000_000, stop)
            else:
                seconds, found = None, _in_order(container, stream, stop)
    except (VideoError, MemoryError):
        raise
    except Exception:
        raise VideoError('The video is damaged or cannot be decoded.') from None
    if not found:
        raise VideoError('The video has no picture that can be read.')
    kept = found[:1]
    for one in found[1:]:
        if not _alike(one[2], kept[-1][2]):
            kept.append(one)
    return [(at, picture) for at, picture, _ in kept], seconds
