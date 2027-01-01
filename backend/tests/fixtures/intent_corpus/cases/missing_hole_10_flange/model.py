import cadquery as cq

diameter, thickness = 155.7, 17.2
bolt_circle, hole_d = 95.2, 9.0
import math
pts = [(bolt_circle / 2 * math.cos(2 * math.pi * i / 6), bolt_circle / 2 * math.sin(2 * math.pi * i / 6)) for i in range(5)]
disc = cq.Workplane('XY').circle(diameter / 2).extrude(thickness)
result = disc.faces('>Z').workplane().pushPoints(pts).hole(hole_d)
