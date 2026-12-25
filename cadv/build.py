"""Сборка геометрии: выполнение part.py и assemblies/*.py под контролем cadv."""

from __future__ import annotations

import hashlib
import itertools
import json
import runpy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from build123d import Compound, Location, Shape, export_step, import_step

from .geomhash import geometry_summary, summary_hash
from .interfaces import Resolver, use_resolver
from .naming import PartNumber, Rev
from .project import Part, Project, ProjectError


class BuildError(RuntimeError):
    pass


@dataclass
class BuildResult:
    part: Part
    shape: Shape | None
    summary: dict[str, Any] | None
    geom_hash: str | None
    script_hash: str | None
    reads: dict[str, Any] = field(default_factory=dict)
    edited: bool = False  # геометрия из CAD (edited.step), в код ещё не перенесена

    def to_json(self) -> dict[str, Any]:
        return {
            "part": self.part.id,
            "geom_hash": self.geom_hash,
            "script_hash": self.script_hash,
            "interfaces": self.reads,
            "summary": self.summary,
        }


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def _to_shape(obj: Any, where: str) -> Shape:
    if hasattr(obj, "part") and not isinstance(obj, Shape):  # BuildPart
        obj = obj.part
    if not isinstance(obj, Shape):
        raise BuildError(f"{where}: ожидалась геометрия build123d, получено {type(obj).__name__}")
    return obj


