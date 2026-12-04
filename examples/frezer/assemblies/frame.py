"""Изделие целиком (для BOM): ось Z и плита X."""
from build123d import Pos
from cadv import Assembly

assembly = Assembly("Фрезер")
assembly.include("axis_z")
assembly.add("FRZ-X-01", loc=Pos(0, 0, 120))
