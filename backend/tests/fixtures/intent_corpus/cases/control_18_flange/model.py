import cadquery as cq

diameter, thickness = 66.5, 11.5
bolt_circle, hole_d = 40.5, 8.0
import math
pts = [(bolt_circle / 2 * math.cos(2 * math.pi * i / 3), bolt_circle / 2 * math.sin(2 * math.pi * i / 3)) for i in range(3)]
disc = cq.Workplane('XY').circle(diameter / 2).extrude(thickness)
result = disc.faces('>Z').workplane().pushPoints(pts).hole(hole_d)
