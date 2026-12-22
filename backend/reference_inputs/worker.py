"""Bounded reader for one uploaded file. Runs in its own process, never in the API.

Usage: python worker.py <input> <format> <units or -> <output folder>

Writes ``report.json`` and ``page-N.png|jpg``. Everything later stages use is made here: pictures are
decoded and encoded again (no metadata, no original bytes) and 3D files become numbers. No text from
the file is copied into the report, only the numbers found in it. ProcessRunner supplies the deadline,
memory cap and an environment without keys; like the acceptance worker this is not an OS sandbox.
"""
import io
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reference_inputs.formats import MAX_PAGE_BYTES, MM_PER_UNIT, UNITLESS, ReferenceError  # noqa: E402

MAX_SIDE = 3072
MAX_PIXELS = 60_000_000
MAX_PAGES = 6
MAX_FILE_NUMBERS = 4000
MAX_CYLINDERS = 200
SHEET_DPI = 200
MAX_SCRATCH_FILE = 80 * 1024**2  # one written file; the largest configurable upload is 64 MB


def save_picture(image, out: Path, index: int, *, photo: bool) -> dict:
    """Pixels only: whatever else the upload carried stays behind."""
    from PIL import Image
    image = image.convert('RGB')
    if max(image.size) > MAX_SIDE:
        image.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    clean = Image.new('RGB', image.size)
    clean.paste(image)
    name = f'page-{index}.' + ('jpg' if photo else 'png')
    if photo:
        clean.save(out / name, 'JPEG', quality=90)
    else:
        clean.save(out / name, 'PNG', optimize=True)
    return dict(file=name, mime='image/jpeg' if photo else 'image/png', width=clean.width, height=clean.height)


def read_image(data: bytes, fmt: str, out: Path) -> dict:
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        with Image.open(io.BytesIO(data), formats=[fmt.upper()]) as image:
            if image.width * image.height > MAX_PIXELS:
                raise ReferenceError('The picture has too many pixels. Save a smaller one, up to 60 megapixels.')
            if min(image.size) < 32:
                raise ReferenceError('The picture is too small to read.')
            page = ImageOps.exif_transpose(image)
            if page.mode in ('RGBA', 'LA', 'PA') or 'transparency' in page.info:  # line art on nothing is on white
                page = page.convert('RGBA')
                page = Image.alpha_composite(Image.new('RGBA', page.size, 'white'), page)
            saved = save_picture(page, out, 1, photo=fmt in ('jpeg', 'webp'))
    except ReferenceError:
        raise
    except Exception:
        raise ReferenceError('The picture is damaged or cannot be decoded.') from None
    return dict(pages=[saved], page_count=1)


def read_pdf(data: bytes, out: Path) -> dict:
    import pypdfium2 as pdfium
    from reference_inputs.dimension_text import numbers, stated_unit
    try:
        document = pdfium.PdfDocument(data)
        count = len(document)
    except Exception as exc:
        locked = 'password' in str(exc).lower()
        raise ReferenceError('The PDF needs a password. Save an unlocked copy and upload that.' if locked
                             else 'The PDF is damaged or cannot be opened.') from None
    if count == 0:
        raise ReferenceError('The PDF has no pages.')
    pages, printed, units, written = [], [], set(), 0
    try:
        for index in range(min(count, MAX_PAGES)):
            page = document[index]
            width, height = page.get_size()  # points, 1/72 inch
            if not (0 < width < 1e5 and 0 < height < 1e5):
                raise ReferenceError('The PDF has a page size that cannot be drawn.')
            scale = min(SHEET_DPI / 72, MAX_SIDE / max(width, height))
            picture = page.render(scale=scale, may_draw_forms=False).to_pil()
            saved = save_picture(picture, out, index + 1, photo=False)
            written += (out / saved['file']).stat().st_size
            if pages and written > MAX_PAGE_BYTES:  # more than can be sent: stop before the scratch disk fills
                (out / saved['file']).unlink()
                break
            pages.append(saved)
            text = page.get_textpage().get_text_bounded()[:200_000]
            for line in text.splitlines():
                printed.extend(numbers(line[:2000]))
                units.add(stated_unit(line[:2000]))
    except ReferenceError:
        raise
    except Exception:
        raise ReferenceError('The PDF is damaged or cannot be drawn.') from None
    units.discard(None)
    return dict(pages=pages, page_count=count, printed_numbers=printed, units=units.pop() if len(units) == 1 else None)


