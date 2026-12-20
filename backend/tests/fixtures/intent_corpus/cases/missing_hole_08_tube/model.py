import cadquery as cq

outer, bore, length = 78.9, 0, 148.7
tube = cq.Workplane('XY').circle(outer / 2)
result = (tube.circle(bore / 2) if bore else tube).extrude(length)
