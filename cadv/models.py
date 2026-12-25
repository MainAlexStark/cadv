"""Модели проекта: что можно открыть в CAD, и выгрузка любой версии в STEP/STL/GLB.

Модель — то, что человек открывает в Fusion, SolidWorks, КОМПАС и т. п.:

* в проекте cadv (project.yaml): детали parts/<номер>, покупные vendor/<ключ>, сборки assemblies/*.py;
* в любом проекте: скрипты build123d (*.py с import build123d) и готовые CAD-файлы
  (STEP, STL, IGES, а также родные файлы Fusion/SolidWorks/КОМПАС — их просто открывают);
* список можно задать явно: cadv.yaml → models: [{file: x.py, name: "…"}].

Поиск моделей (discover) не требует build123d — его делает и сервер. Геометрию строит
export(), обычно в отдельном процессе:  python -m cadv.models export ПАПКА ВЫХОД [--only ID]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import time
import traceback
from pathlib import Path
from typing import Any

import yaml

PREVIEW_EXT = {".step", ".stp", ".iges", ".igs", ".brep", ".stl"}
NATIVE_EXT = {
    ".f3d": "Fusion", ".f3z": "Fusion", ".sldprt": "SolidWorks", ".sldasm": "SolidWorks", ".slddrw": "SolidWorks",
    ".ipt": "Inventor", ".iam": "Inventor", ".idw": "Inventor", ".m3d": "КОМПАС-3D", ".a3d": "КОМПАС-3D",
    ".cdw": "КОМПАС-3D", ".frw": "КОМПАС-3D", ".fcstd": "FreeCAD", ".3dm": "Rhino", ".x_t": "Parasolid",
    ".x_b": "Parasolid", ".par": "Solid Edge", ".psm": "Solid Edge", ".asm": "Solid Edge", ".catpart": "CATIA",
    ".catproduct": "CATIA", ".prt": "Creo/NX", ".skp": "SketchUp", ".3mf": "3MF", ".obj": "OBJ",
    ".dxf": "DXF", ".dwg": "DWG", ".shapr": "Shapr3D",
}
SKIP_DIRS = {".git", ".cadv", "build", "releases", "__pycache__", "node_modules", ".venv", "venv", "_archive",
             "tools", "site", ".idea", ".vscode"}
FORMATS = ("step", "glb")  # STL, IGES, BREP — по запросу
ALL_FORMATS = ("step", "stl", "glb", "iges", "brep")


def source_key(root: Path, model: dict[str, Any], files: list[str] | None = None) -> str:
    """Ключ исходников модели: одинаковые исходники — та же выгрузка, без пересборки."""
    files = files if files is not None else [p.relative_to(root).as_posix() for p in _walk_all(root)]
    deps = model.get("deps", [])
    h = hashlib.sha1(model["id"].encode())
    for rel in sorted(files):
        if any(d == "*" or rel == d or (d.endswith("/") and rel.startswith(d)) for d in deps):
            h.update(rel.encode() + b"\0")
            h.update(hashlib.sha1((root / rel).read_bytes()).digest())
    return safe_id(model["id"])[:40] + "-" + h.hexdigest()[:16]


def _walk_all(root: Path):
    for p in sorted(Path(root).rglob("*")):
        if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts and "build" not in p.relative_to(root).parts[:1]:
            yield p


def safe_id(model_id: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", model_id).strip("_")
    return s[:80] + "-" + hashlib.sha1(model_id.encode()).hexdigest()[:6]


def _yaml(path: Path) -> dict[str, Any]:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}


# ------------------------------------------------------------ discovery ----

def discover(root: Path) -> list[dict[str, Any]]:
    """Модели в папке проекта (без построения геометрии)."""
    root = Path(root)
    models: list[dict[str, Any]] = []
    cfg = _yaml(root / "cadv.yaml")
    proj = _yaml(root / "project.yaml")
    explicit = (cfg.get("models") or proj.get("models") or [])
    is_cadv = bool(proj.get("code"))
    if is_cadv:
        models += _discover_cadv(root, proj)
    for m in explicit:
        f = m.get("file") if isinstance(m, dict) else str(m)
        if not f:
            continue
        p = root / f
        if not p.exists():
            continue
        kind = "script" if p.suffix == ".py" else "file"
        models.append({"id": f"{kind}:{f}", "name": (m.get("name") if isinstance(m, dict) else None) or p.stem,
                       "kind": kind, "source": f, "deps": [f], "group": "Модели"})
    seen = {m["source"] for m in models}
    for p in _walk(root):
        rel = p.relative_to(root).as_posix()
        if rel in seen:
            continue
        ext = p.suffix.lower()
        if is_cadv and (rel.startswith("parts/") or rel.startswith("vendor/") or rel.startswith("assemblies/")):
            continue
        if ext == ".py" and not is_cadv and not explicit:
            try:
                head = p.read_text(encoding="utf-8", errors="replace")[:20000]
            except OSError:
                continue
            if re.search(r"^\s*(from|import)\s+build123d", head, re.M):
                folder = rel.rsplit("/", 1)[0] + "/" if "/" in rel else ""
                models.append({"id": f"script:{rel}", "name": p.stem, "kind": "script", "source": rel,
                               "deps": [folder or "*"], "group": "Скрипты build123d"})
        elif ext in PREVIEW_EXT or ext in NATIVE_EXT:
            native = ext not in PREVIEW_EXT
            models.append({"id": f"file:{rel}", "name": p.name, "kind": "file", "source": rel, "deps": [rel],
                           "group": "Файлы CAD", "native": native,
                           "app": NATIVE_EXT.get(ext), "ext": ext[1:]})
    return models


def _walk(root: Path):
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for e in entries:
            if e.is_dir():
                if e.name in SKIP_DIRS or e.name.startswith("."):
                    continue
                stack.append(e)
            elif e.is_file():
                yield e


def _discover_cadv(root: Path, proj: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = proj.get("nodes") or {}
    res = []
    asm_dir = root / "assemblies"
    if asm_dir.is_dir():
        for p in sorted(asm_dir.glob("*.py")):
            if p.name.startswith("_"):
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"Assembly\(\s*['\"]([^'\"]+)", text)
            res.append({"id": f"asm:{p.stem}", "name": m.group(1) if m else p.stem, "kind": "assembly",
                        "source": f"assemblies/{p.name}", "deps": ["assemblies/", "parts/", "vendor/", "releases/", "project.yaml"],
                        "group": "Сборки", "key": p.stem})
    parts_dir = root / "parts"
    if parts_dir.is_dir():
        for d in sorted(parts_dir.iterdir()):
            if not d.is_dir() or not (d / "part.py").exists():
                continue
            meta = _yaml(d / "part.yaml")
            node = d.name.split("-")[1] if d.name.count("-") >= 2 else ""
            res.append({"id": d.name, "name": meta.get("name") or d.name, "kind": "part", "number": d.name,
                        "source": f"parts/{d.name}/part.py", "deps": [f"parts/{d.name}/", f"releases/{d.name}/", "project.yaml", "vendor/"],
                        "group": nodes.get(node) or "Детали", "node": node, "tech": meta.get("tech"),
                        "material": meta.get("material"),
                        **({"cad_edit": True} if (d / "edited.step").exists() else {})})
    vend = root / "vendor"
    if vend.is_dir():
        for d in sorted(vend.iterdir()):
            meta = _yaml(d / "interface.yaml")
            if not d.is_dir() or not meta:
                continue
            number = meta.get("number") or d.name
            node = number.split("-")[1] if number.count("-") >= 2 else ""
            res.append({"id": number, "name": meta.get("name") or d.name, "kind": "vendor", "number": number,
                        "source": f"vendor/{d.name}/", "deps": [f"vendor/{d.name}/"], "group": "Покупные",
                        "key": d.name, "article": meta.get("article"), "node": node})
    order = {"assembly": 0, "part": 1, "vendor": 2}
    res.sort(key=lambda m: (order[m["kind"]], m["id"]))
    return res


def affected(models: list[dict[str, Any]], changed_paths: list[str]) -> list[str]:
    """Какие модели затронуты изменёнными файлами (по исходникам, без построения)."""
    def hit(dep: str) -> bool:
        return any(p == dep or (dep.endswith("/") and p.startswith(dep)) for p in changed_paths)
    return [m["id"] for m in models if any(hit(d) for d in m.get("deps", []))]


# --------------------------------------------------------------- export ----

def _shape_of(root: Path, model: dict[str, Any], state: dict[str, Any]):
    """Геометрия модели (build123d Shape) и, для скриптов, предупреждение."""
    kind = model["kind"]
    if kind in ("part", "vendor", "assembly"):
        from .build import DisplayCache, assembly_compound
        from .project import Project
        if "project" not in state:
            state["project"] = Project(root)
            state["cache"] = DisplayCache(state["project"])
        proj, cache = state["project"], state["cache"]
        if kind == "assembly":
            return assembly_compound(proj, model["key"], None, cache=cache)
        shape, label = cache.get(model["id"])
        if shape is None:
            raise RuntimeError("нет геометрии: ни STEP продавца, ни part.py")
        from .build import part_color
        try:
            shape.color = part_color(proj.part(model["id"]), proj)
        except Exception:  # noqa: BLE001
            pass
        shape.label = label
        return shape
    if kind == "script":
        return _run_script(root, root / model["source"])
    if kind == "file":
        return _import_file(root / model["source"])
    raise RuntimeError(f"неизвестный вид модели {kind}")


def _import_file(path: Path):
    from build123d import import_step
    ext = path.suffix.lower()
    if ext in (".step", ".stp"):
        return import_step(str(path))
    if ext == ".brep":
        from build123d import import_brep
        return import_brep(str(path))
    if ext in (".iges", ".igs"):
        from OCP.IGESControl import IGESControl_Reader
        from build123d import Compound
        r = IGESControl_Reader()
        r.ReadFile(str(path))
        r.TransferRoots()
        return Compound(r.OneShape())
    raise RuntimeError(f"{path.name}: без превью")


def _run_script(root: Path, script: Path):
    """Выполнить скрипт build123d и забрать результат: то, что передано в show()/show_object(),
    иначе переменные result/part/model/assembly, иначе все тела верхнего уровня."""
    import os
    import runpy
    import types

    from build123d import Compound, Shape

    shown: list[Any] = []

    def show(*objs, **_kw):
        for o in objs:
            if isinstance(o, (list, tuple)):
                shown.extend(o)
            else:
                shown.append(o)

    fake = types.ModuleType("ocp_vscode")
    fake.show = fake.show_object = fake.show_all = show  # type: ignore[attr-defined]
    fake.set_port = fake.set_defaults = fake.reset_show = lambda *a, **k: None  # type: ignore[attr-defined]
    fake.Camera = type("Camera", (), {"RESET": 0, "KEEP": 1})  # type: ignore[attr-defined]
    sys.modules.setdefault("ocp_vscode", fake)
    old = os.getcwd()
    sys.path.insert(0, str(script.parent))
    try:
        os.chdir(script.parent)
        ns = runpy.run_path(str(script), init_globals={"show_object": show, "show": show},
                            run_name="__cadv__")
    finally:
        os.chdir(old)
        sys.path.remove(str(script.parent))

    def as_shape(o):
        if hasattr(o, "part") and not isinstance(o, Shape) and isinstance(getattr(o, "part", None), Shape):
            return o.part
        if hasattr(o, "sketch") and not isinstance(o, Shape):
            return None
        return o if isinstance(o, Shape) else None

    objs = [s for s in (as_shape(o) for o in shown) if s is not None]
    if not objs:
        for name in ("result", "part", "model", "assembly", "asm"):
            s = as_shape(ns.get(name))
            if s is not None:
                objs = [s]
                break
    if not objs:
        objs = [s for k, v in ns.items() if not k.startswith("_") and (s := as_shape(v)) is not None
                and getattr(s, "volume", 0) > 0]
    if not objs:
        raise RuntimeError("скрипт не вернул геометрию: вызовите show(...) или задайте переменную result")
    return objs[0] if len(objs) == 1 else Compound(children=objs, label=script.stem)


def _write(shape, out: Path, fmt: str) -> Path:
    from build123d import export_brep, export_gltf, export_step, export_stl
    if fmt == "step":
        p = out / "model.step"
        export_step(shape, str(p))
        try:
            from .build import step_utf8_fix
            step_utf8_fix(p)
        except Exception:  # noqa: BLE001
            pass
    elif fmt == "stl":
        p = out / "model.stl"
        export_stl(shape, str(p), tolerance=0.02, angular_tolerance=0.2)
    elif fmt == "glb":
        p = out / "model.glb"
        bb = shape.bounding_box()
        lin = max(0.02, min(0.5, bb.diagonal / 1500))
        export_gltf(shape, str(p), binary=True, linear_deflection=lin, angular_deflection=0.4)
    elif fmt == "brep":
        p = out / "model.brep"
        export_brep(shape, str(p))
    elif fmt == "iges":
        p = out / "model.iges"
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.IGESControl import IGESControl_Writer
        w = IGESControl_Writer("MM", 1)
        w.AddShape(shape.wrapped)
        w.ComputeModel()
        if not w.Write(str(p)):
            raise RuntimeError("IGES не записан")
        del IFSelect_RetDone
    else:
        raise ValueError(f"формат {fmt}")
    return p


def _summary(shape) -> dict[str, Any]:
    try:
        from .geomhash import geometry_summary, summary_hash
        s = geometry_summary(shape)
        bb = [round(b - a, 2) for a, b in zip(s["bbox_min"], s["bbox_max"])]
        return {"hash": summary_hash(s), "volume": s.get("volume"), "bbox": bb, "area": s.get("area"),
                "holes": len(s.get("holes") or [])}
    except Exception:  # noqa: BLE001
        try:
            bb = shape.bounding_box()
            return {"hash": None, "bbox": [bb.size.X, bb.size.Y, bb.size.Z]}
        except Exception:  # noqa: BLE001
            return {}


def export(src: Path, store: Path, index_path: Path | None = None, only: list[str] | None = None,
           formats: tuple[str, ...] = FORMATS, log=print, progress=None, retry: bool = False) -> dict[str, Any]:
    """Выгрузить модели папки src. Файлы — store/<ключ исходников>/model.{step,glb,…}: неизменённая
    модель другой версии берётся готовой. index_path (по умолчанию store/index.json) — сводка версии.
    progress(event) — ход сборки: {"event": "plan"|"start"|"done", ...}; retry — заново строить модели,
    которые с теми же исходниками уже падали."""
    def emit(**ev):
        if progress:
            try:
                progress(ev)
            except Exception:  # noqa: BLE001
                pass

    src, store = Path(src), Path(store)
    store.mkdir(parents=True, exist_ok=True)
    index_path = Path(index_path) if index_path else store / "index.json"
    t0 = time.time()
    models = discover(src)
    files = [p.relative_to(src).as_posix() for p in _walk_all(src)]
    state: dict[str, Any] = {}
    todo: list[dict[str, Any]] = []
    for m in models:
        m["dir"] = source_key(src, m, files)
        mdir = store / m["dir"]
        meta_path = mdir / "meta.json"
        meta = json.loads(meta_path.read_text("utf-8")) if meta_path.exists() else {"files": {}}
        m["files"] = meta.get("files", {})
        for k in ("summary", "error", "warnings"):
            if k in meta:
                m[k] = meta[k]
        if only and m["id"] not in only:
            continue
        want = [f for f in formats if f not in m["files"]]
        if m.get("error") and not only and not retry:
            continue  # уже пробовали: те же исходники дадут ту же ошибку
        if not want:
            continue
        if m["kind"] == "file" and "original" in m["files"] and (m.get("native") or m["source"].lower().endswith(".stl")):
            continue  # родной файл CAD или STL: копия уже лежит, строить нечего
        todo.append(m)
    emit(event="plan", total=len(todo), models=len(models), ids=[m["id"] for m in todo])
    for i, m in enumerate(todo):
        mdir = store / m["dir"]
        meta_path = mdir / "meta.json"
        want = [f for f in formats if f not in m["files"]]
        emit(event="start", i=i, total=len(todo), id=m["id"], name=m.get("name"), kind=m["kind"])
        mdir.mkdir(parents=True, exist_ok=True)
        t = time.time()
        if m["kind"] == "file":
            ext = Path(m["source"]).suffix.lower()
            orig = mdir / ("original" + ext)
            if not orig.exists():
                shutil.copy2(src / m["source"], orig)
            m["files"]["original"] = orig.name
            if ext in (".step", ".stp"):
                m["files"]["step"] = orig.name
            if ext == ".stl":
                m["files"]["stl"] = orig.name
            want = [] if (m.get("native") or ext == ".stl") else [f for f in want if f not in m["files"]]
        try:
            if want:
                shape = None
                step_cached = mdir / "model.step"
                if step_cached.exists():
                    from build123d import import_step
                    shape = import_step(str(step_cached))
                if shape is None:
                    shape = _shape_of(src, m, state)
                for fmt in want:
                    try:
                        p = _write(shape, mdir, fmt)
                        m["files"][fmt] = p.name
                    except Exception as e:  # noqa: BLE001
                        m.setdefault("warnings", []).append(f"{fmt}: {e}")
                if "summary" not in m:
                    m["summary"] = _summary(shape)
                log(f"  {m['id']}: {', '.join(want)} за {time.time() - t:.1f} с")
            m.pop("error", None)
        except Exception as e:  # noqa: BLE001
            m["error"] = f"{type(e).__name__}: {e}"
            m["trace"] = traceback.format_exc(limit=6)[-2000:]
            log(f"  {m['id']}: ошибка {m['error']}")
        meta_out = {k: m[k] for k in ("files", "summary", "error", "warnings", "trace") if k in m}
        mdir.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(json.dumps(meta_out, ensure_ascii=False, indent=1, default=str), "utf-8")
        emit(event="done", i=i, total=len(todo), id=m["id"], seconds=round(time.time() - t, 1),
             error=m.get("error"))
    res = {"models": [{k: v for k, v in m.items() if k != "trace"} for m in models],
           "built_at": int(time.time()), "seconds": round(time.time() - t0, 1), "partial": bool(only)}
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), "utf-8")
    return res


def compare(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, str]:
    """Сравнение двух index.json по геометрии: {id: added|removed|changed|same}."""
    am = {m["id"]: m for m in (a or {}).get("models", [])}
    bm = {m["id"]: m for m in (b or {}).get("models", [])}
    res = {}
    for k in set(am) | set(bm):
        if k not in am:
            res[k] = "added"
        elif k not in bm:
            res[k] = "removed"
        else:
            ha = (am[k].get("summary") or {}).get("hash")
            hb = (bm[k].get("summary") or {}).get("hash")
            res[k] = "same" if ha and ha == hb else ("changed" if ha and hb else "unknown")
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cadv.models")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("discover")
    s.add_argument("src")
    s = sub.add_parser("export")
    s.add_argument("src")
    s.add_argument("store")
    s.add_argument("--index")
    s.add_argument("--only", action="append")
    s.add_argument("--formats", default=",".join(FORMATS))
    s.add_argument("--retry", action="store_true", help="заново строить модели, которые уже падали")
    s.add_argument("--progress", action="store_true", help="ход сборки строками «@cadv {json}» в stdout")
    a = ap.parse_args(argv)
    if a.cmd == "discover":
        print(json.dumps(discover(Path(a.src)), ensure_ascii=False, indent=1))
        return 0
    fm = tuple(f for f in a.formats.split(",") if f in ALL_FORMATS)
    def progress(ev):
        print("@cadv " + json.dumps(ev, ensure_ascii=False), flush=True)
    res = export(Path(a.src), Path(a.store), Path(a.index) if a.index else None, a.only, fm,
                 progress=progress if a.progress else None, retry=a.retry)
    bad = [m for m in res["models"] if m.get("error") and (not a.only or m["id"] in a.only)]
    return 1 if bad and a.only else 0


if __name__ == "__main__":
    sys.exit(main())