def read_dxf(data: bytes, out: Path) -> dict:
    from reference_inputs.dimension_text import numbers
    path = out / 'input.dxf'
    path.write_bytes(data)
    try:
        import ezdxf
        from ezdxf import recover
        try:
            document = ezdxf.readfile(path)
        except ezdxf.DXFStructureError:
            document, _ = recover.readfile(path)
        space = document.modelspace()
        if len(space) == 0:
            raise ReferenceError('The DXF drawing is empty.')
        printed: list = []
        dimensions, scaled = 0, False

        def take(entity) -> None:
            kind = entity.dxftype()
            if kind == 'MTEXT':
                printed.extend(numbers(entity.plain_text()))
            elif kind in ('TEXT', 'ATTRIB'):
                printed.extend(numbers(entity.plain_text()))

        for entity in space:
            take(entity)
            if entity.dxftype() == 'DIMENSION':
                dimensions += 1
                scaled |= abs(float(entity.override().get('dimlfac', 1) or 1) - 1) > 1e-9
                before = len(printed)
                for part in entity.virtual_entities():  # the text exactly as it is drawn
                    take(part)
                if len(printed) == before and isinstance(value := entity.get_measurement(), float):
                    printed.append(round(value, 4))
            if len(printed) > 20 * MAX_FILE_NUMBERS:
                break
        from ezdxf.addons.drawing import matplotlib as draw
        from ezdxf.addons.drawing.config import Configuration, ImagePolicy
        space.dxf_layout.dxf.current_style_sheet = ''  # a plot style named by the file would be opened too
        # A DXF names its pictures by path, and by default they would be opened from this machine's disk.
        draw.qsave(space, out / 'sheet.png', bg='#FFFFFF', fg='#000000', dpi=SHEET_DPI, size_inches=(15, 10.5),
                   config=Configuration(image_policy=ImagePolicy.IGNORE))
        from PIL import Image
        with Image.open(out / 'sheet.png') as sheet:
            pages = [save_picture(sheet, out, 1, photo=False)]
        code = int(document.header.get('$INSUNITS', 0) or 0)
    except ReferenceError:
        raise
    except Exception:
        raise ReferenceError('The DXF drawing is damaged or uses features that cannot be read.') from None
    # The header names the unit of the coordinates. A dimension scale prints another unit, which nothing names.
    units = None if scaled else {1: 'in', 2: 'ft', 4: 'mm', 5: 'cm', 6: 'm'}.get(code)
    return dict(pages=pages, page_count=1, printed_numbers=printed, units=units, dimension_entities=dimensions)


def group_holes(cylinders: list) -> list:
    """Full round holes from inward-facing cylindrical faces: same axis line and radius, arcs adding to a full turn.

    A fillet or a slot end is an inward arc too, but never adds up to a full turn, so it is not a hole.
    """
    groups: list = []
    for c in cylinders:
        if not c['inward']:
            continue
        low, high = sorted(c['span'])
        for g in groups:
            offset = [a - b for a, b in zip(c['point_mm'], g['point_mm'])]
            along = sum(a * b for a, b in zip(offset, g['axis']))
            away = math.sqrt(max(0.0, sum(o * o for o in offset) - along * along))
            facing = sum(a * b for a, b in zip(c['axis'], g['axis']))
            if abs(abs(facing) - 1) < 1e-6 and away < 1e-3 and abs(c['radius_mm'] - g['radius_mm']) < 1e-4:
                ends = (along + low, along + high) if facing > 0 else (along - high, along - low)
                g.update(turn=g['turn'] + c['turn'], low=min(g['low'], ends[0]), high=max(g['high'], ends[1]))
                break
        else:
            groups.append(dict(point_mm=c['point_mm'], axis=c['axis'], radius_mm=c['radius_mm'], turn=c['turn'],
                               low=low, high=high))
    holes = [dict(diameter_mm=2 * g['radius_mm'], axis=g['axis'], length_mm=g['high'] - g['low'],
                  point_mm=[p + a * g['low'] for p, a in zip(g['point_mm'], g['axis'])])
             for g in groups if g['turn'] >= 2 * math.pi - 1e-3 and g['high'] > g['low']]
    return sorted(holes, key=lambda h: (round(h['diameter_mm'], 6), h['point_mm']))


