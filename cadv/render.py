"""Картинки детали и сборки для LLM: без видеокарты и окон, только numpy.

Ортогональные виды с рёбрами, подсветка нужных деталей, разрез плоскостью и приближение к месту.
Треугольники сетки раскладываются по строкам экрана, ближайшая точка остаётся (z-буфер).
Разрез не режет тело: точки за плоскостью отбрасываются, а видимая изнанка граней закрашивается как срез.
"""

from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass
from typing import Any

import numpy as np

from .project import Project, ProjectError

# вид: (куда смотрим, что на экране вверх, подпись осей экрана)
VIEWS: dict[str, tuple[tuple[float, float, float], tuple[float, float, float], str]] = {
    "iso": ((-1, 1, -0.8), (0, 0, 1), "изометрия спереди справа"),
    "iso_back": ((1, -1, -0.8), (0, 0, 1), "изометрия сзади слева"),
    "iso_below": ((-1, 1, 0.8), (0, 0, 1), "изометрия снизу"),
    "front": ((0, 1, 0), (0, 0, 1), "спереди: X вправо, Z вверх"),
    "back": ((0, -1, 0), (0, 0, 1), "сзади: X влево, Z вверх"),
    "right": ((-1, 0, 0), (0, 0, 1), "справа: Y вправо, Z вверх"),
    "left": ((1, 0, 0), (0, 0, 1), "слева: Y влево, Z вверх"),
    "top": ((0, 0, -1), (0, 1, 0), "сверху: X вправо, Y вверх"),
    "bottom": ((0, 0, 1), (0, 1, 0), "снизу: X влево, Y вверх"),
}
CUT = np.array([214, 69, 65], np.float32)
HOT = np.array([240, 140, 30], np.float32)
PALE = np.array([205, 209, 214], np.float32)
SS = 2  # сглаживание: рисуем крупнее и уменьшаем
CHUNK = 3_000_000


@dataclass
class Body:
    label: str
    color: np.ndarray
    tri: np.ndarray   # (n, 3, 3) мм
    face: np.ndarray  # номер грани каждого треугольника


@dataclass
class Picture:
    png: bytes
    text: str


def _mesh(shape, tol: float) -> tuple[np.ndarray, np.ndarray]:
    from .occ import occ
    BRep_Tool, TopLoc_Location = occ("BRep").BRep_Tool, occ("TopLoc").TopLoc_Location
    reverse = occ("TopAbs").TopAbs_Orientation.TopAbs_REVERSED
    shape.mesh(tol, 0.3)
    tris, ids = [], []
    for n, f in enumerate(shape.faces()):
        loc = TopLoc_Location()
        poly = BRep_Tool.Triangulation_s(f.wrapped, loc)
        if poly is None:
            continue
        tr = loc.Transformation()
        pts = np.array([(p.X(), p.Y(), p.Z()) for p in
                        (poly.Node(i).Transformed(tr) for i in range(1, poly.NbNodes() + 1))])
        idx = np.array([(t.Value(1), t.Value(2), t.Value(3)) for t in (poly.Triangle(k) for k in range(1, poly.NbTriangles() + 1))]) - 1
        if f.wrapped.Orientation() == reverse:
            idx = idx[:, [0, 2, 1]]
        tris.append(pts[idx])
        ids.append(np.full(len(idx), n))
    if not tris:
        return np.zeros((0, 3, 3)), np.zeros(0, int)
    return np.concatenate(tris), np.concatenate(ids)


def _instances(shape, code: str) -> list[tuple[str, Any, Any]]:
    """Детали дерева сборки. Внутрь детали не спускаемся: у STEP продавца свои узлы и имена."""
    kids = list(getattr(shape, "children", ()) or ())
    if not kids or (shape.label or "").startswith(code + "-"):
        color = shape.color or next((k.color for k in kids if k.color), None)
        return [(shape.label or "", color, shape)]
    return [x for k in kids for x in _instances(k, code)]


