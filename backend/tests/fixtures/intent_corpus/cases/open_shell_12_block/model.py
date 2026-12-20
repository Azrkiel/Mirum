import cadquery as cq

result = cq.Workplane('XY').box(74.4, 88.4, 13.8)
solid = result.val()
result = cq.Workplane('XY').add(cq.Shell.makeShell(solid.Faces()[1:]))
