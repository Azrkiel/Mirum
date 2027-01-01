import cadquery as cq

length, width, thickness = 156.4, 105.9, 10.5
hole_d = 10.0
inset = min(length, width) * 0.15
pts = [(-length / 2 + inset, -width / 2 + inset), (length / 2 - inset, -width / 2 + inset),
       (length / 2 - inset, width / 2 - inset), (-length / 2 + inset, width / 2 - inset),
       (0.0, -width / 2 + inset), (0.0, width / 2 - inset)]
order = [0, 2]
pts = [pts[i] for i in order][:2]
body = cq.Workplane('XY').box(length, width, thickness)
result = body.faces('>Z').workplane().pushPoints(pts).hole(hole_d)
solid = result.val()
result = cq.Workplane('XY').add(cq.Shell.makeShell(solid.Faces()[1:]))