def measure_solid(path: str, fmt: str) -> tuple:
    """(measurements in mm, shape). OCCT converts the file's own unit to millimetres while reading."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp, BRepGProp_Face
    from OCP.BRepTools import BRepTools
    from OCP.Bnd import Bnd_Box
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.GProp import GProp_GProps
    from OCP.gp import gp_Pnt, gp_Vec
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    if fmt == 'step':
        from OCP.STEPControl import STEPControl_Reader as Reader
    else:
        from OCP.IGESControl import IGESControl_Reader as Reader
    reader = Reader()
    if reader.ReadFile(path) != IFSelect_RetDone:
        raise ReferenceError('The 3D model is damaged or cannot be opened.')
    reader.TransferRoots()
    shape = reader.OneShape()
    if shape is None or shape.IsNull():
        raise ReferenceError('The 3D model contains no geometry.')

    solids, explorer = 0, TopExp_Explorer(shape, TopAbs_SOLID)
    while explorer.More():
        solids += 1
        explorer.Next()
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    if box.IsVoid():
        raise ReferenceError('The 3D model contains no geometry.')
    low, high = box.Get()[:3], box.Get()[3:]
    volume, area = GProp_GProps(), GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, area)
    if solids:
        BRepGProp.VolumeProperties_s(shape, volume)
    faces, cylinders, explorer = 0, [], TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face_s(explorer.Current())
        faces += 1
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() == GeomAbs_Cylinder and len(cylinders) < 5000:
            cylinder = surface.Cylinder()
            origin, direction = cylinder.Axis().Location(), cylinder.Axis().Direction()
            umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
            point, normal = gp_Pnt(), gp_Vec()
            BRepGProp_Face(face).Normal((umin + umax) / 2, (vmin + vmax) / 2, point, normal)
            offset = gp_Vec(origin, point)
            radial = offset - gp_Vec(direction).Multiplied(offset.Dot(gp_Vec(direction)))
            cylinders.append(dict(
                radius_mm=float(cylinder.Radius()), axis=[direction.X(), direction.Y(), direction.Z()],
                point_mm=[origin.X(), origin.Y(), origin.Z()], span=[float(vmin), float(vmax)],
                turn=float(umax - umin), inward=bool(normal.Dot(radial) < 0)))
        explorer.Next()
    holes = group_holes(cylinders)
    extents = [float(b - a) for a, b in zip(low, high)]
    if not all(math.isfinite(x) and 0 <= x < 1e7 for x in extents) or max(extents) <= 0:
        raise ReferenceError('The 3D model has a size that is not usable.')
    return dict(extents_mm=extents, bbox_min_mm=[float(x) for x in low], solids=solids, faces=faces,
                valid=bool(BRepCheck_Analyzer(shape).IsValid()), closed=solids > 0,
                volume_mm3=abs(float(volume.Mass())) if solids else None, surface_area_mm2=float(area.Mass()),
                hole_count=len(holes), holes=holes[:MAX_CYLINDERS]), shape


def tessellate(shape, size: float):
    import numpy as np
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    BRepMesh_IncrementalMesh(shape, max(size * 2e-3, 1e-4), False, 0.3, False)
    out, explorer = [], TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        place = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(TopoDS.Face_s(explorer.Current()), place)
        if mesh is not None:
            move = place.Transformation()
            nodes = [mesh.Node(i).Transformed(move) for i in range(1, mesh.NbNodes() + 1)]
            points = np.array([[p.X(), p.Y(), p.Z()] for p in nodes])
            index = np.array([mesh.Triangle(i).Get() for i in range(1, mesh.NbTriangles() + 1)]) - 1
            if len(index):
                out.append(points[index])
        explorer.Next()
    return np.concatenate(out) if out else None


def read_solid(data: bytes, fmt: str, out: Path) -> dict:
    from reference_inputs.mesh import contact_sheet
    path = out / f'input.{fmt}'
    path.write_bytes(data)
    try:
        measured, shape = measure_solid(str(path), fmt)
        triangles = tessellate(shape, max(measured['extents_mm']))
        pages = [save_picture(contact_sheet(triangles), out, 1, photo=False)] if triangles is not None else []
    except ReferenceError:
        raise
    except Exception:
        raise ReferenceError('The 3D model is damaged or uses features that cannot be read.') from None
    return dict(pages=pages, page_count=1, measured=measured, units='mm')


def read_mesh(data: bytes, fmt: str, units: str | None, out: Path) -> dict:
    from reference_inputs import mesh
    scale = None
    if fmt == '3mf':
        triangles, scale = mesh.parse_3mf(data)
    else:
        triangles = (mesh.parse_stl if fmt == 'stl' else mesh.parse_obj)(data)
        scale = MM_PER_UNIT.get(units) if units else None
    measured = mesh.measure(triangles, scale or 1.0)
    if max(measured['extents_mm']) <= 0:
        raise ReferenceError('The mesh has no size.')
    pages = [save_picture(mesh.contact_sheet(triangles), out, 1, photo=False)]
    return dict(pages=pages, page_count=1, measured=measured, units='mm' if scale else None)


def read(data: bytes, fmt: str, units: str | None, out: Path) -> dict:
    if fmt in ('step', 'iges'):
        report = read_solid(data, fmt, out)
    elif fmt in ('stl', 'obj', '3mf'):
        report = read_mesh(data, fmt, units if fmt in UNITLESS else None, out)
    elif fmt == 'pdf':
        report = read_pdf(data, out)
    elif fmt == 'dxf':
        report = read_dxf(data, out)
    else:
        report = read_image(data, fmt, out)
    if (printed := report.get('printed_numbers')) is not None:
        report['printed_numbers'] = sorted({round(float(n), 6) for n in printed if 0 < n < 1e7})[:MAX_FILE_NUMBERS]
    return report


def limit_files() -> None:
    """No core dumps, and no single file that could fill the scratch disk. POSIX only, like ProcessRunner."""
    try:
        import resource
    except ImportError:
        return
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_SCRATCH_FILE, MAX_SCRATCH_FILE))


def main() -> int:
    limit_files()
    source, fmt, units, folder = sys.argv[1:]
    out = Path(folder)
    try:
        report = dict(ok=True, **read(Path(source).read_bytes(), fmt, None if units == '-' else units, out))
    except ReferenceError as exc:
        report = dict(ok=False, message=str(exc))
    except MemoryError:
        report = dict(ok=False, message='The file needs too much memory to read. Upload a simpler one.')
    (out / 'report.json').write_text(json.dumps(report, allow_nan=False), encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
