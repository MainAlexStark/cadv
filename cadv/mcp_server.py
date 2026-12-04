"""MCP-сервер cadv: те же операции для Claude, запускается локально рядом с репозиторием.

    cadv -C ~/frezer mcp          # stdio

Инструменты: parts_list, part_history, part_diff, stale_check, where_used, bom,
check, release, branch_create, measure. Изменяющие (release, branch_create, measure)
помечены в описании; ответы обрезаются до разумного размера.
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
        return Project(root)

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

    return {f.__name__: f for f in (parts_list, part_history, part_diff, stale_check, where_used,
                                    bom, check, release, branch_create, measure, site_build)}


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
