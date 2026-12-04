"""Проект cadv: project.yaml, детали, покупные, сборки, выпуски.

Структура::

    project.yaml              # код проекта, узлы, материалы
    .cadv/numbering.yaml      # счётчики номеров (номер не переиспользуется)
    parts/FRZ-Z-02/part.py    # геометрия, читает интерфейсы через iface()
    parts/FRZ-Z-02/part.yaml  # название, технология, материал, маркировка, свои интерфейсы
    vendor/HM12/interface.yaml# покупная: номер, артикул, интерфейсы (каталог + замер)
    assemblies/axis_z.py      # дерево экземпляров и положения
    releases/FRZ-Z-02/r3/     # замороженный выпуск: manifest.json, STEP, DXF, STL
    releases/FRZ-Z-02/instances.yaml  # статус и счётчики физических экземпляров
    build/                    # результаты cadv build (не в git)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from . import gitutil
from .interfaces import InterfaceSource
from .naming import PartNumber, Rev, branch_suffix, check_node, check_project_code

PROJECT_FILE = "project.yaml"

TECH_ALIASES = {
    "laser": "laser", "лазер": "laser", "plasma": "laser", "плазма": "laser",
    "mill": "mill", "фрезер": "mill", "cnc": "mill",
    "print": "print", "печать": "print", "3d": "print",
    "vendor": "vendor", "покупная": "vendor", "buy": "vendor",
}

STATUSES = ["draft", "released", "ordered", "made", "installed", "removed", "scrapped"]
STATUS_RU = {
    "draft": "черновик", "released": "выпущена", "ordered": "заказана", "made": "изготовлена",
    "installed": "установлена", "removed": "снята", "scrapped": "в брак",
}
COUNTERS = ["ordered", "made", "installed", "removed"]


class ProjectError(RuntimeError):
    pass


def norm_tech(t: str) -> str:
    try:
        return TECH_ALIASES[t.lower()]
    except KeyError:
        raise ProjectError(f"Неизвестная технология {t!r}: laser/mill/print/vendor") from None


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _dump_yaml(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


@dataclass
class Part:
    pn: PartNumber
    name: str
    tech: str
    path: Path  # parts/<ID> или vendor/<KEY>
    material: str | None = None
    thickness: float | None = None
    fit: str | None = None
    marking: dict[str, Any] = field(default_factory=dict)
    interfaces: dict[str, Any] = field(default_factory=dict)
    # только для покупных
    key: str | None = None  # имя в iface(): HM12
    article: str | None = None
    seller: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return self.pn.id

    @property
    def vendor(self) -> bool:
        return self.pn.vendor

    @property
    def script(self) -> Path:
        return self.path / "part.py"

    def hash_extra(self) -> dict[str, Any]:
        """Негеометрические свойства, смена которых тоже поднимает ревизию."""
        return {"material": self.material, "thickness": self.thickness, "fit": self.fit}


@dataclass
class Revision:
    part_id: str
    rev: Rev
    path: Path
    manifest: dict[str, Any]

    @property
    def label(self) -> str:
        return f"{self.part_id}.{self.rev}"


class Project:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        cfg = _load_yaml(self.root / PROJECT_FILE)
        if not cfg:
            raise ProjectError(f"{self.root} не проект cadv (нет {PROJECT_FILE}); выполните cadv init")
        self.config = cfg
        self.code: str = cfg["code"]
        self.name: str = cfg.get("name", self.code)
        self.nodes: dict[str, str] = cfg.get("nodes", {}) or {}
        self._parts: dict[str, Part] | None = None

    # ---- поиск и создание -------------------------------------------------
    @classmethod
    def find(cls, start: Path | str = ".") -> "Project":
        p = Path(start).resolve()
        for d in [p, *p.parents]:
            if (d / PROJECT_FILE).exists():
                return cls(d)
        raise ProjectError(f"Не найден {PROJECT_FILE} в {p} и выше; выполните cadv init")

    @classmethod
    def init(cls, root: Path | str, code: str, name: str | None = None,
             nodes: dict[str, str] | None = None) -> "Project":
        root = Path(root).resolve()
        root.mkdir(parents=True, exist_ok=True)
        check_project_code(code)
        for n in (nodes or {}):
            check_node(n)
        if (root / PROJECT_FILE).exists():
            raise ProjectError(f"В {root} уже есть {PROJECT_FILE}")
        _dump_yaml(root / PROJECT_FILE, {
            "code": code,
            "name": name or code,
            "units": "mm",
            "main_branch": "main",
            "nodes": nodes or {},
            "materials": {},
        })
        for d in ("parts", "vendor", "assemblies", "releases"):
            (root / d).mkdir(exist_ok=True)
            (root / d / ".gitkeep").touch()
        (root / ".cadv").mkdir(exist_ok=True)
        _dump_yaml(root / ".cadv" / "numbering.yaml", {})
        gi = root / ".gitignore"
        lines = gi.read_text().splitlines() if gi.exists() else []
        for pat in ("build/", "__pycache__/", ".cadv/checked/"):
            if pat not in lines:
                lines.append(pat)
        gi.write_text("\n".join(lines) + "\n")
        ga = root / ".gitattributes"
        if not ga.exists():
            ga.write_text("vendor/**/*.step filter=lfs diff=lfs merge=lfs -text\n"
                          "vendor/**/*.STEP filter=lfs diff=lfs merge=lfs -text\n")
        if not gitutil.is_repo(root):
            gitutil.git(root, "init", "-q", "-b", "main")
        return cls(root)

    # ---- git ---------------------------------------------------------------
    @property
    def main_branch(self) -> str:
        configured = self.config.get("main_branch", "main")
        if gitutil.is_repo(self.root):
            existing = gitutil.branches(self.root)
            if existing and configured not in existing and "master" in existing:
                return "master"
        return configured

    def branch(self) -> str:
        return gitutil.current_branch(self.root) if gitutil.is_repo(self.root) else self.main_branch

    def branch_suffix(self) -> str | None:
        b = self.branch()
        return None if b in (self.main_branch, "HEAD") else branch_suffix(b)

    # ---- нумерация ---------------------------------------------------------
    def _numbering_path(self) -> Path:
        return self.root / ".cadv" / "numbering.yaml"

    def next_number(self, node: str, vendor: bool = False) -> PartNumber:
        """Следующий свободный номер в узле. Номер не переиспользуется даже после удаления."""
        check_node(node)
        counters = _load_yaml(self._numbering_path())
        key = f"{node}{'-P' if vendor else ''}"
        used = {p.pn.number for p in self.parts().values() if p.pn.node == node and p.vendor == vendor}
        rel = self.root / "releases"
        if rel.exists():  # номера, у которых были выпуски, тоже заняты
            for d in rel.iterdir():
                try:
                    pn, _ = PartNumber.parse(d.name)
                except ValueError:
                    continue
                if pn.node == node and pn.vendor == vendor:
                    used.add(pn.number)
        n = max([counters.get(key, 0), *used, 0]) + 1
        counters[key] = n
        _dump_yaml(self._numbering_path(), counters)
        return PartNumber(self.code, node, n, vendor)

    def new_part(self, node: str, name: str, tech: str, material: str | None = None,
                 thickness: float | None = None) -> Part:
        tech = norm_tech(tech)
        if tech == "vendor":
            raise ProjectError("Для покупных используйте new_vendor (cadv vendor add)")
        if node not in self.nodes:
            raise ProjectError(f"Узел {node!r} не описан в project.yaml (nodes); есть: {', '.join(self.nodes) or '—'}")
        pn = self.next_number(node)
        path = self.root / "parts" / pn.id
        path.mkdir(parents=True)
        meta: dict[str, Any] = {"name": name, "tech": tech, "material": material}
        if thickness is not None:
            meta["thickness"] = thickness
        meta["marking"] = {"face": "auto"}
        meta["interfaces"] = {}
        _dump_yaml(path / "part.yaml", meta)
        (path / "part.py").write_text(
            f'"""{pn.id} — {name}."""\n'
            "from build123d import *\n"
            "from cadv import iface\n\n"
            "# Размеры других деталей берите только через iface(\"ДЕТАЛЬ.имя\").\n"
            "part = Box(100, 60, 10)\n",
            encoding="utf-8",
        )
        self._parts = None
        return self.parts()[pn.id]

    def new_vendor(self, key: str, node: str, name: str, article: str | None = None,
                   seller: str | None = None, interfaces: dict[str, Any] | None = None) -> Part:
        if node not in self.nodes:
            raise ProjectError(f"Узел {node!r} не описан в project.yaml (nodes)")
        path = self.root / "vendor" / key
        if path.exists():
            raise ProjectError(f"Покупная {key} уже есть")
        pn = self.next_number(node, vendor=True)
        _dump_yaml(path / "interface.yaml", {
            "number": pn.id, "name": name, "article": article, "seller": seller,
            "interfaces": interfaces or {},
        })
        self._parts = None
        return self.parts()[pn.id]

    # ---- загрузка ----------------------------------------------------------
    def parts(self) -> dict[str, Part]:
        if self._parts is not None:
            return self._parts
        parts: dict[str, Part] = {}
        pdir = self.root / "parts"
        if pdir.exists():
            for d in sorted(pdir.iterdir()):
                if not (d / "part.yaml").exists():
                    continue
                pn, _ = PartNumber.parse(d.name)
                m = _load_yaml(d / "part.yaml")
                parts[pn.id] = Part(
                    pn=pn, name=m.get("name", pn.id), tech=norm_tech(m.get("tech", "mill")), path=d,
                    material=m.get("material"), thickness=m.get("thickness"), fit=m.get("fit"),
                    marking=m.get("marking") or {}, interfaces=m.get("interfaces") or {}, meta=m,
                )
        vdir = self.root / "vendor"
        if vdir.exists():
            for d in sorted(vdir.iterdir()):
                if not (d / "interface.yaml").exists():
                    continue
                m = _load_yaml(d / "interface.yaml")
                pn, _ = PartNumber.parse(m["number"])
                if not pn.vendor:
                    raise ProjectError(f"{d}/interface.yaml: номер покупной должен быть вида {self.code}-X-P01")
                parts[pn.id] = Part(
                    pn=pn, name=m.get("name", d.name), tech="vendor", path=d, key=d.name,
                    article=m.get("article"), seller=m.get("seller"),
                    interfaces=m.get("interfaces") or {}, meta=m,
                )
        self._parts = parts
        return parts

    def part(self, ref: str) -> Part:
        parts = self.parts()
        if ref in parts:
            return parts[ref]
        for p in parts.values():
            if p.key == ref:
                return p
        try:
            pn, _ = PartNumber.parse(ref)
        except ValueError:
            raise ProjectError(f"Нет детали {ref!r}") from None
        if pn.id in parts:
            return parts[pn.id]
        raise ProjectError(f"Нет детали {ref!r}")

    def interface_sources(self) -> dict[str, InterfaceSource]:
        """Источники для iface(): покупные — по имени папки и по номеру, свои — по номеру,
        общие размеры компоновки — по коду проекта (``iface("FRZ.portal_y")``, раздел interfaces в project.yaml)."""
        out: dict[str, InterfaceSource] = {}
        layout = self.config.get("interfaces") or {}
        if layout:
            out[self.code] = InterfaceSource(key=self.code, part_id=self.code, values=layout)
        for p in self.parts().values():
            src = InterfaceSource(key=p.key or p.id, part_id=p.id, values=p.interfaces)
            out[p.id] = src
            if p.key:
                out[p.key] = src
        return out

    def assemblies(self) -> dict[str, Path]:
        adir = self.root / "assemblies"
        if not adir.exists():
            return {}
        return {f.stem: f for f in sorted(adir.glob("*.py")) if not f.name.startswith("_")}

    def set_measured(self, ref: str, value: Any) -> tuple[Any, Any]:
        """Внести замер интерфейса покупной детали: ``HM12.axis_height``."""
        key, name = ref.split(".", 1)
        if key == self.code:
            path = self.root / PROJECT_FILE
        else:
            part = self.part(key)
            path = part.path / ("interface.yaml" if part.vendor else "part.yaml")
        data = _load_yaml(path)
        ifs = data.setdefault("interfaces", {})
        if name not in ifs:
            raise ProjectError(f"У {key} нет интерфейса {name!r}")
        raw = ifs[name]
        old = raw.get("measured", raw.get("catalog")) if isinstance(raw, dict) else raw
        if isinstance(raw, dict) and ("catalog" in raw or "measured" in raw):
            raw["measured"] = value
        else:
            ifs[name] = {"catalog": raw, "measured": value}
        _dump_yaml(path, data)
        self._parts = None
        if key == self.code:
            self.config = data
        return old, value

    # ---- выпуски -----------------------------------------------------------
    def releases_dir(self, part_id: str) -> Path:
        return self.root / "releases" / part_id

    def revisions(self, part_id: str) -> list[Revision]:
        d = self.releases_dir(part_id)
        out: list[Revision] = []
        if not d.exists():
            return out
        for sub in d.iterdir():
            mf = sub / "manifest.json"
            if sub.is_dir() and mf.exists():
                out.append(Revision(part_id, Rev.parse(sub.name), sub, json.loads(mf.read_text("utf-8"))))
        return sorted(out, key=lambda r: (r.rev.number, r.rev.branch or ""))

    def revision(self, part_id: str, rev: str | Rev) -> Revision:
        rev = Rev.parse(rev) if isinstance(rev, str) else rev
        for r in self.revisions(part_id):
            if r.rev == rev:
                return r
        raise ProjectError(f"Нет ревизии {part_id}.{rev}")

    def latest(self, part_id: str, suffix: str | None | bool = True) -> Revision | None:
        """Последняя ревизия, видимая в ветке: main + ревизии с суффиксом текущей ветки."""
        if suffix is True:
            suffix = self.branch_suffix()
        revs = [r for r in self.revisions(part_id) if r.rev.branch in (None, suffix)]
        return revs[-1] if revs else None

    def next_rev(self, part_id: str, suffix: str | None) -> Rev:
        numbers = [r.rev.number for r in self.revisions(part_id)]
        return Rev((max(numbers) if numbers else 0) + 1, suffix)

    # ---- физические экземпляры ----------------------------------------------
    def _instances_path(self, part_id: str) -> Path:
        return self.releases_dir(part_id) / "instances.yaml"

    def instances(self, part_id: str) -> dict[str, dict[str, Any]]:
        return _load_yaml(self._instances_path(part_id))

    def set_instance(self, part_id: str, rev: str, status: str | None = None,
                     **counts: int) -> dict[str, Any]:
        if status is not None and status not in STATUSES:
            raise ProjectError(f"Статус {status!r}; допустимо: {', '.join(STATUSES)}")
        self.revision(part_id, rev)  # проверка существования
        data = self.instances(part_id)
        rec = data.setdefault(rev, {"status": "released", **{c: 0 for c in COUNTERS}})
        if status:
            rec["status"] = status
        for k, v in counts.items():
            if k not in COUNTERS:
                raise ProjectError(f"Счётчик {k!r}; допустимо: {', '.join(COUNTERS)}")
            if v is not None:
                rec[k] = int(v)
        _dump_yaml(self._instances_path(part_id), data)
        return rec

    def rev_status(self, part_id: str, rev: Rev) -> str:
        return self.instances(part_id).get(str(rev), {}).get("status", "released")
