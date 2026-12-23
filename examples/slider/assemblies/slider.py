"""Слайдер целиком: рельс на двух торцах, каретка с площадкой на ходу x, привод с торца −X."""
from build123d import Pos, Rot
from cadv import Assembly, iface

L = iface("SLD.rail_length")
off = iface("SLD.end_block_offset")
H = iface("SLD.end_block_height")
top = H + iface("MGN12H.height")        # верх каретки
end = L / 2 - off                        # центр торца по X
reach = L / 2 - iface("MGN12H.block_l") / 2 - 3

assembly = Assembly("Слайдер", travels={"x": (-reach, reach)})
assembly.add("MGN12", loc=Pos(0, 0, H))
assembly.add("SLD-E-01", loc=Pos(-end, 0, 0), name="левый")
assembly.add("SLD-E-01", loc=Pos(end, 0, 0) * Rot(0, 0, 180), name="правый")
assembly.add("MGN12H", loc=lambda t: Pos(t["x"], 0, H))
assembly.add("SLD-R-01", loc=lambda t: Pos(t["x"], 0, top + 1.5))
# кронштейн на торце −X: крепёж на середине высоты торца, мотор ниже рельса
bx = -end - 20 - 3
bz = H / 2 - (75 / 2 - 12)
assembly.add("SLD-D-01", loc=Pos(bx, 0, bz))
assembly.add("NEMA17", loc=Pos(bx - 3, 0, bz - 75 / 2 + 25))
# крепёж: от головки к резьбе, оси и длины cadv находит сам
assembly.bolt("M3", "MGN12", "SLD-E-01", count=2)
assembly.bolt("M3", "SLD-R-01", "MGN12H", count=4)
assembly.bolt("M4", "SLD-D-01", "SLD-E-01", count=2)
assembly.bolt("M3", "SLD-D-01", "NEMA17", count=4)
