"""Builds every ready-made shape for real, in its own process, as ``mirum make`` does. Needs the CAD kernel."""
import json
import math
from pathlib import Path

import pytest

from mirum_terminal import assembly, build, cli, reverie, shapes

cq = pytest.importorskip('cadquery')

# Smaller jobs than the defaults, so the suite stays quick; the workflow also builds every default from the
# installed command.
QUICK = {'rocket-chamber': {'voxel_size_mm': 0.5, 'channel_radius_mm': 1.0, 'wall_thickness_mm': 8.0,
                            'channel_count': 20}, 'glider': {'evaluations': 12}}


def make(shape, tmp_path, values=None, **job):
    values = values or {}
    spec = shape.spec(values)
    job = {'title': shape.title, 'shape': shape.id, **job}
    job.update({'source': spec.decode(), 'name': shape.id} if isinstance(spec, bytes) else
               {'model': spec.record(), 'name': shape.id} if isinstance(spec, assembly.Model) else {'values': values})
    return build.run(job, name=shape.id, timeout_s=900, root=tmp_path)


@pytest.mark.parametrize('shape_id', [s.id for s in shapes.catalog()])
def test_every_shape_builds_and_passes_its_checks(shape_id, tmp_path):
    folder, result = make(shapes.get(shape_id), tmp_path, QUICK.get(shape_id))
    assert result['checks'] and all(c['passed'] for c in result['checks'])
    assert {f[0].rstrip('/\\') for f in result['files']} | {'sizes.csv'} == {p.name for p in folder.iterdir()}
    assert all(p.stat().st_size > 100 for p in folder.rglob('*') if p.is_file() and p.name != 'sizes.csv')
    assert [p for p in tmp_path.iterdir()] == [folder]  # nothing left behind
    drawings = {p.suffix for p in folder.glob('*-drawing.*')}
    if shape_id in ('rocket-chamber', 'glider'):  # meshes
        assert not drawings and (shape_id == 'glider' or any('no 2D drawing' in n for n in result['notes']))
    elif shape_id == 'laptop-enclosure':  # an assembly: the whole, the parts list and every part in one file
        assert not drawings and {p.suffix for p in folder.glob('*-assembly.*')} == {'.pdf', '.dxf'}
        assert len(list((folder / 'parts').glob('*-drawing.dxf'))) == 18 and not any('drawing' in n for n in result['notes'])
        took = (folder / 'laptop-enclosure-assembly.pdf').stat().st_mtime - (folder / 'report.json').stat().st_mtime
        assert took < 180, f'{took:.0f} s for the drawing'
    else:
        assert drawings == {'.pdf', '.dxf'}
        if shape_id == 'race-car':  # its wood is part of the design
            assert 'Balsa, 0.1' in next(folder.glob('*-drawing.dxf')).read_text(encoding='utf-8')
        assert f'{result["draw"][:-5]}-drawing.pdf' in (folder / 'view.html').read_text(encoding='utf-8')


def solid(folder):
    return cq.importers.importStep(str(next(folder.glob('*.step')))).val()


def design(tmp_path, body, name='t'):
    source = f'language mirum "0.3";\ndesign {name} {{\n{body}\n}}\n'.encode()
    folder, result = make(reverie.shape(source, id=name, title=name), tmp_path)
    return folder, result


def test_a_drilled_plate_has_the_closed_form_volume(tmp_path):
    folder, _ = design(tmp_path, '''
      let n = 7;
      sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 50 mm]]; }
      extrude plate { profile = s; distance = 8 mm; }
      sketch h { plane = "XY"; offset = 0 mm; profile = [["circle", 35 mm, 0 mm, 4 mm]]; }
      extrude hole { profile = h; distance = 8 mm; }
      pattern holes { target = hole; arrangement = "polar"; count = n; axis = "Z";
        step = (360 deg - 0.000001 deg) / n; }
      boolean out { operation = "subtract"; target = plate; tool = holes; }''')
    assert solid(folder).Volume() == pytest.approx(math.pi * 8 * (50**2 - 7 * 4**2), rel=1e-9)


