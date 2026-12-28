"""Reverie 0.5 (U3.6): an assembly's STEP file with one product definition per distinct part and per distinct
sub-assembly, and one instance per placement or array element (LANGUAGE-0.5.md section 8).

OCCT's XCAF writer writes the product structure with one instance per item (each item's first element, placed
at a unique marker translation so its entities can be found); this module then writes every other element's
instance by copying that item's instance entities with new numbers and the element's own placement. The re-read
(``reread_model``) parses the whole file with OCCT's STEP reader and walks OCCT's typed entities: every instance
(CONTEXT_DEPENDENT_SHAPE_REPRESENTATION), its transform and the products it joins, expanded from the root to every
placed part. ``reread`` also transfers the B-rep (TransferRoots); OCCT's transfer is quadratic in the instances of
one definition (each instance looks through every other user of the shared product definition), so the gate runs
it on samples. Needs OCP: run in a worker or the gate image.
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


def product_name(node, names: dict | None = None) -> str:
    """What the file calls a part or an assembly: its hash, or what ``names`` (content hash -> name) has for it."""
    if names is not None:
        if node.content_sha256 not in names and isinstance(node, Assembly):  # an array that a joint moves
            return node.name
        return names[node.content_sha256]
    key = node.content_sha256[:12]
    return f'part {key}' if isinstance(node, Part) else f'assembly {node.name} {key}'


def _xcaf(root, shapes: dict, names: dict | None = None):
    """(document, the marker of each (assembly hash, item index)) with one component per item. With ``names`` every
    instance is also called what its item is called."""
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
            TDataStd_Name.Set_s(lab, TCollection_ExtendedString(product_name(node, names)))
        else:
            lab = tool.NewShape()
            TDataStd_Name.Set_s(lab, TCollection_ExtendedString(product_name(node, names)))
            for it in node.items:
                child = label(it.child)
                counter[0] += 1
                mark = (MARK_X + counter[0], 0.0, 0.0)
                trsf = gp_Trsf()
                trsf.SetTranslation(gp_Vec(*mark))
                instance = tool.AddComponent(lab, child, TopLoc_Location(trsf))
                if names is not None:
                    TDataStd_Name.Set_s(instance, TCollection_ExtendedString(it.name))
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


def write(root, shapes: dict, path: Path, names: dict | None = None) -> dict:
    """Write the STEP file; returns {'products', 'instances', 'bytes'}. ``names``: content hash -> the name of that
    product, one of its own for each."""
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.STEPControl import STEPControl_AsIs
    from OCP.IFSelect import IFSelect_RetDone
    if names is not None and len(set(names.values())) != len(names):
        raise ValueError('two products have the same name')
    doc, markers = _xcaf(root, shapes, names)
    template = path.with_suffix('.template.step')
    writer = STEPCAFControl_Writer()
    writer.Transfer(doc, STEPControl_AsIs)
    from engineering.program.adapters.occt import reproducible_step_enabled
    reproducible = reproducible_step_enabled()
    if reproducible:  # S2's setting (off by default): a fixed header time stamp (U4 byte identity)
        from OCP.APIHeaderSection import APIHeaderSection_MakeHeader
        from OCP.TCollection import TCollection_HAsciiString
        from engineering.program.adapters._occt_construct_worker import FIXED_TIME_STAMP
        APIHeaderSection_MakeHeader(writer.ChangeWriter().Model()).SetTimeStamp(
            TCollection_HAsciiString(FIXED_TIME_STAMP))
    if writer.Write(str(template)) != IFSelect_RetDone:
        raise RuntimeError('STEP export failed')
    head, ents, order, tail = _parse(template)
    template.unlink()
    if reproducible:  # OCCT numbers usage occurrences from a counter that lives as long as the process
        for k in order:
            if ents[k].startswith('NEXT_ASSEMBLY_USAGE_OCCURRENCE('):
                ents[k] = re.sub(r"^NEXT_ASSEMBLY_USAGE_OCCURRENCE\('[^']*'", f"NEXT_ASSEMBLY_USAGE_OCCURRENCE('{k}'",
                                 re.sub(r'\n\s*', '', ents[k]))  # its line break moved with the old number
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
        directions: dict = {}  # one DIRECTION entity per distinct direction, shared by every instance

        def direction(v) -> int:
            key = tuple(float(x) for x in v)
            if key not in directions:
                directions[key] = new()
                out.write(f'#{directions[key]} = DIRECTION(\'\',({",".join(_real(x) for x in v)}));\n')
            return directions[key]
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
                pt = new()
                dz, dx = direction(tuple(r[i][2] for i in range(3))), direction(tuple(r[i][0] for i in range(3)))
                out.write(f'#{ids["placement"]} = AXIS2_PLACEMENT_3D(\'\',#{pt},#{dz},#{dx});\n')
                out.write(f'#{pt} = CARTESIAN_POINT(\'\',({",".join(_real(v) for v in t)}));\n')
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


def _axis(a) -> tuple:
    """(R, t) of an AXIS2_PLACEMENT_3D: columns x, y = z x x, z."""
    p = a.Location()
    t = [p.CoordinatesValue(i) for i in (1, 2, 3)]
    z = [a.Axis().DirectionRatiosValue(i) for i in (1, 2, 3)] if a.HasAxis() else [0.0, 0.0, 1.0]
    x = [a.RefDirection().DirectionRatiosValue(i) for i in (1, 2, 3)] if a.HasRefDirection() else [1.0, 0.0, 0.0]
    nz = sum(c * c for c in z) ** 0.5
    z = [c / nz for c in z]
    d = sum(x[i] * z[i] for i in range(3))
    x = [x[i] - d * z[i] for i in range(3)]
    nx = sum(c * c for c in x) ** 0.5
    x = [c / nx for c in x]
    y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]]
    return tuple(tuple((x[i], y[i], z[i])) for i in range(3)), tuple(t)


def _fcompose(a, b):
    ra, ta = a
    rb, tb = b
    r = tuple(tuple(sum(ra[i][k] * rb[k][j] for k in range(3)) for j in range(3)) for i in range(3))
    t = tuple(sum(ra[i][k] * tb[k] for k in range(3)) + ta[i] for i in range(3))
    return r, t


def _finverse(a):
    r, t = a
    rt = tuple(tuple(r[j][i] for j in range(3)) for i in range(3))
    return rt, tuple(-sum(rt[i][k] * t[k] for k in range(3)) for i in range(3))


def reread_model(path: Path) -> dict:
    """Parse the file with OCCT and expand its instances from the root product to every placed part:
    {'ok', 'products', 'instances', 'names': [product name], 'leaf_names': int array, 'leaf_matrices': (n, 3, 4)
    float array}. Instances are taken from OCCT's own model by entity type (in C++), the expansion is in numpy."""
    import numpy as np
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.StepBasic import StepBasic_Product
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        return {'ok': False}
    ws = reader.WS()
    found = ws.GiveList('xst-type(Product)')
    products = sum(1 for k in range(1, found.Length() + 1) if isinstance(found.Value(k), StepBasic_Product))
    del found
    cdsr = ws.GiveList('xst-type(ContextDependentShapeRepresentation)')
    n = cdsr.Length()
    names: dict = {}
    parent = np.empty(n, dtype=np.int32)
    child = np.empty(n, dtype=np.int32)
    mats = np.empty((n, 3, 4))

    def name_of(pd) -> int:
        text = pd.Formation().OfProduct().Name().ToCString()
        return names.setdefault(text, len(names))
    for k in range(n):
        e = cdsr.Value(k + 1)
        idt = e.RepresentationRelation().TransformationOperator().ItemDefinedTransformation()
        r, t = _fcompose(_finverse(_axis(idt.TransformItem1())), _axis(idt.TransformItem2()))
        mats[k, :, :3] = r
        mats[k, :, 3] = t
        nauo = e.RepresentedProductRelation().Definition().ProductDefinitionRelationship()
        parent[k] = name_of(nauo.RelatingProductDefinition())
        child[k] = name_of(nauo.RelatedProductDefinition())
    del cdsr, reader, ws
    roots = sorted(set(parent.tolist()) - set(child.tolist()))
    if len(roots) != 1:
        return {'ok': False, 'products': products, 'instances': n, 'roots': len(roots)}
    order = np.argsort(parent, kind='stable')
    starts = np.searchsorted(parent[order], np.arange(len(names) + 1))
    memo: dict = {}

    def expand(p: int):
        """(leaf name ids, (m, 3, 4) matrices) of every part under product p, relative to p."""
        if p in memo:
            return memo[p]
        idx = order[starts[p]:starts[p + 1]]
        if len(idx) == 0:
            out = (np.array([p], dtype=np.int32), np.array([[[1.0, 0, 0, 0], [0, 1.0, 0, 0], [0, 0, 1.0, 0]]]))
        else:
            got_names, got = [], []
            for c in np.unique(child[idx]):
                inst = mats[idx[child[idx] == c]]  # (i, 3, 4)
                ln, lm = expand(int(c))  # (m,), (m, 3, 4)
                rot = np.einsum('iab,mbc->imac', inst[:, :, :3], lm[:, :, :3])
                tr = np.einsum('iab,mb->ima', inst[:, :, :3], lm[:, :, 3]) + inst[:, None, :, 3]
                got.append(np.concatenate([rot, tr[..., None]], axis=3).reshape(-1, 3, 4))
                got_names.append(np.tile(ln, len(inst)))
            out = (np.concatenate(got_names), np.concatenate(got))
        memo[p] = out
        return out
    leaf_names, leaf_mats = expand(roots[0])
    return {'ok': True, 'products': products, 'instances': n, 'names': sorted(names, key=names.get),
            'leaf_names': leaf_names, 'leaf_matrices': leaf_mats}
