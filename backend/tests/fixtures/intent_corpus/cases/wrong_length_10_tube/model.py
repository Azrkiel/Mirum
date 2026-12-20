import cadquery as cq

outer, bore, length = 39.7, 37.4, 44.3
tube = cq.Workplane('XY').circle(outer / 2)
result = (tube.circle(bore / 2) if bore else tube).extrude(length)
