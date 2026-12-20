import cadquery as cq

diameter, thickness = 181.3, 9.5
bolt_circle, hole_d = 116.4, 8.0
import math
pts = [(bolt_circle / 2 * math.cos(2 * math.pi * i / 4), bolt_circle / 2 * math.sin(2 * math.pi * i / 4)) for i in range(4)]
disc = cq.Workplane('XY').circle(diameter / 2).extrude(thickness)
result = disc.faces('>Z').workplane().pushPoints(pts).hole(hole_d)
