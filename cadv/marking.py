"""Маркировка: номер и ревизия на самой детали.

Технология → способ:
  * фрезер — гравировка глубиной 0,2–0,3 мм, высота 4–6 мм;
  * лазер/плазма — отдельный слой DXF ``ENGRAVE``, деталь не режется;
  * печать — вдавленная надпись 0,4–0,6 мм (или выпуклая), не на нижней грани;
  * покупная — без маркировки (наклейка/маркер).

Грань выбирается автоматически: плоская, надпись помещается с отступом 2 мм от краёв
и отверстий, не касается других деталей сборки (зазор < 0,5 мм), предпочтение —
к оператору (−Y) или вверх (+Z), затем наибольшая площадь. Выбор можно задать
в part.yaml: ``marking: {face: "+Z"}`` (или ``-Y``, ``+X`` …), ``height``, ``depth``,
``mode: engrave|emboss``, ``font``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from build123d import (
    Axis, Face, GeomType, Plane, Pos, Rectangle, Shape, Text, Vector, extrude,
)

DEFAULTS = {
    "mill": {"height": 5.0, "min_height": 4.0, "depth": 0.25},
    "laser": {"height": 6.0, "min_height": 5.0, "depth": 0.0},
    "print": {"height": 6.0, "min_height": 5.0, "depth": 0.5},
}
MARGIN = 2.0
CONTACT_GAP = 0.5

FACE_DIRS = {
    "+X": Vector(1, 0, 0), "-X": Vector(-1, 0, 0),
    "+Y": Vector(0, 1, 0), "-Y": Vector(0, -1, 0),
    "+Z": Vector(0, 0, 1), "-Z": Vector(0, 0, -1),
}


class MarkingError(RuntimeError):
    pass


@dataclass
class Placement:
    face_index: int
    normal: tuple[float, float, float]
    plane: Plane
    center: tuple[float, float]  # в координатах плоскости
    height: float
    text: str

    @property
    def location(self):
        return self.plane.location * Pos(self.center[0], self.center[1], 0)

    def to_json(self) -> dict[str, Any]:
        o = self.location.position
        return {
            "face": _dir_name(Vector(*self.normal)),
            "normal": [round(v, 3) for v in self.normal],
            "origin": [round(o.X, 2), round(o.Y, 2), round(o.Z, 2)],
            "height": self.height,
            "text": self.text,
        }


def _dir_name(n: Vector) -> str:
    for name, d in FACE_DIRS.items():
        if n.dot(d) > 0.999:
            return name
    return "auto"


def face_plane(face: Face) -> Plane:
    """Плоскость надписи: текст читается снаружи, «вверх» — +Z (на горизонтали — +Y)."""
    n = face.normal_at(face.center()).normalized()
    up = Vector(0, 1, 0) if abs(n.Z) > 0.7 else Vector(0, 0, 1)
    x = up.cross(n).normalized()
    return Plane(origin=face.center(), x_dir=x, z_dir=n)


def text_sketch(text: str, height: float, font: str | None = None):
    kw = {"font": font} if font else {}
    return Text(text, font_size=height, **kw)


def _find_spot(local_face: Face, w: float, h: float) -> tuple[float, float] | None:
    """Центр прямоугольника w×h, целиком лежащего на грани; ближайший к центру грани."""
    bb = local_face.bounding_box()
    if bb.size.X < w or bb.size.Y < h:
        return None
    cx0, cy0 = (bb.min.X + bb.max.X) / 2, (bb.min.Y + bb.max.Y) / 2
    xs_n = max(1, int((bb.size.X - w) / 2.0))
    ys_n = max(1, int((bb.size.Y - h) / 2.0))
    xs = [bb.min.X + w / 2 + i * (bb.size.X - w) / xs_n for i in range(xs_n + 1)]
    ys = [bb.min.Y + h / 2 + j * (bb.size.Y - h) / ys_n for j in range(ys_n + 1)]
    candidates = sorted(((x, y) for x in xs for y in ys), key=lambda p: (p[0] - cx0) ** 2 + (p[1] - cy0) ** 2)
    target = w * h
    for x, y in candidates[:400]:
        rect = Pos(x, y) * Rectangle(w, h)
        inter = local_face & rect
        area = sum(f.area for f in inter.faces()) if inter else 0.0
        if area >= target * 0.999:
            return (x, y)
    return None


def _score(n: Vector, tech: str, area: float) -> tuple[float, float]:
    pref = 0.0
    if n.dot(Vector(0, -1, 0)) > 0.9:
        pref = 2.0
    elif n.Z > 0.9:
        pref = 2.5 if tech == "mill" else 1.5  # фрезер: та же установка, что и обработка сверху
    elif abs(n.Z) < 0.1:
        pref = 1.0
    return (pref, area)


def choose_placement(shape: Shape, text: str, tech: str, cfg: dict[str, Any] | None = None,
                     neighbours: list[Shape] | None = None) -> Placement:
    cfg = cfg or {}
    d = DEFAULTS.get(tech)
    if d is None:
        raise MarkingError(f"Маркировка для технологии {tech!r} не наносится")
    want = cfg.get("face", "auto")
    heights = [float(cfg.get("height", d["height"]))]
    while heights[-1] - 1 >= d["min_height"]:
        heights.append(heights[-1] - 1)

    faces = list(shape.faces())
    for height in heights:
        sk = text_sketch(text, height, cfg.get("font"))
        tb = sk.bounding_box()
        w, h = tb.size.X + 2 * MARGIN, tb.size.Y + 2 * MARGIN
        best: tuple[tuple[float, float], Placement] | None = None
        for i, f in enumerate(faces):
            if f.geom_type != GeomType.PLANE:
                continue
            n = f.normal_at(f.center()).normalized()
            if want != "auto":
                if want not in FACE_DIRS:
                    raise MarkingError(f"marking.face: {want!r}; допустимо auto, {', '.join(FACE_DIRS)}")
                if n.dot(FACE_DIRS[want]) < 0.999:
                    continue
            if tech == "print" and n.Z < -0.9 and want == "auto":
                continue  # нижняя грань лежит на столе
            if neighbours and any(f.distance_to(o) < CONTACT_GAP for o in neighbours):
                continue  # привалочная или накрытая грань
            plane = face_plane(f)
            local = plane.to_local_coords(f)
            spot = _find_spot(local, w, h)
            if spot is None:
                continue
            score = _score(n, tech, f.area)
            if best is None or score > best[0]:
                best = (score, Placement(i, (n.X, n.Y, n.Z), plane, spot, height, text))
        if best:
            return best[1]
    raise MarkingError(f"Нет плоской грани, куда помещается надпись «{text}» (высота от {d['min_height']} мм)")


def apply_marking(shape: Shape, placement: Placement, tech: str, cfg: dict[str, Any] | None = None) -> Shape:
    """Нанести надпись на 3D-деталь (фрезер, печать). Для лазера возвращает форму без изменений."""
    cfg = cfg or {}
    if tech == "laser":
        return shape
    depth = float(cfg.get("depth", DEFAULTS[tech]["depth"]))
    mode = cfg.get("mode", "engrave")
    sk = placement.location * text_sketch(placement.text, placement.height, cfg.get("font"))
    if mode == "emboss":
        return shape + extrude(sk, amount=depth)
    return shape - extrude(sk, amount=-depth)


def laser_profile(shape: Shape) -> tuple[Plane, Face]:
    """Контур для лазера: наибольшая плоская грань (лист) в её плоскости."""
    planar = [f for f in shape.faces() if f.geom_type == GeomType.PLANE]
    if not planar:
        raise MarkingError("Нет плоских граней для DXF")
    top = max(planar, key=lambda f: (round(f.area, 3), f.normal_at(f.center()).Z))
    plane = face_plane(top)
    return plane, plane.to_local_coords(top)


def export_laser_dxf(shape: Shape, placement: Placement | None, path: str,
                     cfg: dict[str, Any] | None = None) -> None:
    """DXF: слой CUT — контур и отверстия, слой ENGRAVE (красный) — надпись, не сквозной рез."""
    from build123d import ColorIndex, ExportDXF, Unit

    cfg = cfg or {}
    plane, profile = laser_profile(shape)
    dxf = ExportDXF(unit=Unit.MM)
    dxf.add_layer("CUT", color=ColorIndex.BLACK)
    dxf.add_layer("ENGRAVE", color=ColorIndex.RED)
    dxf.add_shape(profile.edges(), layer="CUT")
    if placement is not None:
        # надпись в координатах той же плоскости листа
        world = placement.location * text_sketch(placement.text, placement.height, cfg.get("font"))
        local = plane.to_local_coords(world)
        dxf.add_shape(local.edges(), layer="ENGRAVE")
    dxf.write(path)


def axis_of(placement: Placement) -> Axis:
    loc = placement.location
    return Axis(loc.position, Vector(*placement.normal))
