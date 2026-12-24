"""CAD and DXF files read for real, and a finished part compared with the file it was made from."""
import pytest

from mirum_terminal import build, files, reverie, reader

cq = pytest.importorskip('cadquery')


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('MIRUM_HOME', str(tmp_path / 'home'))


def plate(path, length=100, holes=4):
    part = cq.Workplane().box(length, 50, 20)
    spots = [(x, y) for x in (-40, 40) for y in (-15, 15)][:holes]
    cq.exporters.export(part.faces('>Z').workplane().pushPoints(spots).hole(6.5), str(path))
    return path


@pytest.mark.parametrize('ending', ['step', 'stl'])
def test_a_model_is_measured(tmp_path, ending):
    found = reader.read(reader.open_file(plate(tmp_path / f'my plate.{ending}')), 'mm')
    assert found.reference.measured['extents_mm'] == pytest.approx([100, 50, 20], abs=1e-3)
    assert len(found.pictures()) == 1
    if ending == 'step':
        assert found.reference.measured['hole_count'] == 4 and found.reference.units == 'mm'


def test_a_dxf_brings_its_numbers_and_unit(tmp_path):
    import ezdxf
    sheet = ezdxf.new(setup=True)
    sheet.header['$INSUNITS'] = 4
    space = sheet.modelspace()
    space.add_lwpolyline([(0, 0), (80, 0), (80, 50), (0, 50)], close=True)
    space.add_linear_dim(base=(0, -10), p1=(0, 0), p2=(80, 0), override={'dimlfac': 1}).render()
    sheet.saveas(tmp_path / 'plate.dxf')
    found = reader.read(reader.open_file(tmp_path / 'plate.dxf')).reference
    assert 80 in found.printed_numbers and found.units == 'mm' and len(found.pages) == 1


BODY = '''language mirum "0.3";
design t {
  let length = 100 mm;
  sketch s { plane = "XY"; offset = 0 mm; profile = [["start", 0 mm, 0 mm], ["line", "du", length, "horizontal"],
    ["line", "vertical", "dv", 50 mm], ["line", "u", 0 mm, "horizontal"], ["close"]]; }
  extrude body { profile = s; distance = 20 mm; }
  sketch h { plane = "XY"; offset = 0 mm; profile = [["circle", 20 mm, 20 mm, 3.25 mm]]; }
  extrude hole { profile = h; distance = 20 mm; }
  boolean out { operation = "subtract"; target = body; tool = hole; }
}
'''


def make(tmp_path, wanted):
    shape = reverie.shape(BODY.encode(), id='t', title='t')
    job = {'title': 't', 'shape': 't', 'name': 't', 'source': shape.spec({}).decode(), 'wanted': wanted}
    result = build.run(job, name='t', timeout_s=300, root=tmp_path / 'out')[1]
    return {c['name']: c['passed'] for c in result['checks']}, result['notes']


def test_the_finished_part_is_checked_against_the_file(tmp_path):
    sizes = [dict(kind=k, label=k.replace('_', ' '), value_mm=v, name='a.png') for k, v in
             (('overall_length', 100.0), ('overall_width', 60.0), ('hole_diameter', 6.5), ('hole_diameter', 8.0))]
    same = reader.read(reader.open_file(plate(tmp_path / 'one.step', holes=1))).reference.measured
    other = reader.read(reader.open_file(plate(tmp_path / 'long.step', length=120))).reference.measured
    checks, notes = make(tmp_path, dict(sizes=sizes, models=[dict(name='one.step', measured=same),
                                                             dict(name='long.step', measured=other)], skipped=['new.step']))
    assert checks['Overall length 100 mm, from a.png'] and checks['Hole diameter 6.5 mm, from a.png']
    assert not checks['Overall width 60 mm, from a.png'] and not checks['Hole diameter 8 mm, from a.png']
    assert checks['Volume as in one.step'] and checks['Round holes as in one.step']
    assert not checks['Largest size as in long.step (100, not 120)'] and not checks['Round holes as in long.step (1, not 4)']
    assert any('not the shape itself' in n for n in notes) and any('Not compared with new.step' in n for n in notes)


def test_a_file_that_sets_nothing_adds_no_check(tmp_path):
    checks, _ = make(tmp_path, files.Brief([]).checks({}))
    assert len(checks) == 2
