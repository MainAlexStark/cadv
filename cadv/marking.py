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
    Axis, Edge, Face, GeomType, Plane, Pos, Rectangle, Rot, Shape, Text, Vector, extrude,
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
    angle: float = 0.0  # поворот надписи в плоскости грани (0 или 90°)
    hidden: float = 0.0  # доля лучей, упёршихся в соседние детали сборки
    qr_url: str | None = None  # QR справа от номера: ссылка на страницу ревизии
    qr_size: float = 0.0
    text_w: float = 0.0

    @property
    def location(self):
        return self.plane.location * Pos(self.center[0], self.center[1], 0) * Rot(0, 0, self.angle)

    @property
    def normal_vec(self) -> Vector:
        return Vector(*self.normal)

    def to_json(self) -> dict[str, Any]:
        o = self.location.position
        return {
            "face": _dir_name(Vector(*self.normal)),
            "normal": [round(v, 3) for v in self.normal],
            "origin": [round(o.X, 2), round(o.Y, 2), round(o.Z, 2)],
            "height": self.height,
            "angle": self.angle,
            "text": self.text,
            "hidden": round(self.hidden, 2),
            "qr": {"url": self.qr_url, "size": round(self.qr_size, 2)} if self.qr_url else None,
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


def _find_spots(local_face: Face, w: float, h: float, limit: int = 400, step: float = 2.0):
    """Центры прямоугольников w×h, целиком лежащих на грани (с отступом); от центра грани наружу.
    step — шаг сетки; крупный шаг покрывает всю грань малым числом мест (для поиска видимого)."""
    bb = local_face.bounding_box()
    if bb.size.X < w or bb.size.Y < h:
        return
    cx0, cy0 = (bb.min.X + bb.max.X) / 2, (bb.min.Y + bb.max.Y) / 2
    xs_n = max(1, int((bb.size.X - w) / step))
    ys_n = max(1, int((bb.size.Y - h) / step))
    xs = [bb.min.X + w / 2 + i * (bb.size.X - w) / xs_n for i in range(xs_n + 1)]
    ys = [bb.min.Y + h / 2 + j * (bb.size.Y - h) / ys_n for j in range(ys_n + 1)]
    candidates = sorted(((x, y) for x in xs for y in ys), key=lambda p: (p[0] - cx0) ** 2 + (p[1] - cy0) ** 2)
    target = w * h
    for x, y in candidates[:limit]:
        rect = Pos(x, y) * Rectangle(w, h)
        inter = local_face & rect
        area = sum(f.area for f in inter.faces()) if inter else 0.0
        if area >= target * 0.999:
            yield (x, y)


def _find_spot(local_face: Face, w: float, h: float) -> tuple[float, float] | None:
    return next(_find_spots(local_face, w, h), None)


VISIBLE_MAX = 0.2  # видима: луч по нормали свободен, закрыт максимум один косой из 4 (1/6)


def rays_blocked(origin: Vector, normal: Vector, others: list[Shape], reach: float = 100.0,
                 only_normal: bool = False) -> float:
    """Доля лучей (по нормали и под ±30° в 4 стороны), упирающихся в другие детали ближе reach."""
    import math

    n = normal.normalized()
    t = Vector(1, 0, 0) if abs(n.X) < 0.9 else Vector(0, 1, 0)
    u = n.cross(t).normalized()
    v = n.cross(u).normalized()
    tan30 = math.tan(math.radians(30))
    dirs = [n] if only_normal else [n] + [(n + d * tan30).normalized() for d in (u, -u, v, -v)]
    start = origin + n * 0.3
    blocked = 0.0
    for k, d in enumerate(dirs):
        ray = Edge.make_line(start, start + d * reach)
        rbb = ray.bounding_box()
        for o in others:
            if rbb.disjoint(o.bounding_box()):
                continue
            inter = ray & o
            if inter is not None and len(inter.edges()) + len(inter.vertices()) > 0:
                blocked += 2 if k == 0 else 1  # луч по нормали весит вдвое: прямо над надписью — закрыто
                break
    return blocked / (len(dirs) + 1) if not only_normal else blocked / 2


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
                     neighbours: list[Shape] | list[list[Shape]] | None = None,
                     qr_url: str | None = None) -> Placement:
    """Грань и место надписи. neighbours — соседние детали сборки в системе этой детали
    (или несколько наборов — по одному на каждый экземпляр детали в сборках): место надписи
    не должно касаться их (зазор < 0,5 мм), и лучи из него не должны в них упираться
    ни в одном из экземпляров."""
    cfg = cfg or {}
    d = DEFAULTS.get(tech)
    if d is None:
        raise MarkingError(f"Маркировка для технологии {tech!r} не наносится")
    want = cfg.get("face", "auto")
    wants = [w.strip() for w in want.split("|")] if want != "auto" else []
    for w in wants:
        if w not in FACE_DIRS:
            raise MarkingError(f"marking.face: {want!r}; допустимо auto, {', '.join(FACE_DIRS)} (или +Z|-Z)")
    max_hidden = float(cfg.get("max_hidden", VISIBLE_MAX))
    heights = [float(cfg.get("height", d["height"]))]
    while heights[-1] - 1 >= d["min_height"]:
        heights.append(heights[-1] - 1)
    sets: list[list[Shape]] = []
    if neighbours:
        sets = neighbours if isinstance(neighbours[0], list) else [neighbours]  # type: ignore[list-item]
    others = [o for st in sets for o in st]

    def contact(region: Face) -> bool:
        rb = region.bounding_box()
        for o in others:
            ob = o.bounding_box()
            if rb.min.X - CONTACT_GAP > ob.max.X or ob.min.X - CONTACT_GAP > rb.max.X or \
               rb.min.Y - CONTACT_GAP > ob.max.Y or ob.min.Y - CONTACT_GAP > rb.max.Y or \
               rb.min.Z - CONTACT_GAP > ob.max.Z or ob.min.Z - CONTACT_GAP > rb.max.Z:
                continue
            if region.distance_to(o) < CONTACT_GAP:
                return True
        return False

    faces = list(shape.faces())
    fallback: tuple[tuple, Placement] | None = None
    for height in heights:
        sk = text_sketch(text, height, cfg.get("font"))
        tb = sk.bounding_box()
        qs = qr_size_for(qr_url) if qr_url else 0.0
        w = tb.size.X + 2 * MARGIN + (QR_GAP + qs if qr_url else 0)
        h = max(tb.size.Y, qs) + 2 * MARGIN
        best: tuple[tuple, Placement] | None = None
        for i, f in enumerate(faces):
            if f.geom_type != GeomType.PLANE:
                continue
            n = f.normal_at(f.center()).normalized()
            if wants and all(n.dot(FACE_DIRS[w]) < 0.999 for w in wants):
                continue
            if tech == "print" and n.Z < -0.9 and want == "auto":
                continue  # нижняя грань лежит на столе
            plane = face_plane(f)
            local = plane.to_local_coords(f)
            pref, area = _score(n, tech, f.area)
            for angle, (rw, rh) in ((0.0, (w, h)), (90.0, (h, w))):
                tried = 0
                # с соседями — крупная сетка по всей грани: центр часто закрыт, а край виден
                step = max(4.0, min(rw, rh)) if others else 2.0
                for spot in _find_spots(local, rw, rh, step=step):
                    pl = Placement(i, (n.X, n.Y, n.Z), plane, spot, height, text, angle,
                                   qr_url=qr_url, qr_size=qs, text_w=tb.size.X)
                    if others:
                        region = plane.location * Pos(spot[0], spot[1], 0) * Rectangle(rw, rh)
                        if contact(region):
                            pl.hidden = 1.0
                        else:
                            tried += 1
                            if tried > 60:
                                break
                            pl.hidden = max(rays_blocked(pl.location.position, n, st) for st in sets)
                            if pl.hidden <= max_hidden:  # и концы надписи: через окно виден только центр
                                hx, hy = (rw / 2 - MARGIN, 0) if angle == 0 else (0, rh / 2 - MARGIN)
                                for k in (-1, 1):
                                    end = (plane.location * Pos(spot[0] + k * hx, spot[1] + k * hy, 0)).position
                                    if any(rays_blocked(end, n, st, only_normal=True) for st in sets):
                                        pl.hidden = max(pl.hidden, 1 / 3)
                                        break
                    # частично видимая грань «к оператору» лучше полностью видимого торца
                    score = (round(pref - 2 * pl.hidden, 2), area, -angle)
                    if pl.hidden <= max_hidden:
                        if best is None or score > best[0]:
                            best = (score, pl)
                        if not others or pl.hidden == 0:
                            break
                    elif fallback is None or pl.hidden < fallback[1].hidden:
                        fallback = (score, pl)
        if best:
            return best[1]
    if fallback:  # место есть, но в сборке закрыто: номер на невидимой грани не ставим
        fb = fallback[1]
        raise MarkingError(
            f"Надпись «{text}» некуда поставить так, чтобы её было видно в сборке: лучшее место "
            f"(грань {_dir_name(Vector(*fb.normal))}) закрыто на {fb.hidden:.0%}. Задайте marking.face/height, "
            f"marking.max_hidden (доля закрытых лучей, сейчас {max_hidden}) или marking.enabled: false")
    raise MarkingError(f"Нет плоской грани, куда помещается надпись «{text}» (высота от {d['min_height']} мм)")


