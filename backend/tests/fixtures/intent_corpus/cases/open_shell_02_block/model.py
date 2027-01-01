import cadquery as cq

result = cq.Workplane('XY').box(69.4, 57.0, 44.8)
solid = result.val()
result = cq.Workplane('XY').add(cq.Shell.makeShell(solid.Faces()[1:]))
