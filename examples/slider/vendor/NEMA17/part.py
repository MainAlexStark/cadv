"""Упрощённая модель NEMA17: корпус, бобышка и вал вдоль -X (фланец в плоскости X=0)."""
from build123d import *
from cadv import iface

b, L = iface("NEMA17.body"), iface("NEMA17.length")
motor = Pos(-L / 2, 0, 0) * Box(L, b, b)
motor += Pos(2 / 2, 0, 0) * Rot(0, 90, 0) * Cylinder(iface("NEMA17.boss_d") / 2, 2)
motor += Pos(2 + 10, 0, 0) * Rot(0, 90, 0) * Cylinder(iface("NEMA17.shaft_d") / 2, 20)
part = motor
