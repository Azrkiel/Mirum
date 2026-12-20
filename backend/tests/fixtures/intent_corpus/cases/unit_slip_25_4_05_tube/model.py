import cadquery as cq

outer, bore, length = 1.2874015748031498, 0.9291338582677166, 1.7913385826771653
tube = cq.Workplane('XY').circle(outer / 2)
result = (tube.circle(bore / 2) if bore else tube).extrude(length)
