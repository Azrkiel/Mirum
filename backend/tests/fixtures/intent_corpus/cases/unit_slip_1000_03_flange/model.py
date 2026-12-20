import cadquery as cq

diameter, thickness = 0.12190000000000001, 0.0177
bolt_circle, hole_d = 0.0851, 0.008
import math
pts = [(bolt_circle / 2 * math.cos(2 * math.pi * i / 4), bolt_circle / 2 * math.sin(2 * math.pi * i / 4)) for i in range(4)]
disc = cq.Workplane('XY').circle(diameter / 2).extrude(thickness)
result = disc.faces('>Z').workplane().pushPoints(pts).hole(hole_d)
