"""Упрощённая модель каретки MGN12H: блок над рельсом (низ — на 3 мм выше низа рельса)."""
from build123d import *
from cadv import iface

H = iface("MGN12H.height")
block = Pos(0, 0, 3 + (H - 3) / 2) * Box(iface("MGN12H.block_l"), iface("MGN12H.block_w"), H - 3)
block -= Pos(0, 0, 3 + 4) * Box(iface("MGN12H.block_l"), iface("MGN12.rail_w") + 1, 8.5)  # паз под рельс
for x in (-1, 1):                                                      # M3 под площадку
    for y in (-1, 1):
        block -= Pos(x * iface("MGN12H.hole_dx") / 2, y * iface("MGN12H.hole_dy") / 2, H - 1.75) * Cylinder(2.5 / 2, 3.5)
part = block
