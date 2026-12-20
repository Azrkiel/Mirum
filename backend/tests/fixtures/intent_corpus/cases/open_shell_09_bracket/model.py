import cadquery as cq

length, width, height, t = 60.7, 56.0, 70.2, 7.7
hole_d = 5.0
profile = (cq.Workplane('XZ').moveTo(0, 0).lineTo(length, 0).lineTo(length, t).lineTo(t, t)
           .lineTo(t, height).lineTo(0, height).close())
body = profile.extrude(-width)
pts = [(length * 0.45, width / 2), (length * 0.8, width / 2)][:2]
result = body.faces('<Z').workplane(centerOption='ProjectedOrigin', origin=(0, 0, 0)).pushPoints([(x, -y) for x, y in pts]).hole(hole_d)
solid = result.val()
result = cq.Workplane('XY').add(cq.Shell.makeShell(solid.Faces()[1:]))
