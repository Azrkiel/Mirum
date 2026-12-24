"""Added files read for real, in their own process. No ChatGPT. The CAD formats are in ``test_files_cad.py``."""
import base64
import io
import json
from pathlib import Path

import numpy as np
import pytest
import reference_files as samples
from PIL import Image

from mirum_terminal import build, read_worker, reader, video, worker
from mirum_terminal.shapes import SizeError


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('MIRUM_HOME', str(tmp_path / 'home'))
    monkeypatch.setattr('tempfile.tempdir', str(tmp_path))
    yield
    assert not list(tmp_path.glob('mirum-reading-*'))  # nothing read is left on the disk


def save(tmp_path, name, data) -> Path:
    (tmp_path / name).write_bytes(data)
    return tmp_path / name


def read(path, units=None):
    return reader.read(reader.open_file(path), units)


def pixels(picture: str) -> Image.Image:
    head, _, data = picture.partition(',')
    assert head in ('data:image/png;base64', 'data:image/jpeg;base64')
    return Image.open(io.BytesIO(base64.b64decode(data)))


def clip(path, codec='mpeg4', seconds=4, size=(320, 240), kind=None, moving=True, pixels='yuv420p'):
    """A video of a square that moves one step a second (or stands still), as FFmpeg's own encoder writes it."""
    import av
    with av.open(str(path), 'w', format=kind) as out:
        stream = out.add_stream(codec, rate=10)
        stream.cctx.width, stream.cctx.height, stream.cctx.pix_fmt = *size, pixels
        for n in range(seconds * 10):
            picture = np.full((size[1], size[0], 3), 230, np.uint8)
            x = 20 + (n // 10) * 60 if moving else 20
            picture[60:120, x:x + 50] = 20
            out.mux(stream.encode(av.VideoFrame.from_ndarray(picture, format='rgb24')))
        out.mux(stream.encode())
    return path


def test_a_mesh_is_measured_in_the_unit_it_is_said_to_be_in(tmp_path):
    path = save(tmp_path, 'my box.stl', samples.stl(samples.box(1, 2, 4)))
    assert reader.open_file(path).unitless
    found = read(path, 'in').reference
    assert found.measured['extents_mm'] == pytest.approx([25.4, 50.8, 101.6]) and found.units == 'mm'
    assert read(path).reference.units is None
    known = read(save(tmp_path, 'box.3mf', samples.threemf(samples.box(1, 2, 4), unit='centimeter')))
    assert not known.opened.unitless and known.reference.measured['extents_mm'] == pytest.approx([10, 20, 40])
    assert len(known.pictures()) == 1 and pixels(known.pictures()[0]).size == (1520, 1520)


def test_a_picture_is_drawn_again_without_what_else_it_carried(tmp_path):
    secret = Image.Exif()
    secret[0x010e] = 'taken at home'
    path = save(tmp_path, 'photo.jpg', samples.picture('JPEG', exif=secret))
    found = read(path)
    data = base64.b64decode(found.pictures()[0].partition(',')[2])
    assert b'taken at home' in path.read_bytes() and b'taken at home' not in data
    assert pixels(found.pictures()[0]).size == (400, 300) and found.opened.label == 'JPEG picture'


def test_a_pdf_brings_the_numbers_in_its_text(tmp_path):
    found = read(save(tmp_path, 'plate.pdf', samples.pdf(['LENGTH 80 mm', 'WIDTH 50 mm'], pages=2))).reference
    assert found.printed_numbers == [50, 80] and found.units == 'mm' and len(found.pages) == 2


@pytest.mark.parametrize('name, data, says', [
    ('a.png', b'', 'empty'), ('a.png', b'just words', 'MP4, MOV'), ('a.dwg', b'AC1032' + bytes(99), 'DXF or PDF and add'),
    ('a.heic', b'\0\0\0\x18ftypheic' + bytes(99), 'JPEG or PNG and add'), ('a.png', samples.picture()[:200], 'damaged'),
    ('a.mp4', b'\0\0\0\x18ftypisom' + bytes(999), 'damaged'), ('a.zip', b'PK\x03\x04' + bytes(99), 'Compressed'),
    ('a.stl', samples.stl(samples.box(1, 1, 1))[:-9], 'not supported')])
def test_a_file_that_cannot_be_read_is_refused_in_one_line(tmp_path, name, data, says):
    with pytest.raises(SizeError) as caught:
        read(save(tmp_path, name, data))
    text = str(caught.value)
    assert text.startswith(name + ': ') and says in text and 'pload' not in text and '\n' not in text


def test_the_type_is_decided_from_the_bytes(tmp_path):
    assert reader.open_file(save(tmp_path, 'movie.mp4', samples.picture())).format == 'png'
    assert reader.open_file(clip(tmp_path / 'part.png', kind='mp4')).format == 'video'


def test_files_over_the_limits_are_refused_before_they_are_read(tmp_path, monkeypatch):
    monkeypatch.setattr('reference_inputs.store.MAX_UPLOAD_BYTES', 1024)
    with pytest.raises(SizeError, match='larger than'):
        reader.open_file(save(tmp_path, 'big.png', samples.picture() + bytes(2000)))
    monkeypatch.setattr(video, 'MAX_BYTES', 1000)
    with pytest.raises(SizeError, match='larger than'):
        reader.open_file(clip(tmp_path / 'big.mp4'))


# ------------------------------------------------------------------ video

@pytest.mark.parametrize('name, codec', [('a.mp4', 'libx264'), ('a.mov', 'mpeg4'), ('a.webm', 'libvpx'),
                                         ('a.mkv', 'mpeg4'), ('a.avi', 'mjpeg')])
def test_a_video_becomes_still_frames_in_order(tmp_path, name, codec):
    path = clip(tmp_path / name, codec, pixels='yuvj420p' if codec == 'mjpeg' else 'yuv420p')
    found = read(path)
    assert found.opened.format == 'video' and found.seconds == pytest.approx(4, abs=0.2)
    assert len(found.times) == len(found.pictures()) == 4 and list(found.times) == sorted(found.times)
    for n, picture in enumerate(found.pictures()):  # each of the four positions, once
        dark = np.asarray(pixels(picture).convert('L')) < 128
        assert np.nonzero(dark.any(axis=0))[0].mean() == pytest.approx(20 + n * 60 + 24.5, abs=4)


def test_a_hand_that_shakes_for_half_a_second_does_not_blur_the_stills(tmp_path):
    """Found by running a rendered walk-around: the blur outlasted the few neighbouring frames that were compared."""
    import av
    from PIL import ImageFilter
    rng = np.random.default_rng(1)
    with av.open(str(tmp_path / 'walk.mp4'), 'w') as out:
        stream = out.add_stream('libx264', rate=30)
        stream.cctx.width, stream.cctx.height, stream.cctx.pix_fmt = 320, 240, 'yuv420p'
        for n in range(240):
            picture = np.full((240, 320), 230, np.uint8)
            for x in range(n // 3, 320, 40):
                picture[:, x:x + 20] = 20
            picture = Image.fromarray(picture).convert('RGB')
            if n // 12 % 3 == 1:  # 0.4 s of every 1.2 s
                picture = picture.filter(ImageFilter.BoxBlur(4))
            noisy = np.asarray(picture).astype(float) + rng.normal(0, 3, (240, 320, 3))
            out.mux(stream.encode(av.VideoFrame.from_ndarray(np.clip(noisy, 0, 255).astype(np.uint8), format='rgb24')))
        out.mux(stream.encode())
    found = read(tmp_path / 'walk.mp4')
    edges = [np.abs(np.diff(np.asarray(pixels(p).convert('L')).astype(float), axis=1)).max() for p in found.pictures()]
    assert len(edges) == 8 and min(edges) > 100  # a blurred edge climbs by about 25 a pixel


def test_a_video_of_a_still_part_is_one_picture(tmp_path):
    assert len(read(clip(tmp_path / 'still.mp4', moving=False)).times) == 1


def test_a_browser_recording_that_does_not_say_its_length(tmp_path):
    """WebM written to a pipe has no length and no index, as a page's recorder writes it."""
    import av

    class Pipe(io.RawIOBase):
        data = b''

        def writable(self):
            return True

        def write(self, some):
            self.data += bytes(some)
            return len(some)
    whole = clip(tmp_path / 'whole.webm', 'libvpx')
    pipe = Pipe()
    with av.open(str(whole)) as source, av.open(pipe, 'w', format='webm', options={'live': '1'}) as out:
        track = out.add_stream_from_template(source.streams.video[0])
        for packet in source.demux(video=0):
            if packet.dts is not None:
                packet.stream = track
                out.mux(packet)
    found = read(save(tmp_path, 'live.webm', pipe.data))
    assert found.seconds is None and 2 <= len(found.times) <= video.MAX_FRAMES
    assert list(found.times) == sorted(found.times)


def test_a_phone_held_upright_gives_an_upright_picture():
    found, _ = video.frames(str(Path(__file__).with_name('turned.mov')), 'mov')
    assert found[0][1].size == (64, 96)


def test_sound_alone_and_long_videos_are_refused(tmp_path, monkeypatch):
    import av
    path = tmp_path / 'sound.mp4'
    with av.open(str(path), 'w') as out:
        stream = out.add_stream('aac', rate=48000)
        stream.cctx.layout = 'mono'
        frame = av.AudioFrame.from_ndarray(np.zeros((1, 1024), np.float32), format='fltp', layout='mono')
        frame.sample_rate, frame.pts = 48000, 0
        out.mux(stream.encode(frame))
        out.mux(stream.encode())
    with pytest.raises(video.VideoError, match='no picture'):
        video.frames(str(path), 'mov')
    monkeypatch.setattr(video, 'MAX_SECONDS', 2)
    with pytest.raises(video.VideoError, match='longer than'):
        video.frames(str(clip(tmp_path / 'long.mp4')), 'mov')


def test_a_playlist_cannot_make_the_reader_open_other_files(tmp_path):
    """FFmpeg reads formats that name other files or addresses. None of them is open here, whatever the file says."""
    for data in (b'#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n', b"ffconcat version 1.0\nfile '/etc/passwd'\n",
                 b'<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011"/>'):
        assert video.detect(data) is None
        for kind in video.KINDS:
            with pytest.raises(video.VideoError):
                video.frames(str(save(tmp_path, 'x.mp4', data)), kind)


def test_a_very_tall_video_does_not_cost_memory(tmp_path):
    import av
    picture = av.VideoFrame.from_ndarray(np.zeros((16000, 32, 3), np.uint8), format='rgb24')
    assert video._grey(picture).nbytes < 2**20


def test_a_folder_left_by_a_closed_terminal_is_removed(tmp_path):
    old, new = tmp_path / 'mirum-reading-old', tmp_path / 'mirum-reading-new'
    for folder in (old, new):
        folder.mkdir()
    __import__('os').utime(old, (1, 1))
    reader._tidy()
    assert not old.exists() and new.exists()  # another terminal may be reading in the new one
    new.rmdir()


def test_where_it_looks_stays_inside_the_video():
    for seconds in (0.01, 0.4, 1, 3.3, 60, 600):
        found = video.moments(seconds)
        assert 1 <= len(found) <= video.MAX_FRAMES and all(0 < t < seconds for t in found) and found == sorted(found)


# ------------------------------------------------------------------ the process

def test_the_reader_gets_no_secrets_and_stops_when_it_is_late(tmp_path, monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'secret-1')
    spy = save(tmp_path, 'spy.py', b'import json, os, sys\nsys.stdin.readline()\n'
               b'print(json.dumps({"failed": "secret-1" if "secret-1" in str(dict(os.environ)) else "clean"}))\n')
    monkeypatch.setattr(reader, 'WORKER', spy)
    with pytest.raises(SizeError, match='clean'):
        read(save(tmp_path, 'a.png', samples.picture()))
    monkeypatch.setattr(reader, 'WORKER', save(tmp_path, 'slow.py', b'import time\ntime.sleep(60)\n'))
    monkeypatch.setattr(reader, 'TIMEOUT_S', 1)
    with pytest.raises(SizeError, match='too long'):
        read(tmp_path / 'a.png')


def test_a_reader_that_breaks_says_nothing_of_its_insides(tmp_path, monkeypatch):
    monkeypatch.setattr(reader, 'WORKER', save(tmp_path, 'broken.py', b'raise SystemExit("C:/secret/path")\n'))
    with pytest.raises(SizeError) as caught:
        read(save(tmp_path, 'a.png', samples.picture()))
    assert 'secret' not in str(caught.value) and 'could not be read' in str(caught.value)


def test_a_name_is_shown_as_the_person_wrote_it(tmp_path):
    path = save(tmp_path, "Kevin's plate #2, new & small.png", samples.picture())
    assert reader.open_file(path).name == path.name


def test_the_person_s_file_is_untouched(tmp_path):
    path = save(tmp_path, 'a.stl', samples.stl(samples.box(1, 2, 3)))
    before = path.read_bytes(), path.stat().st_mtime_ns
    read(path, 'mm')
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_memory_errors_become_a_refusal(monkeypatch, capfd):
    monkeypatch.setattr(worker, '_limit_memory', lambda memory: None)
    monkeypatch.setattr(worker, '_stop_with_parent', lambda: None)
    monkeypatch.setattr('sys.stdin', type('In', (), {'buffer': io.BytesIO(b'{}\n')}))

    def work(job, say):
        raise MemoryError
    saved = __import__('os').dup(1)
    try:
        worker.serve(work, memory=read_worker.MEMORY_LIMIT, too_big='Add a simpler one.')
    finally:
        __import__('os').dup2(saved, 1)
    assert json.loads(capfd.readouterr().out.splitlines()[0]) == {'failed': 'Add a simpler one.'}
    assert build._environment().get('OPENAI_API_KEY') is None
