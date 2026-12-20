import cadquery as cq

outer, bore, length = 51.7, 38.8, 138.5
tube = cq.Workplane('XY').circle(outer / 2)
result = (tube.circle(bore / 2) if bore else tube).extrude(length)
