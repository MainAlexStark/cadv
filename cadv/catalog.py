"""Встроенный каталог покупных: упрощённая 3D по артикулу, когда своей модели нет.

Покупная деталь показывается так: model.step продавца → part.py проекта → эта
модель. Без неё у покупной на сайте не было никакой 3D, а в сборке на её месте
была дыра: почти никто не кладёт в проект STEP каждой опоры и каждого мотора.

Модели — габаритные: корпус, посадочный диаметр, крепёжные отверстия. Размеры
берутся из интерфейсов детали (то, что внесено по каталогу или замерено), а
чего там нет — из типовых таблиц ниже.

Система координат у всех одна, её и держит сборка проекта, когда ставит деталь:
ось вала, винта или рельса — X, опорная плоскость — Z=0, середина детали — в
начале координат (у винта и муфты ось идёт через начало координат).
"""

from __future__ import annotations

import re
from typing import Any, Callable

from .interfaces import effective_value

# ---- типовые размеры, мм ---------------------------------------------------
# Опоры ШВП: d → (ширина L, высота H, высота оси h, толщина B, межосевое отверстий P, отверстие X)
SUPPORT = {
    10: (60, 39, 22, 20, 46, 5.5), 12: (60, 43, 25, 25, 46, 5.5), 15: (70, 48, 28, 27, 54, 5.5),
    17: (86, 64, 39, 35, 68, 6.6), 20: (88, 60, 34, 35, 70, 6.6), 25: (106, 80, 48, 42, 85, 9),
}
# Рельсы: тип → (ширина рельса, высота рельса, шаг отверстий, отверстие, ширина каретки,
#                длина каретки, высота от низа рельса до верха каретки)
RAIL = {
    "MGN7": (7, 4.8, 15, 2.4, 17, 23.5, 8), "MGN9": (9, 6.5, 20, 3.5, 20, 29.7, 10),
    "MGN12": (12, 8, 25, 3.5, 27, 45.4, 13), "MGN15": (15, 10, 40, 3.5, 32, 58.8, 16),
    "HGR15": (15, 15, 60, 4.5, 34, 61.4, 28), "HGR20": (20, 17.5, 60, 6, 44, 77.5, 30),
    "HGR25": (23, 22, 60, 7, 48, 84, 40), "SBR16": (45, 25, 150, 4.5, 45, 45, 45),
    "SBR20": (45, 27.5, 150, 5.5, 48, 50, 50),
}
# Шаговые: размер фланца → (сторона, межосевое отверстий, бобышка, вал, длина по умолчанию)
NEMA = {8: (20.3, 16, 16, 4, 30), 11: (28.2, 23, 22, 5, 40), 14: (35.2, 26, 22, 5, 34),
        17: (42.3, 31, 22, 5, 40), 23: (56.4, 47.1, 38.1, 6.35, 56), 34: (86, 69.6, 73, 14, 80)}
NEMA_BY_MM = {20: 8, 28: 11, 35: 14, 39: 14, 42: 17, 57: 23, 60: 23, 86: 34}


def _num(raw: Any) -> float | None:
    v = effective_value(raw)
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _length(text: str, default: float) -> float:
    """Длина из артикула: SFU1605-400, MGN12-500, 2040-1000 → число после дефиса."""
    m = re.search(r"-(\d{2,4})(?:\b|$)", text)
    return float(m.group(1)) if m else default


class _Ifs:
    def __init__(self, ifs: dict[str, Any]):
        self.ifs = ifs or {}

    def get(self, *names: str, default: float) -> float:
        for n in names:
            v = _num(self.ifs.get(n))
            if v:
                return v
        return float(default)


# ---- модели ----------------------------------------------------------------
def _ballscrew(text: str, f: _Ifs):
    from build123d import Cylinder, Pos, Rot
    m = re.search(r"(?:SFU|SFE|SFI|DFU|SFS)\s*(\d{2})(\d{2})", text)
    d = float(m.group(1)) if m else 16.0
    L = _length(text, 300)
    nut_l = f.get("nut_length", default=42)
    body = f.get("nut_body_d", default=d + 12)
    flange = f.get("nut_flange_d", default=d + 32)
    along = Rot(0, 90, 0)
    screw = along * Cylinder(d / 2, L)
    nut = along * Cylinder(body / 2, nut_l)
    nut += Pos(-nut_l / 2 + 5, 0, 0) * along * Cylinder(flange / 2, 10)
    nut -= along * Cylinder(d / 2, nut_l + 1)
    return screw + nut


