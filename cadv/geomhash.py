"""Геометрический хэш: не зависит от того, как написан скрипт.

Считается по объёму, площади, центру масс, тензору инерции и списку отверстий
(диаметр, центр, ось, глубина). Линейные величины округляются до 0,01 мм;
объём, площадь и инерция — до 7 значащих цифр (у них другая размерность, и
абсолютное округление 0,01 для 10⁹ мм⁵ ловило бы шум вычислений OCC).
Маркировка в хэш не входит: хэш считается до её нанесения.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from build123d import CenterOf, GeomType, Shape

LIN = 2  # знаков после запятой для мм
SIG = 7  # значащих цифр для объёма/площади/инерции


def _r(x: float, nd: int = LIN) -> float:
    v = round(float(x), nd)
    return 0.0 if v == 0 else v  # убираем -0.0


def _sig(x: float, digits: int = SIG) -> float:
    x = float(x)
    if x == 0 or not math.isfinite(x):
        return 0.0
    nd = digits - int(math.floor(math.log10(abs(x)))) - 1
    return _r(x, nd)


def _vec(v) -> list[float]:
    return [_r(v.X), _r(v.Y), _r(v.Z)]


def _radius(f) -> float | None:
    r = f.radius
    if r is None:
        try:
            from OCP.BRepAdaptor import BRepAdaptor_Surface
            r = BRepAdaptor_Surface(f.wrapped).Cylinder().Radius()
        except Exception:  # noqa: BLE001
            return None
    return float(r)


def holes(shape: Shape) -> list[dict[str, Any]]:
    """Отверстия: вогнутые цилиндрические грани, замкнутые по окружности (скругления углов не в счёт).

    Для каждого: диаметр, центр, ось, глубина.
    """
    found: dict[tuple, dict[str, Any]] = {}
    areas: dict[tuple, float] = {}
    for f in shape.faces().filter_by(GeomType.CYLINDER):
        r = _radius(f)
        if not r:
            continue
        ax = f.axis_of_rotation
        p, d = ax.position, ax.direction.normalized()
        c = f.center()
        v = c - p
        radial = v - d * v.dot(d)
        if radial.length < 1e-9 or radial.dot(f.normal_at(c)) >= 0:
            continue  # выпуклая грань (бобышка, вал), не отверстие
        ts = [(vx - p).dot(d) for vx in (vert.center() for vert in f.vertices())]
        if not ts:
            continue
        t0, t1 = min(ts), max(ts)
        center = p + d * ((t0 + t1) / 2)
        # ось без знака: направление выбираем каноническим
        dv = [d.X, d.Y, d.Z]
        first = next(x for x in dv if abs(x) > 1e-9)
        if first < 0:
            dv = [-x for x in dv]
        rec = {
            "d": _r(2 * r),
            "center": _vec(center),
            "axis": [_r(x, 3) for x in dv],
            "depth": _r(t1 - t0),
        }
        # отверстие может состоять из нескольких граней-половинок: объединяем
        key = (rec["d"], tuple(rec["center"]), tuple(rec["axis"]))
        areas[key] = areas.get(key, 0.0) + f.area
        if key in found:
            found[key]["depth"] = max(found[key]["depth"], rec["depth"])
        else:
            found[key] = rec
    full = [h for k, h in found.items()
            if h["depth"] > 0 and areas[k] >= 0.98 * math.pi * h["d"] * h["depth"]]
    return sorted(full, key=lambda h: (h["d"], h["center"], h["axis"], h["depth"]))


def geometry_summary(shape: Shape) -> dict[str, Any]:
    """Сводка геометрии — то, что входит в хэш и показывается в diff."""
    bb = shape.bounding_box()
    try:
        inertia = shape.matrix_of_inertia
        vals = [inertia[i][j] for i in range(3) for j in range(i, 3)]
        scale = max((abs(v) for v in vals), default=0.0)
        # недиагональные «нули» OCC отдаёт шумом 1e-11: всё, что мельче 1e-7 от наибольшего, — ноль
        inertia_flat = [_sig(v) if abs(v) > scale * 1e-7 else 0.0 for v in vals]
    except Exception:  # noqa: BLE001 — у некоторых составных форм инерции нет
        inertia_flat = []
    return {
        "volume": _sig(shape.volume),
        "area": _sig(shape.area),
        "center_of_mass": _vec(shape.center(CenterOf.MASS)),
        "inertia": inertia_flat,
        "bbox_min": _vec(bb.min),
        "bbox_max": _vec(bb.max),
        "holes": holes(shape),
    }


def summary_hash(summary: dict[str, Any], extra: dict[str, Any] | None = None) -> str:
    payload = {k: summary[k] for k in ("volume", "area", "center_of_mass", "inertia", "holes")}
    if extra:
        payload["extra"] = extra  # материал, толщина, допуск посадки
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def geometry_hash(shape: Shape, extra: dict[str, Any] | None = None) -> str:
    return summary_hash(geometry_summary(shape), extra)
