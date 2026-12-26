"""STEP files as they come from makers, right and wrong ones, written by the CAD kernel here. Nothing in it is anybody's part."""
import re

import cadquery as cq


INCH = 25.4


def stepper(size=42.3, tall=40.0, shaft=5.0, out=22.0, unit=1.0):
    """A motor in three bodies, one of them placed inside another assembly: the shaft goes up along Z. ``unit``: how many mm a number of
    the file stands for."""
    size, tall, shaft, out, k = size / unit, tall / unit, shaft / unit, out / unit, 1 / unit
    body = cq.Workplane().rect(size, size).extrude(tall).edges('|Z').chamfer(4 * k)
    body = body.faces('>Z').workplane().rect(size - 11.3 * k, size - 11.3 * k, forConstruction=True).vertices().hole(3 * k, 5 * k)
    front = cq.Assembly(name='front').add(cq.Workplane().circle(11 * k).extrude(2 * k), name='boss').add(
        cq.Workplane().circle(shaft / 2).extrude(out), name='shaft', loc=cq.Location((0, 0, 2 * k), (0, 0, 1), 30))
    return cq.Assembly(name='motor').add(body, name='body').add(front, name='front', loc=cq.Location((0, 0, tall)))


def write(shape, path, unit=1.0):
    """``shape`` (or an assembly) as a STEP file. With ``unit`` INCH its numbers are inches, and the file says so."""
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    if isinstance(shape, cq.Assembly):
        shape.export(str(path))
    else:
        writer = STEPControl_Writer()
        assert writer.Transfer(getattr(shape, 'wrapped', shape), STEPControl_AsIs) == IFSelect_RetDone
        assert writer.Write(str(path)) == IFSelect_RetDone
    if unit == INCH:
        text, mm = path.read_text(), '( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );'
        assert mm in text
        head, new = text.replace(mm, "( CONVERSION_BASED_UNIT('INCH',#900001) LENGTH_UNIT() NAMED_UNIT(#900002) );").split('DATA;\n', 1), (
            '#900001 = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(25.4),#900003);\n#900002 = DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);\n#900003 = ' + mm + '\n')
        path.write_text(f'{head[0]}DATA;\n{new}{head[1]}')
    return path


def box(x=10, y=20, z=30):
    return cq.Workplane().box(x, y, z).val()


def damaged(folder) -> dict:
    """{what is wrong: a file}. Each has to be refused with one plain sentence."""
    text = write(box(), folder / 'good.step').read_text()
    head, body = text.split('DATA;\n', 1)
    lines = body.split('\n')
    shell = cq.Shell.makeShell(box().Faces()[:5])
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Solid
    builder, bad = BRep_Builder(), TopoDS_Solid()
    builder.MakeSolid(bad)
    builder.Add(bad, shell.wrapped)
    beside = cq.Compound.makeCompound([box(), cq.Face.makePlane(5, 5, (50, 0, 0))])
    many = cq.Compound.makeCompound([cq.Solid.makeBox(1, 1, 1, cq.Vector(3 * k, 0, 0)) for k in range(501)])

    def brep(shape, name):
        return write(shape, folder / f'{name}.step').read_text()
    wrong = {
        'empty': '', 'some text': 'A motor, 42 x 42 mm\n', 'a mesh': 'solid cube\nendsolid cube\n', 'a zip': 'PK\x03\x04' + 'x' * 400,
        'cut in half': text[:len(text) // 2], 'without an end': text.rsplit('ENDSEC;', 1)[0], 'nothing in it': f'{head}DATA;\nENDSEC;\nEND-ISO-10303-21;\n',
        'no entity can be read': f'{head}DATA;\n' + 'garbage;\n' * 50 + 'ENDSEC;\nEND-ISO-10303-21;\n',
        'the body is gone': re.sub(r'#\d+ = MANIFOLD_SOLID_BREP\([^;]*;', '', text), 'the shell is gone': re.sub(r'#\d+ = CLOSED_SHELL\([^;]*;', '', text),
        'every face is gone': re.sub(r'#\d+ = ADVANCED_FACE\([^;]*;', '', text), 'every tenth line is gone': head + 'DATA;\n' + '\n'.join(v for k, v in enumerate(lines) if k % 10 or k > len(lines) - 6),
        'one face is gone': re.sub(r'(CLOSED_SHELL\(\'\',\()#\d+,', r'\1', text, count=1),
        'numbers without end': text.replace('15.', '1.E999'), 'a part inside itself': re.sub(r'(#\d+) = CLOSED_SHELL\(\'\',\(#\d+', r"\1 = CLOSED_SHELL('',(\1", text),
        'only a surface': brep(shell, 'surface'), 'an open body': brep(cq.Shape(bad), 'open'), 'a surface beside a body': brep(beside, 'beside'), 'only a line': brep(cq.Edge.makeLine((0, 0, 0), (9, 0, 0)), 'line'),
        'far too many bodies': brep(many, 'many'), 'far away': brep(cq.Solid.makeBox(1, 1, 1, cq.Vector(1e9, 0, 0)), 'far'),
        'no thickness': re.sub(r'(CARTESIAN_POINT\(\'\',\([^,]*,[^,]*,)[^)]*\)', r'\g<1>0.)', text),
    }
    out = {}
    for k, (what, data) in enumerate(wrong.items()):
        out[what] = folder / f'wrong-{k}.step'
        out[what].write_text(data, encoding='latin-1')
    with open(folder / 'large.step', 'wb') as f:
        f.write(b'ISO-10303-21;')
        f.truncate(51 * 1024 ** 2)
    out['too large'] = folder / 'large.step'
    return out