def test_a_duct_from_a_rectangle_to_a_circle_keeps_to_its_outlines(tmp_path):
    # With the kernel's own smooth loft this duct could not be hollowed out at all.
    source = Path('examples/shapes/intake-duct.mir').read_bytes().decode()
    folder, result = build.run({'title': 'Duct', 'source': source, 'name': 'duct'}, name='duct', timeout_s=900, root=tmp_path)
    assert all(c['passed'] for c in result['checks'])
    b = (duct := solid(folder)).BoundingBox()
    assert b.xlen == pytest.approx(120, abs=0.4) and b.ylen == pytest.approx(72, abs=0.3) and b.zlen == pytest.approx(200, abs=0.01)
    inside = [duct.distance(cq.Vertex.makeVertex(0, 0, z)) for z in (20, 110, 190)]  # open along its axis, up to the wall
    assert inside == pytest.approx([23.5, 34, 34], abs=1.0)


def test_a_tray_with_a_question_named_lines_and_two_kinds_of_hole_is_what_its_numbers_say(tmp_path, capsys):
    source = Path('examples/shapes/cable-tray.mir').read_bytes()
    folders = {}
    for wall in (3, 4):
        tray = reverie.shape(source, id='tray', title='Tray')
        folders[wall], result = make(tray, tmp_path, {'wall': float(wall)})
        assert [c['name'] for c in result['checks'] if not c['passed']] == ([] if wall == 3 else ['Mass limit'])  # 33 g and 43 g, and 40 g are allowed
        assert ['Petg, density', '1270 kg/m3'] in result['facts']
        w = wall
        hollow = 80 * 50 * 30 - (80 - 2 * w) * (50 - w) * (30 - w)
        holes = math.pi * (2.5**2 * w + 2 * (2**2 * w + (4**2 - 2**2) * w / 2))
        assert solid(folders[wall]).Volume() == pytest.approx(hollow - holes, rel=1e-6)
        weighed = json.loads((folders[wall] / 'run.json').read_text())['results']['requirements']['require.mass_max']
        assert weighed['value'] == pytest.approx((hollow - holes) * 1.27e-6, rel=1e-6) and weighed['state'] == ('passed' if wall == 3 else 'failed')
        # open at the top and at the back, closed at the front
        inside = solid(folders[wall])
        assert not inside.isInside(cq.Vector(40, 49.9, 20)) and inside.isInside(cq.Vector(40, 0.1, 20)) and not inside.isInside(cq.Vector(40, 25, 29.9))
    capsys.readouterr()
    assert cli.main(['compare', str(folders[3]), str(folders[3])]) == 0
    assert cli.main(['compare', str(folders[3]), str(folders[4])]) == 1
    said = capsys.readouterr().out
    assert 'size wall: 3 mm -> 4' in said and 'require.mass_max: passed -> failed' in said


def test_the_housing_has_the_symmetry_and_size_its_numbers_say(tmp_path):
    housing = shapes.get('motor-housing')
    folder, _ = make(housing, tmp_path, {'fin_count': 24})
    part = solid(folder)
    box = part.BoundingBox()
    assert (box.xlen, box.ylen, box.zlen) == pytest.approx((170, 170, 120), abs=1e-3)
    # Euler: V - E + F - (inner loops) = 2 (1 - g) for one shell. Through holes: bearing bore, 8 bolts and the
    # cable entry, which opens the already open bore: 1 + 8 + 1.
    faces, edges, vertices = part.Faces(), part.Edges(), part.Vertices()
    inner = sum(len(f.innerWires()) for f in faces)
    assert len(vertices) - len(edges) + len(faces) - inner == 2 * (1 - 10)


def test_the_manifold_block_is_as_long_as_its_stations(tmp_path):
    folder, _ = make(shapes.get('valve-manifold'), tmp_path, {'stations': 4})
    assert solid(folder).BoundingBox().xlen == pytest.approx(4 * 38 + 24, abs=1e-6)


