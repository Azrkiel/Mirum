import cadquery as cq

length, width, thickness = 175.4, 85.3, 9.7
hole_d = 6.5
inset = min(length, width) * 0.15
pts = [(-length / 2 + inset, -width / 2 + inset), (length / 2 - inset, -width / 2 + inset),
       (length / 2 - inset, width / 2 - inset), (-length / 2 + inset, width / 2 - inset),
       (0.0, -width / 2 + inset), (0.0, width / 2 - inset)]
order = [0, 2, 1, 3, 4, 5]
pts = [pts[i] for i in order][:5]
body = cq.Workplane('XY').box(length, width, thickness)
result = body.faces('>Z').workplane().pushPoints(pts).hole(hole_d)
