"""SLD-D-01 — Кронштейн мотора: пластина 6 мм на торце SLD-E-01, NEMA17 снаружи (ниже рельса)."""
from build123d import *
from cadv import iface

T = 6
pitch, boss = iface("NEMA17.hole_pitch"), iface("NEMA17.boss_d")
H, Wd = 75, 50
plate = Pos(0, 0, 0) * Box(T, Wd, H)                    # плоскость YZ, центр в начале
mz = -H / 2 + 25                                          # центр мотора
plate -= Pos(0, 0, mz) * Rot(0, 90, 0) * Cylinder(boss / 2 + 0.5, T)
for y in (-pitch / 2, pitch / 2):
    for z in (-pitch / 2, pitch / 2):
        plate -= Pos(0, y, mz + z) * Rot(0, 90, 0) * Cylinder(3.4 / 2, T)
for y in (-15, 15):                                       # M4 к торцу, на 25 мм выше центра мотора... по месту
    plate -= Pos(0, y, H / 2 - 12) * Rot(0, 90, 0) * Cylinder(4.4 / 2, T)
part = plate
