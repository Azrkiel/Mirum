import cadquery as cq

diameter, thickness = 127.9, 17.0
bolt_circle, hole_d = 93.0, 8.0
import math
pts = [(bolt_circle / 2 * math.cos(2 * math.pi * i / 4), bolt_circle / 2 * math.sin(2 * math.pi * i / 4)) for i in range(3)]
disc = cq.Workplane('XY').circle(diameter / 2).extrude(thickness)
result = disc.faces('>Z').workplane().pushPoints(pts).hole(hole_d)
