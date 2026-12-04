"""FRZ-X-01 — Плита X: паз под корпус гайки оси Z."""
from build123d import *
from cadv import iface

slot = iface("SFU1605.nut_length") + 2 * 6 + 1  # корпус гайки + зазор
plate = Box(240, 160, 3)
plate -= Pos(0, 40, 0) * Box(slot, 30, 3)
for x in (-100, 100):
    for y in (-60, 60):
        plate -= Pos(x, y, 0) * Cylinder(3.3, 3)
part = plate