QR_GAP = 3.0
QR_MODULE = 0.6  # мм на модуль: меньше лазер и сопло 0,4 мм не держат


def qr_matrix(url: str) -> list[list[bool]]:
    import segno

    q = segno.make(url, error="l", micro=False)
    return [[bool(v) for v in row] for row in q.matrix]


def qr_size_for(url: str, min_size: float = 12.0) -> float:
    return max(min_size, len(qr_matrix(url)) * QR_MODULE)


def qr_face(url: str, size: float):
    """QR как набор граней, центр в начале координат: тёмные модули, слитые по строкам."""
    m = qr_matrix(url)
    n = len(m)
    px = size / n
    faces = []
    for r, row in enumerate(m):
        c = 0
        while c < n:
            if row[c]:
                c0 = c
                while c < n and row[c]:
                    c += 1
                w = (c - c0) * px
                faces.append(Pos(-size / 2 + c0 * px + w / 2, size / 2 - (r + 0.5) * px) * Rectangle(w, px))
            else:
                c += 1
    out = faces[0]
    for f in faces[1:]:
        out = out + f
    return out


def marking_sketch(placement: Placement, font: str | None = None):
    """Надпись (и QR, если есть) уже на месте: грани в системе детали."""
    sk = text_sketch(placement.text, placement.height, font)
    if not placement.qr_url:
        return placement.location * sk
    shift = (placement.qr_size + QR_GAP) / 2
    out = placement.location * Pos(-shift, 0) * sk
    qr = placement.location * Pos((placement.text_w + QR_GAP) / 2, 0) * qr_face(placement.qr_url, placement.qr_size)
    return out + qr


