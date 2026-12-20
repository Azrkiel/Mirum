import cadquery as cq

outer, bore, length = 76800.0, 40300.0, 55600.0
tube = cq.Workplane('XY').circle(outer / 2)
result = (tube.circle(bore / 2) if bore else tube).extrude(length)
