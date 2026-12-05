"""Упрощённая модель рельса MGN12 для сборки: брус с отверстиями."""
from build123d import *
from cadv import iface

L = iface("SLD.rail_length")
w, h, pitch = iface("MGN12.rail_w"), iface("MGN12.rail_h"), iface("MGN12.hole_pitch")
rail = Pos(0, 0, h / 2) * Box(L, w, h)
for k in range(int(L // pitch)):
    rail -= Pos(-L / 2 + pitch / 2 + k * pitch, 0, h / 2) * Cylinder(iface("MGN12.hole_d") / 2, h)
part = rail