def bodies(shapes: list[tuple[str, Any, Any]]) -> list[Body]:
    """(название, цвет build123d или None, форма) → сетки; точность по размеру всей сцены."""
    boxes = [s.bounding_box() for _, _, s in shapes]
    size = max((b.diagonal for b in boxes), default=1.0)
    out = []
    for (label, color, s), bb in zip(shapes, boxes):
        tri, face = _mesh(s, max(0.01, min(size / 1500, bb.diagonal / 60)))
        rgb = np.array(tuple(color)[:3], np.float32) * 255 if color is not None else np.array([120, 160, 200], np.float32)
        if len(tri):
            out.append(Body(label, rgb, tri, face))
    return out


def scene(project: Project, target: str) -> list[tuple[str, Any, Any]]:
    """Деталь (FRZ-Z-01, FRZ-Z-01@r2, HM12) или сборка с крепежом."""
    from .build import DisplayCache, assembly_compound, part_color
    from .naming import Rev
    if target in project.assemblies():
        return _instances(assembly_compound(project, target), project.code)
    ref, _, rev = target.partition("@")
    part = project.part(ref)
    shape, name = DisplayCache(project).get(part.id, Rev.parse(rev) if rev else None)
    if shape is None:
        raise ProjectError(f"{part.id}: нет геометрии")
    return [(name, part_color(part, project), shape)]


