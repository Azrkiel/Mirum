"""J1: the two STEP readers on real CadQuery geometry.

OCCT XDE rows need CadQuery (the CAD gate image). FreeCAD rows need FreeCAD 1.0
(MIRUM_FREECAD_BIN or FreeCADCmd on PATH); without it they skip, and the J1 gate, which is
recorded in docs/evidence/j1-gate.json, is the place where both readers ran together.
"""
import asyncio
import math

import pytest

cq = pytest.importorskip('cadquery')

from verification.step_readers import freecad_binary, read_freecad, read_occt  # noqa: E402

needs_freecad = pytest.mark.skipif(freecad_binary() is None, reason='FreeCAD 1.0 not installed here')


def _export(tmp_path, workplane_or_shape, name):
    path = tmp_path / f'{name}.step'
    cq.exporters.export(workplane_or_shape, str(path))
    return str(path)


def _plate():
    return (cq.Workplane('XY').box(100, 60, 5).faces('>Z').workplane()
            .rect(80, 40, forConstruction=True).vertices().hole(6))


def _open_shell():
    solid = cq.Workplane('XY').box(10, 10, 10).val()
    return cq.Workplane().add(cq.Shell.makeShell(solid.Faces()[1:]))


READERS = [pytest.param(read_occt, id='occt_xde'), pytest.param(read_freecad, id='freecad', marks=needs_freecad)]


@pytest.mark.parametrize('reader', READERS)
def test_plate_with_four_holes(tmp_path, reader):
    out = asyncio.run(reader(_export(tmp_path, _plate(), 'plate')))
    assert out['ok'] is True, out
    assert out['extents_mm'] == pytest.approx([100, 60, 5], abs=1e-6)
    assert [h['diameter_mm'] for h in out['holes']] == pytest.approx([6.0] * 4)
    assert out['volume_mm3'] == pytest.approx(100 * 60 * 5 - 4 * math.pi * 9 * 5, rel=1e-9)


@pytest.mark.parametrize('reader', READERS)
def test_tube_bore_is_one_hole(tmp_path, reader):
    tube = cq.Workplane('XY').circle(20).circle(15).extrude(50)
    out = asyncio.run(reader(_export(tmp_path, tube, 'tube')))
    assert out['ok'] and [h['diameter_mm'] for h in out['holes']] == pytest.approx([30.0])


@pytest.mark.parametrize('reader', READERS)
def test_open_shell_is_refused(tmp_path, reader):
    out = asyncio.run(reader(_export(tmp_path, _open_shell(), 'open')))
    assert out['ok'] is False and out['failure'] in ('open_shell', 'not_one_solid')


@pytest.mark.parametrize('reader', READERS)
def test_two_solids_are_refused(tmp_path, reader):
    two = cq.Workplane('XY').box(5, 5, 5).union(cq.Workplane('XY').box(5, 5, 5).translate((20, 0, 0)))
    out = asyncio.run(reader(_export(tmp_path, two, 'two')))
    assert out['ok'] is False and out['failure'] == 'not_one_solid'


def test_garbage_file_is_a_typed_failure(tmp_path):
    path = tmp_path / 'bad.step'
    path.write_text('not a step file')
    out = asyncio.run(read_occt(str(path)))
    assert out['ok'] is False and out['failure'] in ('read_failed', 'not_one_solid')


@needs_freecad
def test_readers_agree_on_a_flanged_disc(tmp_path):
    import math as m
    pts = [(30 * m.cos(2 * m.pi * i / 6), 30 * m.sin(2 * m.pi * i / 6)) for i in range(6)]
    disc = cq.Workplane('XY').circle(45).extrude(8).faces('>Z').workplane().pushPoints(pts).hole(6.5)
    path = _export(tmp_path, disc, 'disc')
    a, b = asyncio.run(read_occt(path)), asyncio.run(read_freecad(path))
    assert a['ok'] and b['ok']
    assert abs(a['volume_mm3'] - b['volume_mm3']) / a['volume_mm3'] <= 1e-6
    assert [h['diameter_mm'] for h in a['holes']] == pytest.approx([h['diameter_mm'] for h in b['holes']])


def test_missing_freecad_is_unavailable(monkeypatch, tmp_path):
    monkeypatch.setenv('MIRUM_FREECAD_BIN', str(tmp_path / 'no-such-binary'))
    out = asyncio.run(read_freecad(str(tmp_path / 'x.step')))
    assert out == dict(reader='freecad', ok=False, failure='binary_missing')