def _support(text: str, f: _Ifs):
    from build123d import Box, Cylinder, Pos, Rot
    m = re.search(r"(?:BK|BF|FK|FF|EK|EF|HM)\s*(\d{2})", text)
    d = int(m.group(1)) if m and int(m.group(1)) in SUPPORT else 12
    W, H, h, T, P, X = SUPPORT[d]
    h = f.get("axis_height", default=h)
    P = f.get("holes_dx", "hole_pitch", default=P)
    X = f.get("hole_d", default=X)
    H = max(H, h + d)
    body = Pos(0, 0, H / 2) * Box(T, W, H)
    body -= Pos(0, 0, h) * Rot(0, 90, 0) * Cylinder(d / 2, T + 1)
    for y in (-P / 2, P / 2):
        body -= Pos(0, y, H / 2) * Cylinder(X / 2, H + 1)
    return body


def _rail_type(text: str) -> tuple[str, bool]:
    m = re.search(r"(MGN|HGR|HGH|HGW|SBR)\s*(\d{1,2})([A-Z]?)", text.upper())
    if not m:
        return "MGN12", False
    fam, size, suffix = m.groups()
    key = f"{'HGR' if fam.startswith('HG') else fam}{size}"
    block = suffix in {"H", "C"} or fam in {"HGH", "HGW"} or "КАРЕТК" in text.upper() or "UU" in text.upper()
    return (key if key in RAIL else "MGN12"), block