def test_a_limit_the_part_breaks_is_reported_as_broken(tmp_path):
    _, result = design(tmp_path, '''
      require { envelope = [10 mm, 10 mm, 10 mm]; min_wall = 1 mm; }
      sketch s { plane = "XY"; offset = 0 mm; profile = [["circle", 0 mm, 0 mm, 6 mm]]; }
      extrude out { profile = s; distance = 5 mm; }''')
    assert {'name': 'Overall size limit', 'passed': False} in result['checks']
    assert any('Min wall' in n and 'cannot measure' in n for n in result['notes'])


def test_a_part_the_kernel_cannot_make_says_which_step(tmp_path):
    with pytest.raises(build.BuildError, match='round'):
        design(tmp_path, '''
          sketch s { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", 10 mm, "horizontal"],
            ["line", "vertical", "dv", 10 mm], ["line", "u", 0 mm, "horizontal"], ["close"]]; }
          extrude b { profile = s; distance = 5 mm; }
          fillet round { target = b; edges = b.side_edges; radius = 30 mm; }''')
    assert not list(tmp_path.iterdir())


def test_modules_that_do_not_fit_are_refused_with_the_size_they_need(tmp_path):
    with pytest.raises(build.BuildError, match='do not fit'):
        make(shapes.get('equipment-bay'), tmp_path, {'length_mm': 200.0})


def test_report_and_view_agree_with_the_file(tmp_path):
    folder, _ = make(shapes.get('valve-manifold'), tmp_path)
    report = json.loads((folder / 'report.json').read_text())
    assert report['measured']['volume'] == pytest.approx(solid(folder).Volume(), rel=1e-6)
    assert 'Hydraulic valve manifold' in (folder / 'view.html').read_text(encoding='utf-8')


def test_a_drawing_that_goes_wrong_never_costs_the_part(tmp_path):
    shape = shapes.get('valve-manifold')
    job = {'title': shape.title, 'source': shape.spec({}).decode(), 'name': shape.id, 'shape': shape.id}
    folder, result = build.run(job, name=shape.id, timeout_s=900, root=tmp_path, given={'threads': ['5=M6x1']})
    assert (folder / 'valve-manifold.step').is_file() and result['draw'] is None and not list(folder.glob('*drawing*'))
    assert any(n.startswith('There is no 2D drawing: The part has no round hole') for n in result['notes'])
    assert {f[0] for f in result['files']} | {'sizes.csv'} == {p.name for p in folder.iterdir()}


def test_a_drawing_is_made_again_in_place(tmp_path):
    import pypdfium2
    folder, result = make(shapes.get('dragster-wedge'), tmp_path)
    before = {p.name for p in folder.iterdir()}
    step = folder / result['draw']
    for material in ('Balsa', 'Pine'):
        into, again = build.draw(step, title='Wedge', given={'material': material}, into=folder)
        assert into == folder and {p.name for p in folder.iterdir()} == before
    page = pypdfium2.PdfDocument(folder / again['files'][0][0])
    text = page[0].get_textpage().get_text_range()
    page.close()
    assert 'Pine' in text and 'Balsa' not in text
    other, _ = build.draw(step, title='Wedge', root=tmp_path / 'elsewhere')
    assert other.parent == tmp_path / 'elsewhere' and len(list(other.iterdir())) == 2
    whole = tmp_path / 'broken.step'
    whole.write_text('not a step file')
    with pytest.raises(build.BuildError):
        build.draw(whole, title='x', root=tmp_path / 'elsewhere')


def test_a_fit_goes_through_the_whole_build(tmp_path):
    folder, result = make(shapes.get('dragster-wedge'), tmp_path)
    into, again = build.draw(folder / result['draw'], title='Wedge', given={'fits': ['Ø20=H9']}, into=folder)
    assert again['fitted'] == [next(f'Ø20 has H9: {s["where"]}' for s in again['sizes'] if s['name'] == 'Ø20')]
    assert [s['name'] for s in again['sizes']] == [s['name'] for s in result['sizes']]
    with pytest.raises(build.BuildError, match='no size 21.77 on the drawing'):
        build.draw(folder / result['draw'], title='Wedge', given={'fits': ['21.77=H7']}, into=folder)
    assert (folder / again['files'][0][0]).is_file()  # the drawing from before is still there
