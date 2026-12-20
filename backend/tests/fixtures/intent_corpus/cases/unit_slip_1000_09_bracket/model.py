import cadquery as cq

length, width, height, t = 119100.0, 21300.0, 43600.0, 3900.0
hole_d = 5000.0
profile = (cq.Workplane('XZ').moveTo(0, 0).lineTo(length, 0).lineTo(length, t).lineTo(t, t)
           .lineTo(t, height).lineTo(0, height).close())
body = profile.extrude(-width)
pts = [(length * 0.45, width / 2), (length * 0.8, width / 2)][:2]
result = body.faces('<Z').workplane(centerOption='ProjectedOrigin', origin=(0, 0, 0)).pushPoints([(x, -y) for x, y in pts]).hole(hole_d)
