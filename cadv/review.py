"""Замеры, сводка сборки и чек-лист конструктора: то, что LLM плохо видит в коде и координатах.

Проверки здесь — советы: они не мешают выпуску, но показывают места, которые конструктор заметил бы сразу.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from build123d import GeomType, Vector

from .build import BuildError, GeometryCache, build_part, load_assembly
from .fasteners import HEADS
from .joints import Placed, _slots, bores, place, solve_all
from .project import Part, Project, ProjectError

TOUCH = 0.05     # мм: детали касаются
APART = 2.0      # мм: дальше — деталь ни с чем не связана (каретка на рельсе ходит с зазором)
MAX_LINES = 60
# короткое плечо шестигранного ключа ISO 2936, мм: столько места нужно над головкой
KEY_ARM = {1.5: 14, 2.0: 16, 2.5: 18, 3.0: 20, 4.0: 25, 5.0: 28, 6.0: 32, 8.0: 36, 10.0: 40}
MIN_WALL = {"laser": 1.0, "mill": 1.0, "print": 1.2}

QUESTIONS = {
    "part": [
        "Размеры соседних и покупных деталей взяты через iface(), а не вписаны числом?",
        "Деталь можно поставить и снять: есть место для рук, ключа и самого винта?",
        "Нагрузка идёт через тело детали, а не через тонкую перемычку или резьбу в тонкой стенке?",
        "Понятно, от какой поверхности деталь базируется, и не нужен ли упор или штифт?",
    ],
    "laser": ["Вся форма получается резкой листа насквозь, без карманов и фасок?"],
    "mill": ["Всё обрабатывается за одну-две установки, фреза достаёт до дна карманов?"],
    "print": ["Есть сторона, на которой деталь печатается без лишних поддержек, и слои не поперёк нагрузки?"],
    "assembly": [
        "Каждая деталь закреплена, и ни одна не висит в воздухе?",
        "Подвижные узлы ходят на весь ход и ни во что не упираются, провода и ремни не задеты?",
        "Есть порядок сборки, при котором до каждого винта можно добраться?",
        "Всё, что изнашивается или регулируется, снимается без полной разборки?",
    ],
}


def _v(p) -> list[float]:
    return [round(p.X, 2) + 0.0, round(p.Y, 2) + 0.0, round(p.Z, 2) + 0.0]


def _shape(project: Project, ref: str):
    part = project.part(ref)
    shape = build_part(project, part, write=False).shape
    if shape is None:
        raise ProjectError(f"{part.id}: нет геометрии")
    return part, shape


# --------------------------------------------------------------- замеры ----

def dims(project: Project, ref: str) -> dict[str, Any]:
    """Размеры детали: габарит, уровни плоскостей по осям, отверстия и расстояния между ними."""
    part, shape = _shape(project, ref)
    bb = shape.bounding_box()
    levels: dict[str, Counter] = {"X": Counter(), "Y": Counter(), "Z": Counter()}
    for f in shape.faces().filter_by(GeomType.PLANE):
        n, c = f.normal_at(), f.center()
        for ax in levels:
            if abs(abs(getattr(n, ax)) - 1) < 1e-6:
                levels[ax][round(getattr(c, ax), 2) + 0.0] += 1
    groups: dict[tuple, list] = {}
    for b in bores(shape, 0.5, 1e4):
        u = (b.b - b.a).normalized()
        key = (b.d, tuple(round(x, 3) + 0.0 for x in u), round((b.b - b.a).length, 2))
        groups.setdefault(key, []).append((b.a + b.b) * 0.5)
    holes = []
    for (d, axis, depth), pts in sorted(groups.items()):
        rec: dict[str, Any] = {"d": round(d, 2), "depth": depth, "axis": list(axis), "count": len(pts),
                               "centers": [_v(p) for p in pts[:12]]}
        gaps = sorted({round((p - q).length, 2) for i, p in enumerate(pts) for q in pts[i + 1:]})
        if gaps:
            rec["between_centers"] = gaps[:8]
        holes.append(rec)
    return {"part": part.id, "size": _v(bb.size), "min": _v(bb.min), "max": _v(bb.max),
            "flat_faces_at": {k: sorted(v)[:40] for k, v in levels.items() if v}, "holes": holes[:30]}


def _flat(project: Project, key: str, cache: GeometryCache, seen: tuple[str, ...] = ()) -> list[Placed]:
    """Экземпляры сборки и вложенных сборок; деталь, показанная в двух узлах, — один раз."""
    if key in seen:
        raise ProjectError(f"Циклическое включение сборок: {' → '.join(seen + (key,))}")
    la = load_assembly(project, key)
    out = place(project, la, cache)
    for sub, _n in la.assembly.subassemblies:
        out += _flat(project, sub, cache, seen + (key,))
    if seen:
        return out
    uniq: dict[tuple, Placed] = {}
    for p in out:
        uniq.setdefault((p.part_id, *(round(x, 1) for x in p.bb.center())), p)
    return list(uniq.values())


def gap(project: Project, assembly: str, a: str, b: str) -> dict[str, Any]:
    """Зазор между двумя деталями сборки в каждом крайнем положении ходов: где он наименьший."""
    la = load_assembly(project, assembly)
    cache = GeometryCache(project)

    def pick(ref: str, placed: list[Placed]) -> list[Placed]:
        try:
            pid = project.part(ref).id
        except ProjectError:
            pid = None
        found = [p for p in placed if p.name == ref or p.part_id == pid]
        if not found:
            raise ProjectError(f"В сборке нет «{ref}»; есть: {', '.join(sorted({p.name for p in placed}))}")
        return found
    out = []
    for travel in la.assembly.travel_corners():
        placed = place(project, la, cache, travel) if la.assembly.travels else _flat(project, assembly, cache)
        best = None
        for x in pick(a, placed):
            for y in pick(b, placed):
                if x is y:
                    continue
                d, p, q = x.shape.distance_to_with_closest_points(y.shape)
                if best is None or d < best[0]:
                    best = (d, p, q, x, y)
        if best is None:
            raise ProjectError("Это одна и та же деталь; для её размеров есть dims")
        d, p, q, x, y = best
        rec = {"travel": travel, "gap": round(d, 3), "from": _v(p), "to": _v(q), "parts": [x.name, y.name]}
        if d <= 1e-6:
            common = x.shape & y.shape
            vol = common.volume if common is not None else 0.0
            rec["overlap_mm3"] = round(vol, 2)
            rec["note"] = "детали пересекаются" if vol > 0.01 else "касаются"
        out.append(rec)
    return {"assembly": assembly, "positions": out}


# --------------------------------------------------------------- сборка ----

def _near(placed: list[Placed]) -> list[tuple[int, int, float]]:
    """Пары деталей ближе APART и зазор между ними."""
    pairs = []
    for i, x in enumerate(placed):
        for j in range(i + 1, len(placed)):
            y = placed[j]
            if any(getattr(x.bb.min, k) > getattr(y.bb.max, k) + APART or getattr(y.bb.min, k) > getattr(x.bb.max, k) + APART
                   for k in "XYZ"):
                continue
            d = x.shape.distance_to(y.shape)
            if d <= APART:
                pairs.append((i, j, d))
    return pairs


def _groups(n: int, pairs: list[tuple[int, int, float]]) -> list[list[int]]:
    root = list(range(n))

    def find(i: int) -> int:
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i
    for i, j, _d in pairs:
        root[find(i)] = find(j)
    out: dict[int, list[int]] = {}
    for i in range(n):
        out.setdefault(find(i), []).append(i)
    return sorted(out.values(), key=len, reverse=True)


def _joints(project: Project, key: str, cache: GeometryCache):
    """Соединения сборки и вложенных сборок: (LoadedAssembly, размещение, результаты)."""
    la = load_assembly(project, key)
    placed = place(project, la, cache)
    yield la, placed, solve_all(project, la, cache, placed=placed)
    for sub, _n in la.assembly.subassemblies:
        yield from _joints(project, sub, cache)


def overview(project: Project, key: str) -> dict[str, Any]:
    """Сборка в нескольких строках: где что стоит, что с чем соприкасается и чем скреплено."""
    cache = GeometryCache(project)
    la = load_assembly(project, key)
    placed = _flat(project, key, cache)
    names = _unique(placed)
    pairs = _near(placed)
    near: dict[int, list[str]] = {}
    for i, j, d in pairs:
        note = "" if d <= TOUCH else f" (зазор {d:.2f})"
        near.setdefault(i, []).append(names[j] + note)
        near.setdefault(j, []).append(names[i] + note)
    parts = [{"name": names[i], "part": p.part_id, "title": project.part(p.part_id).name, "center": _v(p.bb.center()),
              "size": _v(p.bb.size), "touches": near.get(i, [])} for i, p in enumerate(placed)]
    joints = []
    for _la, _p, res in _joints(project, key, cache):
        for r in res:
            kinds = Counter(s.screw.label for s in r.screws)
            bad = sum(lv == "error" for lv, _ in r.issues)
            joints.append(f"{' → '.join(r.bolt.refs)}: " + ", ".join(f"{n}× {k}" for k, n in kinds.items())
                          + (f" (ошибок: {bad})" if bad else ""))
    groups = _groups(len(placed), pairs)
    out: dict[str, Any] = {"assembly": key, "name": la.assembly.name, "travels": la.assembly.travels,
                           "includes": [s for s, _ in la.assembly.subassemblies], "parts": parts[:MAX_LINES],
                           "joints": joints}
    if len(parts) > MAX_LINES:
        out["parts_more"] = len(parts) - MAX_LINES
    if len(groups) > 1:
        out["separate_groups"] = [[names[i] for i in g] for g in groups]
    return out


def _unique(placed: list[Placed]) -> list[str]:
    total, n = Counter(p.name for p in placed), Counter()
    out = []
    for p in placed:
        n[p.name] += 1
        out.append(f"{p.name} #{n[p.name]}" if total[p.name] > 1 else p.name)
    return out


# ------------------------------------------------------------- чек-лист ----

def _thin_walls(body: Placed, limit: float) -> list[str]:
    """Перемычка между отверстием и краем (или соседним отверстием) тоньше limit."""
    out: Counter = Counter()
    for b in body.bores:
        u = (b.b - b.a).normalized()
        side = u.cross(Vector(1, 0, 0) if abs(u.X) < 0.9 else Vector(0, 1, 0)).normalized()
        other = u.cross(side)
        mid = (b.a + b.b) * 0.5
        for k in range(24):
            t = 2 * math.pi * k / 24
            ray = side * math.cos(t) + other * math.sin(t)
            if not body.has(mid + ray * (b.d / 2 + 0.05)):
                continue  # отверстие здесь открыто в паз или другое отверстие
            if any(not body.has(mid + ray * (b.d / 2 + limit * f)) for f in (0.35, 0.7, 0.98)):
                out[b.d, tuple(_v(mid))] += 1
                break
    return [f"у отверстия Ø{d:g} в {list(c)} стенка тоньше {limit:g} мм" for d, c in out]


def _sharp_corners(shape, body: Placed) -> int:
    """Острые внутренние углы карманов и окон: фреза оставит там радиус."""
    n = 0
    for f in shape.faces().filter_by(GeomType.PLANE):
        normal = f.normal_at()
        for w in f.inner_wires():
            edges = w.edges()
            ends: dict[tuple, list] = {}
            for e in edges:
                if e.geom_type == GeomType.LINE:
                    p, q = e.position_at(0), e.position_at(1)
                    ends.setdefault(tuple(_v(p)), []).append((q - p).normalized())
                    ends.setdefault(tuple(_v(q)), []).append((p - q).normalized())
            for c, dirs in ends.items():
                if len(dirs) != 2 or abs(dirs[0].dot(dirs[1])) > 0.999:
                    continue
                inner = Vector(*c) + (dirs[0] + dirs[1]).normalized() * 0.2
                if f.is_inside(inner):  # угол обращён наружу окна
                    continue
                if not body.has(inner - normal * 0.2) and not body.has(inner + normal * 0.2):
                    n += 1
    return n


def part_findings(project: Project, part: Part, shape) -> list[str]:
    """Что в детали не понравится технологу."""
    out = []
    solids = shape.solids()
    if len(solids) != 1:
        vols = ", ".join(f"{s.volume:.0f}" for s in sorted(solids, key=lambda s: -s.volume)[:4])
        out.append(f"деталь распалась на {len(solids)} тела (объёмы {vols} мм³): части не соединены")
    if not shape.is_valid:
        out.append("геометрия с ошибками (OCCT is_valid): проверьте булевы операции и скругления")
    body = Placed(part.id, part.id, True, shape, bores(shape))
    size = sorted((body.bb.size.X, body.bb.size.Y, body.bb.size.Z))
    if part.tech == "laser":
        t = part.thickness
        if t and abs(size[0] - t) > 0.05:
            out.append(f"толщина в модели {size[0]:.2f} мм, а в part.yaml {t:g} мм")
        small = sorted({b.d for b in body.bores if b.d < size[0] - 1e-6})
        if small:
            out.append(f"отверстия Ø{', Ø'.join(f'{d:g}' for d in small)} меньше толщины листа {size[0]:g} мм: "
                       "лазер их не прожжёт ровно, сверлите")
    wall = max(MIN_WALL.get(part.tech, 1.0), min(size[0] / 2, 3.0) if part.tech == "laser" else 0)
    walls = _thin_walls(body, wall)
    out += walls[:6] + ([f"и ещё {len(walls) - 6} таких отверстий"] if len(walls) > 6 else [])
    if part.tech == "mill":
        deep = sorted({(b.d, round((b.b - b.a).length, 1)) for b in body.bores if (b.b - b.a).length > 10 * b.d})
        out += [f"отверстие Ø{d:g} глубиной {h:g} мм глубже 10 диаметров: обычным сверлом не взять" for d, h in deep]
        n = _sharp_corners(shape, body)
        if n:
            out.append(f"острых внутренних углов: {n}. Фреза оставит радиус, скруглите угол или сделайте подрез")
    if not part.material:
        out.append("материал не указан (part.yaml: material)")
    return out


def _key_access(project: Project, key: str, cache: GeometryCache) -> list[str]:
    """Есть ли над головкой место для шестигранного ключа хотя бы в одном крайнем положении ходов."""
    la = load_assembly(project, key)
    if not la.assembly.bolts:
        return []
    blocked: dict[tuple[int, int], str | None] = {}
    titles: dict[int, tuple[str, int]] = {}
    for travel in la.assembly.travel_corners():
        placed = place(project, la, cache, travel)
        for n, r in enumerate(solve_all(project, la, cache, travel, placed)):
            _a, head, hexkey = HEADS[r.bolt.head][2][r.bolt.d]
            if not hexkey or any(lv == "error" for lv, _ in r.issues):
                continue  # сначала исправляют само соединение
            titles[n] = (r.bolt.title, len(r.screws))
            for i, s in enumerate(r.screws):
                up = s.direction * -1
                who = next((p.name for p in placed if p.crossed(s.seat, up, head + 0.3, head + KEY_ARM[hexkey])), None)
                if who is None or (n, i) not in blocked:
                    blocked[n, i] = who
                elif blocked[n, i] is not None:
                    blocked[n, i] = who
    count = Counter((n, who) for (n, _i), who in blocked.items() if who)
    return [f"к винтам {titles[n][0]} не подлезть ключом: мешает «{who}» — {k} из {titles[n][1]}"
            for (n, who), k in count.items()]


def review(project: Project, target: str) -> dict[str, Any]:
    """Чек-лист конструктора: найденное программой и вопросы, на которые нужно ответить самому."""
    if target not in project.assemblies():
        part, shape = _shape(project, target)
        if part.vendor:
            raise ProjectError(f"{part.id} покупная: проверять нечего")
        return {"part": part.id, "findings": part_findings(project, part, shape),
                "ask_yourself": QUESTIONS["part"] + QUESTIONS.get(part.tech, [])}
    from .ops import check_assembly
    cache = GeometryCache(project)
    seen: list[str] = []

    def keys(k: str) -> None:
        if k not in seen:
            seen.append(k)
            for sub, _n in load_assembly(project, k).assembly.subassemblies:
                keys(sub)
    keys(target)
    found: list[str] = []
    for k in seen:
        found += [f"{'ошибка' if i.level == 'error' else 'внимание'}: {i.message}"
                  for i in check_assembly(project, k, cache, write_snapshot=False)]
        try:
            found += [f"внимание: {t}" for t in _key_access(project, k, cache)]
        except BuildError as e:
            found.append(f"ошибка: {e}")
    placed = _flat(project, target, cache)
    names = _unique(placed)
    groups = _groups(len(placed), _near(placed))
    if len(groups) > 1:
        found += ["внимание: ни с чем не соприкасается: " + ", ".join(names[i] for i in g) for g in groups[1:]]
    fixed = {p.part_id for _la, own, res in _joints(project, target, cache) for r in res
             for slot in _slots(r.bolt, own, project) for p in slot}
    loose = sorted({p.part_id for p in placed if p.own and p.part_id not in fixed})
    if loose:
        found.append("внимание: своих деталей нет ни в одном соединении bolt(): " + ", ".join(loose))
    return {"assembly": target, "findings": list(dict.fromkeys(found)), "ask_yourself": QUESTIONS["assembly"]}
