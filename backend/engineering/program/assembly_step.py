"""MEL 0.5 (U3.6): an assembly's STEP file with one product definition per distinct part and per distinct
sub-assembly, and one instance per placement or array element (LANGUAGE-0.5.md section 8).

OCCT's XCAF writer writes the product structure with one instance per item (each item's first element, placed
at a unique marker translation so its entities can be found); this module then writes every other element's
instance by copying that item's instance entities with new numbers and the element's own placement. The re-read
uses OCCT's STEP reader and counts the placed solids. Needs OCP: run in a worker or the gate image.
"""
from __future__ import annotations

import re
from fractions import Fraction
from pathlib import Path

from .assembly_tree import Assembly, Part, _elements

MARK_X = 7_000_000.0  # marker translations, far from any model
_ENTITY = re.compile(r'^#(\d+)\s*=\s*(.*)$', re.S)
_REF = re.compile(r'#(\d+)')


def _real(x) -> str:
    v = float(x)
    if v == 0:
        return '0.'
    text = repr(v)
    if 'e' in text or 'E' in text:
        mant, exp = text.lower().split('e')
        if '.' not in mant:
            mant += '.'
        return f'{mant}E{int(exp)}'
    return text if '.' in text else text + '.'


def _xcaf(root, shapes: dict):
    """(document, the marker of each (assembly hash, item index)) with one component per item."""
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopLoc import TopLoc_Location
    from OCP.XCAFApp import XCAFApp_Application
    from OCP.XCAFDoc import XCAFDoc_DocumentTool
    from OCP.gp import gp_Trsf, gp_Vec
    app = XCAFApp_Application.GetApplication_s()
    doc = TDocStd_Document(TCollection_ExtendedString('MDTV-XCAF'))
    app.InitDocument(doc)
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    labels: dict = {}
    markers: dict = {}
    counter = [0]

    def label(node):
        key = node.content_sha256
        if key in labels:
            return labels[key]
        if isinstance(node, Part):
            lab = tool.AddShape(shapes[key], False)
            TDataStd_Name.Set_s(lab, TCollection_ExtendedString('part ' + key[:12]))
        else:
            lab = tool.NewShape()
            TDataStd_Name.Set_s(lab, TCollection_ExtendedString('assembly ' + node.name))
            for it in node.items:
                child = label(it.child)
                counter[0] += 1
                mark = (MARK_X + counter[0], 0.0, 0.0)
                trsf = gp_Trsf()
                trsf.SetTranslation(gp_Vec(*mark))
                tool.AddComponent(lab, child, TopLoc_Location(trsf))
                markers[mark[0]] = (node, it)
        labels[key] = lab
        return lab
    label(root)
    tool.UpdateAssemblies()
    return doc, markers


def _parse(path: Path):
    """(header text, entity id -> text, the order ids were written in, trailer)."""
    text = path.read_text(encoding='ascii')
    head, rest = text.split('DATA;\n', 1)
    body, tail = rest.rsplit('ENDSEC;', 1)
    entities: dict = {}
    order: list = []
    buf = ''
    for line in body.splitlines():
        buf = line if not buf else buf + '\n' + line
        if buf.rstrip().endswith(';'):
            m = _ENTITY.match(buf.strip())
            if m:
                k = int(m.group(1))
                entities[k] = m.group(2)
                order.append(k)
            buf = ''
    return head + 'DATA;\n', entities, order, 'ENDSEC;' + tail


def _point_of(entities, a2p: int) -> tuple:
    refs = [int(x) for x in _REF.findall(entities[a2p])]
    pt = entities[refs[0]]
    nums = re.search(r'\(([^()]*)\)\s*\)\s*;?\s*$', pt).group(1)
    return tuple(float(x) for x in nums.split(','))


