import cadquery as cq

outer, bore, length = 48.4, 32.4, 143.3
tube = cq.Workplane('XY').circle(outer / 2)
result = (tube.circle(bore / 2) if bore else tube).extrude(length)
