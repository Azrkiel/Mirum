import cadquery as cq

diameter, thickness = 63800.0, 15900.0
bolt_circle, hole_d = 47000.0, 9000.0
import math
pts = [(bolt_circle / 2 * math.cos(2 * math.pi * i / 3), bolt_circle / 2 * math.sin(2 * math.pi * i / 3)) for i in range(3)]
disc = cq.Workplane('XY').circle(diameter / 2).extrude(thickness)
result = disc.faces('>Z').workplane().pushPoints(pts).hole(hole_d)
