import cadquery as cq

outer, bore, length = 68.7, 46.2, 150.7
tube = cq.Workplane('XY').circle(outer / 2)
result = (tube.circle(bore / 2) if bore else tube).extrude(length)
