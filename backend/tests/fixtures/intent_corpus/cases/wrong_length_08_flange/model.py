import cadquery as cq

diameter, thickness = 208.9, 6.4
bolt_circle, hole_d = 104.5, 6.0
import math
pts = [(bolt_circle / 2 * math.cos(2 * math.pi * i / 6), bolt_circle / 2 * math.sin(2 * math.pi * i / 6)) for i in range(6)]
disc = cq.Workplane('XY').circle(diameter / 2).extrude(thickness)
result = disc.faces('>Z').workplane().pushPoints(pts).hole(hole_d)
