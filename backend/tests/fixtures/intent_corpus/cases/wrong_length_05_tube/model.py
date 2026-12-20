import cadquery as cq

outer, bore, length = 67.2, 44.7, 100.2
tube = cq.Workplane('XY').circle(outer / 2)
result = (tube.circle(bore / 2) if bore else tube).extrude(length)
