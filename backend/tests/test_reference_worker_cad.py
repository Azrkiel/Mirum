"""STEP, IGES and DXF files read with the real libraries, through the real bounded worker process."""
import asyncio
import io
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import cadquery as cq
import ezdxf
import pytest
from hypothesis import given, settings, strategies as st

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / 'tests'))

from tests.hypothesis_profiles import examples
from reference_inputs import worker
from reference_inputs.formats import ReferenceError, detect
from reference_inputs.store import ReferenceStore, ingest, run_worker


def plate():
    return (cq.Workplane('XY').box(100, 60, 12).faces('>Z').workplane()
            .pushPoints([(-40, -20), (40, -20), (-40, 20), (40, 20)]).hole(6.5)
            .faces('>Z').workplane().slot2D(30, 10).cutThruAll().edges('|Z and (<X or >X)').fillet(5))


def exported(shape, tmp_path, kind='STEP', **options):
    path = tmp_path / f'part.{kind.lower()}'
    if kind == 'STEP':
        cq.exporters.export(shape, str(path), exportType='STEP', **options)
    else:
        from OCP.IGESControl import IGESControl_Writer
        writer = IGESControl_Writer('MM', 1)
        writer.AddShape(shape.val().wrapped)
        writer.ComputeModel()
        assert writer.Write(str(path))
    return path.read_bytes()


@pytest.mark.asyncio
async def test_a_step_part_is_measured_in_the_worker(tmp_path):
    data = exported(plate(), tmp_path)
    assert detect(data) == 'step'
    reference = await ingest(data, 'plate.step', 'in', into=ReferenceStore())  # a chosen unit never rescales a STEP
    m = reference.measured
    assert m['extents_mm'] == pytest.approx([100, 60, 12], abs=1e-6)
    assert m['volume_mm3'] == pytest.approx(plate().val().Volume(), rel=1e-9)
    assert (m['solids'], m['valid'], reference.units, reference.chosen_units) == (1, True, 'mm', None)
    # the four holes only: neither the slot ends nor the corner fillets are holes
    assert [h['diameter_mm'] for h in m['holes']] == pytest.approx([6.5] * 4)
    assert sorted((round(h['point_mm'][0]), round(h['point_mm'][1])) for h in m['holes']) == [(-40, -20), (-40, 20), (40, -20), (40, 20)]
    assert all(h['length_mm'] == pytest.approx(12) for h in m['holes'])
    assert reference.pages[0]['data'][:4] == b'\x89PNG'


@pytest.mark.asyncio
async def test_an_iges_part_is_measured(tmp_path):
    data = exported(cq.Workplane('XY').box(30, 20, 10), tmp_path, 'IGES')
    assert detect(data) == 'iges'
    report, pages = await run_worker(data, 'iges', None)
    assert report['measured']['extents_mm'] == pytest.approx([30, 20, 10], abs=1e-4)
    assert report['measured']['surface_area_mm2'] == pytest.approx(2200, rel=1e-6) and pages


@pytest.mark.asyncio
@pytest.mark.parametrize('fmt,data', [
    ('step', b'ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n#1=GARBAGE(;\nENDSEC;\nEND-ISO-10303-21;\n'),
    ('dxf', b'0\nSECTION\n2\nENTITIES\n0\nLINE\n10\nnot a number\n'), ('pdf', b'%PDF-1.7\nbroken'),
], ids=['step', 'dxf', 'pdf'])
async def test_broken_files_are_refusals_not_crashes(fmt, data):
    with pytest.raises(ReferenceError) as refusal:
        await run_worker(data, fmt, None)
    assert '/' not in str(refusal.value) and 'Traceback' not in str(refusal.value)


def dxf(units=4, override='', factor=1):
    document = ezdxf.new('R2010', setup=True)
    document.header['$INSUNITS'] = units
    space = document.modelspace()
    space.add_lwpolyline([(0, 0), (100, 0), (100, 60), (0, 60)], close=True)
    space.add_circle((20, 20), 3.25)
    space.add_linear_dim(base=(0, -15), p1=(0, 0), p2=(100, 0), text=override or '<>', override={'dimlfac': factor}).render()
    space.add_diameter_dim(center=(20, 20), radius=3.25, angle=45, override={'dimlfac': factor}).render()
    space.add_text('THK 12', dxfattribs={'height': 4}).set_placement((0, 80))
    out = io.StringIO()
    document.write(out)
    return out.getvalue().encode()


@pytest.mark.asyncio
async def test_a_dxf_drawing_gives_its_sheet_numbers_and_unit():
    data = dxf()
    assert detect(data) == 'dxf'
    report, pages = await run_worker(data, 'dxf', None)
    assert {100.0, 6.5, 12.0} <= set(report['printed_numbers'])
    assert report['units'] == 'mm' and report['dimension_entities'] == 2 and len(pages) == 1
    assert 'THK' not in str(report)


@pytest.mark.asyncio
async def test_a_dxf_dimension_counts_as_printed_not_as_drawn():
    """An overridden dimension prints 120 although the line is 100 long: 120 is what the drawing says."""
    report, _ = await run_worker(dxf(units=0, override='120'), 'dxf', None)
    assert 120.0 in report['printed_numbers'] and 100.0 not in report['printed_numbers']
    assert report['units'] is None
    # a sheet drawn in metres and dimensioned in centimetres prints 10000 beside a line of length 100
    report, _ = await run_worker(dxf(factor=100), 'dxf', None)
    assert {10000.0, 650.0} <= set(report['printed_numbers']) and 100.0 not in report['printed_numbers']
    assert report['units'] is None, 'the header gives the unit of the line, not of the scaled number'


