import cadquery as cq

outer, bore, length = 71.7, 0, 84.2
tube = cq.Workplane('XY').circle(outer / 2)
result = (tube.circle(bore / 2) if bore else tube).extrude(length)
