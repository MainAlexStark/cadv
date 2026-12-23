"""Метрический крепёж: размеры и упрощённые 3D-модели (без резьбы — проверкам и показу она не нужна).

Размеры — DIN 912 / ISO 4762, ISO 7380, ISO 4017, ISO 4032, ISO 7089, резьба с крупным шагом.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# d: (отверстие под резьбу, гайка: высота, гайка/болт: ключ, шайба: Ø, толщина)
METRIC = {
    2.0: (1.6, 1.6, 4.0, 5.0, 0.3), 2.5: (2.05, 2.0, 5.0, 6.0, 0.5), 3.0: (2.5, 2.4, 5.5, 7.0, 0.5),
    4.0: (3.3, 3.2, 7.0, 9.0, 0.8), 5.0: (4.2, 4.7, 8.0, 10.0, 1.0), 6.0: (5.0, 5.2, 10.0, 12.0, 1.6),
    8.0: (6.8, 6.8, 13.0, 16.0, 1.6), 10.0: (8.5, 8.4, 16.0, 20.0, 2.0), 12.0: (10.2, 10.8, 18.0, 24.0, 2.5),
}
# вид головки → (название, стандарт, {d: (Ø головки или ключ, высота, внутренний шестигранник)})
HEADS = {
    "cap": ("Винт", "DIN 912", {
        2.0: (3.8, 2.0, 1.5), 2.5: (4.5, 2.5, 2.0), 3.0: (5.5, 3.0, 2.5), 4.0: (7.0, 4.0, 3.0), 5.0: (8.5, 5.0, 4.0),
        6.0: (10.0, 6.0, 5.0), 8.0: (13.0, 8.0, 6.0), 10.0: (16.0, 10.0, 8.0), 12.0: (18.0, 12.0, 10.0)}),
    "button": ("Винт", "ISO 7380", {
        3.0: (5.7, 1.65, 2.0), 4.0: (7.6, 2.2, 2.5), 5.0: (9.5, 2.75, 3.0), 6.0: (10.5, 3.3, 4.0),
        8.0: (14.0, 4.4, 5.0), 10.0: (17.5, 5.5, 6.0), 12.0: (21.0, 6.6, 8.0)}),
    "hex": ("Болт", "ISO 4017", {
        3.0: (5.5, 2.0, 0), 4.0: (7.0, 2.8, 0), 5.0: (8.0, 3.5, 0), 6.0: (10.0, 4.0, 0),
        8.0: (13.0, 5.3, 0), 10.0: (16.0, 6.4, 0), 12.0: (18.0, 7.5, 0)}),
}
LENGTHS = [4, 5, 6, 8, 10, 12, 16, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 80, 90, 100, 110, 120, 130, 140, 150]


def parse_size(text: str) -> tuple[float, float | None]:
    """«M5» → (5, None), «M5x20» → (5, 20). Понимает кириллические М и х."""
    m = re.fullmatch(r"\s*[MmМм](\d+(?:[.,]\d+)?)(?:\s*[xXхХ×*]\s*(\d+(?:[.,]\d+)?))?\s*", text)
    d = float(m.group(1).replace(",", ".")) if m else None
    if d not in METRIC:
        raise ValueError(f"крепёж {text!r}: ожидалось M5 или M5x20; есть " + ", ".join(f"M{k:g}" for k in METRIC))
    return d, float(m.group(2).replace(",", ".")) if m.group(2) else None


@dataclass(frozen=True)
class Screw:
    d: float
    length: float
    head: str = "cap"

    @property
    def label(self) -> str:
        kind, std, _ = HEADS[self.head]
        return f"{kind} M{self.d:g}×{self.length:g} {std}"

    def shape(self):
        """Опорная плоскость головки — Z=0, стержень вниз (−Z)."""
        from build123d import Align, Cylinder, Pos, RegularPolygon, extrude

        a, k, s = HEADS[self.head][2][self.d]
        low = (Align.CENTER, Align.CENTER, Align.MIN)
        if self.head == "hex":
            head = extrude(RegularPolygon(a / 2, 6, major_radius=False), k)
        else:
            head = Cylinder(a / 2, k, align=low)
            head -= Pos(0, 0, k / 2) * extrude(RegularPolygon(s / 2, 6, major_radius=False), k)
        return head + Pos(0, 0, -self.length) * Cylinder(self.d / 2, self.length, align=low)


def nut_label(d: float) -> str:
    return f"Гайка M{d:g} ISO 4032"


def nut_shape(d: float):
    """Нижняя плоскость — Z=0."""
    from build123d import Circle, RegularPolygon, extrude

    return extrude(RegularPolygon(METRIC[d][2] / 2, 6, major_radius=False) - Circle(d / 2), METRIC[d][1])


def washer_label(d: float) -> str:
    return f"Шайба {d:g} ISO 7089"


def washer_shape(d: float):
    from build123d import Circle, extrude

    return extrude(Circle(METRIC[d][3] / 2) - Circle(d / 2 + 0.2), METRIC[d][4])