def apply_marking(shape: Shape, placement: Placement, tech: str, cfg: dict[str, Any] | None = None) -> Shape:
    """Нанести надпись на 3D-деталь (фрезер, печать). Для лазера возвращает форму без изменений."""
    cfg = cfg or {}
    if tech == "laser":
        return shape
    depth = float(cfg.get("depth", DEFAULTS[tech]["depth"]))
    mode = cfg.get("mode", "engrave")
    sk = marking_sketch(placement, cfg.get("font"))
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
        # надпись в координатах той же плоскости листа; с обратной стороны она видна зеркально —
        # отдельный слой: лист переворачивают, гравируют ENGRAVE_BACK
        world = marking_sketch(placement, cfg.get("font"))
        local = plane.to_local_coords(world)
        layer = "ENGRAVE"
        if placement.normal_vec.dot(plane.z_dir) < 0:
            local = Pos(0, 0, -local.bounding_box().center().Z) * local  # на плоскость листа
            layer = "ENGRAVE_BACK"
            dxf.add_layer(layer, color=ColorIndex.MAGENTA)
        dxf.add_shape(local.edges(), layer=layer)
    dxf.write(path)


def axis_of(placement: Placement) -> Axis:
    loc = placement.location
    return Axis(loc.position, Vector(*placement.normal))
