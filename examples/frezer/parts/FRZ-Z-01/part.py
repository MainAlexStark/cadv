"""FRZ-Z-01 — Плита Z: несёт опоры винта HM12 и BF12."""
from build123d import *
from cadv import iface

L, W, T = 200, 120, 15
plate = Box(L, W, T)

# крепёж опор берём только через интерфейсы покупных деталей
for x, key in ((-80, "BF12"), (80, "HM12")):
    dx = iface(f"{key}.holes_dx")
    d = iface(f"{key}.hole_d")
    for y in (-dx / 2, dx / 2):
        plate -= Pos(x, y, 0) * Cylinder(d / 2, T)

part = plate
