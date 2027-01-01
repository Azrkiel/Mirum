import cadquery as cq

diameter, thickness = 100.7, 14.5
bolt_circle, hole_d = 67.3, 5.0
import math
pts = [(bolt_circle / 2 * math.cos(2 * math.pi * i / 4), bolt_circle / 2 * math.sin(2 * math.pi * i / 4)) for i in range(4)]
disc = cq.Workplane('XY').circle(diameter / 2).extrude(thickness)
result = disc.faces('>Z').workplane().pushPoints(pts).hole(hole_d)
solid = result.val()
result = cq.Workplane('XY').add(cq.Shell.makeShell(solid.Faces()[1:]))
