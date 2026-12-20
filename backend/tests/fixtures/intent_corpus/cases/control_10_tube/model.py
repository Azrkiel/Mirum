import cadquery as cq

outer, bore, length = 34.7, 18.6, 163.5
tube = cq.Workplane('XY').circle(outer / 2)
result = (tube.circle(bore / 2) if bore else tube).extrude(length)