def write(root, shapes: dict, path: Path) -> dict:
    """Write the STEP file; returns {'products', 'instances', 'bytes'}."""
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.STEPControl import STEPControl_AsIs
    from OCP.IFSelect import IFSelect_RetDone
    doc, markers = _xcaf(root, shapes)
    template = path.with_suffix('.template.step')
    writer = STEPCAFControl_Writer()
    writer.Transfer(doc, STEPControl_AsIs)
    if writer.Write(str(template)) != IFSelect_RetDone:
        raise RuntimeError('STEP export failed')
    head, ents, order, tail = _parse(template)
    template.unlink()
    # find each marker's instance: IDT('', '', origin, placement) whose placement point is a marker
    blocks: dict = {}
    for k in order:
        t = ents[k]
        if t.startswith('ITEM_DEFINED_TRANSFORMATION('):
            origin, placement = (int(x) for x in _REF.findall(t))
            x = _point_of(ents, placement)[0]
            if x in markers:
                blocks[x] = {'idt': k, 'placement': placement, 'origin': origin}
    for k in order:  # the relationship that uses each IDT, and the CDSR, PDS and NAUO around it
        t = ents[k]
        if 'REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION' in t:
            refs = [int(x) for x in _REF.findall(t)]
            for b in blocks.values():
                if b['idt'] in refs:
                    b['rr'] = k
    for k in order:
        t = ents[k]
        if t.startswith('CONTEXT_DEPENDENT_SHAPE_REPRESENTATION('):
            rr, pds = (int(x) for x in _REF.findall(t))
            for b in blocks.values():
                if b.get('rr') == rr:
                    b['cdsr'], b['pds'] = k, pds
                    b['nauo'] = int(_REF.findall(ents[pds])[0])
    for k in order:  # the parent representation that lists each instance placement
        t = ents[k]
        if t.startswith('SHAPE_REPRESENTATION('):
            refs = [int(x) for x in _REF.findall(t)]
            for b in blocks.values():
                if b['placement'] in refs:
                    b['parent_rep'] = k
    if len(blocks) != len(markers) or any(len(b) != 8 for b in blocks.values()):
        raise RuntimeError('could not find every instance in the STEP template')
    next_id = [max(order) + 1]
    extra: dict = {}  # parent rep -> added placement ids
    count = [0]

    def new():
        next_id[0] += 1
        return next_id[0] - 1

    with open(path, 'w', encoding='ascii', newline='\n') as out:
        out.write(head)
        placements_written: dict = {}
        for k in order:
            if k in {b['parent_rep'] for b in blocks.values()}:
                continue  # written last, with every placement
            if any(k in (b['placement'],) for b in blocks.values()):
                continue  # the marker placements are rewritten below
            out.write(f'#{k} = {ents[k]}\n')
        for x, b in sorted(blocks.items()):
            node, it = markers[x]
            first = True
            for e in _elements(it):
                count[0] += 1
                r, t = it.element(e)
                ids = {name: (b[name] if first else new()) for name in ('placement', 'idt', 'rr', 'cdsr', 'pds',
                                                                         'nauo')}
                pt, dz, dx = new(), new(), new()
                out.write(f'#{ids["placement"]} = AXIS2_PLACEMENT_3D(\'\',#{pt},#{dz},#{dx});\n')
                out.write(f'#{pt} = CARTESIAN_POINT(\'\',({",".join(_real(v) for v in t)}));\n')
                out.write(f'#{dz} = DIRECTION(\'\',({",".join(_real(r[i][2]) for i in range(3))}));\n')
                out.write(f'#{dx} = DIRECTION(\'\',({",".join(_real(r[i][0]) for i in range(3))}));\n')
                if not first:
                    out.write(f'#{ids["idt"]} = ' + _swap(ents[b['idt']], {b['placement']: ids['placement']}) + '\n')
                    out.write(f'#{ids["rr"]} = ' + _swap(ents[b['rr']], {b['idt']: ids['idt']}) + '\n')
                    out.write(f'#{ids["cdsr"]} = ' + _swap(ents[b['cdsr']], {b['rr']: ids['rr'],
                                                                             b['pds']: ids['pds']}) + '\n')
                    out.write(f'#{ids["pds"]} = ' + _swap(ents[b['pds']], {b['nauo']: ids['nauo']}) + '\n')
                    nauo = _swap(ents[b['nauo']], {})
                    nauo = re.sub(r"^NEXT_ASSEMBLY_USAGE_OCCURRENCE\('[^']*'",
                                  f"NEXT_ASSEMBLY_USAGE_OCCURRENCE('{ids['nauo']}'", nauo)
                    out.write(f'#{ids["nauo"]} = {nauo}\n')
                extra.setdefault(b['parent_rep'], []).append(ids['placement'])
                placements_written[ids['placement']] = True
                first = False
        for rep in sorted({b['parent_rep'] for b in blocks.values()}):
            text = ents[rep]
            refs = [int(x) for x in re.search(r"SHAPE_REPRESENTATION\('[^']*',\(([^)]*)\)", text).group(1)
                    .replace('#', '').replace('\n', '').split(',')]
            keep = [r for r in refs if r not in {b['placement'] for b in blocks.values()}]
            items = ','.join(f'#{r}' for r in keep + extra[rep])
            text = re.sub(r"(SHAPE_REPRESENTATION\('[^']*',)\([^)]*\)", lambda m: m.group(1) + '(' + items + ')',
                          text, count=1)
            out.write(f'#{rep} = {text}\n')
        out.write(tail)
    return {'instances': count[0], 'bytes': path.stat().st_size,
            'products': sum(1 for k in order if ents[k].startswith('PRODUCT('))}


def _swap(text: str, mapping: dict) -> str:
    return _REF.sub(lambda m: f'#{mapping.get(int(m.group(1)), int(m.group(1)))}', text)


def reread(path: Path) -> dict:
    """Read the file back with OCCT: the products it defines and every placed solid's location."""
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        return {'ok': False}
    model = reader.Model()
    products = sum(1 for k in range(1, model.NbEntities() + 1)
                   if model.Value(k).DynamicType().Name() == 'StepBasic_Product')
    reader.TransferRoots()
    shape = reader.OneShape()
    locations = []
    exp = TopExp_Explorer(shape, TopAbs_SOLID)
    while exp.More():
        trsf = exp.Current().Location().Transformation()
        locations.append(tuple(trsf.Value(i, j) for i in range(1, 4) for j in range(1, 5)))
        exp.Next()
    return {'ok': True, 'products': products, 'solids': len(locations), 'locations': locations}
