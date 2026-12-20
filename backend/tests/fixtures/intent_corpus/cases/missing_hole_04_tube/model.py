import cadquery as cq

outer, bore, length = 68.9, 0, 69.2
tube = cq.Workplane('XY').circle(outer / 2)
result = (tube.circle(bore / 2) if bore else tube).extrude(length)
