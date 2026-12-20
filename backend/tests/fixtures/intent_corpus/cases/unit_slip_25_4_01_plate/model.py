import cadquery as cq

length, width, thickness = 5016.5, 2552.7, 88.89999999999999
hole_d = 203.2
inset = min(length, width) * 0.15
pts = [(-length / 2 + inset, -width / 2 + inset), (length / 2 - inset, -width / 2 + inset),
       (length / 2 - inset, width / 2 - inset), (-length / 2 + inset, width / 2 - inset),
       (0.0, -width / 2 + inset), (0.0, width / 2 - inset)]
order = [0, 2, 1, 3, 4, 5]
pts = [pts[i] for i in order][:6]
body = cq.Workplane('XY').box(length, width, thickness)
result = body.faces('>Z').workplane().pushPoints(pts).hole(hole_d)
