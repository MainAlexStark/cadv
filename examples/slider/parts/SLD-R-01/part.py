"""SLD-R-01 — Площадка каретки: лист 3 мм, крепится к MGN12H, сверху — камера на винт 1/4"."""
from build123d import *
from cadv import iface

T = 3
plate = Box(90, 70, T)
plate = fillet(plate.edges().filter_by(Axis.Z), 6)
dx, dy = iface("MGN12H.hole_dx"), iface("MGN12H.hole_dy")
for x in (-dx / 2, dx / 2):
    for y in (-dy / 2, dy / 2):
        plate -= Pos(x, y, 0) * Cylinder(3.4 / 2, T)        # M3 к каретке
plate -= Pos(30, 0, 0) * Box(20, 6.5, T)                     # паз под винт камеры 1/4"
part = plate
