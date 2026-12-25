"""Правки человека в CAD: деталь из Fusion, SolidWorks или КОМПАС возвращается в проект файлом STEP.

Правленый STEP кладётся рядом с кодом (parts/<номер>/edited.step) и сразу становится геометрией детали:
сборка, проверки и выпуск берут его. LLM переносит правку в part.py; как только код даёт ту же геометрию,
edited.step удаляется, и деталь снова живёт в коде. Так человек работает в привычной программе,
а параметры и связи между деталями не теряются.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from .project import Part, Project, ProjectError

STEP = "edited.step"
INFO = "edited.json"
MAX_CHUNKS = 20
MIN_CHUNK = 0.05  # мм³: мельче — шум булевых операций


def step_path(part: Part) -> Path:
    return part.path / STEP


def pending(project: Project) -> list[str]:
    """Детали, правка которых из CAD ещё не перенесена в код."""
    return [pid for pid, p in project.parts().items() if not p.vendor and step_path(p).exists()]


def files(project: Project, part: Part) -> list[str]:
    return [(part.path / n).relative_to(project.root).as_posix() for n in (STEP, INFO)]


def info(part: Part) -> dict[str, Any]:
    try:
        return json.loads((part.path / INFO).read_text("utf-8"))
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------- сравнение ----

def _near(a: list[float], b: list[float], tol: float) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


def _same_body(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Тело то же с точностью до положения."""
    scale = max((abs(x) for x in a["inertia"]), default=0.0)
    return (abs(a["volume"] - b["volume"]) <= 0.5 + 1e-6 * a["volume"]
            and abs(a["area"] - b["area"]) <= 0.5 + 1e-6 * a["area"]
            and _near(a["inertia"], b["inertia"], 1e-5 * scale))


