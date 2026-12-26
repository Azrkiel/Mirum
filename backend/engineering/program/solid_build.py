"""Reverie 0.7: the shape of a solid, read from its STEP file and measured (LANGUAGE-0.7.md section 6).

Runs where OCP is available, in a process with limits on its time and memory: the file comes from somebody else. ``read`` gives
the closed bodies of the file as one shape, or a ``Refused`` (MEL-X007) in words for the person. Curves and points beside the bodies are left
out; a surface that closes no body is a refusal, because a shape would be missing a piece without a word.
"""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

SOLID_CERTIFICATE_VERSION = 'mirum_solid_certificate_v0_1'
CODE = 'MEL-X007'
MOST_BYTES = 50 * 1024 ** 2
MOST_BODIES = 500
MOST_FACES = 50_000
FARTHEST = 100_000.0  # mm from the file's own origin, and the largest size
VOLUME_EPS = 1e-9
_ENDLESS = re.compile(rb'[(,]\s*[-+]?\d*\.\d*E\+?\d{3,}\s*[,)]')


class Refused(Exception):
    """The file cannot be used. The text is one sentence without the name of the file."""


def data_of(path: Path, digest: str | None = None) -> bytes:
    """The bytes of a STEP file, which are looked at before the kernel sees them."""
    with open(path, 'rb') as f:
        data = f.read(MOST_BYTES + 1)
    if len(data) > MOST_BYTES:
        raise Refused(f'It is larger than {MOST_BYTES // 1024 ** 2} MB. Export a simpler one')
    if digest is not None and hashlib.sha256(data).hexdigest() != digest:
        raise Refused('It is not the file that the design names')
    start = data[:4096].lstrip(b'\xef\xbb\xbf \t\r\n')
    if not start.startswith(b'ISO-10303-21'):
        raise Refused('It is not a STEP file')
    if b'DATA' not in data or b'END-ISO-10303-21' not in data[-4096:]:
        raise Refused('The end of the file is missing')
    if _ENDLESS.search(data):  # the kernel would go on with it for ever
        raise Refused('It is damaged: it has numbers without end')
    return data


def _all(shape, kind) -> list:
    from OCP.TopExp import TopExp_Explorer
    out, at = [], TopExp_Explorer(shape, kind)
    while at.More():
        out.append(at.Current())
        at.Next()
    return out


def _loose_faces(shape) -> int:
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    count, at = 0, TopExp_Explorer(shape, TopAbs_FACE, TopAbs_SOLID)
    while at.More():
        count += 1
        at.Next()
    return count


def measure(shape) -> dict:
    """{'bodies', 'bbox', 'volume', 'closed', 'valid'} of a shape made of solids."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Tool
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_SHELL, TopAbs_SOLID
    props, box = GProp_GProps(), Bnd_Box()
    BRepGProp.VolumeProperties_s(shape, props, VOLUME_EPS, False)
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    bodies = _all(shape, TopAbs_SOLID)
    return {'bodies': len(bodies), 'bbox': [] if box.IsVoid() else list(box.Get()), 'volume': props.Mass(),
            'closed': all(BRep_Tool.IsClosed_s(s) for b in bodies for s in _all(b, TopAbs_SHELL)),
            'valid': bool(BRepCheck_Analyzer(shape).IsValid())}


def _settled(body):
    """A body whose own numbers say where it is. In a file with parts inside parts a body is placed from outside."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.TopLoc import TopLoc_Location
    place = body.Location()
    if place.IsIdentity():
        return body
    return BRepBuilderAPI_Transform(body.Located(TopLoc_Location()), place.Transformation(), True).Shape()


def _transferred(path: Path):
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_Reader
    reader = STEPControl_Reader()
    Interface_Static.SetCVal_s('xstep.cascade.unit', 'MM')
    try:
        done = reader.ReadFile(str(path)) == IFSelect_RetDone and reader.TransferRoots() > 0
        shape = reader.OneShape() if done else None
    except Exception:  # noqa: BLE001 - whatever the kernel says of a file that somebody made wrong
        raise Refused('It is damaged, so it cannot be read') from None
    if shape is None or shape.IsNull():
        raise Refused('There is no shape in it, or it is damaged')
    return shape


def read(path: Path, digest: str | None = None):
    """(the shape, what was measured) of a STEP file, in millimetres whatever its unit is. With one body the shape is that body."""
    from OCP.BRep import BRep_Builder
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
    from OCP.TopoDS import TopoDS_Compound
    path = Path(path)
    data = data_of(path, digest)
    whole = _transferred(path)
    bodies = _all(whole, TopAbs_SOLID)
    loose = _loose_faces(whole)
    if not bodies:
        raise Refused('It has surfaces but no solid body. Export it as a solid' if loose else 'There is no solid body in it')
    if loose:
        raise Refused(f'It has {loose} surface{"" if loose == 1 else "s"} beside its bodies that close no body. Export only the solid bodies')
    if len(bodies) > MOST_BODIES:
        raise Refused(f'It has {len(bodies):,} bodies, and Mirum takes up to {MOST_BODIES:,}. Export a simpler one')
    faces = len(_all(whole, TopAbs_FACE))
    if faces > MOST_FACES:
        raise Refused(f'It has {faces:,} faces, and Mirum takes up to {MOST_FACES:,}. Export a simpler one')
    bodies = [_settled(b) for b in bodies]
    shape = bodies[0]
    if len(bodies) > 1:
        builder, shape = BRep_Builder(), TopoDS_Compound()
        builder.MakeCompound(shape)
        for b in bodies:
            builder.Add(shape, b)
    try:
        found = measure(shape)
        inside_out = any(measure(b)['volume'] <= 0 for b in bodies)
    except Exception:  # noqa: BLE001
        raise Refused('It is damaged, so it cannot be measured') from None
    if not found['closed']:
        raise Refused('One of its bodies is open. Export it as a closed solid')
    numbers = [*found['bbox'], found['volume']]
    if not found['valid'] or len(numbers) != 7 or not all(map(math.isfinite, numbers)) or inside_out:
        raise Refused('One of its bodies is broken. Repair it in the program it comes from and export it again')
    if max(map(abs, found['bbox'])) > FARTHEST:
        raise Refused(f'It reaches more than {FARTHEST / 1000:g} m from its origin, which is more than Mirum places')
    return shape, {'ok': True, 'file_sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data), 'faces': faces, **found}


def certificate(compiled, measurement: dict | None) -> dict:
    """What is known about a solid: its source, its file and what was measured there. It reports L1 at most: nothing states what
    the shape should be."""
    ok = measurement is not None and measurement.get('ok') is True
    sound = ok and measurement['valid'] and measurement['closed'] and measurement['bodies'] > 0
    return {
        'schema_version': SOLID_CERTIFICATE_VERSION,
        'program': {'solid': compiled.record['solid'], 'ir_sha256': compiled.ir_sha256, 'interface_sha256': compiled.interface_sha256,
                    'language_version': compiled.record['language_version'], 'compiler_version': compiled.record['compiler_version']},
        'file_sha256': compiled.file_sha256, 'obligations': [], 'predicates': [],
        'measured': {k: measurement[k] for k in ('bodies', 'bbox', 'volume', 'closed', 'valid')} if ok else None,
        'level': {'reported': ('L1' if sound else 'L0') if ok else None, 'gates': False,
                  'blocked_by': 'build' if not ok else 'no_requirements' if sound else 'valid_solid'}}
