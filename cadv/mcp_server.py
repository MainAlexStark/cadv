"""MCP-сервер cadv — главный интерфейс: человек говорит с LLM, LLM ведёт проект через эти инструменты.

    claude mcp add cadv -- uvx --python 3.12 --from git+https://github.com/MainAlexStark/cadv cadv mcp

Сервер ищет project.yaml от папки запуска вверх, а если проекта ещё нет — его создаёт project_init.
Изменяющие инструменты помечены в описании «ИЗМЕНЯЕТ»; ответы обрезаются до разумного размера.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

MAX_CHARS = 20000


def _clip(obj: Any) -> str:
    from .ops import to_jsonable
    text = json.dumps(to_jsonable(obj), ensure_ascii=False, indent=1)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + f"\n… обрезано ({len(text)} символов)"
    return text


def make_tools(root: Path) -> dict[str, Any]:
    """Функции-инструменты без зависимости от SDK — их же вызывают тесты."""
    from . import ops
    from .project import Project

    def proj() -> Project:
        # Ищем project.yaml от папки запуска вверх: Claude Code запускает сервер в папке проекта,
        # а проект может появиться уже после старта (project_init).
        return Project.find(root)

    def parts_list() -> str:
        """Все детали проекта: номер, название, технология, последняя ревизия."""
        p = proj()
        rows = []
        for pid, part in p.parts().items():
            latest = None if part.vendor else p.latest(pid)
            rows.append({"part": pid, "name": part.name, "tech": part.tech,
                         "latest": str(latest.rev) if latest else None, "article": part.article})
        return _clip(rows)

    def part_history(part: str) -> str:
        """История ревизий детали: даты, хэши, статусы, счётчики экземпляров."""
        return _clip(ops.history(proj(), part))

    def part_diff(part: str, a: str, b: str = "work") -> str:
        """Разница двух ревизий (b='work' — рабочая версия): объём, габариты, отверстия, интерфейсы."""
        return _clip(ops.diff(proj(), part, a, b))

    def stale_check(build: bool = True) -> str:
        """Что изменилось по геометрии и какие детали/сборки устарели из-за интерфейсов."""
        return _clip(ops.status(proj(), build=build))

    def where_used(part: str) -> str:
        """В каких сборках и ветках стоит деталь, какие ревизии изготовлены физически."""
        return _clip(ops.where(proj(), part))

    def bom(assembly: str | None = None) -> str:
        """Спецификация с ревизиями (по сборке или по всему проекту)."""
        return _clip(ops.bom(proj(), assembly))

    def check(assembly: str | None = None) -> str:
        """Пересечения в крайних положениях ходов, сборка всех деталей, крепёж, видимость маркировки."""
        return _clip(ops.check(proj(), assembly))

    def joints(assembly: str | None = None) -> str:
        """Крепёж сводкой: соединения сборки, сколько каких винтов, ошибки (нет отверстия, оси не совпали,
        винт короток) и suggested — готовые строки assembly.bolt(...) для ещё не описанных соединений.
        Винты по одному с координатами не добавляйте: одна строка bolt() на соединение."""
        return _clip(ops.joints(proj(), assembly))

    def assembly_source(assembly: str) -> str:
        """Код сборки (assemblies/<имя>.py). Список сборок — в ответе на неизвестное имя."""
        from .project import ProjectError
        asms = proj().assemblies()
        if assembly not in asms:
            raise ProjectError(f"Нет сборки {assembly!r}; есть: {', '.join(asms) or '—'}")
        return asms[assembly].read_text("utf-8")

    def assembly_write(assembly: str, code: str) -> str:
        """ИЗМЕНЯЕТ репозиторий: записывает assemblies/<имя>.py (переменная assembly = Assembly(...),
        детали — add(), крепёж — bolt("M5", "ДЕТАЛЬ", "ДЕТАЛЬ С РЕЗЬБОЙ", count=4)) и проверяет крепёж.
        Если код не выполняется, прежний файл остаётся на месте."""
        import re

        from .build import BuildError, load_assembly
        from .project import ProjectError
        pr = proj()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", assembly):
            raise ProjectError("Имя сборки — латиница, цифры и _: axis_z")
        path = pr.root / "assemblies" / f"{assembly}.py"
        old = path.read_text("utf-8") if path.exists() else None
        path.parent.mkdir(exist_ok=True)
        path.write_text(code, "utf-8")
        try:
            load_assembly(pr, assembly)
        except (BuildError, ProjectError) as e:
            if old is None:
                path.unlink()
            else:
                path.write_text(old, "utf-8")
            return _clip({"assembly": assembly, "written": False, "error": str(e)})
        return _clip({"assembly": assembly, "written": True, "joints": ops.joints(pr, assembly)})

    def release(part: str, force: bool = False) -> str:
        """ИЗМЕНЯЕТ репозиторий: выпускает ревизию детали, если изменилась геометрия (коммит + тег)."""
        r = ops.release(proj(), part, force=force)
        return _clip({"part": r.part_id, "rev": str(r.rev) if r.rev else None,
                      "created": r.created, "message": r.message})

    def branch_create(name: str, goal: str = "") -> str:
        """ИЗМЕНЯЕТ репозиторий: создаёт ветку-альтернативу от main."""
        return _clip(ops.branch_create(proj(), name, goal))

    def measure(ref: str, value: float) -> str:
        """ИЗМЕНЯЕТ репозиторий: вносит замер интерфейса покупной (HM12.axis_height) и показывает устаревшие."""
        return _clip(ops.measure(proj(), ref, value))

    def project_init(code: str, name: str, nodes: dict[str, str]) -> str:
        """ИЗМЕНЯЕТ папку: создаёт проект cadv в папке запуска сервера (project.yaml, git).
        code — 2–4 латинские буквы (SLD); nodes — узлы изделия: {"R": "Рельс", "E": "Торцы"}."""
        p = Project.init(Path(root), code, name, nodes)
        return _clip({"project": p.code, "root": str(p.root), "nodes": p.nodes})

    def part_new(node: str, name: str, tech: str, material: str | None = None,
                 thickness: float | None = None) -> str:
        """ИЗМЕНЯЕТ репозиторий: новая деталь с автономером (SLD-R-02) и заготовкой part.py.
        tech: laser | mill | print. Дальше — part_write с кодом build123d, затем release."""
        part = proj().new_part(node, name, tech, material, thickness)
        return _clip({"part": part.id, "script": str(part.script), "yaml": str(part.path / "part.yaml")})

    def vendor_new(key: str, node: str, name: str, interfaces: dict[str, float],
                   article: str | None = None, seller: str | None = None) -> str:
        """ИЗМЕНЯЕТ репозиторий: покупная деталь (без ревизий) с размерами по каталогу.
        key — имя для iface(): MGN12H; interfaces — {"hole_dx": 20, "height": 13}."""
        part = proj().new_vendor(key, node, name, article, seller,
                                 {k: {"catalog": v} for k, v in interfaces.items()})
        return _clip({"part": part.id, "key": key, "path": str(part.path)})

    def part_source(part: str) -> str:
        """Код детали (part.py) и её настройки (part.yaml): технология, материал, маркировка."""
        p = proj().part(part)
        yaml_path = p.path / ("interface.yaml" if p.vendor else "part.yaml")
        return _clip({"part": p.id, "part.py": p.script.read_text("utf-8") if p.script.exists() else None,
                      "yaml": yaml_path.read_text("utf-8")})

    def part_write(part: str, code: str) -> str:
        """ИЗМЕНЯЕТ репозиторий: записывает part.py детали (build123d; результат — переменная part,
        размеры покупных — через iface("KEY.name")) и сразу собирает: хэш, объём или ошибка."""
        from .build import BuildError, build_part
        pr = proj()
        p = pr.part(part)
        p.script.write_text(code, "utf-8")
        try:
            res = build_part(pr, p, write=False)
        except BuildError as e:
            return _clip({"part": p.id, "written": True, "built": False, "error": str(e)})
        return _clip({"part": p.id, "written": True, "built": True, "geom_hash": res.geom_hash,
                      "summary": res.summary, "interfaces": res.reads})

    def release_all(force: bool = False) -> str:
        """ИЗМЕНЯЕТ репозиторий: выпускает все изменённые детали (коммит + тег на каждую),
        в конце отправляет на сервер проекта, если он подключён."""
        pr = proj()
        out: list[Any] = []
        for pid, p in pr.parts().items():
            if p.vendor:
                continue
            r = ops.release(Project(pr.root), pid, force=force, push=False)
            out.append({"part": pid, "rev": str(r.rev) if r.rev else None, "created": r.created,
                        "message": r.message})
        if any(o["created"] for o in out):
            sent = ops.push_quiet(Project(pr.root)).strip()
            if sent:
                out.append({"server": sent})
        return _clip(out)

    def part_link(part: str, rev: str | None = None) -> str:
        """Ссылка на деталь на сайте компании (3D, STEP, история) — давайте её человеку, когда он хочет посмотреть."""
        from .ops import qr_target
        pr = proj()
        p = pr.part(part)
        if not rev and not p.vendor:
            latest = pr.latest(p.id)
            rev = str(latest.rev) if latest else "work"
        url = qr_target(pr, p.id, rev or "work")
        return url or "Проект не связан с сервером компании: откройте его в программе cadv и нажмите «На сервер»"

    def assembly_export(assembly: str, travel: dict[str, float] | None = None) -> str:
        """STEP сборки (build/assemblies/<имя>.step): дерево, цвета, номера; travel — положение ходов {"x": 100}."""
        from .build import export_assembly
        return _clip({"step": str(export_assembly(proj(), assembly, travel))})

    def team_status() -> str:
        """Состояние проекта для команды: ветка, несохранённые файлы, расхождение с сервером компании."""
        from .vcs import Repo
        r = Repo(proj().root)
        st = r.status()
        return _clip({k: st[k] for k in ("branch", "upstream", "ahead", "behind", "files", "merging", "conflicts",
                                         "autosaves")})

    def version_save(message: str, push: bool = True) -> str:
        """ИЗМЕНЯЕТ репозиторий: сохранить все изменения версией с описанием и (push) отправить на сервер компании."""
        from .vcs import Repo
        r = Repo(proj().root)
        sha = r.save(message)
        res = {"sha": sha}
        if push and r.remote_url():
            res.update(r.sync())
        return _clip(res)

    def team_sync() -> str:
        """ИЗМЕНЯЕТ репозиторий: получить изменения коллег и отправить свои (текущая ветка)."""
        from .vcs import Repo
        return _clip(Repo(proj().root).sync())

    def branches_list() -> str:
        """Ветки проекта: последняя версия, автор, на сколько впереди/позади основной, отправлена ли."""
        from .vcs import Repo
        return _clip(Repo(proj().root).branches())

    def branch_switch(name: str, create: bool = False) -> str:
        """ИЗМЕНЯЕТ рабочую папку: перейти в ветку (create=True — создать от текущей версии).
        Несохранённые правки остаются в прежней ветке и вернутся, когда в неё вернутся."""
        from .vcs import Repo
        r = Repo(proj().root)
        return _clip(r.create_branch(name) if create else r.switch(name))

    def history(limit: int = 30) -> str:
        """Последние версии всех веток: кто, когда, что, родители (дерево истории)."""
        from .vcs import Repo
        g = Repo(proj().root).graph(limit=limit)
        return _clip([{k: c[k] for k in ("sha", "parents", "author", "ts", "subject", "refs")} for c in g["commits"]])

    def version_restore(sha: str) -> str:
        """ИЗМЕНЯЕТ репозиторий: откатить проект к версии sha — новой версией, история не теряется."""
        from .vcs import Repo
        return _clip({"sha": Repo(proj().root).restore_version(sha)})

    def mark(part: str, rev: str, status: str | None = None, ordered: int | None = None,
             made: int | None = None, installed: int | None = None, removed: int | None = None) -> str:
        """ИЗМЕНЯЕТ репозиторий: физические экземпляры ревизии — status (ordered/made/installed/removed/scrapped)
        и счётчики. «Заказал 2 площадки r2» → mark(part, "r2", "ordered", ordered=2)."""
        return _clip(proj().set_instance(part, rev, status, ordered=ordered, made=made,
                                         installed=installed, removed=removed))

    def branch_merge(name: str) -> str:
        """ИЗМЕНЯЕТ репозиторий: сливает ветку-альтернативу в main с перенумерацией ревизий и проверкой."""
        return _clip(ops.merge(proj(), name))

    return {f.__name__: f for f in (
        parts_list, part_history, part_source, part_diff, stale_check, where_used, bom, check, joints,
        project_init, part_new, vendor_new, part_write, assembly_source, assembly_write, release, release_all, measure, mark,
        branch_create, branch_merge, assembly_export, team_status, version_save, team_sync, branches_list,
        branch_switch, history, version_restore, part_link)}


def serve(root: Path) -> None:
    try:
        from mcp.server.mcpserver import MCPServer as Server  # mcp >= 2
    except ImportError:
        try:
            from mcp.server.fastmcp import FastMCP as Server  # mcp 1.x
        except ImportError as e:
            raise SystemExit("Нужен пакет mcp: pip install 'cadv[mcp]'") from e
    server = Server("cadv")
    for fn in make_tools(Path(root)).values():
        server.tool()(fn)
    server.run()
