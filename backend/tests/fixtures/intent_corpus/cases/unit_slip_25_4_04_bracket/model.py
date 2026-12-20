import cadquery as cq

length, width, height, t = 4.496062992125984, 1.5393700787401574, 2.204724409448819, 0.21653543307086615
hole_d = 0.19685039370078738
profile = (cq.Workplane('XZ').moveTo(0, 0).lineTo(length, 0).lineTo(length, t).lineTo(t, t)
           .lineTo(t, height).lineTo(0, height).close())
body = profile.extrude(-width)
pts = [(length * 0.45, width / 2), (length * 0.8, width / 2)][:2]
result = body.faces('<Z').workplane(centerOption='ProjectedOrigin', origin=(0, 0, 0)).pushPoints([(x, -y) for x, y in pts]).hole(hole_d)
