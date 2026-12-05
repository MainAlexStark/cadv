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
        """Пересечения в крайних положениях ходов, сборка всех деталей, видимость маркировки."""
        return _clip(ops.check(proj(), assembly))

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

    def site_build(out: str = "site", build: bool = False) -> str:
        """Собирает статический веб-просмотрщик ревизий (страницы, 3D, плашка «устарела»)."""
        from .site import build_site
        return _clip(build_site(proj(), Path(out), build=build))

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

    def project_remote(url: str, viewer_url: str | None = None) -> str:
        """ИЗМЕНЯЕТ репозиторий: подключить проект к серверу пользователя. url — git-remote вида
        ssh://user@cad.example.com/opt/cadv/viewer/repos/frz.git, viewer_url — https://frz.cad.example.com
        (обе строки печатает `./deploy.sh new-project КОД` на VPS). Задаёт origin, пишет viewer_url
        в project.yaml и отправляет все ветки и теги; сайт проекта сервер собирает сам."""
        return ops.set_remote(proj(), url, viewer_url)

    def server_connect(host: str, domain: str | None = None) -> str:
        """ИЗМЕНЯЕТ репозиторий и сервер: подключить проект к своему VPS одним действием.
        host — как пользователь заходит по ssh (root@1.2.3.4 или просто IP). Если на сервере
        ещё нет cadv, он ставится сам (Docker, HTTPS, просмотрщик; 5–10 минут), без domain адрес
        будет <ip>.sslip.io — DNS не нужен. Дальше: репозиторий проекта на сервере, origin,
        viewer_url, отправка; после этого каждый выпуск сам уходит на сервер и обновляет сайт.
        Если сервер не пускает по ключу — ответ скажет, какую одну команду выполнить в терминале."""
        return ops.server_connect(proj(), host, domain)

    def user_invite(name: str, admin: bool = False) -> str:
        """ИЗМЕНЯЕТ сервер: пригласить человека на сайт организации («добавь Ивана на сайт»).
        Возвращает ссылку-приглашение на 7 дней — по ней человек сам задаёт пароль; передайте её
        пользователю. admin=True — сможет сам приглашать людей (страница /admin на сайте)."""
        return ops.user_invite(proj(), name, admin)

    def users_list() -> str:
        """Кто есть на сайте организации (имена, кто администратор)."""
        return _clip(ops.users_list(proj()))

    def project_push() -> str:
        """Отправить ветки и теги на сервер проекта (после выпуска это делается само).
        Нужен, если прошлая отправка не удалась или изменения были без выпуска."""
        return ops.sync(proj())

    def assembly_export(assembly: str, travel: dict[str, float] | None = None) -> str:
        """STEP сборки (build/assemblies/<имя>.step): дерево, цвета, номера; travel — положение ходов {"x": 100}."""
        from .build import export_assembly
        return _clip({"step": str(export_assembly(proj(), assembly, travel))})

    def viewer_link(part: str, rev: str | None = None) -> str:
        """Ссылка на страницу детали/ревизии в веб-просмотрщике (3D, история, что изменилось, файлы, QR) —
        давайте её человеку, когда он хочет посмотреть деталь глазами."""
        pr = proj()
        p = pr.part(part)
        base = pr.config.get("viewer_url")
        if not rev and not p.vendor:
            latest = pr.latest(p.id)
            rev = str(latest.rev) if latest else None
        page = f"{p.id}/{rev}.html" if rev else f"{p.id}/index.html"
        if base:
            return f"{str(base).rstrip('/')}/{page}"
        return (f"viewer_url не задан: локально — {pr.root / 'site' / page} после site_build; "
                "чтобы была ссылка для телефона и QR — разверните viewer/deploy.sh и задайте viewer_url")

    def site_publish(build: bool = False) -> str:
        """ИЗМЕНЯЕТ сервер просмотрщика: собирает сайт и заливает на VPS (viewer_publish в project.yaml)."""
        from .site import publish
        return _clip(publish(proj(), build=build))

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
        parts_list, part_history, part_source, part_diff, stale_check, where_used, bom, check, viewer_link,
        project_init, part_new, vendor_new, part_write, release, release_all, measure, mark,
        branch_create, branch_merge, assembly_export, site_build, site_publish, server_connect, project_remote, project_push, user_invite, users_list)}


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