@pytest.mark.parametrize('nested', [False, True])
def test_a_dxf_cannot_open_pictures_on_this_machine(tmp_path, nested):
    """Security review M4: an IMAGE entity names a file by path, and the drawing library would open it."""
    from PIL import Image
    secret = tmp_path / 'secret.png'
    Image.new('RGB', (64, 64), (255, 0, 0)).save(secret)
    document = ezdxf.new('R2010', setup=True)
    space = document.modelspace()
    space.add_lwpolyline([(0, 0), (100, 0), (100, 60), (0, 60)], close=True)
    home = document.blocks.new('B') if nested else space
    for name in (str(secret), str(tmp_path / 'missing.png'), '../secret.png', 'secret.png'):
        home.add_image(document.add_image_def(filename=name, size_in_pixel=(64, 64)), insert=(10, 10), size_in_units=(40, 40))
    if nested:
        space.add_blockref('B', (0, 0))
    style = tmp_path / 'secret-style.txt'
    style.write_text('not a plot style')
    space.dxf_layout.dxf.current_style_sheet = str(style)
    text = io.StringIO()
    document.write(text)
    out = tmp_path / 'out'
    out.mkdir()
    source = tmp_path / 'in.dxf'
    source.write_bytes(text.getvalue().encode())
    # In a process of its own, as the app runs it. What earlier tests left in this one must not decide the result.
    code = """
import json, sys, traceback
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from PIL import Image
from reference_inputs import worker
opened, real = [], Image.open
Image.open = lambda f, *a, **k: opened.append(str(f)) or real(f, *a, **k)
try:
    report = worker.read(Path(sys.argv[2]).read_bytes(), 'dxf', None, Path(sys.argv[3]))
except Exception as exc:
    traceback.print_exception(exc.__context__ or exc)
    sys.exit(1)
print(json.dumps([opened, report['pages'][0]['file']]))
"""
    done = subprocess.run([sys.executable, '-c', code, str(BACKEND), str(source), str(out)], capture_output=True, text=True,
                          timeout=120, env=dict(os.environ, HOME=str(tmp_path), MPLCONFIGDIR=str(tmp_path), MPLBACKEND='Agg',
                                                XDG_CACHE_HOME=str(tmp_path)))
    assert done.returncode == 0, done.stderr[-3000:]
    opened, drawn = json.loads(done.stdout.splitlines()[-1])
    assert not any('secret' in f or 'missing' in f for f in opened), opened
    with Image.open(out / drawn) as page:
        colours = {c for _, c in page.getcolors(1 << 24)}
    assert (255, 0, 0) not in colours and len(colours) > 1, 'the outline is drawn, the picture is not'


@pytest.mark.asyncio
async def test_the_worker_environment_holds_no_keys(monkeypatch, tmp_path):
    import process_runner
    monkeypatch.setenv('GEMINI_API_KEY_HEAVY', 'secret-key')
    monkeypatch.setenv('MIRUM_ACCESS_TOKEN', 'secret-token')
    seen = {}
    real = process_runner.ProcessRunner.run

    async def spy(self, command, **kwargs):
        seen.update(kwargs['env'])
        return await real(self, command, **kwargs)

    monkeypatch.setattr(process_runner.ProcessRunner, 'run', spy)
    await run_worker(exported(cq.Workplane('XY').box(1, 2, 3), tmp_path), 'step', None)
    assert seen and 'secret' not in ' '.join(seen.values())


@pytest.mark.asyncio
async def test_only_two_files_are_read_at_once(monkeypatch):
    from reference_inputs import store
    gate = asyncio.Event()

    async def slow(*_args):
        await gate.wait()
        return dict(ok=True, pages=[], page_count=1), []

    monkeypatch.setattr(store, 'run_worker', slow)
    data = b'%PDF-1.4'
    busy = [asyncio.create_task(ingest(data, 'a', None, into=ReferenceStore())) for _ in range(2)]
    await asyncio.sleep(0.01)
    with pytest.raises(ReferenceError) as refusal:
        await ingest(data, 'b', None)
    assert refusal.value.status == 503
    gate.set()
    await asyncio.gather(*busy)
    assert store._reading == 0
    await ingest(data, 'c', None, into=ReferenceStore())


@settings(max_examples=examples(12))
@given(st.integers(30, 200), st.integers(30, 200), st.integers(3, 40), st.integers(2, 12), st.integers(1, 3), st.booleans())
def test_box_with_holes_matches_the_closed_form(tmp_path_factory, a, b, c, d, n, flip):
    """V = abc - n pi (d/2)^2 c, and exactly n holes of diameter d, whichever way the part is turned."""
    points = [((i - (n - 1) / 2) * 1.0 * a / 4, 0) for i in range(n)]
    d = min(d, a // 5)
    part = cq.Workplane('XY').box(a, b, c).faces('>Z').workplane().pushPoints(points).hole(d)
    if flip:
        part = part.rotate((0, 0, 0), (1, 1, 0), 90).translate((500, -30, 7))
    path = tmp_path_factory.mktemp('p') / 'p.step'
    cq.exporters.export(part, str(path), exportType='STEP')
    m, _ = worker.measure_solid(str(path), 'step')
    assert m['volume_mm3'] == pytest.approx(a * b * c - n * math.pi * (d / 2) ** 2 * c, rel=1e-9)
    assert [h['diameter_mm'] for h in m['holes']] == pytest.approx([d] * n)
    if not flip:
        assert m['extents_mm'] == pytest.approx([a, b, c], abs=1e-6)