def same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Геометрия совпала. Мягче хэша: другая CAD-программа пишет STEP с погрешностью в сотые доли мм."""
    if not (_same_body(a, b) and _near(a["center_of_mass"], b["center_of_mass"], 0.02)
            and _near(a["bbox_min"], b["bbox_min"], 0.02) and _near(a["bbox_max"], b["bbox_max"], 0.02)
            and len(a["holes"]) == len(b["holes"])):
        return False
    rest = list(b["holes"])
    for h in a["holes"]:
        hit = next((x for x in rest if abs(x["d"] - h["d"]) <= 0.02 and abs(x["depth"] - h["depth"]) <= 0.03
                    and _near(x["center"], h["center"], 0.03) and _near(x["axis"], h["axis"], 0.002)), None)
        if hit is None:
            return False
        rest.remove(hit)
    return True


def _chunks(a, b) -> list[dict[str, Any]]:
    """Куски тела a, которых нет в b: где и какого объёма."""
    from build123d import GeomType
    try:
        d = a - b
        solids = d.solids() if d is not None else []
    except Exception:  # noqa: BLE001 — булева операция не далась, остаётся сводка
        return []
    out = []
    for s in sorted(solids, key=lambda s: -s.volume):
        if s.volume < MIN_CHUNK:
            continue
        bb = s.bounding_box()
        rec = {"volume": round(s.volume, 2), "min": [round(v, 2) for v in (bb.min.X, bb.min.Y, bb.min.Z)],
               "max": [round(v, 2) for v in (bb.max.X, bb.max.Y, bb.max.Z)]}
        radii = sorted({round(f.radius, 2) for f in s.faces().filter_by(GeomType.CYLINDER) if f.radius})
        if radii:
            rec["radii"] = radii[:6]
        out.append(rec)
    return out


def difference(code, edited) -> dict[str, Any]:
    """Чем форма из CAD отличается от кода, словами и координатами детали (мм)."""
    from .geomhash import geometry_summary
    from .ops import summary_change
    out = dict(summary_change(geometry_summary(code), geometry_summary(edited)) or {})
    for key, chunks in (("material_added", _chunks(edited, code)), ("material_removed", _chunks(code, edited))):
        if chunks:
            out[key] = chunks[:MAX_CHUNKS]
            if len(chunks) > MAX_CHUNKS:
                out[key + "_more"] = len(chunks) - MAX_CHUNKS
    return out


def short(diff: dict[str, Any]) -> str:
    """Разница одной строкой — для описания версии."""
    bits = []
    for key, sign in (("holes_added", "+"), ("holes_removed", "−")):
        if diff.get(key):
            bits.append(f"отверстия {sign}{len(diff[key])}")
    if diff.get("size"):
        a, b = ("×".join(f"{x:g}" for x in s) for s in diff["size"])
        bits.append(f"габарит {a} → {b}")
    if not bits:
        bits.append("форма изменена")
    return ", ".join(bits)


def status(project: Project, part: Part) -> dict[str, Any]:
    """Что осталось перенести в код."""
    from .build import build_part
    if not step_path(part).exists():
        raise ProjectError(f"{part.id}: правок из CAD нет, деталь совпадает с кодом")
    edited = build_part(project, part, write=False)
    out: dict[str, Any] = {"part": part.id, "file": info(part).get("file")}
    try:
        code = build_part(project, part, write=False, source="code")
    except Exception as e:  # noqa: BLE001
        return {**out, "code_error": str(e), "summary": edited.summary}
    return {**out, "left": difference(code.shape, edited.shape)}


# ----------------------------------------------------------------- приём ----

def _read(path: Path):
    from build123d import import_step
    if path.suffix.lower() not in (".step", ".stp"):
        raise ProjectError(f"{path.name}: нужен файл STEP. В CAD выберите «Экспорт» или «Сохранить как» → STEP")
    try:
        shape = import_step(str(path))
        solids = shape.solids()
    except Exception as e:  # noqa: BLE001
        raise ProjectError(f"{path.name}: STEP не читается ({e})") from e
    if not solids or shape.volume <= 0:
        raise ProjectError(f"{path.name}: в файле нет твёрдого тела (только поверхности или пусто)")
    return shape


def _without_number(project: Project, part: Part, shape):
    """Убрать выгравированный номер, если правили STEP выпуска: в геометрию детали номер не входит."""
    from build123d import Box, Pos, extrude

    from .marking import DEFAULTS, LASER_VIEW_DEPTH, marking_sketch, placement_from_json, released_font, stroke_width
    rev = project.latest(part.id)
    mk = (rev.manifest.get("marking") or {}) if rev else {}
    cfg = {k: v for k, v in (part.marking or {}).items() if k != "chosen"}
    if "origin" not in mk or cfg.get("mode", "engrave") != "engrave":
        return shape, False
    try:
        pl = placement_from_json(mk, part.tech, cfg)
        laser = part.tech == "laser"
        depth = LASER_VIEW_DEPTH if laser else float(cfg.get("depth", DEFAULTS[part.tech]["depth"]))
        font = released_font(rev.manifest, part.tech, cfg)
        sk = marking_sketch(pl, font) if laser else marking_sketch(pl, font, stroke_width(part.tech, cfg))
        letters = extrude(sk, amount=-depth)

        def inside(body) -> float:
            common = shape & body
            return (common.volume if common is not None else 0.0) / body.volume
        # канавка пуста, а под ней материал — значит, это номер, а не срезанное место
        if inside(letters) > 0.05 or inside(Pos(*(pl.normal_vec * -depth)) * letters) < 0.95:
            return shape, False
        # заплатка сплошным прямоугольником чуть глубже канавок: по контуру букв остаются щели в сотые доли мм
        bb = sk.bounding_box()
        plane = pl.normal_vec
        size = [max(v, 0.0) + 0.4 for v in (bb.size.X, bb.size.Y, bb.size.Z)]
        axis = max(range(3), key=lambda i: abs((plane.X, plane.Y, plane.Z)[i]))
        size[axis] = depth + 0.05
        if abs((plane.X, plane.Y, plane.Z)[axis]) > 0.999:
            plug = Pos(*(bb.center() - plane * (size[axis] / 2))) * Box(*size)
            hollow = plug.volume - plug.volume * inside(plug)
            if abs(hollow - letters.volume) < 0.02 * letters.volume + 0.05:  # под заплаткой только номер
                return (shape + plug).clean(), True
        return (shape + letters).clean(), True
    except Exception:  # noqa: BLE001 — оставим как есть, номер будет виден в разнице
        return shape, False


def accept(project: Project, part: Part, path: Path, name: str | None = None) -> dict[str, Any]:
    """Принять правленый STEP. Пишет файлы в папку детали, версию сохраняет вызывающий."""
    from build123d import export_step

    from .build import build_part
    from .geomhash import geometry_summary
    from .ops import summary_change
    if part.vendor:
        raise ProjectError(f"{part.id} покупная: её модель — файл vendor/{part.key}/model.step")
    name = name or path.name
    shape = _read(path)
    shape, cleaned = _without_number(project, part, shape)
    new = geometry_summary(shape)
    try:
        code = build_part(project, part, write=False, source="code")
    except Exception:  # noqa: BLE001 — код сломан, а форма из CAD есть: принимаем её
        code = None
    had = step_path(part).exists()
    now = build_part(project, part, write=False) if had else code
    if now is not None and same(now.summary, new):
        return {"part": part.id, "changed": False, "note": "форма та же, что в проекте: принимать нечего"}
    if now is not None and _same_body(now.summary, new):
        shift = [round(b - a, 2) for a, b in zip(now.summary["center_of_mass"], new["center_of_mass"])]
        if any(abs(x) > 0.02 for x in shift):
            raise ProjectError(f"{name}: форма прежняя, но деталь сдвинута на {shift} мм. Экспортируйте её "
                               "без переноса, от исходного начала координат: по нему деталь стоит в сборке")
    if code is not None and same(code.summary, new):  # человек вернул форму из кода
        drop(part)
        return {"part": part.id, "changed": True, "diff": {}, "message": f"Правка в CAD: {part.id} снова как в коде",
                "paths": files(project, part)}
    if cleaned:
        export_step(shape, str(step_path(part)))
    else:
        shutil.copyfile(path, step_path(part))
    (part.path / INFO).write_text(json.dumps({"file": name}, ensure_ascii=False, indent=1) + "\n", "utf-8")
    diff = difference(code.shape, shape) if code is not None else {}  # что переносить в код
    step = summary_change(now.summary, new) if had and now is not None else diff  # что поправили сейчас
    return {"part": part.id, "changed": True, "diff": diff, "message": f"Правка в CAD: {part.id}, {short(step or {})}",
            "paths": files(project, part)}


def drop(part: Part) -> None:
    for n in (STEP, INFO):
        (part.path / n).unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    """Отдельный процесс для программы cadv: геометрия не грузится в её сервер. Ответ — JSON последней строкой."""
    ap = argparse.ArgumentParser(prog="python -m cadv.handedit")
    ap.add_argument("cmd", choices=["accept", "clean", "check"])
    ap.add_argument("root")
    ap.add_argument("part")
    ap.add_argument("file", nargs="?")
    ap.add_argument("--name")
    a = ap.parse_args(argv)
    from .build import BuildError, build_part
    from .ops import to_jsonable
    try:
        project = Project(Path(a.root))
        part = project.part(a.part)
        if a.cmd == "accept":
            res = accept(project, part, Path(a.file), a.name)
        elif a.cmd == "clean":  # для правки в CAD: деталь без выгравированного номера
            from .models import _write
            shape = build_part(project, part, write=False).shape
            shape.label = f"{part.id} {part.name}"
            _write(shape, Path(a.file), "step")
            res = {}
        else:
            res = {"summary": build_part(project, part, write=False).summary}
    except (ProjectError, BuildError) as e:
        res = {"error": str(e)}
    print(json.dumps(to_jsonable(res), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
