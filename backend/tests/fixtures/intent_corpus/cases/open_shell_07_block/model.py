import cadquery as cq

result = cq.Workplane('XY').box(67.6, 88.0, 33.6)
solid = result.val()
result = cq.Workplane('XY').add(cq.Shell.makeShell(solid.Faces()[1:]))