def _camera(view: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    look, up, _ = VIEWS[view]
    f = np.array(look, float) / np.linalg.norm(look)
    r = np.cross(f, up)
    r /= np.linalg.norm(r)
    return r, np.cross(r, f), f


def _fragments(p: np.ndarray, w: int, h: int):
    """Точки экрана, покрытые треугольниками p (n, 3, [x, y, глубина]) → порциями (номер, x, y, глубина)."""
    y0 = np.clip(np.ceil(p[:, :, 1].min(1) - 0.5), 0, h).astype(int)
    y1 = np.clip(np.floor(p[:, :, 1].max(1) - 0.5), -1, h - 1).astype(int)
    rows = np.maximum(y1 - y0 + 1, 0)
    start = 0
    ends = np.cumsum(rows)
    while start < len(p):
        base = ends[start - 1] if start else 0
        stop = max(start + 1, int(np.searchsorted(ends, base + CHUNK // 40, "right")))
        n = rows[start:stop]
        t = np.repeat(np.arange(start, stop), n)
        y = y0[t] + np.arange(len(t)) - np.repeat(np.cumsum(n) - n, n)
        start = stop
        if not len(t):
            continue
        q, yc = p[t], y + 0.5
        lo, hi = np.full(len(t), np.inf), np.full(len(t), -np.inf)
        for a, b in ((0, 1), (1, 2), (2, 0)):
            ya, yb = q[:, a, 1], q[:, b, 1]
            ok = (np.minimum(ya, yb) <= yc) & (np.maximum(ya, yb) >= yc) & (ya != yb)
            k = np.where(ok, (yc - ya) / np.where(ya == yb, 1, yb - ya), 0)
            x = q[:, a, 0] + k * (q[:, b, 0] - q[:, a, 0])
            lo, hi = np.where(ok, np.minimum(lo, x), lo), np.where(ok, np.maximum(hi, x), hi)
        good = np.isfinite(lo)
        x0 = np.clip(np.ceil(np.where(good, lo, 0) - 0.5), 0, w).astype(int)
        x1 = np.clip(np.floor(np.where(good, hi, -1) - 0.5), -1, w - 1).astype(int)
        m = np.maximum(x1 - x0 + 1, 0)
        s = np.repeat(np.arange(len(t)), m)
        x = x0[s] + np.arange(len(s)) - np.repeat(np.cumsum(m) - m, m)
        tt, yy = t[s], y[s]
        # глубина — линейная функция экрана в плоскости треугольника
        a, b, c = p[tt, 0], p[tt, 1], p[tt, 2]
        ux, uy, uz = (b - a).T
        vx, vy, vz = (c - a).T
        det = ux * vy - uy * vx
        det = np.where(np.abs(det) < 1e-12, np.inf, det)
        dx, dy = x + 0.5 - a[:, 0], yy + 0.5 - a[:, 1]
        z = a[:, 2] + ((dx * vy - dy * vx) * uz + (ux * dy - uy * dx) * vz) / det
        yield tt, x, yy, z


def draw(items: list[Body], view: str, size: tuple[int, int], section: tuple[int, float] | None = None,
         frame: tuple[np.ndarray, float] | None = None, tint: list[np.ndarray] | None = None):
    """Один вид → (картинка uint8, мм на точку). frame — центр и радиус показа, иначе всё целиком."""
    w, h = size[0] * SS, size[1] * SS
    r, u, f = _camera(view)
    tri = np.concatenate([b.tri for b in items])
    body = np.repeat(np.arange(len(items)), [len(b.tri) for b in items])
    face = np.concatenate([b.face for b in items])
    if frame:
        c, half = frame
        cx, cy, scale = c @ r, c @ u, 2 * half / min(w, h)
    else:
        X, Y = tri @ r, tri @ u
        cx, cy = (X.min() + X.max()) / 2, (Y.min() + Y.max()) / 2
        scale = max((X.max() - X.min()) / (w * 0.88), (Y.max() - Y.min()) / (h * 0.86), 1e-6)
    p = np.stack([(tri @ r - cx) / scale + w / 2, h / 2 - (tri @ u - cy) / scale, tri @ f], -1)
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
    back = normal @ f > 1e-6
    depth = np.full(w * h, np.inf)
    owner = np.full(w * h, -1)
    cut = None
    if section:
        axis, at = section
        keep = 1.0 if f[axis] >= 0 else -1.0  # убираем половину, которая ближе к зрителю
        cut = (r[axis], u[axis], f[axis], at, keep)
    for t, x, y, z in _fragments(p, w, h):
        if cut:
            pos = cut[0] * ((x + 0.5 - w / 2) * scale + cx) + cut[1] * ((h / 2 - y - 0.5) * scale + cy) + cut[2] * z
            ok = (pos - cut[3]) * cut[4] >= 0
            t, x, y, z = t[ok], x[ok], y[ok], z[ok]
        px = y * w + x
        near = z < depth[px]
        t, px, z = t[near], px[near], z[near]
        order = np.argsort(-z, kind="stable")  # при повторах остаётся последняя запись — ближайшая
        depth[px[order]] = z[order]
        owner[px[order]] = t[order]
    hit = owner >= 0
    img = np.full((w * h, 3), 255, np.float32)
    o = owner[hit]
    light = np.abs(normal[o] @ (-f * 0.75 + u * 0.45 + r * 0.25))
    colors = np.stack(tint or [b.color for b in items])
    shade = colors[body[o]] * (0.45 + 0.55 * np.clip(light, 0, 1))[:, None] + 18
    inside = back[o] & bool(section)
    shade[inside] = CUT * 0.75 + colors[body[o]][inside] * 0.25
    img[hit] = np.clip(shade, 0, 255)
    # рёбра: рядом другая грань, другая деталь или пустота
    key = np.full(w * h, -1, np.int64)
    key[hit] = body[o].astype(np.int64) * 1_000_003 + np.where(inside, -7, face[o])
    key, img = key.reshape(h, w), img.reshape(h, w, 3)
    edge = np.zeros((h, w), bool)
    edge[:, 1:] |= key[:, 1:] != key[:, :-1]
    edge[1:] |= key[1:] != key[:-1]
    img[edge] = 35
    img = img.reshape(size[1], SS, size[0], SS, 3).mean((1, 3))
    return img.astype(np.uint8), scale * SS


def _match(label: str, refs: list[str], project: Project) -> bool:
    names = []
    for r in refs:
        names.append(r)
        try:
            names.append(project.part(r).id)
        except ProjectError:
            pass
    return any(n.lower() in label.lower() for n in names)


def _section(text: str) -> tuple[int, float]:
    m = re.fullmatch(r"\s*([xyzXYZ])\s*=\s*(-?\d+(?:[.,]\d+)?)\s*", text)
    if not m:
        raise ProjectError(f"Разрез {text!r}: ожидалось, например, «x=12.5»")
    return "xyz".index(m[1].lower()), float(m[2].replace(",", "."))


def _nice(mm: float) -> float:
    k = 10 ** math.floor(math.log10(mm))
    return next(m * k for m in (5, 2, 1) if m * k <= mm)


def picture(project: Project, target: str, views: list[str] | None = None, highlight: list[str] | None = None,
            only: list[str] | None = None, hide: list[str] | None = None, section: str | None = None,
            center: list[float] | None = None, radius: float | None = None) -> Picture:
    """Лист с видами (по умолчанию четыре) и подписью, что на нём."""
    from PIL import Image, ImageDraw, ImageFont
    views = views or (["iso", "front", "top", "right"] if not center else ["iso", "front"])
    bad = [v for v in views if v not in VIEWS]
    if bad or len(views) > 6:
        raise ProjectError(f"Виды: {', '.join(VIEWS)}; не больше шести" + (f" (нет {', '.join(bad)})" if bad else ""))
    if center is not None and len(center) != 3:
        raise ProjectError("center — точка [x, y, z] в мм")
    shapes = scene(project, target)
    every = sorted({s[0] for s in shapes})
    for refs in (highlight, only, hide):
        lost = [r for r in refs or [] if not any(_match(x, [r], project) for x in every)]
        if lost:
            raise ProjectError(f"Нет на картинке: {', '.join(lost)}. Есть: {'; '.join(every)}")
    if only:
        shapes = [s for s in shapes if _match(s[0], only, project)]
    if hide:
        shapes = [s for s in shapes if not _match(s[0], hide, project)]
    items = bodies(shapes)
    if not items:
        raise ProjectError("Показывать нечего: всё скрыто или нет геометрии")
    tint = [HOT if _match(b.label, highlight, project) else PALE for b in items] if highlight else None
    frame = (np.array(center, float), float(radius or 40)) if center is not None else None
    cell = {1: (1100, 820), 2: (780, 700)}.get(len(views), (720, 540))
    cols = 1 if len(views) == 1 else 2 if len(views) <= 4 else 3
    rows = -(-len(views) // cols)
    sheet = Image.new("RGB", (cell[0] * cols, cell[1] * rows), "white")
    pen = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(17)
    for i, v in enumerate(views):
        img, mm = draw(items, v, cell, _section(section) if section else None, frame, tint)
        x, y = (i % cols) * cell[0], (i // cols) * cell[1]
        sheet.paste(Image.fromarray(img), (x, y))
        pen.rectangle((x, y, x + cell[0] - 1, y + cell[1] - 1), outline="#c8ccd2")
        bar = _nice(mm * cell[0] / 5)
        yb = y + cell[1] - 16
        pen.line((x + 14, yb, x + 14 + bar / mm, yb), fill="black", width=3)
        # шрифт Pillow без кириллицы: на картинке латиница, расшифровка — в тексте
        pen.text((x + 20 + bar / mm, yb - 11), f"{bar:g} mm", fill="black", font=font)
        pen.text((x + 12, y + 8), v, fill="black", font=font)
    buf = io.BytesIO()
    sheet.save(buf, "PNG")
    note = [f"{target}. Виды: " + "; ".join(f"{v} — {VIEWS[v][2]}" for v in views)]
    if section:
        note.append(f"Разрез {section}: ближняя половина убрана, срез красный")
    if highlight:
        note.append("Оранжевым: " + ", ".join(b.label for b in items if _match(b.label, highlight, project)))
    names = sorted({b.label for b in items})
    if len(names) > 1:
        note.append("Показаны: " + "; ".join(names))
    return Picture(buf.getvalue(), "\n".join(note))
