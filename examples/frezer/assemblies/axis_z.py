"""Ось Z: плита, опоры винта, корпус гайки на ходу z."""
from build123d import Pos
from cadv import Assembly, iface

T = 15  # толщина плиты Z
h = iface("SFU1605.nut_body_d") + 12  # высота корпуса гайки

assembly = Assembly("Ось Z", travels={"z": (-40, 40)})
assembly.add("FRZ-Z-01")
assembly.add("FRZ-Z-02", loc=lambda t: Pos(t["z"], 0, T / 2 + h / 2 + 0.5))
assembly.add("HM12")
assembly.add("BF12")
assembly.add("SFU1605")
