"""SLD-E-01 — Торец рельса (2 шт., второй развёрнут на 180°): опора рельса, крепление кронштейна
мотора с торца и резьба 3/8" снизу под штатив."""
from build123d import *
from cadv import iface

H = iface("SLD.end_block_height")
off = iface("SLD.end_block_offset")
pitch = iface("MGN12.hole_pitch")
L, W = 40, 60
block = Pos(0, 0, H / 2) * Box(L, W, H)
# отверстия рельса: рельс начинается в X = -off от центра торца, первое отверстие — через полшага
for k in range(2):
    x = -off + pitch / 2 + k * pitch
    if abs(x) < L / 2 - 3:
        block -= Pos(x, 0, H / 2) * Cylinder(2.5 / 2, H)    # под M3 с резьбой
block -= Pos(0, 0, 6) * Cylinder(8 / 2, 12)                 # 3/8" штатив (под резьбу)
for y in (-15, 15):                                          # M4 кронштейна мотора с торца −X
    block -= Pos(-L / 2 + 6, y, H / 2) * Rot(0, 90, 0) * Cylinder(3.3 / 2, 12)
part = block
