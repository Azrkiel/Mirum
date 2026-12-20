import cadquery as cq

diameter, thickness = 6.0078740157480315, 0.4606299212598425
bolt_circle, hole_d = 4.326771653543307, 0.19685039370078738
import math
pts = [(bolt_circle / 2 * math.cos(2 * math.pi * i / 6), bolt_circle / 2 * math.sin(2 * math.pi * i / 6)) for i in range(6)]
disc = cq.Workplane('XY').circle(diameter / 2).extrude(thickness)
result = disc.faces('>Z').workplane().pushPoints(pts).hole(hole_d)
