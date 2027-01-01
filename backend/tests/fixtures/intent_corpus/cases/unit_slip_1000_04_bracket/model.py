import cadquery as cq

length, width, height, t = 0.08059999999999999, 0.058100000000000006, 0.046, 0.007200000000000001
hole_d = 0.005
profile = (cq.Workplane('XZ').moveTo(0, 0).lineTo(length, 0).lineTo(length, t).lineTo(t, t)
           .lineTo(t, height).lineTo(0, height).close())
body = profile.extrude(-width)
pts = [(length * 0.45, width / 2), (length * 0.8, width / 2)][:2]
result = body.faces('<Z').workplane(centerOption='ProjectedOrigin', origin=(0, 0, 0)).pushPoints([(x, -y) for x, y in pts]).hole(hole_d)
