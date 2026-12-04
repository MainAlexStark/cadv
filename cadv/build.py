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


def build_part(project: Project, part: Part, write: bool = True) -> BuildResult:
    if part.vendor:
        step = part.path / "model.step"
        shape = import_step(str(step)) if step.exists() else None
        return BuildResult(part, shape, None, None, None, {})
    if not part.script.exists():
        raise BuildError(f"Нет {part.script}")
    ns, reads = run_script(project, part.script)
    if "build" in ns and callable(ns["build"]) and "part" not in ns:
        obj = ns["build"]()
    elif "part" in ns:
        obj = ns["part"]
    else:
        raise BuildError(f"{part.script}: определите переменную part или функцию build()")
    shape = _to_shape(obj, str(part.script.relative_to(project.root)))
    summary = geometry_summary(shape)
    res = BuildResult(part, shape, summary, summary_hash(summary, part.hash_extra()),
                      file_hash(part.script), reads)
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


def export_assembly(project: Project, key: str, travel: dict[str, float] | None = None) -> Path:
    la = load_assembly(project, key)
    shapes = assembly_shapes(project, la, travel or {})
    out = project.root / "build" / "assemblies"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{key}.step"
    comp = Compound(children=[s for _, s in shapes]) if shapes else Compound()
    export_step(comp, str(path))
    return path


def part_number_of(text: str) -> str:
    return PartNumber.parse(text)[0].id