def _rail(text: str, f: _Ifs):
    from build123d import Box, Cylinder, Pos
    key, _ = _rail_type(text)
    w, h, pitch, hole, *_ = RAIL[key]
    w = f.get("rail_w", default=w)
    h = f.get("rail_h", default=h)
    pitch = f.get("hole_pitch", default=pitch)
    hole = f.get("hole_d", default=hole)
    L = _length(text, 400)
    rail = Pos(0, 0, h / 2) * Box(L, w, h)
    for k in range(int(L // pitch)):
        rail -= Pos(-L / 2 + pitch / 2 + k * pitch, 0, h / 2) * Cylinder(hole / 2, h + 1)
    return rail


def _carriage(text: str, f: _Ifs):
    from build123d import Box, Cylinder, Pos
    key, _ = _rail_type(text)
    w, h, *_, bw, bl, top = RAIL[key]
    bw = f.get("block_w", default=bw)
    bl = f.get("block_l", default=bl)
    top = f.get("height", default=top)
    gap = h * 0.25  # каретка начинается чуть выше низа рельса
    body = Pos(0, 0, gap + (top - gap) / 2) * Box(bl, bw, top - gap)
    body -= Pos(0, 0, gap + (h - gap) / 2) * Box(bl + 1, w + 0.4, h - gap + 0.01)
    dx = f.get("hole_dx", default=bl * 0.45)
    dy = f.get("hole_dy", default=bw * 0.75)
    for x in (-dx / 2, dx / 2):
        for y in (-dy / 2, dy / 2):
            body -= Pos(x, y, top - 2) * Cylinder(1.5, 4.01)
    return body


def _stepper(text: str, f: _Ifs):
    from build123d import Box, Cylinder, Pos, Rot
    m = re.search(r"NEMA\s*(\d{1,2})", text.upper()) or re.search(r"\b(\d{2})HS", text.upper())
    n = int(m.group(1)) if m else 17
    n = n if n in NEMA else NEMA_BY_MM.get(n, 17)
    side, pitch, boss, shaft, L = NEMA[n]
    side = f.get("body", "side", default=side)
    pitch = f.get("hole_pitch", default=pitch)
    boss = f.get("boss_d", default=boss)
    shaft = f.get("shaft_d", default=shaft)
    L = f.get("length", default=_length(text, L) if re.search(r"-\d{2,3}$", text) else L)
    # вал вдоль +X, фланец на X=0, корпус в −X; опорная плоскость — низ корпуса
    c = side / 2
    along = Rot(0, 90, 0)
    body = Pos(-L / 2, 0, c) * Box(L, side, side)
    for y in (-pitch / 2, pitch / 2):
        for z in (-pitch / 2, pitch / 2):
            body -= Pos(-4, y, c + z) * along * Cylinder(1.6, 8.01)
    body += Pos(1, 0, c) * along * Cylinder(boss / 2, 2)
    body += Pos(12, 0, c) * along * Cylinder(shaft / 2, 24)
    return body


def _coupling(text: str, f: _Ifs):
    from build123d import Cylinder, Rot
    m = re.search(r"D\s*(\d{2})\s*L\s*(\d{2})", text.upper())
    D, L = (float(m.group(1)), float(m.group(2))) if m else (20.0, 25.0)
    D = f.get("outer_d", "d", default=D)
    L = f.get("length", default=L)
    along = Rot(0, 90, 0)
    return along * Cylinder(D / 2, L) - along * Cylinder(2.5, L + 1)


def _spindle(text: str, f: _Ifs):
    from build123d import Cylinder, Pos
    m = re.search(r"(\d{2,3})\s*MM", text.upper()) or re.search(r"Ø\s*(\d{2,3})", text)
    D = f.get("body_d", "diameter", default=float(m.group(1)) if m else 52)
    L = f.get("length", default=D * 3.2)
    # шпиндель стоит вертикально: цанга вниз, Z=0 — низ корпуса
    body = Pos(0, 0, L / 2) * Cylinder(D / 2, L)
    body += Pos(0, 0, -12) * Cylinder(D * 0.22, 24)
    return body


def _profile(text: str, f: _Ifs):
    from build123d import Box, Cylinder, Pos, Rot
    m = re.search(r"\b(20|30|40|45)(20|30|40|45|60|80|90)\b", text)
    a, b = (float(m.group(1)), float(m.group(2))) if m else (20.0, 20.0)
    L = f.get("length", default=_length(text, 500))
    body = Pos(0, 0, a / 2) * Box(L, b, a)
    for k in range(int(b // a)):
        body -= Pos(0, -b / 2 + a / 2 + k * a, a / 2) * Rot(0, 90, 0) * Cylinder(a * 0.21, L + 1)
    return body


def _bearing(text: str, f: _Ifs):
    from build123d import Cylinder, Rot
    m = re.search(r"\b6(\d)(\d{1,2})\b", text)
    table = {"608": (8, 22, 7), "6000": (10, 26, 8), "6001": (12, 28, 8), "6201": (12, 32, 10),
             "6202": (15, 35, 11), "6204": (20, 47, 14), "625": (5, 16, 5), "626": (6, 19, 6)}
    d, D, B = table.get(m.group(0) if m else "", (8, 22, 7))
    along = Rot(0, 90, 0)
    return along * Cylinder(D / 2, B) - along * Cylinder(d / 2, B + 1)


# порядок важен: «каретка» раньше «рельса», опора раньше винта (HM12-SFU1605 — опора)
RULES: list[tuple[str, Callable[[str], bool], Callable]] = [
    ("опора ШВП", lambda t: bool(re.search(r"\b(BK|BF|FK|FF|EK|EF|HM)\s*\d{2}", t)) or "ОПОРА" in t, _support),
    ("каретка", lambda t: _rail_type(t)[1] and bool(re.search(r"MGN|HG[RHW]|SBR|КАРЕТК", t)), _carriage),
    ("рельс", lambda t: bool(re.search(r"MGN|HGR|SBR|РЕЛЬС", t)), _rail),
    ("ШВП", lambda t: bool(re.search(r"SFU|SFE|SFI|DFU|SFS|ШВП|ВИНТ", t)), _ballscrew),
    ("шаговый двигатель", lambda t: bool(re.search(r"NEMA|\d{2}HS\d|ШАГОВ|ДВИГАТЕЛ|МОТОР", t)), _stepper),
    ("муфта", lambda t: "МУФТ" in t or "COUPL" in t, _coupling),
    ("шпиндель", lambda t: "ШПИНДЕЛ" in t or "SPINDLE" in t or "ER11" in t or "ER16" in t, _spindle),
    ("профиль", lambda t: bool(re.search(r"ПРОФИЛ|\b(2020|2040|3030|4040|4080)\b", t)), _profile),
    ("подшипник", lambda t: "ПОДШИПН" in t or "BEARING" in t, _bearing),
]


def match(key: str | None, article: str | None, name: str | None) -> tuple[str, Callable] | None:
    text = " ".join(x for x in (article, key, name) if x).upper()
    for kind, test, make in RULES:
        if test(text):
            return kind, make
    return None


def shape_for(key: str | None, article: str | None, name: str | None,
              interfaces: dict[str, Any] | None = None):
    """Упрощённая модель покупной по артикулу/названию, None — тип не узнан."""
    hit = match(key, article, name)
    if not hit:
        return None
    text = " ".join(x for x in (article, key, name) if x).upper()
    return hit[1](text, _Ifs(interfaces or {}))