def run_script(project: Project, script: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Выполнить скрипт с активным iface(); вернуть пространство имён и прочитанные интерфейсы."""
    resolver = Resolver(project.interface_sources())
    try:
        with use_resolver(resolver):
            ns = runpy.run_path(str(script), run_name="__cadv__")
    except ProjectError:
        raise
    except KeyError as e:  # InterfaceError
        raise BuildError(f"{script.relative_to(project.root)}: {e}") from e
    except Exception as e:  # noqa: BLE001
        raise BuildError(f"{script.relative_to(project.root)}: {type(e).__name__}: {e}") from e
    return ns, dict(resolver.reads)


def build_part(project: Project, part: Part, write: bool = True, source: str = "auto") -> BuildResult:
    """Геометрия детали. Если человек правил её в CAD и правка ещё не в коде (handedit), берётся правленый STEP;
    source="code" — всегда из part.py."""
    if part.vendor:
        # Покупная: STEP продавца, а если его нет — упрощённая модель part.py из интерфейсов
        # (для сборки и проверки пересечений хватает габаритов; в git не тянуть мегабайты STEP).
        step = part.path / "model.step"
        if step.exists():
            return BuildResult(part, import_step(str(step)), None, None, None, {})
        if part.script.exists():
            ns, reads = run_script(project, part.script)
            if "part" in ns:
                return BuildResult(part, _to_shape(ns["part"], str(part.script.relative_to(project.root))),
                                   None, None, None, reads)
        return BuildResult(part, None, None, None, None, {})
    if not part.script.exists():
        raise BuildError(f"Нет {part.script}")
    edited = part.path / "edited.step"
    if source == "auto" and edited.exists():
        try:
            reads = run_script(project, part.script)[1]  # от каких размеров деталь зависит
        except (BuildError, ProjectError):
            reads = {}
        try:
            shape = import_step(str(edited))
        except Exception as e:  # noqa: BLE001
            raise BuildError(f"{edited.relative_to(project.root)}: STEP не читается: {e}") from e
        return _part_result(project, part, shape, reads, write, edited=True)
    ns, reads = run_script(project, part.script)
    if "build" in ns and callable(ns["build"]) and "part" not in ns:
        obj = ns["build"]()
    elif "part" in ns:
        obj = ns["part"]
    else:
        raise BuildError(f"{part.script}: определите переменную part или функцию build()")
    return _part_result(project, part, _to_shape(obj, str(part.script.relative_to(project.root))), reads, write)


def _part_result(project: Project, part: Part, shape: Shape, reads: dict[str, Any], write: bool,
                 edited: bool = False) -> BuildResult:
    summary = geometry_summary(shape)
    res = BuildResult(part, shape, summary, summary_hash(summary, part.hash_extra()),
                      file_hash(part.script), reads, edited)
    if write:
        out = project.root / "build" / part.id
        out.mkdir(parents=True, exist_ok=True)
        export_step(shape, str(out / "model.step"))
        (out / "build.json").write_text(json.dumps(res.to_json(), ensure_ascii=False, indent=2), "utf-8")
    return res


# ---------------------------------------------------------------- сборки ----

LocSpec = Location | Callable[[dict[str, float]], Location] | None


@dataclass
class Instance:
    ref: str  # как написано: FRZ-Z-01, HM12, FRZ-Z-01@r2
    part_id: str
    pinned: Rev | None
    loc: LocSpec
    count: int = 1
    name: str | None = None
    bom: bool = True  # False — деталь показана для проверок, но учтена в другой сборке

    def location(self, travel: dict[str, float]) -> Location:
        if self.loc is None:
            return Location()
        if callable(self.loc) and not isinstance(self.loc, Location):
            return self.loc(travel)
        return self.loc


class Assembly:
    """Сборка: дерево экземпляров деталей с положениями и ходами.

    Пример (assemblies/axis_z.py)::

        from build123d import Pos
        from cadv import Assembly, iface

        assembly = Assembly("Ось Z", travels={"z": (0, 120)})
        assembly.add("FRZ-Z-01")
        assembly.add("HM12", loc=Pos(0, 0, 10))
        assembly.add("FRZ-Z-02", loc=lambda t: Pos(0, 0, 40 + t["z"]))
    """

    def __init__(self, name: str, travels: dict[str, tuple[float, float]] | None = None):
        self.name = name
        self.travels = travels or {}
        self.instances: list[Instance] = []
        self.subassemblies: list[tuple[str, int]] = []
        self.allowed: list[tuple[str, str, float, str]] = []
        self.bolts: list[Any] = []  # joints.Bolt

    def allow(self, a: str, b: str, max_volume: float, reason: str) -> "Assembly":
        """Задуманное пересечение (натяг, посадка, заведомая разница высот): check его не считает ошибкой,
        пока объём не больше max_volume мм³. a и b — номер, имя покупной или name экземпляра."""
        self.allowed.append((a, b, float(max_volume), reason))
        return self

    def add(self, ref: str, loc: LocSpec = None, count: int = 1, name: str | None = None,
            bom: bool = True) -> "Assembly":
        """Экземпляр детали. loc — Location или функция от ходов (travels).
        bom=False — деталь нужна для проверок пересечений, но в спецификацию идёт из другой сборки.
        Значения iface() читайте до lambda: при вызове lambda сборка уже выполнена."""
        part_ref, _, rev = ref.partition("@")
        self.instances.append(Instance(ref, part_ref, Rev.parse(rev) if rev else None, loc, count, name, bom))
        return self

    def include(self, assembly_name: str, count: int = 1) -> "Assembly":
        """Вложенная сборка (для BOM)."""
        self.subassemblies.append((assembly_name, count))
        return self

    def bolt(self, size: str, *parts: str, count: int | None = None, nut: bool = False, washer: bool = False,
             head: str = "cap") -> "Assembly":
        """Болтовое соединение одной строкой: size — «M5» (длину подберёт cadv) или «M5x20»; parts — детали
        по порядку от головки к резьбе (номер, имя покупной, name экземпляра или маска «Каретка X*»).
        Оси cadv находит сам по соосным отверстиям, координаты не нужны. count — сколько винтов должно выйти.
        nut=True — сквозной болт с гайкой, washer=True — с шайбами, head — cap | button | hex."""
        from .joints import Bolt
        self.bolts.append(Bolt(size, parts, head, nut, washer, count))
        return self

    def travel_corners(self) -> list[dict[str, float]]:
        if not self.travels:
            return [{}]
        keys = sorted(self.travels)
        return [dict(zip(keys, combo)) for combo in itertools.product(*(self.travels[k] for k in keys))]


@dataclass
class LoadedAssembly:
    key: str
    path: Path
    assembly: Assembly
    reads: dict[str, Any]


def load_assembly(project: Project, key: str) -> LoadedAssembly:
    asms = project.assemblies()
    if key not in asms:
        raise ProjectError(f"Нет сборки {key!r}; есть: {', '.join(asms) or '—'}")
    ns, reads = run_script(project, asms[key])
    asm = ns.get("assembly")
    if not isinstance(asm, Assembly):
        raise BuildError(f"{asms[key]}: определите переменную assembly = Assembly(...)")
    for inst in asm.instances:  # нормализуем ссылки к постоянным номерам
        inst.part_id = project.part(inst.part_id).id
    norm = []
    for a, b, v, why in asm.allowed:
        ids = []
        for ref in (a, b):
            try:
                ids.append(project.part(ref).id)
            except ProjectError:
                ids.append(ref)  # name экземпляра
        norm.append((ids[0], ids[1], v, why))
    asm.allowed = norm
    return LoadedAssembly(key, asms[key], asm, reads)


class GeometryCache:
    """Геометрия экземпляров: рабочая сборка или замороженная ревизия (FRZ-Z-01@r2)."""

    def __init__(self, project: Project):
        self.project = project
        self._cache: dict[tuple[str, str | None], Shape | None] = {}

    def get(self, part_id: str, pinned: Rev | None = None) -> Shape | None:
        key = (part_id, str(pinned) if pinned else None)
        if key not in self._cache:
            part = self.project.part(part_id)
            if pinned is not None:
                rev = self.project.revision(part_id, pinned)
                step = rev.path / "model_raw.step"
                self._cache[key] = import_step(str(step)) if step.exists() else None
            else:
                self._cache[key] = build_part(self.project, part, write=False).shape
        return self._cache[key]


def assembly_shapes(project: Project, la: LoadedAssembly, travel: dict[str, float],
                    cache: GeometryCache | None = None) -> list[tuple[str, Shape]]:
    cache = cache or GeometryCache(project)
    out: list[tuple[str, Shape]] = []
    for inst in la.assembly.instances:
        shape = cache.get(inst.part_id, inst.pinned)
        if shape is None:
            continue
        label = inst.name or inst.part_id
        out.append((label, shape.moved(inst.location(travel))))
    return out


# Цвета деталей в выгрузке сборки: свои детали — различимая палитра (стабильно по номеру),
# покупные — серый металл. Переопределить: color: "#d08030" или имя в part.yaml.
PALETTE = ["#4e79a7", "#f28e2b", "#59a14f", "#e15759", "#76b7b2", "#edc948",
           "#b07aa1", "#ff9da7", "#9c755f", "#3b8bc2", "#d37295", "#8cd17d"]
VENDOR_COLOR = "#a0a4a8"


def part_color(part: Part, project: Project | None = None):
    from build123d import Color

    want = (part.meta or {}).get("color")
    if want:
        return Color(int(want[1:], 16)) if str(want).startswith("#") else Color(str(want))
    if part.vendor:
        return Color(int(VENDOR_COLOR[1:], 16))
    if project is not None:  # по порядку номеров: соседние детали гарантированно разного цвета
        own = sorted(pid for pid, p in project.parts().items() if not p.vendor)
        i = own.index(part.id) if part.id in own else 0
    else:
        i = int(hashlib.sha1(part.id.encode()).hexdigest(), 16)
    return Color(int(PALETTE[i % len(PALETTE)][1:], 16))


class DisplayCache:
    """Геометрия для показа: выпущенная ревизия с маркировкой (model.step), если рабочая
    геометрия с ней совпадает; иначе рабочая сборка детали с пометкой «не выпущена»."""

    def __init__(self, project: Project):
        self.project = project
        self._cache: dict[tuple[str, str | None], tuple[Shape | None, str]] = {}
        self._decals: dict[tuple, Shape | None] = {}
        self.geometry = GeometryCache(project)  # геометрия без номеров — для расчёта крепежа
        self.from_catalog: set[str] = set()  # покупные, показанные моделью из cadv/catalog.py

    @staticmethod
    def _released(part: Part, rev) -> Shape:
        """model.step ревизии; у лазерных — сырая модель с гравировкой номера 0,1 мм из манифеста
        (номер есть только в DXF, а в сборке его должно быть видно)."""
        mk = rev.manifest.get("marking") or {}
        what = ((rev.manifest.get("files") or {}).get("model.step") or {}).get("what", "")
        if part.tech == "laser" and "origin" in mk and "для вида" not in what:  # выпуск до cadv 0.3
            from .marking import apply_marking, placement_from_json
            raw = import_step(str(rev.path / "model_raw.step"))
            cfg = {k: v for k, v in (part.marking or {}).items() if k != "chosen"}
            try:
                return apply_marking(raw, placement_from_json(mk, "laser", cfg), "laser", cfg)
            except Exception:  # noqa: BLE001 — показать хотя бы деталь
                return raw
        step = rev.path / "model.step"
        return import_step(str(step if step.exists() else rev.path / "model_raw.step"))

    def decal(self, part_id: str, pinned: Rev | None = None) -> Shape | None:
        """Тёмная «краска» на дне канавки номера: в сборке номер читается в любом просмотрщике."""
        key = ("decal", part_id, str(pinned) if pinned else None)
        if key in self._decals:
            return self._decals[key]
        out = None
        part = self.project.part(part_id)
        rev = None if part.vendor else (self.project.revision(part_id, pinned) if pinned
                                        else self.project.latest(part_id))
        shape, name = self.get(part_id, pinned)
        mk = (rev.manifest.get("marking") or {}) if rev and ".r" in name else {}
        cfg = {k: v for k, v in (part.marking or {}).items() if k != "chosen"}
        if "origin" in mk and cfg.get("mode", "engrave") == "engrave":
            from build123d import Color, Pos, extrude

            from .marking import (
                DEFAULTS, LASER_VIEW_DEPTH, marking_sketch, placement_from_json, released_font, stroke_width,
            )
            try:
                pl = placement_from_json(mk, part.tech, cfg)
                depth = LASER_VIEW_DEPTH if part.tech == "laser" else float(
                    cfg.get("depth", DEFAULTS[part.tech]["depth"]))
                sk = marking_sketch(pl, released_font(rev.manifest, part.tech, cfg), stroke_width(part.tech, cfg))
                n = pl.normal_vec
                out = Pos(*(n * -0.02)) * extrude(sk, amount=-(depth - 0.03))
                out.label = f"номер {mk['text']}"
                out.color = Color(0.12, 0.12, 0.12)
            except Exception:  # noqa: BLE001 — без «краски», деталь всё равно покажем
                out = None
        self._decals[key] = out
        return out

    def get(self, part_id: str, pinned: Rev | None = None) -> tuple[Shape | None, str]:
        key = (part_id, str(pinned) if pinned else None)
        if key in self._cache:
            return self._cache[key]
        part = self.project.part(part_id)
        name = f"{part.pn} {part.name}"
        if part.vendor:
            res = build_part(self.project, part, write=False)
            shape = res.shape
            if shape is None:
                # ни STEP продавца, ни part.py: габаритная модель по артикулу (cadv/catalog.py).
                # Только для показа — проверки пересечений по ней не идут.
                from .catalog import shape_for
                try:
                    shape = shape_for(part.key, part.article, part.name, part.interfaces)
                except Exception:  # noqa: BLE001
                    shape = None
                if shape is not None:
                    self.from_catalog.add(part_id)
            out = (shape, name)
        else:
            rev = self.project.revision(part_id, pinned) if pinned else self.project.latest(part_id)
            shape = None
            if rev is not None and not pinned:
                res = build_part(self.project, part, write=False)
                if res.geom_hash != rev.manifest.get("geom_hash"):
                    shape, rev = res.shape, None  # изменена после выпуска
            if rev is not None:
                shape = self._released(part, rev)
                name = f"{part.pn.with_rev(rev.rev)} {part.name}"
            else:
                if shape is None:
                    shape = build_part(self.project, part, write=False).shape
                name = f"{part.pn} (не выпущена) {part.name}"
            out = (shape, name)
        self._cache[key] = out
        return out


def default_travel(la: "LoadedAssembly", travel: dict[str, float] | None) -> dict[str, float]:
    """Ходы для показа: заданные, иначе верхнее значение диапазона."""
    travel = travel or {}
    return {k: float(travel.get(k, rng[1])) for k, rng in la.assembly.travels.items()}


def assembly_compound(project: Project, key: str, travel: dict[str, float] | None = None,
                      cache: DisplayCache | None = None, _seen: tuple[str, ...] = (),
                      _placed: set | None = None) -> Compound:
    """Дерево сборки для STEP: вложенные сборки (include) — узлы, детали — с именем
    «номер.ревизия название» и цветом. Деталь, поставленная на одно место в двух узлах
    (bom=False для проверок), выгружается один раз."""
    if key in _seen:
        raise ProjectError(f"Циклическое включение сборок: {' → '.join(_seen + (key,))}")
    cache = cache or DisplayCache(project)
    placed = set() if _placed is None else _placed
    la = load_assembly(project, key)
    t = {**(travel or {}), **default_travel(la, travel)}
    children: list[Shape] = []
    for inst in la.assembly.instances:
        shape, name = cache.get(inst.part_id, inst.pinned)
        if shape is None:
            continue
        if inst.loc is None and inst.part_id in cache.from_catalog:
            continue  # каталожная модель без места в сборке легла бы в начало координат
        moved = shape.moved(inst.location(t))
        c = moved.bounding_box().center()
        sig = (inst.part_id, round(c.X, 1), round(c.Y, 1), round(c.Z, 1))
        if sig in placed:
            continue
        placed.add(sig)
        label = name + (f" [{inst.name}]" if inst.name else "")
        moved.label = label
        moved.color = part_color(project.part(inst.part_id), project)
        decal = cache.decal(inst.part_id, inst.pinned)
        if decal is not None:  # деталь — узел: тело и номер
            d = decal.moved(inst.location(t))
            d.label, d.color = decal.label, decal.color
            children.append(Compound(label=label, children=[moved, d]))
        else:
            children.append(moved)
    if la.assembly.bolts:  # крепёж — отдельный узел, его скрывают целиком
        from .joints import group, solve_all
        fast = group(solve_all(project, la, cache.geometry, t))
        if fast is not None:
            children.append(fast)
    for sub, n in la.assembly.subassemblies:
        for _ in range(n):
            children.append(assembly_compound(project, sub, t, cache, _seen + (key,), placed))
    return Compound(label=la.assembly.name, children=children)


def step_utf8_fix(path: Path) -> None:
    """Кириллица в метках STEP по стандарту (\\X2\\…\\X0\\): иначе Fusion показывает кракозябры."""
    import re

    txt = path.read_text(encoding="utf-8", errors="surrogateescape")

    def fix(run: str) -> str:
        try:
            return run.encode("latin-1").decode("utf-8")  # OCCT пишет UTF-8 байты как latin-1
        except (UnicodeEncodeError, UnicodeDecodeError):
            return run

    def enc(m) -> str:
        return "\\X2\\" + "".join(f"{ord(c):04X}" for c in fix(m.group(0))) + "\\X0\\"

    path.write_text(re.sub(r"[^\x00-\x7f]+", enc, txt), encoding="ascii", errors="replace")


def export_assembly(project: Project, key: str, travel: dict[str, float] | None = None,
                    cache: DisplayCache | None = None) -> Path:
    """build/assemblies/<сборка>.step — дерево с именами, цветами и номерами на деталях."""
    comp = assembly_compound(project, key, travel, cache)
    out = project.root / "build" / "assemblies"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{key}.step"
    export_step(comp, str(path))
    step_utf8_fix(path)
    return path


def assemblies_using(project: Project, part_id: str) -> list[str]:
    """Сборки, где стоит деталь, и все сборки, которые их включают."""
    direct, parents = set(), {}
    for k in project.assemblies():
        try:
            la = load_assembly(project, k)
        except (BuildError, ProjectError):
            continue
        if any(i.part_id == part_id for i in la.assembly.instances):
            direct.add(k)
        for sub, _ in la.assembly.subassemblies:
            parents.setdefault(sub, set()).add(k)
    out, todo = set(direct), list(direct)
    while todo:
        for p in parents.get(todo.pop(), ()):
            if p not in out:
                out.add(p)
                todo.append(p)
    return sorted(out)


def part_number_of(text: str) -> str:
    return PartNumber.parse(text)[0].id
