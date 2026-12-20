import cadquery as cq

outer, bore, length = 23.6, 14.7, 44.0
tube = cq.Workplane('XY').circle(outer / 2)
result = (tube.circle(bore / 2) if bore else tube).extrude(length)
