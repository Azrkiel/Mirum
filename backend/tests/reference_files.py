"""Small valid files for the reference-input tests, written by hand so no exporter is needed."""
import io
import zipfile

import numpy as np

BOX_FACES = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
             (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]


def box(a, b, c, origin=(0, 0, 0)):
    corners = np.array([[x, y, z] for x in (0, a) for y in (0, b) for z in (0, c)], float) + origin
    return corners[np.array(BOX_FACES)]


def stl(triangles):
    rows = np.zeros(len(triangles), dtype=[('n', '<f4', 3), ('v', '<f4', (3, 3)), ('a', '<u2')])
    rows['v'] = triangles
    return b'mirum test'.ljust(80) + len(triangles).to_bytes(4, 'little') + rows.tobytes()


def stl_text(triangles):
    lines = ['solid part']
    for t in triangles:
        lines += ['facet normal 0 0 0', 'outer loop', *(f'vertex {x:g} {y:g} {z:g}' for x, y, z in t), 'endloop', 'endfacet']
    return '\n'.join([*lines, 'endsolid part']).encode()


def obj(triangles):
    points = '\n'.join(f'v {x:g} {y:g} {z:g}' for x, y, z in triangles.reshape(-1, 3))
    faces = '\n'.join(f'f {i + 1}//1 {i + 2}//1 {i + 3}//1' for i in range(0, 3 * len(triangles), 3))
    return f'mtllib ../../etc/passwd\n{points}\n{faces}\n'.encode()


def threemf(triangles, unit='millimeter', item='', xml=None):
    points = ''.join(f'<vertex x="{x:g}" y="{y:g}" z="{z:g}"/>' for x, y, z in triangles.reshape(-1, 3))
    faces = ''.join(f'<triangle v1="{i}" v2="{i + 1}" v3="{i + 2}"/>' for i in range(0, 3 * len(triangles), 3))
    model = xml or ('<?xml version="1.0"?><model unit="%s" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/'
                    '2015/02"><resources><object id="1" type="model"><mesh><vertices>%s</vertices><triangles>%s'
                    '</triangles></mesh></object><object id="2"><components><component objectid="1"/></components>'
                    '</object></resources><build><item objectid="2" %s/></build></model>' % (unit, points, faces, item))
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, text in (('[Content_Types].xml', '<Types/>'), ('3D/3dmodel.model', model)):
            archive.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), text, zipfile.ZIP_DEFLATED)
    return out.getvalue()


def pdf(lines, pages=1, size=(842, 595)):
    """Each line is drawn as real text, so it lands in the PDF's text layer."""
    objects = ['<< /Type /Catalog /Pages 2 0 R >>',
               '<< /Type /Pages /Count %d /Kids [%s] >>' % (pages, ' '.join(f'{4 + 2 * i} 0 R' for i in range(pages))),
               '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>']
    text = ''.join(f'BT /F1 18 Tf 60 {500 - 30 * i} Td ({line}) Tj ET\n' for i, line in enumerate(lines))
    text += '100 100 400 200 re S\n'
    for i in range(pages):
        objects.append('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %g %g] /Contents %d 0 R /Resources << /Font '
                       '<< /F1 3 0 R >> >> >>' % (*size, 5 + 2 * i))
        objects.append(f'<< /Length {len(text)} >>\nstream\n{text}endstream')
    out, offsets = b'%PDF-1.4\n', []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f'{number} 0 obj\n{body}\nendobj\n'.encode('latin-1')
    start = len(out)
    out += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode()
    out += b''.join(f'{o:010d} 00000 n \n'.encode() for o in offsets)
    return out + f'trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n'.encode()


def picture(fmt='PNG', size=(400, 300), **save):
    from PIL import Image, ImageDraw
    image = Image.new('RGB', size, 'white')
    ImageDraw.Draw(image).rectangle((size[0] // 8, size[1] // 8, size[0] // 2, size[1] // 2), outline='black')
    out = io.BytesIO()
    image.save(out, fmt, **save)
    return out.getvalue()
