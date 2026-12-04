"""FRZ-Z-02 — Корпус гайки Z: обнимает гайку ШВП."""
from build123d import *
from cadv import iface

nut_len = iface("SFU1605.nut_length")
nut_d = iface("SFU1605.nut_body_d")

wall = 6
body = Box(nut_len + 2 * wall, nut_d + 2 * wall, nut_d + 2 * wall)
body -= Rot(0, 90, 0) * Cylinder(nut_d / 2 + 0.2, nut_len + 2 * wall)
part = body
