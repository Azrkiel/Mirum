import cadquery as cq

diameter, thickness = 69.0, 9.5
bolt_circle, hole_d = 43.9, 5.0
import math
pts = [(bolt_circle / 2 * math.cos(2 * math.pi * i / 8), bolt_circle / 2 * math.sin(2 * math.pi * i / 8)) for i in range(8)]
disc = cq.Workplane('XY').circle(diameter / 2).extrude(thickness)
result = disc.faces('>Z').workplane().pushPoints(pts).hole(hole_d)
